"""Documentation agent: RAG over the PDF manuals indexed by `python -m app.ingest`."""
import json
import math
import re
from collections import Counter

from functools import cache
from langchain_core.documents import Document
from langchain_core.messages import HumanMessage, SystemMessage

from langchain_chroma import Chroma

from app.config import CHROMA_DIR, get_embeddings, EMBED_MODEL, SUMMARIES
from app.access import query_one, query_all


# "the manual often names things differently": "Non c'è un tasto o interruttore che toglie la corrente?" had the
# "DOOR LOCK disconnecting knife switch" (p.72) in context and answered that the manual names no such switch
# (RESULTS.md section 42; in section 36, with the page missing from the context, this rule had not helped)
# interval headings: "Ogni quanto devo scaricare la condensa?" had p.196 ("11.5.1.1 EVERY 40 WORKING HOURS ... Drain the
# possible condensate") and answered that no interval is given (RESULTS.md section 44)
PROMPT = """You are a technical assistant for AROL capping machines.
Reply in the same language as the user's question: English question -> English answer, Italian question -> Italian answer.
Answer ONLY from the manual excerpts and the platform data below. The manual often names things differently from the user: if an
excerpt describes the device, part or procedure asked about under another name, answer with it and give the
manual's name for it. If they only describe a similar but different part, give it and say that it is a different
part. Say that they do not contain the answer only if none of them is about what was asked.
When the user asks whether they may or can do something, look first for a prohibition or a required condition
in the excerpts (forbidden, prohibition, only with the machine stopped): if one excludes it, the answer is no.
In a fault table ("FAULT CAUSE REMEDY") the rows after a fault are all its causes until the next fault: give every cause
with its remedy, not only the first one.
In the maintenance tables every operation listed under a heading such as "EVERY 40 WORKING HOURS" has that
interval, also when the heading is far above it.
Letters in brackets in the text, like (A) or (CW), are labels of parts in the figures: never a direction and never a step.
Cite pages like [manual.pdf p.12], with the page of the excerpt's label, never a page number written inside the text
(the manual's own cross-references use the printed page numbers).

{context}"""


@cache
def vectorstore() -> Chroma:
    return Chroma(
        collection_name=re.sub(r"[^a-zA-Z0-9]+", "-", EMBED_MODEL),
        persist_directory=str(CHROMA_DIR),
        embedding_function=get_embeddings(),
    )

