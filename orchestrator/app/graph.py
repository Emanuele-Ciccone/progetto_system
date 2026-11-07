import re
from functools import partial
from typing import Annotated

from langchain_core.messages import AnyMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from typing_extensions import TypedDict

from app.agents import business, doc, telemetry

AGENTS = {"doc": doc.run, "telemetry": telemetry.run, "business": business.run}

ROUTER_PROMPT = """You route requests from an operator of an AROL capping machine.
Reply with exactly ONE word:
doc       - how-to, procedures, maintenance, settings, anything in the user manual
telemetry - current machine status, alarms, torque, speed, live or recent data
business  - orders, quotes, contracts, invoices, spare parts purchases"""


class ChatState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    machine_id: str
    route: str
    sources: list[dict]


def parse_route(text: str) -> str:
    """First agent name mentioned in the LLM reply; 'doc' if none (manual is the safest default)."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).lower()
    found = [(text.find(name), name) for name in AGENTS if name in text]
    return min(found)[1] if found else "doc"


def build_graph(llm, checkpointer=None):
    def router(state: ChatState) -> dict:
        reply = llm.invoke([SystemMessage(ROUTER_PROMPT), state["messages"][-1]])
        return {"route": parse_route(reply.content), "sources": []}

    builder = StateGraph(ChatState).add_node("router", router).add_edge(START, "router")
    builder.add_conditional_edges("router", lambda s: s["route"], list(AGENTS))
    for name, run in AGENTS.items():
        builder.add_node(name, partial(run, llm=llm)).add_edge(name, END)
    return builder.compile(checkpointer=checkpointer)
