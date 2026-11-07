"""HTTP entrypoint. Contract: docs/API_CONTRACT.md."""
from collections.abc import AsyncIterable

from fastapi import FastAPI
from fastapi.sse import EventSourceResponse, ServerSentEvent
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel

from app.config import get_llm
from app.graph import AGENTS, build_graph

app = FastAPI(title="AROL orchestrator")
# NOTE: chat memory lost on restart; swap for SqliteSaver/PostgresSaver when needed
graph = build_graph(get_llm(), checkpointer=InMemorySaver())


class ChatRequest(BaseModel):
    session_id: str
    machine_id: str
    message: str


def event(type_: str, **data) -> ServerSentEvent:
    return ServerSentEvent(event=type_, data={"type": type_, **data})


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/chat", response_class=EventSourceResponse)
async def chat(req: ChatRequest) -> AsyncIterable[ServerSentEvent]:
    config = {"configurable": {"thread_id": req.session_id}}
    inputs = {"messages": [HumanMessage(req.message)], "machine_id": req.machine_id}
    async for mode, chunk in graph.astream(inputs, config, stream_mode=["updates", "messages"]):
        if mode == "updates":
            for node, update in chunk.items():
                if node == "router":
                    yield event("agent", name=update["route"])
                elif node in AGENTS:
                    for src in (update or {}).get("sources", []):
                        yield event("source", **src)
        else:
            token, meta = chunk
            if meta.get("langgraph_node") in AGENTS and token.content:
                yield event("token", text=token.content)
    yield event("done")