def context(state) -> tuple[str, list]:
    """Documentation part of the prompt (rules + manual excerpts) and the chunks that may become sources."""
    q = state["question"]
    serial = state["serial_number"]

    asked = alarm_codes(q)  # alarm codes written in the question: all of them, also outside the platform catalogue
    codes = list(asked)
    # 7d: with telemetry in the answer, also look up ALL the machine's alarm codes in its manual, so that
    # "how do I fix them?" gets every remedy. Each found row is labelled repeated / once, as in the telemetry,
    # so one-off codes are not presented as recurring.
    # Alarms are operational data: never read them when the user may not see telemetry.
    times = {}  # alarm number -> times raised on this machine
    if "telemetry" in state.get("allowed", []):
        for num, mnemonic, count in machine_alarm_codes(state["machine_id"]):
            times[num] = count
            if num not in {n for n, _ in codes}:
                codes.append((num, mnemonic))

    exact, notes, found_codes, unresolved = [], [], set(), False
    asked_nums, unlisted_machine_codes = {n for n, _ in asked}, False
    for num, mnemonic in codes:
        rows = alarm_chunks(serial, num, mnemonic)
        if rows:
            found_codes.add(num)
            name = f"AL{num:03d} ({mnemonic})" if mnemonic else f"AL{num:03d}"
            notes.append(f'Alarm {name} is the row starting with "{num}" in the alarm table below.')
            shared = shared_row(rows, num)
            if shared:
                # "shares the description and reset mode" + "report both" made the LLM invent a reset for AL021
                # (row 20 has none in the PDF) taken from another row: give the text and nothing else (section 29)
                notes.append(f'Row {num} has no text of its own (merged cells in the PDF): its whole text is the one of '
                             f'row {shared[0]}: "{shared[1]}". Report only this text for AL{num:03d}; if it has no '
                             f'reset instruction, say that the manual gives none.')
            elif any(table_rows(d.page_content).get(num) == "" for d in rows):
                unresolved = True
            if num in times:
                notes.append(f"AL{num:03d} was raised {times[num]} times on this machine (repeated)." if times[num] >= 2
                             else f"AL{num:03d} was raised once on this machine (not repeated).")
        elif num in asked_nums:
            notes.append(f"Alarm AL{num:03d} is not listed in this machine's manual.")
        else:
            # only 17478 has an alarm table: for MCH-0001 the answer listed 26 codes "not listed in the manual"
            # (RESULTS.md section 40). Codes the user did not name get one sentence in all.
            unlisted_machine_codes = True
        seen = {d.page_content for d in exact}
        exact += [d for d in rows if d.page_content not in seen]  # e.g. AL019 and AL020 share one chunk
    if unresolved:  # only for an empty row whose lending row is in another chunk (shared_row could not resolve it)
        notes.append("In that table, rows without their own description share the DESCRIPTION and RESET MODE "
                     "of the nearest row above: report both.")
    if unlisted_machine_codes:
        # written as a fact: as an instruction ("say so in one sentence…") it was copied into an answer (section 52)
        notes.append("None of this machine's other alarm codes is described in its manual.")
    if asked_nums - found_codes:
        # "Alarm AL062 is not listed ..." was copied word for word in English to an Italian question (RESULTS.md section 26)
        notes.append("Tell the user which alarms are not listed, in the language of their question "
                     "(translate this note when the question is not in English).")
    note = " ".join(notes)  # with one alarm: the same note as before

    docs = retrieve(q, serial, state.get("section_titles") or [], state.get("search_query") or "",
                    state.get("pages") or [])
    seen = {d.page_content for d in exact}
    docs = exact + [d for d in docs if d.page_content not in seen]
    tech = technical_data(serial)  # always there, last: one short chunk
    if tech is not None and tech.page_content not in {d.page_content for d in docs}:
        docs.append(tech)

    # the note goes BEFORE the excerpts: small models follow instructions read before the data
    # the manual's cross-references ("as described in 4.4.8 ... page 18") use the printed page numbers: rewritten as
    # PDF pages, the ones the viewer opens; the LLM cited "p.18" for the printed page (RESULTS.md section 50)
    offset = page_offset(serial)
    def pdf_pages(text: str) -> str:
        return text if offset is None else re.sub(r"\b(page)\s+(\d+)", lambda m: f"{m.group(1)} {int(m.group(2)) + offset}", text)
    def block(ds):
        # the second chunk of a fault table has no heading: two of the five causes were given (RESULTS.md section 65)
        def label(d):
            note = " (fault table: each fault is followed by ALL its causes with their remedies)" if d.metadata["page"] in tables else ""
            return f"[{d.metadata['doc']} p.{d.metadata['page']}]{note}"
        return "\n\n".join(f"{label(d)}\n{pdf_pages(d.page_content)}" for d in ds)
    tables = {d.metadata["page"] for d in manual_sections(serial)[1] if "FAULT CAUSE REMEDY" in d.page_content}
    excerpts = note + "\n\n" + block([d for d in docs if not d.metadata.get("rule")])
    rules = [d for d in docs if d.metadata.get("rule")]
    if rules:
        # apart from the excerpts: among them, "it is forbidden to work on moving components" ended up in answers about
        # greasing the chuck or changing a lamp (RESULTS.md section 65)
        excerpts += ("\n\nProhibitions written in the manual. Use them only when the user asks whether something is allowed "
                     "or safe; for every other question ignore them:\n\n" + block(rules))
    # identity AFTER the excerpts and labelled: at the top it made the LLM list the whole alarm table, answer
    # Italian questions in English and mix quote ids (RESULTS.md section 29)
    # only when the manual answers alone (identity questions are routed to documentation only): combined with the
    # commercial section it made the LLM give a quote another quote's discount (com-latest-revision-e7, section 29)
    # now with every combination: "Che versione software ha questa macchina e quando è stata consegnata?" (documentation
    # + commercial) got "the manual does not say"; the quote mix-up of section 29 is prevented by the quote id and the
    # computed changes on every revision line (RESULTS.md section 40)
    identity = machine_identity(state["machine_id"])
    if identity:
        # the questions it answers named: with 8 manual excerpts and no answer in them, "Which software version does this
        # machine run?" got "the excerpts do not contain the answer" (RESULTS.md section 44)
        excerpts += (f"\n\nPlatform data about this machine (not from the manual). It answers questions about the machine's "
                     f"model, serial number, configuration, control / PLC, software version and delivery date:\n{identity}")
        # read last, so it beats the English text just above when the manual has no answer (section 29)
        excerpts += "\n\nReply in the same language as the user's question."
    # none of the alarms asked about is in this manual: no page to offer
    sources = [] if asked and not found_codes & {n for n, _ in asked} else docs
    return PROMPT.format(context=excerpts.strip() or "(no manual indexed)"), sources


ITALIAN = set("il lo la le gli un una uno di del della dei delle da dal dalla con su per tra che come cosa quale quali "
              "quando perché perche non è sono ho ha hai questa questo quanto quanta quanti mi si ci fa ieri oggi domani "
              "c'è ce posso devo".split())
ENGLISH = set("the a an is are was were what how which when why who do does did can could should must my "
              "this that these it of to with there have has".split())


