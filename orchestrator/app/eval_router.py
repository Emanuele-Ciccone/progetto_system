"""Measure the router on eval/routing.json and save the run to eval/runs/.

Run from orchestrator/:  uv run --env-file .env python -m app.eval_router <name>
A question is exact when the set of chosen domains equals the expected set: a missing domain leaves the
answer incomplete, an extra one adds context the answer does not need.
"""
import json
import os
import sys
import time
from datetime import date
from pathlib import Path

from app.config import get_llm
from app.graph import ROUTER_PROMPT, classify

EVAL = Path(__file__).resolve().parents[1] / "eval"


def main() -> None:
    name = sys.argv[1]
    questions = json.load(open(EVAL / "routing.json"))
    llm = get_llm()

    results = []
    for x in questions:
        t0 = time.time()
        chosen = classify(llm, x["q"])
        seconds = round(time.time() - t0, 2)
        expected = set(x["domains"])
        results.append({**x, "chosen": chosen, "exact": set(chosen) == expected,
                        "missing": sorted(expected - set(chosen)), "extra": sorted(set(chosen) - expected),
                        "seconds": seconds})
        if set(chosen) != expected:
            print("--", chosen, x["domains"], x["q"])

    single = [r for r in results if len(r["domains"]) == 1]
    multi = [r for r in results if len(r["domains"]) > 1]
    metrics = {
        "questions": len(results),
        "exact": sum(r["exact"] for r in results),
        "exact_single": f"{sum(r['exact'] for r in single)}/{len(single)}",
        "exact_multi": f"{sum(r['exact'] for r in multi)}/{len(multi)}",
        "with_missing_domain": sum(bool(r["missing"]) for r in results),
        "with_extra_domain": sum(bool(r["extra"]) for r in results),
        "avg_seconds": round(sum(r["seconds"] for r in results) / len(results), 2),
    }
    print(metrics)
    run = {
        "date": date.today().isoformat(),
        "name": name,
        "settings": {"llm_model": os.getenv("LLM_MODEL", "ollama:gemma4:12b"), "router_prompt": ROUTER_PROMPT},
        "metrics": metrics,
        "results": results,
    }
    out = EVAL / "runs" / f"{run['date']}_router-{name}.json"
    json.dump(run, open(out, "w"), ensure_ascii=False, indent=1)
    print("saved", out)


if __name__ == "__main__":
    main()
