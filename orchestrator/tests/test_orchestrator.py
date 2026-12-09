import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.memory import InMemorySaver

import app.main
from app import ingest
from app.access import names_other_company
from app.agents import commercial, documentation, telemetry
from app.graph import build_graph, classify


class FakeLLM(FakeListChatModel):
    """FakeListChatModel that also supports with_structured_output, used by the router:
    the fake reply "telemetry" or "telemetry,documentation" becomes schema(domains=[...])."""

    def with_structured_output(self, schema, **kwargs):
        return self | RunnableLambda(lambda msg: schema(domains=[d.strip() for d in msg.content.split(",")]))


def test_session_memory():
    # LLM calls in order: turn 1: router, answer | turn 2: condense, router, answer
    llm = FakeLLM(responses=["commercial", "ORD-2025-0001 is closed.",
                                       "What does the contract for this machine say?", "commercial", "No contract in the data."])
    graph = build_graph(llm, checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "s1"}}
    # "full" may see commercial; "technician" would be denied -> no answer -> 2 messages
    base = {"machine_id": "MCH-0001", "company_id": "CMP-001", "visibility": "full", "serial_number": "15610"}
    graph.invoke({**base, "messages": [HumanMessage("last order?")]}, cfg)
    out = graph.invoke({**base, "messages": [HumanMessage("and the contract?")]}, cfg)
    assert out["question"] == "What does the contract for this machine say?"
    assert out["allowed"] == ["commercial"]
    assert len(out["messages"]) == 4  # 2 questions + 2 answers kept across calls


# valid request: USR-012 (technician) and MCH-0004 both belong to CMP-003
BODY = {"session_id": "t", "user_id": "USR-012", "machine_id": "MCH-0004", "message": "status?"}


class RecordingLLM(FakeLLM):
    """FakeLLM that also remembers the messages of every call (to inspect the prompt)."""

    calls: list = []

    def _call(self, messages, *a, **k):
        self.calls.append(messages)
        return super()._call(messages, *a, **k)

    def _stream(self, messages, *a, **k):  # the graph streams tokens, so this path is used too
        self.calls.append(messages)
        yield from super()._stream(messages, *a, **k)


def fake_store(docs=(), manual=()):
    """Stand-in for Chroma (no Ollama in tests).

    similarity_search -> `docs`; get(where={"serial": s}) -> the `manual` chunks of serial s,
    in Chroma's format: a dict of parallel lists.
    """
    def get(where):
        mine = [d for d in manual if d.metadata["serial"] == where["serial"]]
        return {"documents": [d.page_content for d in mine], "metadatas": [d.metadata for d in mine]}

    return SimpleNamespace(similarity_search=lambda *a, **k: list(docs), get=get)


def call_chat(monkeypatch, body, router_answer="telemetry", answer=None, docs=(), manual=(), llm=None):
    """POST /chat with a fake LLM. Returns (status, list of SSE event dicts).

    answer: what the documentation agent's LLM replies (default: repeats router_answer).
    docs: chunks the fake semantic search returns (default: none).
    manual: chunks the fake Chroma .get() can return (alarm-row lookup).
    llm: a ready fake LLM (e.g. RecordingLLM), replaces router_answer/answer.
    """
    # FakeListChatModel cycles its responses: 1st call = router, 2nd call = agent
    fake = llm or FakeLLM(responses=[router_answer] if answer is None else [router_answer, answer])
    monkeypatch.setattr(app.main, "graph", build_graph(fake, checkpointer=InMemorySaver()))
    monkeypatch.setattr(documentation, "vectorstore", lambda: fake_store(docs, manual))
    with TestClient(app.main.app).stream("POST", "/chat", json=body) as r:
        if r.status_code != 200:
            return r.status_code, []
        return 200, [json.loads(line[5:]) for line in r.iter_lines() if line.startswith("data:")]


def test_chat_sse_contract(monkeypatch):
    status, data = call_chat(monkeypatch, BODY)
    assert status == 200
    assert data[0] == {"type": "agent", "name": "telemetry"}
    assert data[-1] == {"type": "done"}


def test_unknown_user_404(monkeypatch):
    assert call_chat(monkeypatch, {**BODY, "user_id": "USR-999"})[0] == 404


def test_unknown_machine_404(monkeypatch):
    assert call_chat(monkeypatch, {**BODY, "machine_id": "MCH-9999"})[0] == 404


# --- access control matrix: visibility x domain x company (docs/API_CONTRACT.md §1) ---

# CMP-003 users, one per visibility; their machine is MCH-0004, MCH-0001 belongs to CMP-001
USERS = {"full": "USR-011", "technician": "USR-012", "commercial": "USR-014"}
DOMAINS = ["documentation", "telemetry", "commercial"]

# Written out from the contract table on purpose, not taken from access.ALLOWED:
# a mistake in ALLOWED must make these tests fail, not agree with it.
EXPECTED = {
    ("full", "documentation"): True,
    ("full", "telemetry"): True,
    ("full", "commercial"): True,
    ("technician", "documentation"): True,
    ("technician", "telemetry"): True,
    ("technician", "commercial"): False,
    ("commercial", "documentation"): True,
    ("commercial", "telemetry"): False,
    ("commercial", "commercial"): True,
}


@pytest.mark.parametrize(("visibility", "domain"), list(EXPECTED))
def test_own_company_visibility(monkeypatch, visibility, domain):
    body = {**BODY, "user_id": USERS[visibility], "machine_id": "MCH-0004"}
    status, data = call_chat(monkeypatch, body, router_answer=domain)
    assert status == 200
    assert data[-1] == {"type": "done"}
    if EXPECTED[visibility, domain]:
        assert data[0] == {"type": "agent", "name": domain}
        assert all(d["type"] != "denied" for d in data)
    else:
        assert data[0]["type"] == "denied" and data[0]["domain"] == domain
        assert visibility in data[0]["message"]
        assert all(d["type"] != "agent" for d in data)  # the agent never ran


@pytest.mark.parametrize("domain", DOMAINS)
@pytest.mark.parametrize("visibility", list(USERS))
def test_other_company_always_403(monkeypatch, visibility, domain):
    # even "full" never crosses the company boundary, whatever the question
    body = {**BODY, "user_id": USERS[visibility], "machine_id": "MCH-0001"}
    assert call_chat(monkeypatch, body, router_answer=domain)[0] == 403


@pytest.mark.parametrize("machine_id", [f"MCH-{n:04d}" for n in range(1, 9)])
@pytest.mark.parametrize("user_id", ["USR-018", "USR-019"])
def test_company_without_machines_403(monkeypatch, user_id, machine_id):
    # CMP-005 has users (full, commercial) but owns no machine (data dictionary E4)
    assert call_chat(monkeypatch, {**BODY, "user_id": user_id, "machine_id": machine_id})[0] == 403


@pytest.mark.parametrize("text, refused", [
    # another company: machine, serial, company, quote, order, alarm, ticket, user; as a user may type them
    ("alarms of MCH-0001?", True), ("allarmi della mch 1", True), ("manual of A2055", True), ("is 15610 running?", True),
    ("quotes of CMP-001", True), ("preventivi di valgrande bevande", True), ("QTE-2025-0001?", True), ("qte 2025-1", True),
    ("ORD-2026-0007", True), ("ALM-0228", True), ("TCK-0063?", True), ("who is USR-001", True),
    ("compare MCH-0004 with MCH-0007", True),
    # own company (CMP-003), and things that only look like an id
    ("alarms of MCH-0004 and MCH-0005?", False), ("serial 17478", False), ("CMP-003", False), ("farmaceutica del ebro", False),
    ("QTE-2026-0012", False), ("ALM-0124", False), ("AL024", False), ("MCH-9999", False), ("in 2025 1 order", False), ("", False)])
def test_names_other_company(text, refused):
    assert names_other_company(text, "CMP-003") is refused


def test_other_company_named_in_the_question_is_refused(monkeypatch):
    # "How many alarms has MCH-0001?" got "no data"; the assignment wants an explicit refusal (RESULTS.md section 72)
    llm = RecordingLLM(responses=["telemetry"])
    llm.calls.clear()
    status, data = call_chat(monkeypatch, {**BODY, "message": "How many alarms has MCH-0001?"}, llm=llm)
    assert status == 200
    assert [d["type"] for d in data] == ["denied", "done"]
    assert data[0]["domain"] == "company" and "your own company" in data[0]["message"]
    assert llm.calls == []  # refused in the code, nothing reaches the LLM


def test_refused_question_does_not_stay_in_the_chat_memory():
    # it made the next question, on the user's own machine, refused too
    llm = RecordingLLM(responses=["telemetry"])
    llm.calls.clear()
    graph = build_graph(llm, checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "refused"}}
    base = {"machine_id": "MCH-0004", "company_id": "CMP-003", "visibility": "technician", "serial_number": "17478"}
    assert graph.invoke({**base, "messages": [HumanMessage("How many alarms has MCH-0001?")]}, cfg)["denied"] == ["company"]
    out = graph.invoke({**base, "messages": [HumanMessage("And how many alarms has my machine?")]}, cfg)
    assert out["denied"] == [] and out["allowed"] == ["telemetry"]
    assert "MCH-0001" not in str(llm.calls)


@pytest.mark.parametrize("question, router_answer, expected", [
    ("Come risolvo gli allarmi ALM-0124 e ALM-0126?", "documentation", ["documentation", "telemetry"]),
    ("Chi segue il ticket TCK-0032?", "none", ["telemetry"]),
    ("Quando arriva ORD-2026-0008?", "telemetry", ["telemetry", "commercial"]),
    ("Cosa significa AL019?", "documentation", ["documentation"])])  # an alarm code, not an alarm id
def test_ids_bring_their_data_source(question, router_answer, expected):
    # the manual has no alarm ids: "come risolvo ALM-0124 e ALM-0126?" got "no information" (RESULTS.md section 75)
    graph = build_graph(FakeLLM(responses=[router_answer, "ok"]), checkpointer=InMemorySaver())
    base = {"machine_id": "MCH-0004", "company_id": "CMP-003", "visibility": "full", "serial_number": "17478"}
    out = graph.invoke({**base, "messages": [HumanMessage(question)]}, {"configurable": {"thread_id": question}})
    assert out["routes"] == expected


def test_memory_not_shared_between_users(monkeypatch):
    # same session_id reused by another user (shared tablet, gateway bug): memories must stay apart
    graph = build_graph(FakeLLM(responses=["documentation"]), checkpointer=InMemorySaver())
    monkeypatch.setattr(app.main, "graph", graph)
    monkeypatch.setattr(documentation, "vectorstore", lambda: fake_store())
    client = TestClient(app.main.app)
    for user in ("USR-011", "USR-012"):  # full, then technician, same company and machine
        client.post("/chat", json={**BODY, "session_id": "shared", "user_id": user})
    state = graph.get_state({"configurable": {"thread_id": "USR-012:shared:MCH-0004"}})
    assert len(state.values["messages"]) == 2  # only USR-012's question and answer