def language(question: str) -> str | None:
    """Language of the question by its common words; None when it cannot tell (e.g. "AL017?")."""
    words = re.findall(r"[a-zàèéìòù]+", question.lower())
    it, en = sum(w in ITALIAN for w in words), sum(w in ENGLISH for w in words)
    if re.search(r"\bI\b", question):  # the English pronoun; the Italian article "i" is written small
        en += 1
    if it == en and len(words) > 2:
        # no common word of either ("Dove si possono ordinare i lubrificanti?"): nearly every Italian word ends in a vowel
        vowels = sum(w[-1] in "aeiouàèéìòù" for w in words) / len(words)
        it, en = (1, 0) if vowels >= 0.75 else (0, 0)
    return "Italian" if it > en else "English" if en > it else None


# Line 1 (the action as an Italian infinitive) comes before the English query: asked for the query directly, with the
# long list of titles (many "START UP") in view, gemma4 wrote "How to turn on the machine" for "Come spengo la
# macchina?"; writing "spegnere la macchina" first fixes the verb (RESULTS.md section 35).
# "already installed and in use": "How do I disconnect the power supply?" picked the installation chapter
# ("8.9 ELECTRICAL CONNECTION") instead of the maintenance procedures (RESULTS.md section 37).
# "For a fault, describe the fault": for "Le bottiglie si rompono durante la tappatura" the query was a guessed
# cause, "check closing head adjustment" (RESULTS.md section 39). "Keep the user's key words, translated": "posso
# prendere la scossa?" became "is the machine safe to touch", without "electric shock" (RESULTS.md section 40).
# Line 3, the manual's wording: "grease the turret" -> "turret lubrication" (RESULTS.md section 41).
PICK_PROMPT = """Below are the section titles of the use and maintenance manual of this machine. The machine is already
installed and in use: the user is an operator or a maintenance technician working on it.
Line 1: what the user wants to do or know, as an Italian verb in the infinitive and its object
(for example "pulire il selezionatore", "sapere la temperatura ammessa").
Line 2: an English search query for that, with the technical words a machine manual would use; keep the
user's key words, translated. For a fault,
describe the fault as the user states it (for example "caps fall from the chute"), not a cause you guess.
Line 3: the same search rewritten with the words a capping machine manual uses for those parts and
operations, when they differ from the user's.
Then up to 3 titles, copied exactly from the list, of the sections most likely to answer the question,
one per line. If no title fits, write NONE instead of the titles.

Section titles:
{titles}"""

# numbered section heading on its own line, e.g. "9.8 WORKING CYCLE STOP"
HEADING = re.compile(r"^(\d+(?:\.\d+)+\.?\s+[A-Z][A-Z0-9 ,/()\-&'.]{3,80})$", re.M)


def is_toc(text: str) -> bool:
    """Chunk of the manual's table of contents: titles followed by dot leaders and a page number."""
    return len(re.findall(r"\.{4,}\s*\d+", text)) >= 3


def manual_sections(serial: str) -> tuple[list[str], list[Document]]:
    """Section titles of one machine's manual (about 5% of its text) and its chunks, table of contents excluded."""
    r = vectorstore().get(where={"serial": serial})
    chunks = [Document(page_content=t, metadata=m) for t, m in zip(r["documents"], r["metadatas"]) if not is_toc(t)]
    chunks.sort(key=lambda d: d.metadata["page"])
    titles = list(dict.fromkeys(h.strip() for d in chunks for h in HEADING.findall(d.page_content)))
    return titles, chunks


def pick_titles(llm, question: str, serial: str) -> tuple[str, list[str]]:
    """(English search query, titles of at most 3 sections) that the LLM picks from this machine's manual index.

    The operator's words ("switch off", "si arresta") are not the manual's ("WORKING CYCLE STOP"): neither
    vectors nor BM25 bridge them, the index does (RESULTS.md section 31). The same call writes an English query
    for the search (section 32). Only the manual of the user's machine.
    Runs in its own graph node: its tokens must never be streamed to the user.
    """
    titles, _ = manual_sections(serial)
    if not titles:
        return "", []
    reply = llm.invoke([SystemMessage(PICK_PROMPT.format(titles="\n".join(titles))), HumanMessage(question)]).content
    lines = [line.strip() for line in reply.splitlines() if line.strip()]
    known = {norm(t).strip(): t for t in titles}
    free = [l for l in lines if norm(l).strip() not in known and l != "NONE"]  # action, query, manual wording
    # lines 2 and 3 searched together: the user's words and the manual's ("grease" + "lubrication", RESULTS.md
    # section 41; a hand-written synonym list did the same and was removed: it only covered the cases seen)
    query = " ".join(free[1:3]) if len(free) > 1 else (free[0] if free else "")
    picked = [known[norm(l).strip()] for l in lines if norm(l).strip() in known]  # never a title the LLM invented
    return query, picked[:3]


