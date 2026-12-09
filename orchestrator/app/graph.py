import re
from typing import Annotated, Literal

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, RemoveMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from typing_extensions import TypedDict
from app.access import can_access, names_other_company
from app.agents import commercial, documentation, telemetry
from pydantic import BaseModel

# each domain prepares its part of the prompt: (text with its rules and data, chunks that may become sources)
# "none": greetings and requests about nothing of this machine. "Scrivimi una mail per il mio capo" went to commercial and a
# technician got only a refusal; "Chi ha vinto la partita ieri?" went to telemetry (RESULTS.md section 44)
OFF_TOPIC_PROMPT = """You are the assistant of an operator of an AROL capping machine. You help only with this machine:
its manual (procedures, maintenance, alarms), its data (status, production, alarms, tickets) and the company's quotes
and orders. The user's message is not about these. Reply in one or two sentences in the user's language: greet or thank
back if they greet or thank you, otherwise say kindly that you cannot help with that and what you can help with.
Never carry out the request itself: do not translate, write, compute or explain anything for it."""

CONTEXTS = {"documentation": documentation.context, "telemetry": telemetry.context, "commercial": commercial.context,
            "none": lambda state: (OFF_TOPIC_PROMPT, [])}

ROUTER_PROMPT = """You route requests from an operator of an AROL capping machine to the data sources needed to answer.
Data sources:
documentation - how-to, procedures, safety, maintenance steps and intervals, settings, lubricants and oils, cleaning products, alarm meanings and remedies, spare parts ordering procedure: anything in the machine's user manual; also the machine identity (model, configuration, PLC, software version)
telemetry     - current status, production, temperature, energy, uptime, alarm history (the alarm codes this machine has raised) and open alarms, maintenance tickets and work done
commercial    - quotes, revisions, discounts, orders, shipment, order delivery, prices
none          - only for a message clearly not about this machine or the company's quotes and orders: greetings,
                thanks, writing emails, weather, sport. Any question about the machine (how it works, its parts, its
                data, its use) is never none, also when it does not name the machine ("how much does it weigh?").
                Choose none alone. When unsure between none and documentation, choose documentation.
Choose ALL sources the answer needs. Most questions need only one; choose two only when the question
asks for information that lives in two different sources.
A question asking WHICH alarm codes this machine has (all its alarms, its alarm codes) needs telemetry,
plus documentation if it also asks how to fix them. A question about what a NAMED alarm code means, or about
the messages the machine CAN display (the alarm table of the manual), needs documentation only, even when it
says "this machine".
Maintenance intervals by working shifts (1, 2 or 3 shifts) are in the manual's tables: documentation only.
How much the machine HAS produced compared with its nominal rate: telemetry only (it has both numbers).
A quote's revisions, discounts or changes: commercial only, even when the quote names a machine part.
The machine's delivery date alone: documentation (machine identity, every profile can see it). Its price, with
or without the delivery date: commercial only.
The machine's technical data (weight, installed power, direction of rotation, manufacturing year): documentation.
The warranty, and who may use the machine or in what condition (training, age, alcohol, medicines): documentation."""

CONDENSE_PROMPT = """Rewrite the LAST user message as a standalone question that can be understood without the conversation.
If the last message can already be understood on its own, reply with it unchanged.
"The machine" is the machine the user is looking at: keep "the machine", never replace it with a company name.
When the message refers to items of the previous question ("these", "of them"), keep the limits of that question.
For example, after "Which alarms did the machine raise yesterday?", "which of these are still open?" becomes
"Which of the alarms raised yesterday are still open?".
Replace words like "it", "that", "this alarm" with what they refer to. Keep alarm codes (e.g. AL062) and the user's language.
A word like "them" or "li" refers to the whole set the user asked about before (e.g. all the alarms the machine
has had), not to a part of it that the assistant mentioned (e.g. only the open ones).
Reply with the question only. Do NOT answer it."""

ANSWER_PROMPT = """You answer an operator of an AROL capping machine. The question needs the data sources below.
Combine them into ONE answer in the user's language, following the rules written in each section.
Cite the manual page, like [manual.pdf p.12], after every fact taken from the documentation section. Cite nothing
else as a source: no file or table names.
For each alarm code the question asks about that the documentation section describes, give its cause and remedy from the manual, citing the page. Call an alarm repeated only if it is listed under "Repeated alarm codes"; codes under "Alarm codes seen once" are not repeated.
{denied}
{sections}"""


# what the answer node sees of the conversation: only the standalone question written by `condense`.
# With the whole history the LLM copied its own old (wrong) answer instead of reading the current data,
# and the chat memory keeps old answers across restarts (eval/RESULTS.md, section 21).
HISTORY_MESSAGES = "standalone question only"