def test_manual_search_filtered_by_serial(monkeypatch):
    # MCH-0004 has serial 17478 (written by hand, not read from the DB)
    calls = []

    def fake_search(*a, **k):
        calls.append(k)  
        return []

    gets = []

    def fake_get(*a, **k):
        gets.append(k)
        return {"documents": [], "metadatas": []}

    graph = build_graph(FakeLLM(responses=["documentation"]), checkpointer=InMemorySaver())
    monkeypatch.setattr(app.main, "graph", graph)
    monkeypatch.setattr(documentation, "vectorstore", lambda: SimpleNamespace(similarity_search=fake_search, get=fake_get))
    TestClient(app.main.app).post("/chat", json=BODY)

    assert calls[0]["filter"] == {"serial": "17478"}  # never another company's manual
    assert gets and all(g["where"] == {"serial": "17478"} for g in gets)  # keyword search (and alarm rows) too


# --- page citations (source events) ---

def chunk(page):
    return Document(page_content=f"text of page {page}", metadata={"doc": "17478_manual_EN.pdf", "page": page, "serial": "17478"})


def sources(data):
    return [(d["doc"], d["page"]) for d in data if d["type"] == "source"]


def test_sources_reach_frontend_without_duplicates(monkeypatch):
    # 3 chunks found, two from the same page -> 2 source events, in search order
    answer = "See [17478_manual_EN.pdf p.86] and [17478_manual_EN.pdf p.87]."
    status, data = call_chat(monkeypatch, BODY, router_answer="documentation", answer=answer,
                             docs=[chunk(86), chunk(86), chunk(87)])
    assert status == 200
    assert sources(data) == [("17478_manual_EN.pdf", 86), ("17478_manual_EN.pdf", 87)]


def test_only_cited_pages_are_sources(monkeypatch):
    # pages 86 and 87 found, but the answer cites only 86 -> 87 must not be offered to the user
    answer = "Check the air supply [17478_manual_EN.pdf p.86]"
    status, data = call_chat(monkeypatch, BODY, router_answer="documentation", answer=answer, docs=[chunk(86), chunk(87)])
    assert sources(data) == [("17478_manual_EN.pdf", 86)]


def test_no_citation_no_sources(monkeypatch):
    # an answer that cites nothing (e.g. "the manual does not say") must not come with unrelated pages
    status, data = call_chat(monkeypatch, BODY, router_answer="documentation",
                             answer="The manual excerpts do not explain this.", docs=[chunk(86), chunk(87)])
    assert sources(data) == []


def test_two_citations_on_one_line(monkeypatch):
    # both citations must count, not only the last one (greedy regex trap)
    answer = "Check the air [17478_manual_EN.pdf p.86] then the valve [17478_manual_EN.pdf p.87]."
    status, data = call_chat(monkeypatch, BODY, router_answer="documentation", answer=answer, docs=[chunk(86), chunk(87), chunk(88)])
    assert sources(data) == [("17478_manual_EN.pdf", 86), ("17478_manual_EN.pdf", 87)]


def test_two_pages_in_one_citation(monkeypatch):
    # gemma4 wrote "[17478_manual_EN.pdf p.140, 141]": the second page was lost
    answer = "Cleaning intervals and washing [17478_manual_EN.pdf p.86, 87]."
    status, data = call_chat(monkeypatch, BODY, router_answer="documentation", answer=answer, docs=[chunk(86), chunk(87), chunk(88)])
    assert sources(data) == [("17478_manual_EN.pdf", 86), ("17478_manual_EN.pdf", 87)]


def test_citation_of_a_page_not_given_is_fixed():
    # "p.192" for the maintenance intervals of p.194: a page the LLM never read (RESULTS.md section 77)
    from app.graph import fix_citations
    citable = {"doc": "17478_manual_EN.pdf", "pages": [193, 194], "offset": 11}
    assert fix_citations("120 ore [17478_manual_EN.pdf p.192].", citable) == "120 ore."
    assert fix_citations("Intervals [17478_manual_EN.pdf p.183] and [17478_manual_EN.pdf p.194, 192].", citable) \
        == "Intervals [17478_manual_EN.pdf p.194] and [17478_manual_EN.pdf p.194]."  # printed 183 = PDF 194
    assert fix_citations("Table [manual.pdf p.193].", citable) == "Table [17478_manual_EN.pdf p.193]."
    assert fix_citations("No manual given [manual.pdf p.12].", None) == "No manual given."
    assert fix_citations("Ok [17478_manual_EN.pdf p.193, 194].", citable) == "Ok [17478_manual_EN.pdf p.193, 194]."


def test_citation_without_manual_pages_is_removed(monkeypatch):
    # an answer from the commercial data alone cited "[manual.pdf p.12]" (RESULTS.md section 78)
    llm = RecordingLLM(responses=["commercial", "An overhaul is due [manual.pdf p.12]."])
    _, data = call_chat(monkeypatch, {**BODY, "user_id": "USR-011"}, llm=llm)
    assert "".join(d["text"] for d in data if d["type"] == "token") == "An overhaul is due."


def test_streamed_citation_of_a_page_not_given_is_removed(monkeypatch):
    answer = "Check the air supply [17478_manual_EN.pdf p.86] and the valve [17478_manual_EN.pdf p.99]."
    status, data = call_chat(monkeypatch, BODY, router_answer="documentation", answer=answer, docs=[chunk(86), chunk(87)])
    assert "".join(d["text"] for d in data if d["type"] == "token") == "Check the air supply [17478_manual_EN.pdf p.86] and the valve."
    assert sources(data) == [("17478_manual_EN.pdf", 86)]


# --- alarm codes: exact row of THIS machine's manual ---

ALARM_PAGE = Document(  # same SHAPE as the p.86 chunk (rows 61-62 without own description); invented text, no manual excerpt
    page_content="MESSAGE DESCRIPTION RESET MODE\n60 RIGHT-FRONT DOOR OPEN \n(SQ12)\nTest description of row 60.\n"
    "Test reset of row 60.\n61 LEFT-FRONT DOOR OPEN \n(SQ13)\n62 RIGHT-REAR DOOR OPEN \n(SQ14)\n",
    metadata={"doc": "17478_manual_EN.pdf", "page": 86, "serial": "17478"},
)
DECOY = Document(  # "162 ..." contains "62 ..." : must NOT match alarm 62
    page_content="162 RIGHT-REAR DOOR OPEN (SQ99)",
    metadata={"doc": "17478_manual_EN.pdf", "page": 90, "serial": "17478"},
)
AL062 = {**BODY, "message": "What does alarm AL062 mean?"}


def agent_prompt(llm):
    return llm.calls[-1][0].content  # last call = documentation agent, message 0 = system prompt


def test_keyword_search_finds_exact_words_the_vectors_miss(monkeypatch):
    # vectors return an unrelated page; the chunk with "STOP button" must still reach the top through BM25
    stop = Document(page_content="9.8 WORKING CYCLE STOP Press the red STOP button to stop the closing machine.",
                    metadata={"doc": "17478_manual_EN.pdf", "page": 137, "serial": "17478"})
    other = Document(page_content="Lubrication of the worm pin every 250 hours.",
                     metadata={"doc": "17478_manual_EN.pdf", "page": 229, "serial": "17478"})
    monkeypatch.setattr(documentation, "vectorstore", lambda: fake_store(docs=[other], manual=[stop, other]))
    pages = [d.metadata["page"] for d in documentation.search("How do I stop the machine?", "17478")]
    assert 137 in pages


def test_table_rows_split_own_text_and_shared_cells():
    # PyPDF flattens the merged cells of rows 60-68: rows 61-62 are left with their title only
    rows = documentation.table_rows(ALARM_PAGE.page_content)
    assert rows == {60: "Test description of row 60. Test reset of row 60.", 61: "", 62: ""}


def test_shared_row_text_is_written_in_the_note(monkeypatch):
    # the general note ("rows without a description share the row above") was applied to AL062 but not to AL066
    # (RESULTS.md section 21): the shared text is now copied into the note for the asked row
    llm = RecordingLLM(responses=["documentation", "Close the door."])
    call_chat(monkeypatch, AL062, manual=[ALARM_PAGE], llm=llm)
    prompt = agent_prompt(llm)
    assert ('Row 62 has no text of its own (merged cells in the PDF): its whole text is the one of row 60: '
            '"Test description of row 60. Test reset of row 60."') in prompt
    # the general "report both" note made the LLM invent a reset for AL021 (section 29): only for unresolved rows
    assert "report both" not in prompt


def test_alarm_row_comes_first(monkeypatch):
    llm = RecordingLLM(responses=["documentation", "Close the door. [17478_manual_EN.pdf p.86] [17478_manual_EN.pdf p.87]"])
    status, data = call_chat(monkeypatch, AL062, docs=[chunk(87)], manual=[ALARM_PAGE, DECOY], llm=llm)
    assert status == 200
    # exact row first, semantic result after, no "162" decoy
    assert sources(data) == [("17478_manual_EN.pdf", 86), ("17478_manual_EN.pdf", 87)]
    prompt = agent_prompt(llm)
    assert 'row starting with "62"' in prompt
    # the note is read BEFORE the excerpts (small models ignore it at the end)
    assert prompt.index("row starting with") < prompt.index("[17478_manual_EN.pdf p.86]")


def test_alarm_code_lowercase_or_as_a_word(monkeypatch):
    for message in ("what is al062?", "what is AL 62?", "Cosa significa l'allarme 62?", "what is AL-062?"):
        llm = RecordingLLM(responses=["documentation", "Close the door."])
        call_chat(monkeypatch, {**BODY, "message": message}, manual=[ALARM_PAGE], llm=llm)
        assert 'row starting with "62"' in agent_prompt(llm), message


def test_italian_al_before_a_number_is_not_an_alarm_code():
    # "al 60%" became AL060 and put an unrelated alarm row at the top of the prompt (RESULTS.md section 25)
    assert documentation.alarm_codes("Posso far lavorare la macchina al 60% della velocità nominale?") == []
    assert documentation.alarm_codes("Quanti allarmi dal 20 luglio al 31 luglio?") == []
    assert documentation.alarm_codes("Al 31 luglio quanti allarmi c'erano?") == []


def test_every_alarm_code_of_the_question_is_looked_up(monkeypatch):
    # only the first code was looked up: "AL017 e AL062" answered "the manual has no information on AL062"
    assert [n for n, _ in documentation.alarm_codes("Che differenza c'è tra l'allarme AL017 e l'allarme AL062?")] == [17, 62]
    llm = RecordingLLM(responses=["documentation", "Close the door."])
    call_chat(monkeypatch, {**BODY, "message": "AL017 or AL062?"}, manual=[ALARM_PAGE], llm=llm)
    assert 'row starting with "62"' in agent_prompt(llm)


