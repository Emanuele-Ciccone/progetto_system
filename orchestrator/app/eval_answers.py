"""End-to-end evaluation: ask every question of eval/answers.json to the real /chat and score the answers.

Run from orchestrator/:  uv run --env-file .env python -m app.eval_answers <name>
Other LLM:               LLM_MODEL=ollama:qwen3.5:9b uv run --env-file .env python -m app.eval_answers qwen3.5-9b

Per question it checks: HTTP status, routing (agent events), refusals (denied events), expected facts in the
answer (each group satisfied by any of its alternatives, case-insensitive), cited pages, forbidden text,
time to first token and total time. Uses the in-memory chat memory, never data/memory.db.
"""
import json
import os
import statistics
import sys
import time
import uuid
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

import app.main
from app.config import EMBED_MODEL
from app.ingest import CHUNK_OVERLAP, CHUNK_SIZE

EVAL = Path(__file__).resolve().parents[1] / "eval"


def ask(client, case):
    """POST /chat, return (status, events, seconds to first token, total seconds)."""
    body = {"session_id": f"eval-{uuid.uuid4().hex[:8]}", "user_id": case["user"], "machine_id": case["machine"], "message": case["q"]}
    t0, first = time.time(), None
    with client.stream("POST", "/chat", json=body) as r:
        if r.status_code != 200:
            return r.status_code, [], None, round(time.time() - t0, 2)
        events = []
        for line in r.iter_lines():
            if line.startswith("data:"):
                e = json.loads(line[5:])
                if e["type"] == "token" and first is None:
                    first = round(time.time() - t0, 2)
                events.append(e)
    return 200, events, first, round(time.time() - t0, 2)


def score(case, status, events):
    text = "".join(e["text"] for e in events if e["type"] == "token")
    agents = [e["name"] for e in events if e["type"] == "agent"]
    denied = [e["domain"] for e in events if e["type"] == "denied"]
    pages = [e["page"] for e in events if e["type"] == "source"]
    low = text.lower()
    found = [any(alt.lower() in low for alt in group) for group in case["facts"]]
    if case.get("no_sources"):
        pages_ok = pages == []
    elif case["pages"]:
        pages_ok = any(p in pages for p in case["pages"])
    else:
        pages_ok = None  # nothing to check
    status_ok = status == case.get("status", 200)
    r = {
        "status": status, "agents": agents, "denied": denied, "pages_found": pages, "answer": text,
        "status_ok": status_ok,
        "route_ok": status != 200 or set(agents) == set(case["domains"]),
        "deny_ok": status != 200 or set(denied) == set(case["denied"]),
        "facts_found": f"{sum(found)}/{len(found)}",
        "facts_ok": all(found),
        "pages_ok": pages_ok,
        "must_not_found": [m for m in case["must_not"] if m.lower() in low],
    }
    # what the user sees: right status, refusals, facts, sources, nothing forbidden (an extra routed domain is invisible)
    r["answer_ok"] = (r["status_ok"] and r["deny_ok"] and r["facts_ok"]
                      and r["pages_ok"] is not False and not r["must_not_found"])
    r["correct"] = r["answer_ok"] and r["route_ok"]
    return r


def main() -> None:
    name = sys.argv[1]
    cases = json.load(open(EVAL / "answers.json"))
    client = TestClient(app.main.app)  # no lifespan: the module's in-memory graph with the real LLM
    results = []
    for case in cases:
        status, events, first, total = ask(client, case)
        r = {"id": case["id"], "q": case["q"], **score(case, status, events), "first_token_s": first, "total_s": total}
        results.append(r)
        flag = "OK" if r["correct"] else "--"
        print(f"{flag} {case['id']:32} route={r['route_ok']!s:5} deny={r['deny_ok']!s:5} facts={r['facts_found']} "
              f"pages={r['pages_ok']!s:5} must_not={r['must_not_found']} {total}s", flush=True)

    def rate(rows, key):
        rows = [x for x in rows if x[key] is not None]
        return f"{sum(bool(x[key]) for x in rows)}/{len(rows)}"

    answered = [x for x in results if x["status"] == 200]
    refusals = [x for x, c in zip(results, cases) if c["denied"] or c.get("status")]
    with_facts = [x for x, c in zip(results, cases) if c["facts"]]
    timed = [x["first_token_s"] for x in answered if x["first_token_s"] is not None]
    metrics = {
        "questions": len(results),
        "correct": rate(results, "correct"),
        "answer_ok": rate(results, "answer_ok"),
        "routing": rate(answered, "route_ok"),
        "refusals": rate(refusals, "correct"),
        "facts": rate(with_facts, "facts_ok"),
        "citations": rate(results, "pages_ok"),
        "must_not_violations": sum(bool(x["must_not_found"]) for x in results),
        "median_first_token_s": round(statistics.median(timed), 2) if timed else None,
        "median_total_s": round(statistics.median(x["total_s"] for x in answered), 2),
        "mean_total_s": round(statistics.mean(x["total_s"] for x in answered), 2),
    }
    print(metrics)
    run = {
        "date": date.today().isoformat(),
        "name": name,
        "settings": {
            "llm_model": os.getenv("LLM_MODEL", "ollama:gemma4:12b"),
            "embed_model": EMBED_MODEL, "k": 4, "chunk_size": CHUNK_SIZE, "chunk_overlap": CHUNK_OVERLAP,
        },
        "metrics": metrics,
        "results": results,
    }
    out = EVAL / "runs" / f"{run['date']}_answers-{name}.json"
    json.dump(run, open(out, "w"), ensure_ascii=False, indent=1)
    print("saved", out)


if __name__ == "__main__":
    main()