# ids have a fixed number of digits; the LLM wrote "QTE-2026-012" for QTE-2026-0012 in every order summary, whatever
# the wording of the data (RESULTS.md section 52): a missing leading zero is put back in the code
DATED_ID = re.compile(r"\b(QTE|ORD)-(\d{4})-(\d{1,3})(?!\d)")
PLAIN_ID = re.compile(r"\b(ALM|TCK)-(\d{1,3})(?!\d)")
# end of a text that may still become an id: held back while streaming
ID_TAIL = re.compile(r"\b(?:Q|QT|QTE|O|OR|ORD|A|AL|ALM|T|TC|TCK)(?:-\d{0,4}(?:-\d{0,4})?)?$")


# a line of the data written as a source: "[Tickets still open (not Closed or Resolved): 1 - TCK-0032 ...]", seen in
# 7 answers of about 900 despite the rule "cite nothing else" (RESULTS.md section 74). Kept: manual pages ("p.83"),
# and short brackets of the manual tables ("[bar]", "[l]")
DATA_REF = re.compile(r" ?\[(?![^\]]*(?:\.pdf|manual|\bpp?\.\s*\d))[^\[\]\n]{13,400}\]")
# a bracket still open at the end of a text: held back while streaming, it may become a DATA_REF
OPEN_BRACKET = re.compile(r" ?(?:\[[^\]\n]{0,400})?$")  # with the space before it, removed together


# only ids ("[QTE-2025-0003 rev 3]", "[ALM-0124, ALM-0120]"): kept, in round brackets, they may be the only mention
ONLY_IDS = re.compile(r"(?:(?:QTE|ORD|ALM|TCK)-[\d-]+(?: rev \d+)?(?:, )?)+")


# a citation of the manual: "[17478_manual_EN.pdf p.194]", "[manual.pdf p.140, 141]"
CITATION = re.compile(r"( ?)\[([\w.-]*?\.pdf)\s+pp?\.\s*(\d+(?:\s*[,\-–]\s*(?:pp?\.\s*)?\d+)*)\]")


def fix_citations(text: str, citable: dict | None) -> str:
    """Only pages the LLM was given: "p.192" for the intervals of p.194 (3 answers of 422 with citations, RESULTS.md
    section 77). A printed page number becomes its PDF page; a page not given is removed, and the citation with it if
    nothing is left. citable: {"doc": file name, "pages": [PDF pages given], "offset": PDF minus printed page or None}."""
    def fix(m):
        if not citable:  # no manual page given at all: "[manual.pdf p.12]" in an answer from the machine data (section 78)
            return ""
        pages = []
        for n in map(int, re.findall(r"\d+", m[3])):
            if n in citable["pages"]:
                pages.append(n)
            elif citable["offset"] and n + citable["offset"] in citable["pages"]:
                pages.append(n + citable["offset"])
        pages = list(dict.fromkeys(pages))
        # the file name of this machine's manual: the LLM also copies the "manual.pdf" of the instructions
        return f"{m[1]}[{citable['doc']} p.{', '.join(map(str, pages))}]" if pages else ""
    return CITATION.sub(fix, text)


def fix_ids(text: str) -> str:
    text = DATA_REF.sub(lambda m: f" ({m[0].strip()[1:-1]})" if ONLY_IDS.fullmatch(m[0].strip()[1:-1]) else "", text)
    text = DATED_ID.sub(lambda m: f"{m.group(1)}-{m.group(2)}-{int(m.group(3)):04d}", text)
    return PLAIN_ID.sub(lambda m: f"{m.group(1)}-{int(m.group(2)):04d}", text)


class ChatState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    machine_id: str
    sources: list[dict]
    company_id: str
    visibility: str
    serial_number: str
    question: str
    routes: list[str]   # domains the question needs (router)
    allowed: list[str]  # ...that the user's visibility may see
    denied: list[str]   # ...that it may not: refused explicitly, their data never reaches the LLM
    section_titles: list[str]  # manual sections picked from the index (documentation only)
    search_query: str          # English search query written by the same call
    pages: list[int]           # manual pages picked from the page list
    period: tuple[str, str] | None  # days the question asks about (telemetry only)


class Route(BaseModel):
    domains: list[Literal["documentation", "telemetry", "commercial", "none"]]


def classify(llm, question: str) -> list[str]:
    """Domains a (standalone) question needs, most relevant first. Separate from the graph so app.eval_router can measure it."""
    route = llm.with_structured_output(Route).invoke([SystemMessage(ROUTER_PROMPT), HumanMessage(question)])
    domains = list(dict.fromkeys(route.domains))
    return [d for d in domains if d != "none"] or domains or ["documentation"]  # "none" only when alone