def test_alarm_outside_the_catalogue_found_by_row_number(monkeypatch):
    # AL021 was never raised by any machine (not in table Alarms): its row is found on the alarm table page by number,
    # and its shared text is still written in the note. Same shape as p.83 (row 21 shares row 20), invented text.
    page83 = Document(page_content="MESSAGE DESCRIPTION RESET MODE\n20 HEIGHT MAXIMUM LIMIT \nREACHED (SQ5)\n"
                      "Test description of row 20.\n21 HEIGHT MINIMUM LIMIT \nREACHED (SQ6)\n",
                      metadata={"doc": "17478_manual_EN.pdf", "page": 83, "serial": "17478"})
    lube = Document(page_content="21 GREASE POINTS\nTest lubrication text.",  # a "21 ..." line outside the alarm table
                    metadata={"doc": "17478_manual_EN.pdf", "page": 229, "serial": "17478"})
    assert documentation.alarm_codes("What does AL021 mean?") == [(21, "")]
    llm = RecordingLLM(responses=["documentation", "Height limit. [17478_manual_EN.pdf p.83]"])
    status, data = call_chat(monkeypatch, {**BODY, "message": "What does AL021 mean?"}, manual=[page83, lube], llm=llm)
    prompt = agent_prompt(llm)
    assert 'Alarm AL021 is the row starting with "21"' in prompt
    assert ('Row 21 has no text of its own (merged cells in the PDF): its whole text is the one of row 20: '
            '"Test description of row 20.". Report only this text for AL021; if it has no reset instruction, '
            'say that the manual gives none.') in prompt
    assert "GREASE POINTS" not in prompt.split("[17478_manual_EN.pdf p.83]")[0]  # the p.229 chunk is not an alarm row
    assert sources(data) == [("17478_manual_EN.pdf", 83)]


def test_alarm_not_in_this_machines_manual(monkeypatch):
    # MCH-0005 (serial A4344, same company as USR-012) has no alarm table;
    # the 17478 row exists in the index but belongs to another machine
    llm = RecordingLLM(responses=["documentation", "Alarm AL062 is not listed in this machine's manual."])
    other = Document(page_content="lubrication", metadata={"doc": "A4344_manual_EN.pdf", "page": 24, "serial": "A4344"})
    body = {**AL062, "machine_id": "MCH-0005"}
    status, data = call_chat(monkeypatch, body, docs=[other], manual=[ALARM_PAGE], llm=llm)
    assert status == 200
    prompt = agent_prompt(llm)
    assert "AL062 is not listed in this machine's manual" in prompt
    assert "translate this note when the question is not in English" in prompt  # copied in English to Italian questions
    assert "17478" not in prompt  # never another machine's manual
    assert sources(data) == []  # random pages under "not listed" would mislead the user


def test_alarm_row_found_twice_is_sent_once(monkeypatch):
    # the semantic search often finds the same p.86 chunk: send it to the LLM only once
    llm = RecordingLLM(responses=["documentation", "Close the door."])
    call_chat(monkeypatch, AL062, docs=[ALARM_PAGE], manual=[ALARM_PAGE], llm=llm)
    assert agent_prompt(llm).count("[17478_manual_EN.pdf p.86]") == 1


# --- follow-up questions: rewritten into a standalone question before routing/search (4e) ---

STATE_17478 = {"machine_id": "MCH-0004", "company_id": "CMP-003", "visibility": "technician", "serial_number": "17478"}


def test_first_question_is_not_rewritten(monkeypatch):
    # nothing to resolve on the first message: no extra LLM call (saves ~0.5 s per question)
    llm = RecordingLLM(responses=["documentation", "Close the door."])
    monkeypatch.setattr(documentation, "vectorstore", lambda: fake_store())
    graph = build_graph(llm, checkpointer=InMemorySaver())
    out = graph.invoke({**STATE_17478, "messages": [HumanMessage("What does alarm AL062 mean?")]},
                       {"configurable": {"thread_id": "first"}})
    assert out["question"] == "What does alarm AL062 mean?"
    assert len(llm.calls) == 2  # router + agent, no condense


def two_turns(monkeypatch):
    """'What does alarm AL062 mean?' then 'How do I reset it?' on MCH-0004.

    Returns (llm, final state, queries received by the manual search).
    LLM calls in order: turn 1 = router, agent | turn 2 = condense, router, agent.
    """
    llm = RecordingLLM(responses=["documentation", "Close the door.",
                                  "How do I reset alarm AL062?", "documentation", "Close the door."])
    queries = []

    def search(q, *a, **k):
        queries.append(q)
        return []

    store = SimpleNamespace(similarity_search=search, get=fake_store(manual=[ALARM_PAGE]).get)
    monkeypatch.setattr(documentation, "vectorstore", lambda: store)
    graph = build_graph(llm, checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "follow-up"}}
    for q in ("What does alarm AL062 mean?", "How do I reset it?"):
        out = graph.invoke({**STATE_17478, "messages": [HumanMessage(q)]}, cfg)
    return llm, out, queries


def test_follow_up_search_uses_rewritten_question(monkeypatch):
    llm, out, queries = two_turns(monkeypatch)
    assert out["question"] == "How do I reset alarm AL062?"
    assert queries[-1] == "How do I reset alarm AL062?"  # not "How do I reset it?"
    # thanks to the rewrite the alarm code is found again -> exact row note in the prompt
    assert 'row starting with "62"' in llm.calls[4][0].content


def test_condense_sees_labelled_history(monkeypatch):
    llm, _, _ = two_turns(monkeypatch)
    history = llm.calls[2][-1].content  # condense call, its HumanMessage
    assert history == ("User: What does alarm AL062 mean?\n"
                       "Assistant: Close the door.\n"
                       "User: How do I reset it?")


def test_router_gets_rewritten_question(monkeypatch):
    llm, _, _ = two_turns(monkeypatch)
    assert llm.calls[3][-1].content == "How do I reset alarm AL062?"


def test_agent_answers_the_standalone_question_without_old_answers(monkeypatch):
    # with the whole history the LLM copied its own old (wrong) answer from the chat memory instead of the
    # current data (RESULTS.md section 21): the answering LLM sees only the rewritten question
    llm, _, _ = two_turns(monkeypatch)
    agent_msgs = llm.calls[4]
    assert [m.content for m in agent_msgs[1:]] == ["How do I reset alarm AL062?"]


# --- telemetry agent (phase 5): SQL summary of the machine, then the LLM ---
# Expected values written by hand from docs/DATA_DICTIONARY.md and the DB, not computed with the same SQL.

def test_production_counts_only_productive_hours():
    # E9: production/uptime are 0 when the machine does not produce; averaging all 720 hours
    # would give ~880 bph and ~21% uptime for MCH-0004
    s = telemetry.status_section("MCH-0004")
    assert "Production in the 162 productive hours only: average 3919 bph = 87% of nominal 4500 bph" in s
    assert "uptime 93.5%" in s


def test_energy_of_the_whole_30_days():
    # "How much energy in the last 30 days?" got 776.1 kWh, the productive hours only (RESULTS.md section 27)
    s = telemetry.status_section("MCH-0004")
    assert "Energy in the whole last 30 days (720 hours, producing or not): 947.1 kWh (776.1 kWh of them in the productive hours)." in s


def test_alarm_severity_says_if_resolved_and_most_recent_alarm():
    # a resolved Critical alarm (ALM-0116) was called active; "the last alarm" was the last UNRESOLVED one
    s = telemetry.alarms_section("MCH-0004")
    assert "Critical: 1 (all resolved)" in s and "Medium: 7 (1 not resolved)" in s
    assert "Most recent alarm: ALM-0054" not in s  # MCH-0001's
    assert "Most recent alarm: ALM-0054 2026-08-04T19:41 AL095_CAPS_SORTER_DISCONNECT_OFF (Low, Resolved)." in telemetry.alarms_section("MCH-0001")
    assert "not the current state" in telemetry.status_section("MCH-0004")  # health notes are past hours


def test_health_notes_show_overhaul_flag():
    # E8: MCH-0007 is flagged past the overhaul threshold for 286 hours
    assert "Head temperature above baseline - overhaul threshold exceeded: 286" in telemetry.status_section("MCH-0007")


def test_unresolved_alarms_only():
    s = telemetry.alarms_section("MCH-0004")
    assert s.startswith("Alarms (last 30 days): 12 -")
    unresolved = "\n".join(line for line in s.splitlines() if line.startswith("Unresolved"))
    assert "ALM-0124" in unresolved and "ALM-0126" in unresolved  # the two Open alarms
    assert "ALM-0115" not in unresolved  # Resolved: must not be listed as unresolved


def test_alarms_per_month_and_per_day():
    # "How many alarms in July?" got 12 (the 30-day total) and 2 ids: resolved alarms had no date (RESULTS.md section 70)
    s = telemetry.alarms_section("MCH-0004")
    assert "Alarms per month (data from 2026-07-06): 2026-07: 10; 2026-08: 2. Last 7 days (2026-07-29 to 2026-08-04): 2." in s
    assert "- 2026-07-07: 3 (ALM-0115 AL066_ENTRANCE_TUNNEL_OPEN Resolved, ALM-0116 " in s
    assert "AL020_HEIGHT_MAXIMUM_LIMIT_REACHED Open)" in s and "- 2026-08-04 (yesterday): 0\n" in s
    assert "(any other day since 2026-07-06: 0)" in s
    # no alarm in August is said, not left out
    assert "2026-07: 9; 2026-08: 0." in telemetry.alarms_section("MCH-0005")
    assert "The most alarms in one day: 7 on 2026-07-31." in telemetry.alarms_section("MCH-0007")


def test_alarms_of_the_period_of_the_question():
    # "How many alarms between July 27 and July 31?" got 11, 12, 16, 17: the LLM cannot sum the days (section 71)
    assert telemetry.period_line("MCH-0007", ("2026-07-27", "2026-07-31")).endswith("\nTotal of the period asked, 2026-07-27 to 2026-07-31 (5 days): 18 alarms.")
    # only the alarms and tickets of those days (RESULTS.md section 76)
    day = telemetry.period_line("MCH-0007", ("2026-07-31", "2026-07-31"))
    assert "not resolved: ALM-0217 (Acknowledged), ALM-0220 (Open);" in day and "ALM-0177" not in day
    assert "Critical: ALM-0220;" in day and "tickets opened in these days: TCK-0057 (In progress)." in day
    assert "not resolved: none; by severity:" in telemetry.period_line("MCH-0004", ("2026-07-07", "2026-07-08"))
    # clipped to the data; a period outside it is unknown, not 0
    assert "2026-07-06 to 2026-07-14 (9 days): 16 alarms. The days before 2026-07-06 have no data" in telemetry.period_line("MCH-0007", ("2026-07-01", "2026-07-14"))
    assert telemetry.period_line("MCH-0004", ("2026-06-01", "2026-06-30")) == ""
    assert telemetry.period_line("MCH-0004", ("2026-08-05", "2026-08-06")) == ""  # today: no data yet
    assert telemetry.period_line("MCH-0004", None) == ""
    prompt, _ = telemetry.context({"machine_id": "MCH-0007", "period": ("2026-07-27", "2026-07-31")})
    assert prompt.rstrip().endswith(".") and prompt.rindex("Total of the period asked") > prompt.rindex("Maintenance tickets")  # last


