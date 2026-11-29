"""Index every PDF in Project-Q2-DataBase/manuals into Chroma. Run: uv run python -m app.ingest"""
import re

from langchain_community.document_loaders import PyPDFLoader
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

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


def main() -> None:
    pages = []
    for pdf in sorted(MANUALS_DIR.glob("*.pdf")):
        serial=pdf.name.split("_")[0]
        for page in PyPDFLoader(str(pdf)).load():
            page.metadata = {"doc": pdf.name, "page": page.metadata["page"] + 1, "serial": serial}
            page.page_content = clean_page(page.page_content)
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