def build_graph(llm, checkpointer=None, pick_llm=None):
    pick_llm = pick_llm or llm  # tests pass one fake LLM for everything
    def condense(state: ChatState) -> dict:
        last = state["messages"][-1].content
        if len(state["messages"]) == 1:          # prima domanda della sessione: niente da risolvere
            return {"question": last}
        history = "\n".join(f"{'User' if m.type == 'human' else 'Assistant'}: {m.content}" for m in state["messages"][-6:])
        # "unchanged" and "keep the machine": after a quote answer naming the company, "the machine" became "the machine
        # Farmaceutica del Ebro S.L. (CMP-003)" and the manual was not found (RESULTS.md section 75)
        reply = llm.invoke([SystemMessage(CONDENSE_PROMPT), HumanMessage(history)])
        return {"question": reply.content.strip()}

    def router(state: ChatState) -> dict:
        # what the user typed too: `condense` may rewrite the question without the id
        if names_other_company(f"{state['messages'][-1].content}\n{state['question']}", state["company_id"]):
            # out of the chat memory: after a refused MCH-0001, "how many alarms has my machine?" became one about MCH-0001
            return {"routes": [], "allowed": [], "denied": ["company"], "sources": [],
                    "messages": [RemoveMessage(id=state["messages"][-1].id)]}
        routes = classify(llm, state["question"])
        # an alarm / ticket id is only in the telemetry data, a quote / order id only in the commercial data:
        # "come risolvo gli allarmi ALM-0124 e ALM-0126?" went to the manual alone, which has no ids (RESULTS.md section 75)
        for pattern, domain in ((r"\b(?:ALM|TCK)-\d", "telemetry"), (r"\b(?:QTE|ORD)-\d", "commercial")):
            if re.search(pattern, state["question"], re.I) and domain not in routes:
                routes = [d for d in routes if d != "none"] + [domain]
        allowed = [d for d in routes if d == "none" or can_access(state["visibility"], d)]
        denied = [d for d in routes if d not in allowed]
        return {"routes": routes, "allowed": allowed, "denied": denied, "sources": []}

    def sections(state: ChatState) -> dict:
        # its own node: main.py streams only the tokens of "answer", so the picked titles never reach the user
        # (inside "answer" they were shown before the reply). One LLM call more, only when the manual is used.
        # always written, also as None: the chat memory would keep the one of the previous question
        period = (telemetry.pick_period(pick_llm, state["question"], state["machine_id"])
                  if "telemetry" in state["allowed"] else None)
        if "documentation" not in state["allowed"]:
            return {"section_titles": [], "search_query": "", "pages": [], "period": period}
        query, titles = documentation.pick_titles(pick_llm, state["question"], state["serial_number"])
        pages = documentation.pick_pages(pick_llm, state["question"], state["serial_number"])
        return {"section_titles": titles, "search_query": query, "pages": pages, "period": period}

    def answer(state: ChatState) -> dict:
        # note: contexts built one after the other (SQL + one Chroma search, milliseconds); parallel nodes if it ever matters
        texts, docs = {}, []
        for domain in state["allowed"]:
            texts[domain], found = CONTEXTS[domain](state)
            docs += found
        refused = "".join(f"The user's profile ({state['visibility']}) cannot see {d} data: say so for that part, never guess it.\n"
                          for d in state["denied"])
        if len(texts) == 1 and not refused:
            prompt = next(iter(texts.values()))  # one source: exactly the prompt measured and tested so far
        else:
            sections = "\n\n".join(f"=== {d.upper()} ===\n{t}" for d, t in texts.items())
            prompt = ANSWER_PROMPT.format(denied=refused, sections=sections)
        # read last: "Che tempo fa domani a Torino?" got an English "the manual does not contain..." despite the
        # language rule at the top of the prompt (RESULTS.md section 37)
        lang = documentation.language(state["question"])
        if lang:
            prompt += f"\n\nThe user's question is in {lang}: write the whole answer in {lang}."
        # the pages that may be cited, also in the metadata of the streamed tokens (main.py fixes them while streaming)
        citable = ({"doc": docs[0].metadata["doc"], "pages": sorted({d.metadata["page"] for d in docs}),
                    "offset": documentation.page_offset(state["serial_number"])} if docs else None)
        reply = llm.invoke([SystemMessage(prompt), HumanMessage(state["question"])], config={"metadata": {"citable": citable}})
        reply = AIMessage(content=fix_citations(fix_ids(reply.content), citable), id=reply.id)  # the text kept in the chat memory
        return {"messages": [reply], "sources": documentation.cited_sources(docs, reply.content)}

    builder = (
        StateGraph(ChatState)
        .add_node("condense", condense)
        .add_node("router", router)
        .add_node("sections", sections)
        .add_node("answer", answer)
        .add_edge(START, "condense")
        .add_edge("condense", "router")
        .add_edge("sections", "answer")
        .add_edge("answer", END)
    )
    # nothing the user may see -> no answer, only the denied events
    builder.add_conditional_edges("router", lambda s: "sections" if s["allowed"] else END, ["sections", END])
    return builder.compile(checkpointer=checkpointer)