@pytest.mark.parametrize("kind, days, first, last, expected", [
    ("between", None, "2026-07-27", "2026-07-31", ("2026-07-27", "2026-07-31")),
    ("last_days", 14, None, None, ("2026-07-22", "2026-08-04")),
    ("since", None, "2026-07-20", None, ("2026-07-20", "2026-08-04")),
    ("after", None, "2026-07-20", None, ("2026-07-21", "2026-08-04")),
    ("before", None, None, "2026-07-20", ("2026-07-06", "2026-07-19")),
    ("until", None, None, "2026-07-20", ("2026-07-06", "2026-07-20")),
    ("none", None, "2026-07-20", "2026-07-21", None),
    # what the LLM may write wrong: no number, no date, words, reversed, absurd -> no period
    ("last_days", None, None, None, None), ("between", None, "2026-07-20", None, None), ("since", None, "July 20", None, None),
    ("between", None, "2026-07-31", "2026-07-27", None), ("last_days", 10**9, None, None, None), ("last_days", 0, None, None, None)])
def test_pick_period(kind, days, first, last, expected):
    llm = SimpleNamespace(with_structured_output=lambda schema: SimpleNamespace(
        invoke=lambda m: schema(kind=kind, days=days, first=first, last=last)))
    assert telemetry.pick_period(llm, "q", "MCH-0007") == expected


def test_repeated_alarms_are_only_codes_seen_twice_or_more():
    # MCH-0004: AL019 raised 4 times, every other code once. The LLM read a "top 5" list (AL019: 4, AL020: 1, ...)
    # plus two unresolved alarms as "2 repeated alarms": the repeated line must hold AL019 only.
    s = telemetry.alarms_section("MCH-0004")
    repeated = next(line for line in s.splitlines() if line.startswith("Repeated alarm codes"))
    assert "AL019_CAPS_SORTER_UPPER_DOOR_OPEN: 4" in repeated
    assert "AL020" not in repeated
    once = next(line for line in s.splitlines() if line.startswith("Alarm codes seen once"))
    assert "AL020_HEIGHT_MAXIMUM_LIMIT_REACHED" in once and "AL019" not in once


def test_alarm_code_ties_in_stable_order():
    # three codes with 6 occurrences: ordered by code, so the text never changes between runs
    s = telemetry.alarms_section("MCH-0007")
    assert "AL016_CAPS_CHUTE_FULL: 6, AL031_HEADS_MOTOR_OVERLOAD: 6, AL032_CAPS_SORTER_MOTOR_OVERLOAD: 6" in s


def test_tickets_without_alarm_are_kept():
    # E2: an inner JOIN would drop TCK-0016 and TCK-0063 (overhauls with no alarm) -> 12 instead of 14
    s = telemetry.tickets_section("MCH-0007")
    assert s.startswith("Maintenance tickets: 14 (12 opened for an alarm, 2 not originated by an alarm) -")
    assert "TCK-0063 2026-08-03 Overhaul (Critical, Open, AROL Technical Service) not originated by an alarm" in s
    assert "TCK-0065 2026-08-05 Overhaul (High, Open, Plant Maintenance Manager) for alarm ALM-0228 AL031_HEADS_MOTOR_OVERLOAD" in s


def test_telemetry_prompt_is_about_the_requested_machine(monkeypatch):
    # USR-012 asks about MCH-0004 (4500 bph): the prompt must hold that machine's data only
    llm = RecordingLLM(responses=["telemetry", "Two alarms are open."])
    status, data = call_chat(monkeypatch, BODY, llm=llm)
    assert status == 200
    assert data[0] == {"type": "agent", "name": "telemetry"}
    prompt = agent_prompt(llm)
    assert "Machine MCH-0004" in prompt and "nominal 4500 bph" in prompt
    assert "MCH-0007" not in prompt and "nominal 3000 bph" not in prompt
    assert "Today is 2026-08-05" in prompt
    assert "NOT a fault" in prompt  # E9 rule reaches the LLM


# --- commercial agent (phase 6): quotes, revisions, items, by company ---
# Expected values written by hand from docs/DATA_DICTIONARY.md (edge cases E1, E5, E7) and the DB.

def test_quotes_only_of_the_users_company():
    s = commercial.quotes_section("CMP-003")
    assert s.startswith("Quotes: 3")
    assert "QTE-2025-0003" not in s and "QTE-2026-0010" not in s  # CMP-002 and CMP-005 quotes


def test_current_revision_is_the_highest_even_if_rejected():
    # E7: rev 3 Rejected is the current state, not the earlier revisions
    s = commercial.quotes_section("CMP-002")
    assert "QTE-2025-0003" in s and "Status: current revision 3 Rejected; no order exists for this quote." in s


def test_quote_validity_compared_with_today():
    # E5: QTE-2026-0013 (Submitted, valid until 2026-07-30) was offered as "open and valid" on 2026-08-05 (RESULTS.md section 28)
    s = commercial.quotes_section("CMP-004")
    assert "QTE-2026-0013 (GBP, created 2026-06-15, valid until 2026-07-30, validity expired)" in s
    assert "valid until 2026-08-27, still valid today" in commercial.quotes_section("CMP-001")  # QTE-2026-0014, Draft


def test_quote_without_order_is_listed():
    # E5: approved but no purchase order ever issued -> still listed, no invented order
    s = commercial.quotes_section("CMP-001")
    assert "QTE-2025-0008" in s and "Status: current revision 1 Approved; no order exists for this quote." in s
    assert "QTE-2025-0001" in s and "order ORD-2025-0001" in s


def test_revision_total_is_net_not_discounted_twice():
    # prices are already net: 5035 + 3562.5 = 8597.50 (discounting 5% again would give 8167.63)
    s = commercial.quotes_section("CMP-003")
    assert "rev 2 2025-10-02 Expired, discount 5% (already in the prices), net total 8597.50 EUR" in s


def test_items_of_current_revision_only():
    s = commercial.quote_lines_section("CMP-003")
    assert "QTE-2025-0006 rev 2: CLOSYS EAGLE PK closure chuck, 28 mm cap format - 5035.00 EUR, for MCH-0005" in s
    assert "QTE-2025-0006 rev 1" not in s  # superseded revision: its items must not look current
    assert s.count("\n  ") == 7  # 2 + 2 + 3 items


def test_items_without_machine():
    # E1: new machine for CMP-005, not installed yet -> machineId NULL on its lines
    s = commercial.quote_lines_section("CMP-005")
    assert s.count("not tied to an installed machine") == 3
    assert "New TSI-EURO-VA-IES-LIGHT rotary closing machine" in s and "305280.00 EUR" in s


def test_order_after_quote_expiry_is_flagged_once():
    # E6: ORD-2026-0007 ordered 2026-05-20, QTE-2026-0011 valid until 2026-05-14; ORD-2025-0005 ordered in time
    s = commercial.orders_section("CMP-002")
    assert s.count("Ordered after the quote validity ended") == 1
    order_0007 = next(line for line in s.splitlines() if line.startswith("ORD-2026-0007"))
    assert "Ordered after the quote validity ended (2026-05-14)." in order_0007
    # content = approved revision 3 only (not the sum of all revisions)
    assert "rev 3 (approved, net total 30452.00 EUR)" in order_0007


def test_delivery_compared_with_today():
    # today = 2026-08-05: ORD-2026-0008 still to come, ORD-2025-0003 delivered long ago
    s = commercial.orders_section("CMP-003")
    assert "ORD-2026-0008" in s and "expected delivery 2026-08-24" in s
    assert "ORD-2025-0003" in s and "delivery date 2025-08-27 (past)" in s


def test_order_lines_are_not_paired_with_quote_items():
    # E12: ORD-2025-0004 has 3 order lines, its approved revision (QTE-2025-0005 rev 2) has 4 items
    orders = commercial.orders_section("CMP-001")
    assert "ORD-2025-0004 from QTE-2025-0005 rev 2" in orders and "order lines: Delivered 3." in orders
    assert commercial.quote_lines_section("CMP-001").count("QTE-2025-0005 rev 2:") == 4


def test_company_without_orders():
    # CMP-005 has only a submitted quote for a new machine
    assert commercial.orders_section("CMP-005") == "Orders: none."


def test_commercial_prompt_is_about_the_users_company(monkeypatch):
    # USR-014 (commercial, CMP-003) looks at MCH-0004 (delivered 2019-07-22)
    llm = RecordingLLM(responses=["commercial", "Delivered on 2019-07-22, price not available."])
    status, data = call_chat(monkeypatch, {**BODY, "user_id": "USR-014"}, llm=llm)
    assert status == 200
    assert data[0] == {"type": "agent", "name": "commercial"}
    prompt = agent_prompt(llm)
    assert "machine MCH-0004 (delivered 2019-07-22)" in prompt
    assert "QTE-2026-0012" in prompt and "ORD-2026-0008" in prompt  # CMP-003 data
    assert "QTE-2025-0003" not in prompt and "ORD-2026-0007" not in prompt  # CMP-002 data never
    assert "Today is 2026-08-05" in prompt
    assert "never apply it again" in prompt  # net prices
    assert "purchase price of the installed machines themselves is not in the data" in prompt  # E11


def test_every_agent_prompt_asks_for_the_users_language():
    # with one domain the agent's prompt is used alone: without this rule Italian questions got English answers
    # ("Alarm AL062 is not listed in this machine's manual.", RESULTS.md section 24)
    for prompt in (documentation.PROMPT, telemetry.PROMPT, commercial.PROMPT):
        assert "Reply in the same language as the user's question" in prompt
        assert prompt.index("Reply in the same language") < prompt.index("Answer ONLY")  # with the rules, before the data


def test_prompt_examples_are_not_real_ids_of_other_customers():
    # an example id in the prompt (e.g. ALM-0228 of MCH-0007) could be cited in another customer's answer
    assert "ALM-0228" not in telemetry.PROMPT and "TCK-0063" not in telemetry.PROMPT
    assert "QTE-2025-0003" not in commercial.PROMPT and "ORD-2026-0007" not in commercial.PROMPT


# --- router with structured output (7b): one or more domains per question ---

