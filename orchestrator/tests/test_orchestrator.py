import json

from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver

import app.main
from app.graph import build_graph, parse_route


def test_parse_route():
    assert parse_route("Telemetry") == "telemetry"
    assert parse_route("business, not doc") == "business"
    assert parse_route("<think>doc? business?</think>telemetry") == "telemetry"
    assert parse_route("???") == "doc"


def test_session_memory():
    graph = build_graph(FakeListChatModel(responses=["business"]), checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "s1"}}
    graph.invoke({"messages": [HumanMessage("last order?")], "machine_id": "EQ-001"}, cfg)
    out = graph.invoke({"messages": [HumanMessage("and the contract?")], "machine_id": "EQ-001"}, cfg)
    assert out["route"] == "business"
    assert len(out["messages"]) == 4  # 2 questions + 2 answers kept across calls


def test_chat_sse_contract(monkeypatch):
    # router answers "telemetry", then telemetry agent answers "All good"
    fake = FakeListChatModel(responses=["telemetry", "All good"])
    monkeypatch.setattr(app.main, "graph", build_graph(fake, checkpointer=InMemorySaver()))
    body = {"session_id": "t", "machine_id": "EQ-001", "message": "status?"}
    with TestClient(app.main.app).stream("POST", "/chat", json=body) as r:
        data = [json.loads(line[5:]) for line in r.iter_lines() if line.startswith("data:")]
    assert data[0] == {"type": "agent", "name": "telemetry"}
    assert "".join(d["text"] for d in data if d["type"] == "token") == "All good"
    assert data[-1] == {"type": "done"}
