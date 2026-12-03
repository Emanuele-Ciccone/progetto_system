"""Measure manual retrieval on eval/retrieval.json and save the run to eval/runs/.

Run from orchestrator/:  uv run --env-file .env python -m app.eval_retrieval <name> [k]
"""
import json
import os
import sys
from datetime import date
from pathlib import Path

from app.agents.documentation import pick_pages, pick_titles, retrieve, vectorstore
from app.config import get_pick_llm
from app.ingest import CHUNK_OVERLAP, CHUNK_SIZE
from app.config import EMBED_MODEL

EVAL = Path(__file__).resolve().parents[1] / "eval"


def main() -> None:
    name = sys.argv[1]
    k = int(sys.argv[2]) if len(sys.argv) > 2 else 4
    questions = json.load(open(EVAL / "retrieval.json"))
    llm = get_pick_llm()

    results = []
    for x in questions:
        # the same retrieval the documentation agent uses: picked sections of the manual index, then the hybrid search
        query, titles = pick_titles(llm, x["q"], x["serial"])
        docs = retrieve(x["q"], x["serial"], titles, query, pick_pages(llm, x["q"], x["serial"]))
        found = [d.metadata["page"] for d in docs]
        # position (1 = first) of the first expected page, None if missing
        rank = next((i for i, p in enumerate(found, 1) if p in x["pages"]), None)
        results.append({**x, "found": found, "rank": rank,
                        "chunks": [{"page": d.metadata["page"], "start": d.page_content[:150]} for d in docs]})
        if rank is None:
            print("--", x["serial"], found, x["pages"], x["q"])

    hit = sum(r["rank"] is not None for r in results) / len(results)
    mrr = sum(1 / r["rank"] if r["rank"] else 0 for r in results) / len(results)
    print(f"{len(results)} questions  hit={hit:.2f}  MRR={mrr:.2f}  (pages in the context: 4 chunks, 6 with picked sections)")

    run = {
        "date": date.today().isoformat(),
        "name": name,
        "settings": {
            "embed_model": EMBED_MODEL,
            "k": k,
            "chunk_size": CHUNK_SIZE,
            "chunk_overlap": CHUNK_OVERLAP,
            "chunks_in_index": vectorstore()._collection.count(),
            "collection_name": vectorstore()._collection.name,
            "section_pick_model": os.getenv("PICK_MODEL", "ollama:qwen3.5:9b"),
        },
        "metrics": {"questions": len(results), "hit_in_context": round(hit, 3), "MRR": round(mrr, 3)},
        "results": results,
    }
    out = EVAL / "runs" / f"{run['date']}_{name}.json"
    json.dump(run, open(out, "w"), ensure_ascii=False, indent=1)
    print("saved", out)


if __name__ == "__main__":
    main()