def test_router_keeps_every_domain(monkeypatch):
    # "why repeated alarms?" needs telemetry AND the manual: the whole list must reach the state
    monkeypatch.setattr(documentation, "vectorstore", lambda: fake_store())
    graph = build_graph(FakeLLM(responses=["telemetry,documentation", "AL019 repeated 4 times."]), checkpointer=InMemorySaver())
    state = {"machine_id": "MCH-0004", "company_id": "CMP-003", "visibility": "full", "serial_number": "17478"}
    out = graph.invoke({**state, "messages": [HumanMessage("Why repeated alarms?")]}, {"configurable": {"thread_id": "multi"}})
    assert out["routes"] == ["telemetry", "documentation"]  # dropped silently if not declared in ChatState
    assert out["allowed"] == ["telemetry", "documentation"] and out["denied"] == []  # "full" sees both


def test_classify_removes_duplicates_and_never_returns_empty():
    def stub(domains):  # an LLM whose structured output is always `domains`
        return SimpleNamespace(with_structured_output=lambda schema: SimpleNamespace(invoke=lambda msgs: schema(domains=domains)))

    assert classify(stub(["documentation", "telemetry", "documentation"]), "q") == ["documentation", "telemetry"]
    assert classify(stub([]), "q") == ["documentation"]  # manual = safest default


# --- 7d: alarms found by telemetry are looked up in the machine's manual ---

AL019_PAGE = Document(  # MCH-0004's most frequent alarm (4 times) is AL019, listed on p.83 of manual 17478
    page_content="MESSAGE DESCRIPTION RESET MODE\n19 CAPS SORTER UPPER DOOR \nOPEN (SQ19)\nTest description of row 19.\n",
    metadata={"doc": "17478_manual_EN.pdf", "page": 83, "serial": "17478"},
)
WHY_ALARMS = {**BODY, "message": "Why is this machine generating repeated alarms?"}


def test_frequent_alarms_reach_the_manual_with_telemetry(monkeypatch):
    # USR-011 (full): telemetry + documentation -> the manual row of AL019 is in the prompt, no code in the question
    llm = RecordingLLM(responses=["telemetry,documentation", "AL019: close the caps sorter upper door."])
    status, data = call_chat(monkeypatch, {**WHY_ALARMS, "user_id": "USR-011"}, manual=[AL019_PAGE], llm=llm)
    assert [d["name"] for d in data if d["type"] == "agent"] == ["telemetry", "documentation"]
    prompt = agent_prompt(llm)
    assert 'Alarm AL019 (CAPS_SORTER_UPPER_DOOR_OPEN) is the row starting with "19"' in prompt
    assert "[17478_manual_EN.pdf p.83]" in prompt
    # AL066 raised once, looked up too, not in the fake manual: not named (the user did not ask for it), one sentence
    assert "Alarm AL066 is not listed" not in prompt
    assert "None of this machine's other alarm codes is described in its manual." in prompt
    assert "AL019 was raised 4 times on this machine (repeated)." in prompt
    assert "=== TELEMETRY ===" in prompt and "=== DOCUMENTATION ===" in prompt  # one combined answer


def test_one_off_alarms_reach_the_manual_labelled_not_repeated(monkeypatch):
    # "how do I fix all the alarms?" needs the remedy of AL020 too (raised once): its row is in the prompt,
    # labelled "not repeated" so the LLM does not call it recurring
    al020 = Document(page_content="20 HEIGHT MAXIMUM LIMIT \nREACHED (SQ5)\nTest description of row 20.\n",
                     metadata={"doc": "17478_manual_EN.pdf", "page": 83, "serial": "17478"})
    llm = RecordingLLM(responses=["telemetry,documentation", "AL019 four times, AL020 once."])
    call_chat(monkeypatch, {**WHY_ALARMS, "user_id": "USR-011"}, manual=[AL019_PAGE, al020], llm=llm)
    prompt = agent_prompt(llm)
    assert 'Alarm AL020 (HEIGHT_MAXIMUM_LIMIT_REACHED) is the row starting with "20"' in prompt
    assert "AL020 was raised once on this machine (not repeated)." in prompt
    assert "Test description of row 20." in prompt


def test_commercial_user_gets_no_alarm_codes(monkeypatch):
    # USR-014 (commercial) may not see telemetry: the manual part must not read the machine's alarms either
    llm = RecordingLLM(responses=["telemetry,documentation", "I cannot show telemetry."])
    status, data = call_chat(monkeypatch, {**WHY_ALARMS, "user_id": "USR-014"}, manual=[AL019_PAGE], llm=llm)
    assert {"type": "denied", "domain": "telemetry"} == {k: data[0][k] for k in ("type", "domain")}
    assert [d["name"] for d in data if d["type"] == "agent"] == ["documentation"]
    prompt = agent_prompt(llm)
    assert "AL019" not in prompt and "row starting with" not in prompt
    assert "cannot see telemetry data" in prompt  # the refusal reaches the LLM too


def test_no_sources_when_the_asked_alarm_is_missing_even_if_others_are_found(monkeypatch):
    # AL066 (asked) is not in the fake manual, AL019 (from telemetry) is: still no page offered for AL066
    llm = RecordingLLM(responses=["telemetry,documentation", "AL066 is not listed in this machine's manual."])
    body = {**BODY, "user_id": "USR-011", "message": "Is alarm AL066 still open and how do I fix it?"}
    status, data = call_chat(monkeypatch, body, docs=[chunk(87)], manual=[AL019_PAGE], llm=llm)
    assert "Alarm AL066 is not listed in this machine's manual." in agent_prompt(llm)
    assert sources(data) == []


# --- 7e: chat memory on disk survives a server restart ---

def test_memory_survives_restart(tmp_path):
    import asyncio

    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    db = str(tmp_path / "memory.db")  # temporary file: the real data/memory.db is never touched
    cfg = {"configurable": {"thread_id": "USR-007:s1:MCH-0001"}}
    base = {"machine_id": "MCH-0001", "company_id": "CMP-001", "visibility": "full", "serial_number": "15610"}

    async def turn(responses, question):
        # a new saver and a new graph each time = a fresh server process reading the same file
        async with AsyncSqliteSaver.from_conn_string(db) as saver:
            graph = build_graph(FakeLLM(responses=responses), checkpointer=saver)
            return await graph.ainvoke({**base, "messages": [HumanMessage(question)]}, cfg)

    asyncio.run(turn(["commercial", "ORD-2025-0001 is closed."], "last order?"))
    # after the "restart": condense runs only if the earlier messages were loaded from disk
    out = asyncio.run(turn(["What is the status of order ORD-2025-0001?", "commercial", "Closed."], "and its status?"))
    assert out["question"] == "What is the status of order ORD-2025-0001?"
    assert [m.content for m in out["messages"]] == ["last order?", "ORD-2025-0001 is closed.", "and its status?", "Closed."]


# --- 8e: repeated header/footer removed at ingest (they carry the printed page number) ---

def test_clean_page_removes_headers_and_printed_page_numbers():
    from app.ingest import clean_page

    arol = ("40THIS MANUAL IS PROPERTY OF AROL S.p.A.. ANY REPRODUCTION OR MODIFICATION, EVEN IN PART, IS PROHIBITED.\n"
            "7 HOW TO ORDER SPARE PARTS\nAll orders for spare parts must be sent to AROL S.p.A..\n"
            "AROL S.p.A. - teaching copy, Politecnico di Torino, System and Device Programming. Do not redistribute.")
    assert clean_page(arol) == "7 HOW TO ORDER SPARE PARTS\nAll orders for spare parts must be sent to AROL S.p.A.."
    closys = ("4. HEIGHT ADJUSTMENT OF THE TURRET\n31\n"
              "COPYRIGHT BY CLOSYS S.r.l. NO REPRODUCTION OR CHANGE - - - EVEN PARTIAL - - - ALLOWED\n"
              "unlock the screw (A)")
    cleaned = clean_page(closys)
    assert "31" not in cleaned and "COPYRIGHT" not in cleaned
    assert cleaned.startswith("4. HEIGHT ADJUSTMENT OF THE TURRET") and cleaned.endswith("unlock the screw (A)")
    front = "IITHIS MANUAL IS PROPERTY OF AROL S.p.A.. ANY REPRODUCTION OR MODIFICATION, EVEN IN PART, IS PROHIBITED.\nWARNING"
    assert clean_page(front) == "WARNING"  # roman page numbers of the front matter


def test_alarm_code_written_in_full_is_recognised():
    # the README writes codes in full ("AL017_LOW_AIR_PRESSURE"): "_" after the digits is not a word boundary
    assert documentation.alarm_codes("What does AL017_LOW_AIR_PRESSURE mean?") == [(17, "LOW_AIR_PRESSURE")]
    assert documentation.alarm_codes("What does alarm AL017 mean?") == [(17, "LOW_AIR_PRESSURE")]
    assert documentation.alarm_codes("What does AL999 mean?") == [(999, "")]  # not in the catalogue: looked up by number
    assert documentation.alarm_codes("Which alarms has ALM-0124?") == []  # alarm id, not a code


def test_lubrication_rows_become_sentences():
    # the table rows as PyPDF splits them are invisible to the embedding search: one sentence per row
    from app.ingest import lubrication_rows

    page = ("11.6.5.2 LUBRICATION POINT LIST AND SCHEMES\nLUBRICATION POINTS LIST\n"
            "Test bearing B 1 901A\n 7 400\nTest cam M9\n  2000\nTest screw N 1 9001\n 60 3500 *\n")  # invented rows, real format
    rows = lubrication_rows(page)
    assert "Lubrication point list: Test bearing (point 901A) - lubricant type B, 1 point(s), 7 g per point, lubricate every 400 hours." in rows
    assert any(r.startswith("Lubrication point list: Test screw") and "every 3500 hours" in r for r in rows)
    assert any(r.startswith("Lubrication point list: Test cam") and "every 2000 hours" in r for r in rows)
    assert lubrication_rows("Test bearing B 1 901A\n 7 400") == []  # only on the lubrication table pages


def test_machine_identity_reaches_every_profile(monkeypatch):
    # E13: PLC and software version (Machines) are machine identity, visible to every user of the company,
    # also to a commercial user (USR-014) who may not see telemetry (section 29)
    llm = RecordingLLM(responses=["documentation", "Software 2.3.1."])
    call_chat(monkeypatch, {**BODY, "user_id": "USR-014", "message": "Which software version does it have?"}, llm=llm)
    prompt = agent_prompt(llm)
    assert "control: SIEMENS-SIMATIC-S7; software version: 2.3.1." in prompt
    assert "Machine MCH-0004 (serial 17478): model M-EURO-VP-IES" in prompt


def test_uptime_given_over_all_hours_and_productive_hours():
    # "uptime over the last 30 days?" got the productive-hours mean (93.5%) only: both numbers, each labelled
    s = telemetry.status_section("MCH-0004")
    assert "Uptime over the whole last 30 days (720 hours, producing or not): 21.0%; uptime in the 162 productive hours only: 93.5%." in s


