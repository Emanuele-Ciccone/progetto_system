"""Index every PDF in Project-Q2-DataBase/manuals into Chroma. Run: uv run python -m app.ingest"""
import re

from langchain_community.document_loaders import PyPDFLoader
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader

from app.agents.documentation import vectorstore
from app.config import MANUALS_DIR

# also recorded by app.eval_retrieval in every run file
CHUNK_SIZE = 1500
CHUNK_OVERLAP = 300

# lines repeated on every page; the first two carry the PRINTED page number, which differs from the PDF one
# (the LLM cited "p.40" for PDF page 51) and is not the page the frontend viewer opens
BOILERPLATE = re.compile(
    r"^[\dIVXLC]*\s*THIS MANUAL IS PROPERTY OF AROL.*$"  # AROL manuals: "40THIS MANUAL ..." (roman numerals in the front matter)
    r"|^\d+\s*\n\s*COPYRIGHT BY CLOSYS.*$"         # Closys manuals: page number alone, then the copyright line
    r"|^\s*COPYRIGHT BY CLOSYS.*$"
    r"|^AROL S\.p\.A\. - teaching copy.*$",        # footer of every manual
    re.M,
)


def clean_page(text: str) -> str:
    """Page text without the repeated header/footer lines."""
    return BOILERPLATE.sub("", text).strip()


# rows of the "LUBRICATION POINTS LIST" table as PyPDF extracts them (AROL manuals), e.g.
#   "Worm pin B 1 551A\n 5 250"          description, lubricant type, points, point code / grams per point, interval [h]
#   "Pistons controlling cam M4\n  1000"   description, type+code glued, interval only
LUBE_ROW = re.compile(r"^(?P<desc>[A-Za-z].*?) (?P<type>[A-Z]) (?P<n>\d+) (?P<code>\w+)\s*\n\s*(?P<qty>\d+)\s+(?P<h>\d+)", re.M)
LUBE_ROW_SHORT = re.compile(r"^(?P<desc>[A-Za-z].*?) (?P<type>[A-Z])(?P<code>\d+\w*)\s*\n\s+(?P<h>\d+)", re.M)


def lubrication_rows(text: str) -> list[str]:
    """One self-contained sentence per lubrication table row: the split rows alone are invisible to the embedding search."""
    if "LUBRICATION POINTS LIST" not in text:
        return []
    rows = [f"Lubrication point list: {m['desc']} (point {m['code']}) - lubricant type {m['type']}, {m['n']} point(s), "
            f"{m['qty']} g per point, lubricate every {m['h']} hours." for m in LUBE_ROW.finditer(text)]
    rows += [f"Lubrication point list: {m['desc']} (point {m['type']}{m['code']}) - lubricant type {m['type']}, "
             f"lubricate every {m['h']} hours." for m in LUBE_ROW_SHORT.finditer(text)]
    return rows


def text_positions(page) -> list[tuple[float, float, str]]:
    """(x, y, text) of every piece of text of a PDF page."""
    out = []
    def visit(op, args, cm, tm):
        if op in (b"Tj", b"TJ") and args:
            parts = args[0] if isinstance(args[0], list) else [args[0]]
            text = "".join(t.decode("latin-1") if isinstance(t, bytes) else t for t in parts if isinstance(t, (bytes, str)))
            out.append((tm[4], tm[5], text.strip()))
    page.extract_text(visitor_operand_before=visit)
    return out


def kit_rows(positions: list[tuple[float, float, str]]) -> list[tuple[str, str]]:
    """(part, hours) for each row of the "SPARE PART KIT / Working hours" tables, in page order.

    The plain text has only "Magnetic rings x x": the column is lost, and the answer put every part in the 3000 hour kit.
    An x belongs to the first hours heading at its right (marks are left-aligned in the cell, headings centred).
    """
    rows = {}
    for x, y, text in positions:
        rows.setdefault(round(y), []).append((x, text))
    out, hours, in_kit = [], [], False
    for y in sorted(rows, reverse=True):
        row = sorted(rows[y])
        texts = [t for _, t in row]
        joined = "".join(texts).replace(" ", "")
        if "SPAREPARTKIT" in joined:
            in_kit, hours = True, []
        elif in_kit and not hours and texts and all(re.fullmatch(r"\d{3,5}", t) for t in texts if t):
            hours = [(x, t) for x, t in row if t]
        elif in_kit and hours:
            marks = [x for x, t in row if t == "x"]
            if not marks:
                in_kit = False  # end of the table
                continue
            part = " ".join(t for x, t in row if t != "x" and x < marks[0]).strip()
            found = [next((h for hx, h in hours if hx >= m), None) for m in marks]
            if part and all(found):
                out.append((part, ", ".join(found)))
    return out


