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


def test_memory_not_shared_between_users(monkeypatch):
    # same session_id reused by another user (shared tablet, gateway bug): memories must stay apart
    graph = build_graph(FakeLLM(responses=["documentation"]), checkpointer=InMemorySaver())
    monkeypatch.setattr(app.main, "graph", graph)
    monkeypatch.setattr(documentation, "vectorstore", lambda: SimpleNamespace(similarity_search=lambda *a, **k: []))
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

    graph = build_graph(FakeLLM(responses=["documentation"]), checkpointer=InMemorySaver())
    monkeypatch.setattr(app.main, "graph", graph)
    monkeypatch.setattr(documentation, "vectorstore", lambda: SimpleNamespace(similarity_search=fake_search))
    TestClient(app.main.app).post("/chat", json=BODY)

    assert calls[0]["filter"] == {"serial": "17478"}  # never another company's manual


# --- page citations (source events) ---

def chunk(page):
    return Document(page_content=f"text of page {page}", metadata={"doc": "17478_manual_EN.pdf", "page": page, "serial": "17478"})


def sources(data):
    return [(d["doc"], d["page"]) for d in data if d["type"] == "source"]


def test_sources_reach_frontend_without_duplicates(monkeypatch):
    # 3 chunks found, two from the same page -> 2 source events, in search order
    status, data = call_chat(monkeypatch, BODY, router_answer="documentation", docs=[chunk(86), chunk(86), chunk(87)])
    assert status == 200
    assert sources(data) == [("17478_manual_EN.pdf", 86), ("17478_manual_EN.pdf", 87)]


def test_only_cited_pages_are_sources(monkeypatch):
    # pages 86 and 87 found, but the answer cites only 86 -> 87 must not be offered to the user
    answer = "Check the air supply [17478_manual_EN.pdf p.86]"
    status, data = call_chat(monkeypatch, BODY, router_answer="documentation", answer=answer, docs=[chunk(86), chunk(87)])
    assert sources(data) == [("17478_manual_EN.pdf", 86)]


def test_no_citation_keeps_all_found_pages(monkeypatch):
    # small models sometimes forget to cite: better all found pages than none
    status, data = call_chat(monkeypatch, BODY, router_answer="documentation", answer="Check the air supply.", docs=[chunk(86), chunk(87)])
    assert sources(data) == [("17478_manual_EN.pdf", 86), ("17478_manual_EN.pdf", 87)]


def test_two_citations_on_one_line(monkeypatch):
    # both citations must count, not only the last one (greedy regex trap)
    answer = "Check the air [17478_manual_EN.pdf p.86] then the valve [17478_manual_EN.pdf p.87]."
    status, data = call_chat(monkeypatch, BODY, router_answer="documentation", answer=answer, docs=[chunk(86), chunk(87), chunk(88)])
    assert sources(data) == [("17478_manual_EN.pdf", 86), ("17478_manual_EN.pdf", 87)]


# --- alarm codes: exact row of THIS machine's manual (docs/TODO.md 4d) ---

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


def test_alarm_row_comes_first(monkeypatch):
    llm = RecordingLLM(responses=["documentation", "Close the door."])  # no citation -> all pages kept
    status, data = call_chat(monkeypatch, AL062, docs=[chunk(87)], manual=[ALARM_PAGE, DECOY], llm=llm)
    assert status == 200
    # exact row first, semantic result after, no "162" decoy
    assert sources(data) == [("17478_manual_EN.pdf", 86), ("17478_manual_EN.pdf", 87)]
    prompt = agent_prompt(llm)
    assert 'row starting with "62"' in prompt
    # the note is read BEFORE the excerpts (small models ignore it at the end)
    assert prompt.index("row starting with") < prompt.index("[17478_manual_EN.pdf p.86]")


def test_alarm_code_lowercase_with_space(monkeypatch):
    llm = RecordingLLM(responses=["documentation", "Close the door."])
    body = {**BODY, "message": "what is al 62?"}
    call_chat(monkeypatch, body, manual=[ALARM_PAGE], llm=llm)
    assert 'row starting with "62"' in agent_prompt(llm)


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


def test_agent_still_answers_the_real_conversation(monkeypatch):
    # rewrite is for searching only: the answering LLM sees the user's actual words
    llm, _, _ = two_turns(monkeypatch)
    agent_msgs = llm.calls[4]
    assert [m.content for m in agent_msgs[1:]] == ["What does alarm AL062 mean?", "Close the door.", "How do I reset it?"]


# --- telemetry agent (phase 5): SQL summary of the machine, then the LLM ---
# Expected values written by hand from docs/DATA_DICTIONARY.md and the DB, not computed with the same SQL.

def test_production_counts_only_productive_hours():
    # E9: production/uptime are 0 when the machine does not produce; averaging all 720 hours
    # would give ~880 bph and ~21% uptime for MCH-0004
    s = telemetry.status_section("MCH-0004")
    assert "Production in the 162 productive hours: average 3919 bph = 87% of nominal 4500 bph" in s
    assert "uptime 93.5%" in s


def test_health_notes_show_overhaul_flag():
    # E8: MCH-0007 is flagged past the overhaul threshold for 286 hours
    assert "Head temperature above baseline - overhaul threshold exceeded: 286" in telemetry.status_section("MCH-0007")


def test_unresolved_alarms_only():
    s = telemetry.alarms_section("MCH-0004")
    assert s.startswith("Alarms (last 30 days): 12 -")
    assert "ALM-0124" in s and "ALM-0126" in s  # the two Open alarms
    assert "ALM-0115" not in s  # Resolved: must not be listed as unresolved


def test_alarm_code_ties_in_stable_order():
    # three codes with 6 occurrences: ordered by code, so the text never changes between runs
    s = telemetry.alarms_section("MCH-0007")
    assert "AL016_CAPS_CHUTE_FULL: 6, AL031_HEADS_MOTOR_OVERLOAD: 6, AL032_CAPS_SORTER_MOTOR_OVERLOAD: 6" in s


def test_tickets_without_alarm_are_kept():
    # E2: an inner JOIN would drop TCK-0016 and TCK-0063 (overhauls with no alarm) -> 12 instead of 14
    s = telemetry.tickets_section("MCH-0007")
    assert s.startswith("Maintenance tickets: 14 -")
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
    assert "purchase price of the installed machines is not in the data" in prompt  # E11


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
    assert "Alarm AL066 is not listed in this machine's manual." in prompt  # not in the fake manual
    assert "=== TELEMETRY ===" in prompt and "=== DOCUMENTATION ===" in prompt  # one combined answer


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
    assert documentation.alarm_mnemonic("What does AL017_LOW_AIR_PRESSURE mean?") == (17, "LOW_AIR_PRESSURE")
    assert documentation.alarm_mnemonic("What does alarm AL017 mean?") == (17, "LOW_AIR_PRESSURE")
    assert documentation.alarm_mnemonic("What does AL999 mean?") is None  # not in the catalogue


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
