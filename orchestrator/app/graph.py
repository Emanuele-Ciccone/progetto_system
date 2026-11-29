from typing import Annotated, Literal

from langchain_core.messages import AnyMessage, SystemMessage, HumanMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from typing_extensions import TypedDict
from app.access import can_access
from app.agents import commercial, documentation, telemetry
from pydantic import BaseModel

# each domain prepares its part of the prompt: (text with its rules and data, chunks that may become sources)
CONTEXTS = {"documentation": documentation.context, "telemetry": telemetry.context, "commercial": commercial.context}

ROUTER_PROMPT = """You route requests from an operator of an AROL capping machine to the data sources needed to answer.
Data sources:
documentation - how-to, procedures, safety, maintenance steps and intervals, settings, alarm meanings and remedies, spare parts ordering procedure: anything in the machine's user manual
telemetry     - current status, production, temperature, energy, uptime, alarm history and open alarms, maintenance tickets and work done
commercial    - quotes, revisions, discounts, orders, shipment, order delivery, prices
Choose ALL sources the answer needs. Most questions need only one; choose two only when the question
asks for information that lives in two different sources."""

CONDENSE_PROMPT = """Rewrite the LAST user message as a standalone question that can be understood without the conversation.
Replace words like "it", "that", "this alarm" with what they refer to. Keep alarm codes (e.g. AL062) and the user's language.
Reply with the question only. Do NOT answer it."""

ANSWER_PROMPT = """You answer an operator of an AROL capping machine. The question needs the data sources below.
Combine them into ONE answer in the user's language, following the rules written in each section.
When the telemetry lists alarm codes and the documentation section describes them, explain each recurring alarm with its cause and remedy from the manual, citing the page.
{denied}
{sections}"""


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


class Route(BaseModel):
    domains: list[Literal["documentation", "telemetry", "commercial"]]


def classify(llm, question: str) -> list[str]:
    """Domains a (standalone) question needs, most relevant first. Separate from the graph so app.eval_router can measure it."""
    route = llm.with_structured_output(Route).invoke([SystemMessage(ROUTER_PROMPT), HumanMessage(question)])
    return list(dict.fromkeys(route.domains)) or ["documentation"]


def build_graph(llm, checkpointer=None):
    def condense(state: ChatState) -> dict:
        last = state["messages"][-1].content
        if len(state["messages"]) == 1:          # prima domanda della sessione: niente da risolvere
            return {"question": last}
        history = "\n".join(f"{'User' if m.type == 'human' else 'Assistant'}: {m.content}" for m in state["messages"][-6:])
        reply = llm.invoke([SystemMessage(CONDENSE_PROMPT), HumanMessage(history)])
        return {"question": reply.content.strip()}

    def router(state: ChatState) -> dict:
        routes = classify(llm, state["question"])
        allowed = [d for d in routes if can_access(state["visibility"], d)]
        denied = [d for d in routes if d not in allowed]
        return {"routes": routes, "allowed": allowed, "denied": denied, "sources": []}

    def answer(state: ChatState) -> dict:
        # ponytail: contexts built one after the other (SQL + one Chroma search, milliseconds); parallel nodes if it ever matters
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
        reply = llm.invoke([SystemMessage(prompt), *state["messages"]])
        return {"messages": [reply], "sources": documentation.cited_sources(docs, reply.content)}

    builder = (
        StateGraph(ChatState)
        .add_node("condense", condense)
        .add_node("router", router)
        .add_node("answer", answer)
        .add_edge(START, "condense")
        .add_edge("condense", "router")
        .add_edge("answer", END)
    )
    # nothing the user may see -> no answer, only the denied events
    builder.add_conditional_edges("router", lambda s: "answer" if s["allowed"] else END, ["answer", END])
    return builder.compile(checkpointer=checkpointer)