def test_pick_sections_from_this_manual_index(monkeypatch):
    # "switch off" is not in the manual; the LLM picks "9.8 WORKING CYCLE STOP" from the index of THIS manual.
    # The table of contents chunk (same titles + dot leaders) is never returned, an invented title is ignored.
    toc = Document(page_content="9.8 WORKING CYCLE STOP ........ 126\n9.9 EMERGENCY STOP ........ 126\n10 MAINTENANCE ........ 130",
                   metadata={"doc": "17478_manual_EN.pdf", "page": 5, "serial": "17478"})
    stop = Document(page_content="9.8 WORKING CYCLE STOP\nPress the red STOP button.\n9.9 EMERGENCY STOP\nPress EMERGENCY.",
                    metadata={"doc": "17478_manual_EN.pdf", "page": 137, "serial": "17478"})
    other = Document(page_content="9.8 WORKING CYCLE STOP\nSame title, another serial.",
                     metadata={"doc": "15610_manual_EN.pdf", "page": 99, "serial": "15610"})
    monkeypatch.setattr(documentation, "vectorstore", lambda: fake_store(manual=[toc, stop, other]))
    llm = RecordingLLM(responses=["spegnere la macchina\nhow to stop the machine\n9.8 WORKING CYCLE STOP\n42 INVENTED TITLE"])
    found = documentation.pick_sections(llm, "How do I switch off the machine?", "17478")
    assert [d.metadata["page"] for d in found] == [137]
    assert "9.9 EMERGENCY STOP" in llm.calls[0][0].content and "........" not in llm.calls[0][0].content


def test_picked_section_titles_are_never_streamed(monkeypatch):
    # the section pick ran inside the "answer" node and its reply ("9.8 WORKING CYCLE STOP ...") was streamed to the
    # user before the answer: it is now its own node, and only the answer's tokens reach the frontend
    stop = Document(page_content="9.8 WORKING CYCLE STOP\nPress the red STOP button.",
                    metadata={"doc": "17478_manual_EN.pdf", "page": 137, "serial": "17478"})
    llm = RecordingLLM(responses=["documentation", "spegnere la macchina\nhow to stop the machine\n9.8 WORKING CYCLE STOP", "Press STOP. [17478_manual_EN.pdf p.137]"])
    status, data = call_chat(monkeypatch, {**BODY, "message": "How do I switch off the machine?"}, manual=[stop], llm=llm)
    text = "".join(d["text"] for d in data if d["type"] == "token")
    assert text == "Press STOP. [17478_manual_EN.pdf p.137]"
    assert "Press the red STOP button." in agent_prompt(llm)  # the picked section reached the prompt


def test_every_revision_line_names_its_quote():
    # QTE-2025-0003 and QTE-2026-0011 both have a "rev 3" about turrets: without the quote id on the line the LLM
    # gave the first one the 8% discount of the second (section 32)
    s = commercial.quotes_section("CMP-002")
    assert "  QTE-2025-0003 rev 3 2025-05-26 Rejected, discount 10%" in s
    assert "  QTE-2026-0011 rev 3 2026-05-06 Approved, discount 8%" in s


def test_revision_line_says_what_changed_from_the_previous_one():
    # "what changed" answered from one line: the LLM had added the summary of the other turret quote
    s = commercial.quotes_section("CMP-002")
    assert ("41850.00 EUR: changes from rev 2: Final offer at 10% discount, declined by the customer on budget grounds; "
            "discount 7% -> 10%, net total 50034.00 -> 41850.00 EUR") in s
    assert "rev 1 2025-04-15 Superseded, discount 0% (already in the prices), net total 58700.00 EUR: " \
           "Initial proposal for full turret overhaul including reducer\n" in s  # first revision: nothing to compare


def test_pick_query_joins_the_users_and_the_manuals_wording(monkeypatch):
    # line 2 (user's words) and line 3 (manual's words) are searched together
    lube = Document(page_content="4.2 LUBRICATION\nEvery 250 hours.", metadata={"doc": "x_manual_EN.pdf", "page": 54, "serial": "99998"})
    monkeypatch.setattr(documentation, "vectorstore", lambda: fake_store(manual=[lube]))
    llm = RecordingLLM(responses=["ingrassare la torretta\ngrease the turret\nturret lubrication\n4.2 LUBRICATION"])
    assert documentation.pick_titles(llm, "How often do I grease the turret?", "99998") == (
        "grease the turret turret lubrication", ["4.2 LUBRICATION"])


def test_pick_query_is_the_line_after_the_italian_action(monkeypatch):
    # line 1 = action as Italian infinitive (fixes "spengo" read as "turn on"), line 2 = English query, then titles
    stop = Document(page_content="9.8 WORKING CYCLE STOP\nPress the red STOP button.",
                    metadata={"doc": "17478_manual_EN.pdf", "page": 137, "serial": "17478"})
    monkeypatch.setattr(documentation, "vectorstore", lambda: fake_store(manual=[stop]))
    llm = RecordingLLM(responses=["spegnere la macchina\nhow to switch off the machine\n9.8 WORKING CYCLE STOP"])
    assert documentation.pick_titles(llm, "Come spengo la macchina?", "17478") == (
        "how to switch off the machine", ["9.8 WORKING CYCLE STOP"])


def test_reference_to_a_printed_page_brings_that_page(monkeypatch):
    # "8.8 PNEUMATIC CONNECTION" only says "see the table page 12": printed page 12 is PDF page 23 in the 17478
    # (offset from the table of contents), where the air pressure is
    meta = lambda page: {"doc": "x_manual_EN.pdf", "page": page, "serial": "99999"}
    toc = Document(page_content="4.3 TECHNICAL DATA ........ 12\n8.8 PNEUMATIC CONNECTION ........ 56\n9 USE ........ 60",
                   metadata=meta(4))
    data = Document(page_content="4.3 TECHNICAL DATA\nSterile air min. pressure 6 bar", metadata=meta(23))
    pneu = Document(page_content="8.8 PNEUMATIC CONNECTION\nConnect the air, see the table page 12.", metadata=meta(67))
    monkeypatch.setattr(documentation, "vectorstore", lambda: fake_store(manual=[toc, data, pneu]))
    documentation.page_offset.cache_clear()
    try:
        assert documentation.page_offset("99999") == 11
        assert documentation.references("99999", [pneu]) == [data]
        assert documentation.references("99999", [data]) == []  # no reference, nothing added
    finally:
        documentation.page_offset.cache_clear()


def test_last_seven_days_per_day():
    # "how much did it produce yesterday?" / "energy this week?" had only 30-day totals
    s = telemetry.status_section("MCH-0004")
    assert "Last 7 days, per day: 2026-08-04 (yesterday): 8 productive hours, about 30461 pieces, 45.2 kWh; 2026-08-03:" in s
    assert "Total of these 7 days: about 144274 pieces, 215.3 kWh." in s


def test_language_of_the_question():
    # read last in the prompt: "Che tempo fa domani a Torino?" got an English answer
    from app.agents.documentation import language
    assert language("Che tempo fa domani a Torino?") == "Italian"
    assert language("Non c'è un tasto che toglie la corrente?") == "Italian"
    assert language("How do I disconnect the power supply of the machine?") == "English"
    assert language("AL017?") is None


def test_answer_prompt_ends_with_the_language_of_the_question(monkeypatch):
    llm = RecordingLLM(responses=["telemetry", "Nessun allarme aperto."])
    status, data = call_chat(monkeypatch, {**BODY, "message": "Quali allarmi sono aperti?"}, llm=llm)
    assert agent_prompt(llm).endswith("The user's question is in Italian: write the whole answer in Italian.")


def test_search_words_are_stemmed():
    # "After switching off, how long can the inverters..." never met "switched off" / "inverter" in the manual
    assert documentation.keywords("switching inverters disconnected") == documentation.keywords("switch inverter disconnect")
    assert documentation.keywords("bar caps") == ["bar", "caps"]  # short words untouched


def test_bottles_and_bottle_are_one_search_word():
    # the "-es" cut made "bottles" -> "bottl" while "bottle" stayed "bottle"
    assert documentation.keywords("bottles") == documentation.keywords("bottle")


def test_italian_question_searches_with_the_english_query_only(monkeypatch):
    # the manual is English: the Italian question's own search pushed p.151 from 4th to 8th
    asked = []
    monkeypatch.setattr(documentation, "search", lambda q, serial, k=4: asked.append(q) or [])
    monkeypatch.setattr(documentation, "section_chunks", lambda serial, titles: [])
    monkeypatch.setattr(documentation, "prohibitions", lambda question, q, serial: asked.append(f"prohibitions: {q}") or [])
    documentation.retrieve("Le bottiglie si rompono durante la tappatura, cosa devo controllare?", "15610", [], "bottles breaking")
    assert asked == ["bottles breaking", "prohibitions: bottles breaking"]
    asked.clear()
    documentation.retrieve("Bottles break while they are being capped, why?", "15610", [], "bottles breaking")
    assert asked == ["Bottles break while they are being capped, why?", "bottles breaking", "prohibitions: bottles breaking"]


def test_tickets_still_open_are_counted():
    # "how many tickets are still open?" mixed in closed ones
    s = telemetry.tickets_section("MCH-0002")
    assert s.endswith("Tickets still open (not Closed or Resolved): 1 - TCK-0047 (In progress, Medium priority, Maintenance Man, not originated by an alarm).")
    # "how many tickets did the Plant Maintenance Manager follow?" got 3, then 2
    assert "Tickets per owner: AROL Technical Service 10 (" in telemetry.tickets_section("MCH-0007")
    assert "Plant Maintenance Manager 2 (TCK-0057, TCK-0065)." in telemetry.tickets_section("MCH-0007")


def test_quotes_ranked_by_total_and_orders_per_year():
    # "most expensive quote?" got the wrong one; "maintenance cost last year?" got the purchase-price sentence
    s = commercial.quotes_section("CMP-001")
    assert ("Quotes by net total of their current revision, highest first: QTE-2025-0001 45837.50 EUR; "
            "QTE-2025-0005 15927.40 EUR; QTE-2026-0009 15472.40 EUR; QTE-2026-0014 10950.00 EUR; QTE-2025-0008 7291.20 EUR.") in s
    # a tie and the most recent approved revision, computed (section 50)
    assert "Number of revisions per quote, most first: QTE-2025-0003 3; QTE-2026-0011 3;" in commercial.quotes_section("CMP-002")
    assert "Most recent revision with each status (by issue date): Approved: QTE-2026-0009 rev 2 (2026-02-11);" in s
    assert commercial.orders_section("CMP-003").startswith(
        "Orders: 2. Per year of the order date: 2025: 1 order(s), net total 22100.00 EUR; 2026: 1 order(s), net total 30500.00 EUR.")


