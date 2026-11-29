"""Documentation agent: RAG over the PDF manuals indexed by `python -m app.ingest`."""
import re

from functools import cache
from langchain_core.documents import Document

from langchain_chroma import Chroma

from app.config import CHROMA_DIR, get_embeddings, EMBED_MODEL
from app.access import query_one, query_all


PROMPT = """You are a technical assistant for AROL capping machines.
Answer ONLY from the manual excerpts below. If they do not contain the answer, say so.
Cite pages like [manual.pdf p.12].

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

    allarms = alarm_mnemonic(q)  # alarm code written in the question, if any
    codes = [allarms] if allarms else []
    # 7d: with telemetry in the answer, also look up the machine's most frequent alarms in its manual.
    # Alarms are operational data: never read them when the user may not see telemetry.
    if "telemetry" in state.get("allowed", []):
        codes += [c for c in machine_alarm_codes(state["machine_id"]) if c[0] not in {n for n, _ in codes}]

    exact, notes, found_codes = [], [], set()
    for num, mnemonic in codes:
        rows = alarm_chunks(serial, num, mnemonic)
        if rows:
            found_codes.add(num)
            notes.append(f'Alarm AL{num:03d} ({mnemonic}) is the row starting with "{num}" in the alarm table below.')
        else:
            notes.append(f"Alarm AL{num:03d} is not listed in this machine's manual.")
        seen = {d.page_content for d in exact}
        exact += [d for d in rows if d.page_content not in seen]  # e.g. AL019 and AL020 share one chunk
    if found_codes:
        notes.append("In that table, rows without their own description share the DESCRIPTION and RESET MODE "
                     "of the nearest row above: report both.")
    note = " ".join(notes)  # with one alarm: the same note as before

    docs = vectorstore().similarity_search(q, k=4, filter={"serial": serial})
    seen = {d.page_content for d in exact}
    docs = exact + [d for d in docs if d.page_content not in seen]

    # the note goes BEFORE the excerpts: small models follow instructions read before the data
    excerpts = note + "\n\n" + "\n\n".join(f"[{d.metadata['doc']} p.{d.metadata['page']}]\n{d.page_content}" for d in docs)
    # the alarm asked about is not in this manual: no page to offer
    sources = [] if allarms and allarms[0] not in found_codes else docs
    return PROMPT.format(context=excerpts.strip() or "(no manual indexed)"), sources


def cited_sources(docs, answer: str) -> list[dict]:
    """Pages to offer as sources: only the cited ones; all found pages if the answer cites none."""
    sources = list({(d.metadata["doc"], d.metadata["page"]): None for d in docs})
    cited = {int(n) for n in re.findall(r"p\.(\d+)", answer)}
    if cited:
        sources = [(n, p) for n, p in sources if p in cited]
    return [{"doc": n, "page": p} for n, p in sources]


def norm(s: str) -> str:
    """Upper case; every run of non-alphanumerics becomes one space."""
    return re.sub(r"[^A-Z0-9]+", " ", s.upper())

def alarm_mnemonic(question: str) -> tuple[int, str] | None:
    """If the question mentions an alarm code, return (number, mnemonic), e.g. (62, "RIGHT_REAR_DOOR_OPEN")."""
    # (?!\d) and not \b after the number: in the full code "AL017_LOW_AIR_PRESSURE" the "_" is a word character
    m = re.search(r"\bAL\s?0*(\d{1,3})(?!\d)", question, re.I)
    if not m:
        return None
    num = int(m.group(1))
    row = query_one("SELECT alarmCode FROM Alarms WHERE alarmCode LIKE ? LIMIT 1", f"AL{num:03d}%")
    if not row:
        return None
    return num, row[0].split("_", 1)[1]

def alarm_chunks(serial: str, num: int, mnemonic: str) -> list[Document]:
    """Chunks of this machine's manual that contain the alarm row, e.g. '62 RIGHT-REAR DOOR OPEN'."""
    key = f" {num} {norm(mnemonic).strip()}"
    r = vectorstore().get(where={"serial": serial})
    return [
        Document(page_content=text, metadata=meta)
        for text, meta in zip(r["documents"], r["metadatas"])
            if key in " " + norm(text)
    ]

def machine_alarm_codes(machine_id: str) -> list[tuple[int, str]]:
    """The machine's 5 most frequent alarm codes as (number, mnemonic). Operational data: call only if telemetry is allowed."""
    alarm_codes = query_all("SELECT alarmCode FROM Alarms WHERE machineId = ? GROUP BY alarmCode ORDER BY COUNT(*) DESC, alarmCode LIMIT 5", machine_id)
    codes = []
    for code, in alarm_codes:
        (num, mnemonic) = code.split("_", 1)
        num = int(num[2:])  # "AL062" -> 62
        codes.append((num, mnemonic))
    return codes