PAGES_PROMPT = """Below is the list of the pages of the use and maintenance manual of a capping machine. Each line has the page number
and, in everyday words, the questions and problems that page answers.
The user asks something. Write the page numbers of the 5 pages most likely to answer, most likely first, separated by
commas. Only numbers.

{pages}"""


@cache
def page_list(serial: str) -> str:
    """One line per page of this manual: "152: Why aren't the caps coming out of the sorter? ..." (app.summarize)."""
    pages = json.loads(SUMMARIES.read_text()).get(serial, {}) if SUMMARIES.exists() else {}
    def some(lines):
        # 4 lines taken along the page: the first 4 covered only its first chunk (p.50, RESULTS.md section 65)
        return " ".join(lines[i] for i in sorted({0, min(1, len(lines) - 1), len(lines) // 2, len(lines) - 1}))
    return "\n".join(f"{p}: {some(lines)}" for p, lines in sorted(pages.items(), key=lambda x: int(x[0])) if lines)


def pick_pages(llm, question: str, serial: str, limit: int = 3) -> list[int]:
    """Pages of this manual that the LLM chooses by reading what every page answers.

    The titles say little ("9.5 EMPTYING OF THE CAPS DISTRIBUTION SYSTEM") and the fault tables have none: "i tappi non
    scendono" never reached p.152. With these pages added, the right page reaches the context in 107 questions out of
    107, 96 without (RESULTS.md section 65).
    """
    pages = page_list(serial)
    if not pages:
        return []
    reply = llm.invoke([SystemMessage(PAGES_PROMPT.format(pages=pages)), HumanMessage(question)]).content
    listed = {int(line.split(":", 1)[0]) for line in pages.splitlines()}
    return [p for p in dict.fromkeys(int(n) for n in re.findall(r"\d+", reply)) if p in listed][:limit]


def page_chunks(serial: str, pages: list[int]) -> list[Document]:
    """The chunks of these pages, without the one-row chunks of the lubrication list."""
    chunks = [d for d in manual_sections(serial)[1] if not d.page_content.startswith("Lubrication point list:")]
    return [d for p in pages for d in chunks if d.metadata["page"] == p]


def section_chunks(serial: str, titles: list[str]) -> list[Document]:
    """For each title, the first chunk of the manual (table of contents excluded) that contains it."""
    if not titles:
        return []
    _, chunks = manual_sections(serial)
    found = []
    for key in (norm(t).strip() for t in titles):
        # the title as a heading line, not a "see 5.4 SAFETY PROCEDURES ..." reference inside another section
        hit = next((i for i, d in enumerate(chunks) if chunks[i] not in found
                    and any(norm(h).strip() == key for h in HEADING.findall(d.page_content))), None)
        if hit is None:
            continue
        found.append(chunks[hit])
        # heading at the very end of its chunk: the section text is in the next one (RESULTS.md section 50)
        heading = next(m for m in HEADING.finditer(chunks[hit].page_content) if norm(m.group(1)).strip() == key)
        if len(chunks[hit].page_content) - heading.end() < 80 and hit + 1 < len(chunks) and chunks[hit + 1] not in found:
            found.append(chunks[hit + 1])
    return found


def following(serial: str, chunk: Document, limit: int) -> list[Document]:
    """The next chunks of the manual while the text of `chunk` goes on (until a section starts), at most `limit`."""
    chunks = manual_sections(serial)[1]
    out = []
    i = chunks.index(chunk)
    for d in chunks[i + 1:i + 1 + limit]:
        head = HEADING.search(d.page_content)
        if head and head.start() < 80:
            break  # the next section starts here
        out.append(d)
        if head:
            break  # it starts further down: the top of this chunk is the end of the section
    return out


def continuation(serial: str, titles: list[str], pages: list[int] = (), limit: int = 2) -> list[Document]:
    """The rest of the first picked section and of the first picked page when their text goes on in the next chunks.

    "How do I adjust the belt of the head rotation motor?" stopped at p.131: p.132 says to tighten the bolts and put
    the casing back, and only the first chunk of a section was in the context (RESULTS.md section 62). The same for a page
    chosen from the list: the timing of the star-wheel (p.250) ends on p.251, with the bolt to tighten (section 65).
    """
    out = []
    first = section_chunks(serial, titles[:1])
    if first:
        headings = list(HEADING.finditer(first[-1].page_content))
        # another section starting in the same chunk: this one is over
        if not headings or norm(headings[-1].group(1)).strip() == norm(titles[0]).strip():
            out += following(serial, first[-1], limit)
    chunks = page_chunks(serial, list(pages[:1]))
    if chunks:
        # 3 pages: the height adjustment of the 17203 goes from p.45 to p.48, where the screws are locked again (section 67)
        out += [d for d in following(serial, chunks[-1], 3) if d.page_content not in {x.page_content for x in out}]
    return out


# line of the table of contents: "4.3 CLOSING MACHINE TECHNICAL DATA ........ 12"
TOC_LINE = re.compile(r"^(\d+(?:\.\d+)*\.?\s+[^\n]*?)\s*\.{3,}\s*(\d+)\s*$", re.M)


@cache
def page_offset(serial: str) -> int | None:
    """PDF page minus printed page in this manual, from its table of contents; None for a manual without one.

    Constant within a manual (17478: +11 for 210 titles, the others +5 or +7).
    """
    r = vectorstore().get(where={"serial": serial})
    toc = {norm(title).strip(): int(p) for t in r["documents"] if is_toc(t) for title, p in TOC_LINE.findall(t)}
    _, chunks = manual_sections(serial)
    offsets = Counter(d.metadata["page"] - toc[k] for d in chunks for h in HEADING.findall(d.page_content)
                      if (k := norm(h).strip()) in toc)
    return offsets.most_common(1)[0][0] if offsets else None


@cache
def technical_data(serial: str) -> Document | None:
    """The technical data page of this manual (pitch diameter, heads, direction of rotation, weight, power...), None for
    a manual without one (the Closys manuals).

    Many short questions are answered there ("which way does it rotate?", "how much power?") and the search missed it:
    "In che senso ruota questa macchina?" was read as "understand the production cycle" (RESULTS.md section 46).
    """
    _, chunks = manual_sections(serial)
    hits = [d for d in chunks if all(re.search(w, d.page_content, re.I) for w in ("pitch diameter", "direction of rotation", "weight"))]
    return max(hits, key=lambda d: len(d.page_content)) if hits else None


def references(serial: str, sections: list[Document], limit: int = 2) -> list[Document]:
    """Pages the picked sections send the reader to ("see the table page 12"), at most `limit`.

    "8.8 PNEUMATIC CONNECTION" (p.67) only says "see the table page 12": the air pressure is in the technical data
    at printed page 12 = PDF page 23, which the search did not bring (RESULTS.md section 37).
    """
    offset = page_offset(serial) if sections else None
    if offset is None:
        return []
    _, chunks = manual_sections(serial)
    first = {}
    for d in chunks:
        first.setdefault(d.metadata["page"], d)
    out = []
    for s in sections:
        for p in re.findall(r"(?i)\bpage\s+(\d+)", s.page_content):
            d = first.get(int(p) + offset)
            if d is not None and d.metadata["page"] != s.metadata["page"] and d not in out + sections:
                out.append(d)
                break  # one page per section
    return out[:limit]


# words the manuals use for a rule, as printed ("It is forbidden to carry out maintenance ... on moving components")
PROHIBITION = re.compile(r"forbidden|prohibit|not allowed|do not use", re.I)


SENTENCE = re.compile(r"[^.•▪]+(?:\.(?=\d)[^.•▪]+)*[.•▪]?")


def prohibition_text(text: str) -> str:
    """Only the sentences or bullets of a chunk that state a prohibition; one opening a list ("... clean with:") keeps 250 characters of it."""
    out = []
    for m in SENTENCE.finditer(text):
        rule = PROHIBITION.search(m.group(0))
        if rule:
            rest = text[m.end():m.end() + 250] if ":" in m.group(0)[rule.end():] else ""
            out.append(" ".join((m.group(0) + rest).split()))
    return "\n".join(out)


@cache
def prohibition_rules(serial: str) -> list[tuple[Document, list[float]]]:
    """Every sentence of this manual that states a prohibition (8-18 of them), with its embedding."""
    rules = {}
    for d in manual_sections(serial)[1]:
        for line in prohibition_text(d.page_content).split("\n"):
            if line:
                rules.setdefault((line, d.metadata["page"]), Document(page_content=line, metadata=d.metadata))
    docs = list(rules.values())
    return list(zip(docs, get_embeddings().embed_documents([d.page_content for d in docs]))) if docs else []


def prohibitions(question: str, query: str, serial: str, limit: int = 3) -> list[Document]:
    """The prohibitions of the manual closest to the question and to its English query, one sentence each.

    "Can I do maintenance on moving parts?" got "yes": the search brings the procedures, not the line that forbids it
    (p.50, p.31: RESULTS.md section 60). Compared with single sentences: with whole pages p.31 ("prohibition to extinguish
    fires with water") reached the context only for some wordings of the query, 1 answer out of 5. Compared with the
    question too: the query changes at every run, and "fire suppression on the closing machine" brought the rules that
    name the closing machine instead (section 62).
    """
    rules = prohibition_rules(serial)
    if not rules:
        return []
    asked = [v for v in get_embeddings().embed_documents([question, query or question])]
    def cosine(a, b):
        return sum(x * y for x, y in zip(a, b)) / math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))
    return [d for d, v in sorted(rules, key=lambda r: -sum(cosine(a, r[1]) for a in asked))[:limit]]


def pick_sections(llm, question: str, serial: str) -> list[Document]:
    return section_chunks(serial, pick_titles(llm, question, serial)[1])


# search results always in the context besides the picked sections: with 4, p.49 (5th result) was left out for
# "How do I disconnect the power supply of the machine?" (RESULTS.md section 38). At most 3 + 5 + 2 references =
# 10 chunks; the longest answer prompt of the eval is 5721 tokens, under LLM_NUM_CTX.
SEARCH_SLOTS = 5


def retrieve(question: str, serial: str, titles: list[str], query: str = "", pages: list[int] = ()) -> list[Document]:
    """Chunks for the documentation context: picked sections taken in turn with the hybrid search results.

    The search uses the question and, when the pick call wrote one, its English query (fused by RRF). With picked
    sections the context holds them plus SEARCH_SLOTS search results, so the sections do not push the best results out: p.49
    ("door disconnecting switch") was found by the search and then dropped (RESULTS.md section 32).
    """
    if query and language(question) == "Italian":
        # the manuals are English: the Italian question's own search only pushed the English query's results down
        # (p.151 from 4th to 8th for "Le bottiglie si rompono durante la tappatura", RESULTS.md section 39)
        found = search(query, serial, k=8)
    else:
        found = search(question, serial, k=8)
        if query:
            found = fuse([found, search(query, serial, k=8)], k=8)
    sections = section_chunks(serial, titles)
    # always SEARCH_SLOTS search results besides the picked sections: with 6 slots in all only the top 3 results
    # entered, and p.49 (4th-5th) was left out for "Is there a switch that cuts the power..." (RESULTS.md section 36)
    # no section picked: their 3 slots go to the search (8 results), the context never exceeds 3 + SEARCH_SLOTS.
    # "Ogni quanto devo scaricare la condensa dell'aria?" (NONE picked) had its page 8th (RESULTS.md section 44)
    docs = with_sections(sections, found, k=(len(sections) or 3) + SEARCH_SLOTS)
    # last: put after their section they pushed the search results down (MRR 0.61 -> 0.59, section 37)
    docs += [d for d in references(serial, sections) if d.page_content not in {x.page_content for x in docs}]
    # the pages chosen from the page list, after the search results (RESULTS.md section 65)
    docs += [d for d in page_chunks(serial, pages) if d.page_content not in {x.page_content for x in docs}]
    for d in continuation(serial, titles, pages):
        if d.page_content in {x.page_content for x in docs}:
            docs = [x for x in docs if x.page_content != d.page_content]
        # right after the page it continues: at the end of the context p.251 was not read as the end of p.250 (section 65)
        before = [i for i, x in enumerate(docs) if x.metadata["page"] == d.metadata["page"] - 1 and not x.metadata.get("rule")]
        docs.insert(before[-1] + 1 if before else len(docs), d)
    # always, also when their page is already in the context: the rule of p.153 ("do not use water") was read between
    # "water at 35 °C" of p.55 and lost (RESULTS.md section 65)
    return docs + [Document(page_content=d.page_content, metadata={**d.metadata, "rule": True})
                   for d in prohibitions(question, query, serial)]


def fuse(lists: list[list[Document]], k: int) -> list[Document]:
    """Reciprocal rank fusion of ranked chunk lists (constant 60), first k."""
    scores, best = Counter(), {}
    for docs in lists:
        for rank, d in enumerate(docs):
            scores[d.page_content] += 1 / (60 + rank + 1)
            best.setdefault(d.page_content, d)
    return [best[text] for text, _ in scores.most_common(k)]


def with_sections(sections: list[Document], docs: list[Document], k: int = 4) -> list[Document]:
    """Picked section chunks and search results taken in turn (section, result, section, ...), no duplicates, k in all.

    All sections first pushed the best search result out (p.49 for "how do I make the machine safe"): taking them in
    turn keeps both (hit@4 0.93, MRR 0.66 against 0.63 with the sections first, RESULTS.md section 31).
    """
    out, seen = [], set()
    for pair in zip(sections + [None] * len(docs), docs + [None] * len(sections)):
        for d in pair:
            if d is not None and d.page_content not in seen:
                out.append(d)
                seen.add(d.page_content)
    return out[:k]


def machine_identity(machine_id: str) -> str:
    """Machine identity (Machines + MachineModels): visible to every user of the owning company, like the manual.

    PLC family and software version (E13) never reached the LLM, and "which software version?" asked by a
    commercial user went to telemetry and was refused (RESULTS.md section 29).
    """
    m = query_one(
        "SELECT m.machineId, m.serialNumber, mm.modelCode, mm.description, m.deliveryDate, m.plantLocation, "
        "m.configurationProfile, m.plcFamily, m.softwareVersion "
        "FROM Machines m JOIN MachineModels mm USING (modelId) WHERE m.machineId = ?",
        machine_id,
    )
    if m is None:
        return ""
    mid, serial, code, desc, delivered, plant, profile, plc, software = m
    return (f"Machine {mid} (serial {serial}): model {code} - {desc}; delivered {delivered}; {plant}; "
            f"configuration: {profile}; control: {plc}; software version: {software or 'no own control software (line PLC / hardwired)'}.")


def cited_sources(docs, answer: str) -> list[dict]:
    """Pages to offer as sources: only the ones the answer cites, none if it cites none.

    It used to offer all found pages when the answer cited none, so "the manual does not say how to switch
    off the machine" came with four unrelated pages (RESULTS.md section 23).
    """
    # "[... p.140, 141]" cites both pages: the second used to be lost
    cited = {int(n) for group in re.findall(r"pp?\.\s*(\d+(?:\s*[,\-–]\s*\d+)*)", answer) for n in re.findall(r"\d+", group)}
    sources = [k for k in dict.fromkeys((d.metadata["doc"], d.metadata["page"]) for d in docs) if k[1] in cited]
    return [{"doc": n, "page": p} for n, p in sources]


def norm(s: str) -> str:
    """Upper case; every run of non-alphanumerics becomes one space."""
    return re.sub(r"[^A-Z0-9]+", " ", s.upper())

# "AL062", "AL 62", "AL-062", "al062", "AL017_LOW_AIR_PRESSURE", "allarme 62", "alarm 62".
# Lower-case "al" only without a space: "al 60%", "dal 20 luglio al 31 luglio" are Italian, not alarm codes.
# (?!\d) and not \b after the number: in "AL017_LOW_AIR_PRESSURE" the "_" is a word character
ALARM_REF = re.compile(r"\b(?:AL[\s-]?|[Aa][Ll]-?|(?i:allarme|alarm)\s+(?:n\.?\s*)?)0*(\d{1,3})(?!\d)")


def alarm_codes(question: str) -> list[tuple[int, str]]:
    """Alarm codes written in the question as (number, mnemonic), e.g. [(62, "RIGHT_REAR_DOOR_OPEN")].

    The mnemonic comes from the platform catalogue (table Alarms); "" for a code no machine has raised
    (e.g. AL021), which is then looked up in the manual by its row number only.
    """
    codes = {}
    for m in ALARM_REF.finditer(question):
        num = int(m.group(1))
        row = query_one("SELECT alarmCode FROM Alarms WHERE alarmCode LIKE ? LIMIT 1", f"AL{num:03d}%")
        codes.setdefault(num, row[0].split("_", 1)[1] if row else "")
    return list(codes.items())


def alarm_chunks(serial: str, num: int, mnemonic: str) -> list[Document]:
    """Chunks of this machine's manual that contain the alarm row, e.g. '62 RIGHT-REAR DOOR OPEN'.

    Without a mnemonic, or when the manual words it differently, the row is found by its number
    on the pages of the alarm table (the ones with the "MESSAGE DESCRIPTION RESET MODE" header).
    """
    r = vectorstore().get(where={"serial": serial})
    chunks = [Document(page_content=t, metadata=m) for t, m in zip(r["documents"], r["metadatas"])]
    if mnemonic:
        key = f" {num} {norm(mnemonic).strip()}"
        found = [d for d in chunks if key in " " + norm(d.page_content)]
        if found:
            return found
    pages = {d.metadata["page"] for d in chunks if "MESSAGE DESCRIPTION RESET MODE" in d.page_content}
    return [d for d in chunks if d.metadata["page"] in pages and num in table_rows(d.page_content)]

# English and Italian: an Italian question matched English chunks through "come", "di", "la" ("has not come out")
STOPWORDS = set("a an the of to in on for and or is are be do does how what which when why can i my this that it "
                "with by at from must should "
                "il lo la le gli un una uno di del della dei delle da dal dalla in con su per tra fra e o che come "
                "cosa quale quali quando perché si mi ci non è sono va ho ha questa questo".split())


def stem(word: str) -> str:
    """Crude English suffix cut: "disconnect" and "disconnecting", "inverter" and "inverters" become one word."""
    # no "-es": it made "bottles" -> "bottl" while "bottle" stayed "bottle"
    for suffix in ("ing", "ed", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def keywords(text: str) -> list[str]:
    # stemmed: BM25 compared exact words, so "switching off" never met "switched off" (RESULTS.md section 37)
    return [stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS and len(w) > 1]


def bm25_rank(query: str, chunks: list[Document], k1: float = 1.5, b: float = 0.75) -> list[Document]:
    """Chunks ordered by BM25 score for the query words (exact words: "STOP button" that embeddings miss)."""
    docs = [keywords(d.page_content) for d in chunks]
    if not docs:
        return []
    avg = sum(map(len, docs)) / len(docs)
    df = Counter(w for d in docs for w in set(d))
    n = len(docs)

    def score(words):
        tf = Counter(words)
        return sum(math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5)) * tf[w] * (k1 + 1)
                   / (tf[w] + k1 * (1 - b + b * len(words) / avg)) for w in set(keywords(query)) if w in tf)

    scores = [score(d) for d in docs]
    return [chunks[i] for i in sorted(range(n), key=lambda i: -scores[i]) if scores[i] > 0]