def test_off_topic_request_gets_a_reply_and_no_refusal(monkeypatch):
    # "Scrivimi una mail per il mio capo" went to commercial: a technician got only a refusal
    llm = RecordingLLM(responses=["none", "Posso aiutarla solo con la macchina."])
    status, data = call_chat(monkeypatch, {**BODY, "message": "Scrivimi una mail per il mio capo."}, llm=llm)
    assert [d for d in data if d["type"] in ("agent", "denied")] == []
    assert "".join(d["text"] for d in data if d["type"] == "token") == "Posso aiutarla solo con la macchina."
    assert "Never carry out the request itself" in agent_prompt(llm)


def test_item_lines_carry_the_quote_total_and_unresolved_alarms_are_counted():
    # "what does the HMI upgrade quote cost?" got the item price only; "open alarms?" got 13 for 14
    s = commercial.quote_lines_section("CMP-003")
    assert "SIMATIC HMI panel software upgrade to v2.4.0 with extended alarm historian - 8900.00 EUR, for MCH-0004 " \
           "(the quote has 3 item(s), net total 30500.00 EUR)" in s
    s = telemetry.alarms_section("MCH-0007")
    assert "Unresolved alarms: 14 (9 Acknowledged, 5 Open) - ALM-0177" in s
    assert "Critical alarms (last 30 days): ALM-0186" in s  # critical ones listed by id (section 58)


def test_technical_data_page_is_found(monkeypatch):
    # "In che senso ruota questa macchina?" missed the technical data page: now always in the documentation context
    meta = lambda page: {"doc": "x_manual_EN.pdf", "page": page, "serial": "99997"}
    cover = Document(page_content="Model X\nPitch diameter 288 mm.", metadata=meta(1))
    data = Document(page_content="4.3 TECHNICAL DATA\nPitch diameter 288 mm.\nDirection of rotation Clockwise\nWeight 1450 kg.", metadata=meta(23))
    monkeypatch.setattr(documentation, "vectorstore", lambda: fake_store(manual=[cover, data]))
    documentation.technical_data.cache_clear()
    try:
        assert documentation.technical_data("99997") == data
    finally:
        documentation.technical_data.cache_clear()


def test_printed_page_references_become_pdf_pages(monkeypatch):
    # "as described in 4.4.8 ... page 18": the LLM cited p.18 (printed); the viewer opens PDF pages (offset 11 in the 17478)
    ref = Document(page_content="5.5 RESIDUAL RISKS\nSee 4.4.8 SIGNS page 18.",
                   metadata={"doc": "17478_manual_EN.pdf", "page": 50, "serial": "17478"})
    monkeypatch.setattr(documentation, "page_offset", lambda serial: 11)
    llm = RecordingLLM(responses=["documentation", "See the signs [17478_manual_EN.pdf p.29]."])
    call_chat(monkeypatch, {**BODY, "message": "Quali sono i rischi residui?"}, docs=[ref], llm=llm)
    prompt = agent_prompt(llm)
    assert "See 4.4.8 SIGNS page 29." in prompt and "page 18" not in prompt


def test_ids_missing_a_leading_zero_are_fixed():
    # the LLM wrote "QTE-2026-012" for QTE-2026-0012 in every order summary
    from app.graph import fix_ids
    assert fix_ids("da QTE-2026-012 rev 1, ORD-2026-8 e ALM-124, TCK-32.") == "da QTE-2026-0012 rev 1, ORD-2026-0008 e ALM-0124, TCK-0032."
    assert fix_ids("QTE-2026-0012 rev 1, 2026-08-12, 120 hours") == "QTE-2026-0012 rev 1, 2026-08-12, 120 hours"


def test_data_written_as_a_source_is_removed():
    # "[Tickets still open ...: 1 - TCK-0032 ...]" looked like a citation of the manual (RESULTS.md section 74)
    from app.graph import fix_ids
    assert fix_ids("Ticket TCK-0032 in progress [Tickets still open (not Closed or Resolved): 1 - TCK-0032 (In progress)].") \
        == "Ticket TCK-0032 in progress."
    assert fix_ids("Net total 8597.50 EUR [QTE-2025-0006 rev 2].") == "Net total 8597.50 EUR (QTE-2025-0006 rev 2)."
    assert fix_ids("AL019 4 times [ALM-0124, ALM-0120, ALM-0122].") == "AL019 4 times (ALM-0124, ALM-0120, ALM-0122)."
    assert fix_ids("Open alarms [platform data].") == "Open alarms."
    kept = ["Close the door [17478_manual_EN.pdf p.83].", "See [17478_manual_EN.pdf p.140, 141].", "Cited [manual.pdf p.83].", "Written badly [17478_manual_EN_p.86].",
            "Pressure [bar] 2,5 and oil 0.30 [l].", "Alarm [ALM-0124].", "[17478_manual_EN.pdf p.83] and [A2055_manual_EN.pdf p.52]"]
    assert [fix_ids(k) for k in kept] == kept


def test_streamed_answer_drops_a_data_reference_split_across_tokens(monkeypatch):
    reply = "Ticket TCK-0032 [Tickets still open: 1 - TCK-0032] in progress [17478_manual_EN.pdf p.83]."
    llm = RecordingLLM(responses=["commercial", reply])  # commercial: one LLM call less than telemetry (no period)
    _, data = call_chat(monkeypatch, {**BODY, "user_id": "USR-011"}, llm=llm)
    # the manual citation goes too: no manual page was given to this commercial answer (section 78)
    assert "".join(d["text"] for d in data if d["type"] == "token") == "Ticket TCK-0032 in progress."


def test_streamed_answer_fixes_an_id_split_across_tokens(monkeypatch):
    # tokens "QTE-2026-01" + "2 rev 1": the end of the text is held back until the id is complete
    llm = RecordingLLM(responses=["commercial", "Ordine da QTE-2026-012 rev 1."])
    status, data = call_chat(monkeypatch, {**BODY, "user_id": "USR-011", "message": "Quale ordine?"}, llm=llm)
    assert "".join(d["text"] for d in data if d["type"] == "token") == "Ordine da QTE-2026-0012 rev 1."


def test_discounts_ranked_highest_first():
    # the list of the discounts, each with the money it saved (the prices are already discounted)
    assert ("Revisions with a discount, highest first: QTE-2025-0003 rev 3 10%, worth 4650.00 EUR; "
            "QTE-2026-0011 rev 3 8%, worth 2648.00 EUR;") in commercial.quotes_section("CMP-002")
    assert "QTE-2025-0007 rev 2 4%, worth 628.80 EUR." in commercial.quotes_section("CMP-002")
    assert "Revisions with a discount, highest first: none." in commercial.quotes_section("CMP-004")


def test_daily_line_has_size_change_hours():
    # "was there a format change last week?": the daily line now has the hours of size change / maintenance / alarm
    assert "2026-08-01: 18 productive hours, about 633998 pieces, 58.0 kWh (4 h size change)" in telemetry.status_section("MCH-0001")


def test_prohibitions_about_the_question_reach_the_context(monkeypatch):
    # "Can I do maintenance on moving parts?" got "yes": p.50 forbids it and was not in the context
    class Words:  # embeddings made of three words, enough to rank the sentences
        def embed_query(self, t):
            return [float(w in t.lower()) + 0.01 for w in ("water", "moving", "guards")]
        def embed_documents(self, ts):
            return [self.embed_query(t) for t in ts]
    def doc(text, page):
        return Document(page_content=text, metadata={"page": page, "source": "m.pdf"})
    chunks = [doc("Wear gloves. It is forbidden to carry out maintenance on moving components.", 50),
              doc("It is forbidden to extinguish fires with water. Other text.", 31), doc("Do not use without guards.", 43)]
    monkeypatch.setattr(documentation, "manual_sections", lambda serial: ([], chunks))
    monkeypatch.setattr(documentation, "get_embeddings", Words)
    documentation.prohibition_rules.cache_clear()
    found = documentation.prohibitions("can I use water?", "extinguish fire on the closing machine with water", "test-serial", limit=1)
    assert [(d.metadata["page"], d.page_content) for d in found] == [(31, "It is forbidden to extinguish fires with water.")]
    monkeypatch.setattr(documentation, "search", lambda q, serial, k=4: [doc("5.4 procedures", 49)])
    monkeypatch.setattr(documentation, "section_chunks", lambda serial, titles: [])
    monkeypatch.setattr(documentation, "references", lambda serial, sections: [])
    assert [d.metadata["page"] for d in documentation.retrieve("Can I do it?", "test-serial", [], "moving parts")][:2] == [49, 50]
    documentation.prohibition_rules.cache_clear()
    # only the rule and its list, not the rest of the page ("water 35 °C" answered "you can")
    text = "Water at 35 °C is allowed. It is absolutely forbidden to clean with: • water jets under pressure. • steam."
    assert documentation.prohibition_text(text).startswith("It is absolutely forbidden to clean with: ")
    assert "water jets under pressure" in documentation.prohibition_text(text)


def test_section_text_of_the_next_page_is_kept(monkeypatch):
    # the belt procedure stopped before its last step (p.132: tighten the bolts, put the casing back)
    pages = [d.metadata["page"] for d in documentation.continuation(
        "A4344", ["11.5.7 ADJUSTING THE HEAD ROTATION MOTOR BELT TENSION"])]
    assert pages == [131, 132]
    monkeypatch.setattr(documentation, "search", lambda q, serial, k=4: [])
    monkeypatch.setattr(documentation, "prohibitions", lambda question, q, serial: [])
    titles = ["11.5.7 ADJUSTING THE HEAD ROTATION MOTOR BELT TENSION"]
    assert [d.metadata["page"] for d in documentation.retrieve("belt?", "A4344", titles, "belt")][-2:] == [131, 132]


def test_unresolved_alarms_of_a_repeated_code_and_quotes_waiting():
    assert "; AL086_LINE_EMERGENCY_PRESSED: 2 (ALM-0024 Acknowledged, ALM-0043 Open). Any other code: 0." in telemetry.alarms_section("MCH-0001")
    s = commercial.quotes_section("CMP-004")
    assert ("Quotes waiting for the customer's decision (current revision Submitted): "
            "QTE-2026-0013 (valid until 2026-07-30, validity expired).") in s


def test_delivered_orders_are_counted():
    s = commercial.orders_section("CMP-001")
    assert "Orders delivered or installed: 3 of 3 (ORD-2025-0001, ORD-2025-0004, ORD-2026-0006)." in s
    assert "Orders delivered or installed: 1 of 2 (ORD-2025-0003)." in commercial.orders_section("CMP-003")


