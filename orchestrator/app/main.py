"""HTTP entrypoint. Contract: docs/API_CONTRACT.md."""
from collections.abc import AsyncIterable

from fastapi import FastAPI, HTTPException, Depends
from fastapi.sse import EventSourceResponse, ServerSentEvent
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel
from typing import Annotated

from app.access import get_machine, get_user
from app.config import get_llm, MEMORY_DB
from app.graph import build_graph

from contextlib import asynccontextmanager

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Open the chat memory at startup, close it at shutdown."""
    global graph
    async with AsyncSqliteSaver.from_conn_string(str(MEMORY_DB)) as saver:
        graph = build_graph(get_llm(), checkpointer=saver)
        yield


app = FastAPI(title="AROL orchestrator", lifespan=lifespan)
# replaced at startup by the SQLite one; tests (no startup) replace it with their own graph
graph = build_graph(get_llm(), checkpointer=InMemorySaver())


class ChatRequest(BaseModel):
    user_id: str
    session_id: str
    machine_id: str
    message: str


def event(type_: str, **data) -> ServerSentEvent:
    return ServerSentEvent(event=type_, data={"type": type_, **data})

def checked(req: ChatRequest) -> dict:
    user=get_user(req.user_id)
    machine=get_machine(req.machine_id)
    if user is None:
        raise HTTPException(404,"User not found")
    if machine is None:
        raise HTTPException(404,"Machine  not found")
    if user[0] != machine[0]:
        raise HTTPException(403,"User and machine belong to different companies")
    return {"req": req, "company_id": user[0], "visibility": user[1], "serial_number": machine[1]}

@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/chat", response_class=EventSourceResponse)
async def chat(check: Annotated[dict, Depends(checked)]) -> AsyncIterable[ServerSentEvent]:
    req=check["req"]
    config = {"configurable": {"thread_id": f"{req.user_id}:{req.session_id}:{req.machine_id}"}}
    inputs = {"messages": [HumanMessage(req.message)], "machine_id": req.machine_id, "company_id" : check["company_id"], "visibility": check["visibility"], "serial_number": check["serial_number"]}
    async for mode, chunk in graph.astream(inputs, config, stream_mode=["updates", "messages"]):
        if mode == "updates":
            for node, update in chunk.items():
                if node == "router":
                    # one event per domain: refused ones first, then the ones that will answer
                    for domain in update["denied"]:
                        yield event("denied", domain=domain, message=f"Your profile ({check["visibility"]}) cannot access {domain} data.")
                    for domain in update["allowed"]:
                        yield event("agent", name=domain)
                elif node == "answer":
                    for src in (update or {}).get("sources", []):
                        yield event("source", **src)
        else:
            token, meta = chunk
            # only the answer node talks to the user (condense and router stay silent)
            if meta.get("langgraph_node") == "answer" and token.content:
                yield event("token", text=token.content)
    yield event("done")