def search(q: str, serial: str, k: int = 4) -> list[Document]:
    """Hybrid search in one machine's manual: vector and BM25 lists of 4k chunks, fused with reciprocal rank fusion.

    Vectors alone missed "How do I stop the machine?" (p.137 "Press the red STOP button"): RESULTS.md section 23.
    """
    store = vectorstore()
    # table of contents never returned: "7 HOW TO ORDER SPARE PARTS ....... 40" made the LLM cite "p.40" (RESULTS.md section 44)
    # 4k per list, not 2k: with 16 each, "how to store the machine for a long time" lost p.224 ("If the closing machine
    # is not used for a long time, lubricate it again"), found in both lists further down (RESULTS.md section 58)
    depth = 4 * k
    vector = [d for d in store.similarity_search(q, k=depth + k, filter={"serial": serial}) if not is_toc(d.page_content)][:depth]
    r = store.get(where={"serial": serial})
    chunks = [Document(page_content=t, metadata=m) for t, m in zip(r["documents"], r["metadatas"]) if not is_toc(t)]
    # note: BM25 statistics recomputed per question (~200 chunks per manual, milliseconds); cache if manuals grow
    lists = [vector, bm25_rank(q, chunks)[:depth]]
    fused, best = Counter(), {}
    for docs in lists:
        for rank, d in enumerate(docs):
            fused[d.page_content] += 1 / (60 + rank + 1)  # RRF, the usual constant 60
            best.setdefault(d.page_content, d)
    # at most 2 chunks per page: the 7 one-row chunks of the lubrication point list filled 7 places out of 8 and the
    # table with the temperature of the lubricants stayed out (RESULTS.md section 65)
    top, per_page = [], Counter()
    for text, _ in fused.most_common():
        page = best[text].metadata.get("page")
        if per_page[page] < 2:
            per_page[page] += 1
            top.append(best[text])
    top = top[:k]
    # the 2 best exact-word matches always kept: "Drain the possible condensate" (p.196, BM25 2nd, not in the vector
    # list) was 9th after the fusion, under pages found by both lists (RESULTS.md section 44)
    missing = [d for d in lists[1][:2] if d.page_content not in {t.page_content for t in top}]
    return top[: k - len(missing)] + missing