def test_kit_table_columns_are_read_from_positions():
    # "Magnetic rings x x" in the plain text: every part was put in the 3000 hour kit
    positions = [(107, 652, "SPARE PART KIT"), (372, 652, "Working hours"), (298, 638, "3000"), (365, 638, "6000"),
                 (429, 638, "12000"), (31, 625, "Compensating spring"), (279, 625, "x"), (31, 556, "Magnetic rings"),
                 (346, 556, "x"), (413, 556, "x"), (76, 477, "Service the closing head"), (31, 400, "Not a part"), (279, 400, "x")]
    rows = ingest.kit_rows(positions)
    assert rows == [("Compensating spring", "3000"), ("Magnetic rings", "6000, 12000")]
    text = ingest.with_kit_hours("3000 6000 12000\nCompensating spring x\nMagnetic rings x x\nend", rows)
    assert text.splitlines()[1:3] == ["Compensating spring: in the 3000 working hours kit", "Magnetic rings: in the 6000, 12000 working hours kit"]


def test_one_page_cannot_fill_the_search_results(monkeypatch):
    # the 7 one-row chunks of the lubrication point list left no room for the table of the lubricants
    rows = [Document(page_content=f"lubricant point {i}", metadata={"page": 138}) for i in range(7)]
    table = Document(page_content="lubricant temperature table", metadata={"page": 135})

    class Store:
        def similarity_search(self, q, k, filter):
            return [*rows, table]

        def get(self, where):
            return {"documents": [d.page_content for d in [*rows, table]], "metadatas": [d.metadata for d in [*rows, table]]}
    monkeypatch.setattr(documentation, "vectorstore", Store)
    pages = [d.metadata["page"] for d in documentation.search("lubricant point", "x", k=4)]
    assert 135 in pages


def test_prohibitions_are_apart_from_the_excerpts(monkeypatch):
    # among the excerpts, "it is forbidden to work on moving components" ended up in answers about greasing the chuck
    def doc(text, page, **more):
        return Document(page_content=text, metadata={"page": page, "doc": "m.pdf", "serial": "17478", **more})
    monkeypatch.setattr(documentation, "retrieve", lambda *a, **k: [doc("grease the chuck", 96), doc("It is forbidden", 25, rule=True)])
    prompt, _ = documentation.context({"question": "grease?", "serial_number": "17478", "machine_id": "MCH-0004"})
    assert prompt.index("grease the chuck") < prompt.index("Prohibitions written in the manual") < prompt.index("It is forbidden")


@pytest.fixture(autouse=True)
def no_page_list(request, monkeypatch):
    """The fake LLMs answer a fixed sequence of calls: no page list, no extra call (the tests of the list set their own)."""
    if "page_list" not in request.node.name:
        monkeypatch.setattr(documentation, "page_list", lambda serial: "")


def test_page_list_lets_the_llm_choose_pages(monkeypatch):
    # "i tappi non scendono dal selezionatore" never reached the fault table, which has no title (p.152)
    monkeypatch.setattr(documentation, "page_list", lambda serial: "50: How do I empty the sorter?\n152: Why aren't the caps coming out of the sorter?")
    llm = RecordingLLM(responses=["152, 999, 50, 152"])  # 999 is not in the list
    assert documentation.pick_pages(llm, "i tappi non scendono", "15610") == [152, 50]
    chunk = Document(page_content="FAULT CAUSE REMEDY caps", metadata={"page": 152})
    monkeypatch.setattr(documentation, "manual_sections", lambda serial: ([], [chunk]))
    monkeypatch.setattr(documentation, "search", lambda q, serial, k=4: [])
    monkeypatch.setattr(documentation, "prohibitions", lambda question, q, serial: [])
    assert documentation.retrieve("i tappi non scendono", "x", [], "empty the sorter", [152]) == [chunk]


def test_page_list_takes_lines_from_the_whole_page(monkeypatch, tmp_path):
    f = tmp_path / "s.json"
    f.write_text(json.dumps({"S": {"10": ["a?", "b?", "c?", "d?", "e?", "f?"], "9": ["x?"], "11": []}}))
    monkeypatch.setattr(documentation, "SUMMARIES", f)
    assert documentation.page_list.__wrapped__("S") == "9: x?\n10: a? b? d? f?"


def test_picked_page_continues_and_extremes_are_computed(monkeypatch):
    # the star-wheel timing (p.250) ends on p.251: "screw the fixing central bolt"
    assert 251 in [d.metadata["page"] for d in documentation.continuation("17478", [], [250])]
    assert "highest 54.1 °C" in telemetry.status_section("MCH-0006")


def test_language_of_questions_without_common_words():
    # the article "i" was counted as the English "I": an Italian question was answered in English
    assert documentation.language("Chi deve autorizzare i lavori sull'impianto sotto tensione?") == "Italian"
    assert documentation.language("Dove si possono ordinare i lubrificanti?") == "Italian"
    assert documentation.language("Can I use water?") == "English"
    assert documentation.language("AL017?") is None


def test_alarms_and_tickets_are_grouped_by_status_and_type():
    s = telemetry.alarms_section("MCH-0008")
    assert "Unresolved alarms: 11 (6 Acknowledged, 5 Open) - " in s
    assert "Open: ALM-0253, ALM-0256, ALM-0257, ALM-0258, ALM-0259." in s
    assert "Critical 3: ALM-0024 AL086_LINE_EMERGENCY_PRESSED, ALM-0041 AL024_FRONT_PANEL_EMERGENCY_PRESSED, ALM-0043" in telemetry.alarms_section("MCH-0001")
    t = telemetry.tickets_section("MCH-0006")
    assert "Tickets finished (Closed or Resolved): 5 (TCK-0015, TCK-0020, TCK-0056, TCK-0061, TCK-0064)." in t
    assert "Scheduled maintenance 2 (TCK-0014 Resolved, TCK-0039 Resolved)" in telemetry.tickets_section("MCH-0001")


def test_anomalies_and_degradation():
    # computed against the machine's own history (RESULTS.md section 79)
    s = telemetry.anomalies_section("MCH-0001")
    assert "2026-07-29 to 2026-08-04: 128 productive hours, 34393 bph (86% of nominal)" in s
    assert "Performance degradation: none" in s
    assert "2026-07-17T05:00 13450 bph (39%)" in s and "Critical alarm active" in s  # sudden drop, with its reason
    assert "Days with many alarms (average 1.8 a day): 2026-07-07 (6), 2026-07-17 (5), 2026-07-29 (7), 2026-08-03 (5)." in s
    assert "87% of its nominal 40000 bph, every week the same" in s
    assert "0.37 kWh per 1000 pieces" in telemetry.anomalies_section("MCH-0008")
    assert "2026-07-15 to 2026-07-21: 16 productive hours" in telemetry.anomalies_section("MCH-0005")
    assert "2026-07-11 to 2026-07-19 (9 days: Idle 120 h, Stopped 96 h)" in telemetry.anomalies_section("MCH-0005")


def test_nominal_line_never_contradicts_a_drop():
    # "every week the same, not a degradation" was written also after a production drop (RESULTS.md section 80)
    stable = telemetry.nominal_line(1000, 1200, [1010, 995, 1000, 990], production_drop=False)
    assert stable.endswith("every week the same: the usual micro-stops, not a degradation.")
    for weekly, drop in (([1010, 995, 1000, 990], True), ([1100, 1050, 950, 900], False)):
        line = telemetry.nominal_line(1000, 1200, weekly, production_drop=drop)
        assert "not a degradation" not in line and line.endswith("not the same every week: see the weekly trend above.")


def test_overhaul_threshold_e8():
    # E8: the note means the service hours passed the overhaul threshold; the 30-day hours are not the total (section 78)
    s = telemetry.service_hours_section("MCH-0007")
    assert "accumulated service hours since its delivery (2007-11-06) are not in the data" in s
    assert 'the note "overhaul threshold exceeded" (286 hours,' in s and "an overhaul is due" in s
    assert "no note says that this machine has passed it" in telemetry.service_hours_section("MCH-0001")
    assert "Overhaul 6 (TCK-0010 Resolved, TCK-0016 In progress," in telemetry.tickets_section("MCH-0007")
    # the overhaul quote only for who may see quotes, only for a machine past the threshold
    full = telemetry.overhaul_quotes({"machine_id": "MCH-0007", "visibility": "full"})
    assert "QTE-2025-0003 rev 3 Rejected - EAGLE VA turret general overhaul, 24000 h" in full
    assert telemetry.overhaul_quotes({"machine_id": "MCH-0007", "visibility": "technician"}) == ""
    assert telemetry.overhaul_quotes({"machine_id": "MCH-0001", "visibility": "full"}) == ""


def test_long_procedure_is_followed_to_its_last_page():
    # the height adjustment (p.45-48) stopped at p.46: the screws were never locked again
    assert [d.metadata["page"] for d in documentation.continuation("17203", [], [45])] == [46, 47, 48]


def test_user_gets_a_message_when_the_llm_is_unreachable(monkeypatch):
    # with Ollama off the answer was empty: status 200 and no event
    class Broken:
        async def astream(self, *a, **k):
            raise ConnectionError("no ollama")
            yield
    monkeypatch.setattr(app.main, "graph", Broken())
    r = TestClient(app.main.app).post("/chat", json={"session_id": "s", "user_id": "USR-012", "machine_id": "MCH-0004", "message": "Come si ferma la macchina?"})
    assert r.status_code == 200 and "non posso rispondere" in r.text and "event: done" in r.text
    assert "no ollama" not in r.text  # the technical error stays in the server log


def test_spring_rows_are_sentences():
    # "20 RED" was read as the row next to it: blue, 25 kg
    text = ingest.with_spring_rows("Load Kgf Colour Code\n4 None P07D00621300\n20 RED P03D00363500\n80 YEL- LOW P07D00621700\nFig. 1")
    assert "Spring for a load of 20 Kgf: colour RED, code P03D00363500." in text
    assert "load of 4 Kgf: colour none" in text and "load of 80 Kgf: colour YELLOW" in text and text.endswith("Fig. 1")
    assert ingest.with_spring_rows("20 RED P03D00363500") == "20 RED P03D00363500"  # no spring table, nothing changes


def test_group_kit_marks_get_the_hours_of_their_column():
    # "the manual gives no hours for the magnetic rings": the column was lost in the text
    positions = [(407, 666, "1000"), (458, 666, "3000"), (509, 666, "6000"), (468, 632, "x"), (518, 545, "x"),
                 (407, 430, "1000"), (458, 430, "3000"), (509, 430, "6000"), (416, 415, "x")]
    text = "SPARE PARTS KIT Working hours 1000 3000 6000\nSprings:\nCompensation spring\nEjector spring\nx\nMagnetic rings x\nO-rings: x"
    out = ingest.with_group_kit_hours(text, positions)
    assert "Ejector spring\n(all the parts of this group: in the 3000 working hours kit)" in out
    assert "Magnetic rings: in the 6000 working hours kit" in out and "O-rings: in the 1000 working hours kit" in out
    assert ingest.with_group_kit_hours(text, positions[:5]) == text  # marks that do not match: the text is not touched