def with_kit_hours(text: str, rows: list[tuple[str, str]]) -> str:
    """Page text with "Magnetic rings x x" rewritten as "Magnetic rings: in the 6000, 12000 working hours kit"."""
    for part, hours in rows:
        text = re.sub(rf"^{re.escape(part)}\s+x(?:\s+x)*[ \t]*$", f"{part}: in the {hours} working hours kit", text, count=1, flags=re.M)
    return text


SPRING_HEADER = re.compile(r"Load\s+(kgf(?: \(N\))?)\s+Colou?r\s+Code", re.I)
SPRING_ROW = re.compile(r"^(\d+) (None|[A-Z]+(?:- ?[A-Z]+)?) ([A-Z]\d{2}[A-Z]\d{8})[ \t]*$", re.M)


def with_spring_rows(text: str) -> str:
    """Each row of the spring table as a sentence: "20 RED P03D00363500" was read as the row next to it (blue, 25 kg)."""
    header = SPRING_HEADER.search(text)
    if not header:
        return text
    unit = header.group(1)
    def sentence(m):
        colour = re.sub(r"- ?", "", m.group(2))
        return f"Spring for a load of {m.group(1)} {unit}: colour {'none' if colour == 'None' else colour}, code {m.group(3)}."
    return SPRING_ROW.sub(sentence, text)


def with_group_kit_hours(text: str, positions: list[tuple[float, float, str]]) -> str:
    """Page text with the marks of the "SPARE PARTS KIT" tables (Closys manuals) replaced by the hours of their column.

    Here a mark is centred under its heading, unlike the "SPARE PART KIT" tables, and one mark covers a group of parts:
    in the text it is a line with only "x" after the parts. The marks of the text and of the page are in the same order.
    """
    if "SPARE PARTS KIT" not in text:
        return text
    hours, marks = [], []
    for x, y, t in sorted(positions, key=lambda p: (-p[1], p[0])):
        if re.fullmatch(r"\d{4}", t):
            # the first heading of a new table replaces the previous ones
            hours = [(hx, hy, h) for hx, hy, h in hours if abs(hy - y) < 3] + [(x, y, t)]
        elif t == "x" and hours:
            marks.append(min(hours, key=lambda h: abs(h[0] - x))[2])
    if len(marks) != len(re.findall(r"(?:^|\s)x[ \t]*$", text, re.M)):
        return text  # not read with certainty: the text stays as it is
    it = iter(marks)

    def hours_of(m):
        kit = f"in the {next(it)} working hours kit"
        part = (m.group(1) or "").strip().rstrip(":")
        return f"{part}: {kit}" if part else f"(all the parts of this group: {kit})"
    return re.sub(r"^(?:(.*\S)[ \t]+)?x[ \t]*$", hours_of, text, flags=re.M)


def main() -> None:
    pages = []
    for pdf in sorted(MANUALS_DIR.glob("*.pdf")):
        serial=pdf.name.split("_")[0]
        reader = PdfReader(str(pdf))
        for page in PyPDFLoader(str(pdf)).load():
            page.metadata = {"doc": pdf.name, "page": page.metadata["page"] + 1, "serial": serial}
            page.page_content = clean_page(page.page_content)
            page.page_content = with_spring_rows(page.page_content)
            if "SPARE PARTS KIT" in page.page_content:
                page.page_content = with_group_kit_hours(page.page_content, text_positions(reader.pages[page.metadata["page"] - 1]))
            if "SPARE PART KIT" in page.page_content:
                rows = kit_rows(text_positions(reader.pages[page.metadata["page"] - 1]))
                page.page_content = with_kit_hours(page.page_content, rows)
            pages.append(page)
    if not pages:
        raise SystemExit(f"No PDF in {MANUALS_DIR}")

    chunks = RecursiveCharacterTextSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP).split_documents(pages)
    # extra small chunks for the lubrication tables (same doc/page/serial, so citations and filters still work)
    chunks += [Document(page_content=row, metadata=page.metadata) for page in pages for row in lubrication_rows(page.page_content)]
    vs = vectorstore()
    vs.reset_collection()  # full rebuild, no duplicates
    for i in range(0, len(chunks), 100):
        vs.add_documents(chunks[i:i+100])
    print(f"Indexed {len(chunks)} chunks from {len(pages)} pages")


if __name__ == "__main__":
    main()