# start of an alarm table row as PyPDF writes it: "66 ENTRANCE TUNNEL OPEN", number then upper-case title
ROW_START = re.compile(r"^(\d{1,3}) (?=[A-Z])", re.M)


def table_rows(text: str) -> dict[int, str]:
    """Alarm table rows of a chunk: number -> its own text (description + reset mode), "" when it has none.

    The title (upper case: message and sensor) ends at the first word with a lower-case letter. Rows whose
    cells are merged with the row above in the PDF (60-68 on p.86 of manual 17478) are left with the title only.
    """
    starts = list(ROW_START.finditer(text))
    rows = {}
    for m, nxt in zip(starts, starts[1:] + [None]):
        words = text[m.end(): nxt.start() if nxt else len(text)].split()
        first = next((i for i, w in enumerate(words) if any(c.islower() for c in w)), len(words))
        rows[int(m.group(1))] = " ".join(words[first:])
    return rows


def shared_row(chunks: list[Document], num: int) -> tuple[int, str] | None:
    """(row number, text) of the nearest row above that lends its text to row `num`, if `num` has none."""
    for d in chunks:
        rows = table_rows(d.page_content)
        if rows.get(num) == "":
            above = [n for n, t in rows.items() if n < num and t]
            if above:
                return max(above), rows[max(above)]
    # note: the lending row must be in the same chunk; a shared cell split across chunks keeps the general note
    return None


def machine_alarm_codes(machine_id: str) -> list[tuple[int, str, int]]:
    """Every alarm code raised on the machine as (number, mnemonic, times raised), most frequent first.
    Operational data: call only if telemetry is allowed."""
    # note: no limit; 9 codes / 4 chunks on MCH-0004, 18 codes (none in its manual) on MCH-0007
    alarm_codes = query_all("SELECT alarmCode, COUNT(*) FROM Alarms WHERE machineId = ? GROUP BY alarmCode "
                            "ORDER BY 2 DESC, 1", machine_id)
    codes = []
    for code, count in alarm_codes:
        (num, mnemonic) = code.split("_", 1)
        num = int(num[2:])  # "AL062" -> 62
        codes.append((num, mnemonic, count))
    return codes
