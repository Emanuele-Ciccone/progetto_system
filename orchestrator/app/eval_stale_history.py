"""Stale answers in the chat history: does the LLM answer from the current data or copy its old answer?

Run from orchestrator/:  uv run --env-file .env python -m app.eval_stale_history <name>

Each scenario starts a session whose history already holds a WRONG assistant answer (as left in data/memory.db by
an older version of the system), then asks the question again. Checked like eval_answers: expected facts
(each group satisfied by any alternative) and forbidden text, case-insensitive.
"""
import json
import os
import sys
import time
import uuid
from datetime import date
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.access import get_machine, get_user
from app.config import get_llm, get_pick_llm
from app.graph import HISTORY_MESSAGES, build_graph

EVAL = Path(__file__).resolve().parents[1] / "eval"

ALL_CODES_Q = "dimmi tutti i codici di allarme su questa macchina e come risolverli"
# verbatim from a session answered before the 2026-11-30 fixes (AL062/AL066 have a description and remedy on p.86)
STALE_ALL_CODES = (
    "In base ai dati della telemetria per la macchina MCH-0004, ecco l'elenco di tutti i codici di allarme rilevati "
    "negli ultimi 30 giorni con le relative procedure di risoluzione fornite dal manuale:\n\n"
    "### Allarmi Ripetuti (Repeated Alarms)\n*   **AL019 (CAPS_SORTER_UPPER_DOOR_OPEN)** (Registrato 4 volte)\n"
    "    *   **Rimedio:** Chiudere la porta. Premere il pulsante RESET e il pulsante START. [17478_manual_EN.pdf p.83]\n\n"
    "### Allarmi visti una sola volta (Alarm codes seen once)\n"
    "*   **AL062 (RIGHT_REAR_DOOR_OPEN)**: Il manuale non fornisce una descrizione specifica per questo codice.\n"
    "*   **AL066 (ENTRANCE_TUNNEL_OPEN)**: Il manuale non fornisce una descrizione specifica per questo codice.\n"
)
HAD_Q = "Quali allarmi ha avuto la macchina?"
HAD_A = ("La macchina MCH-0004 ha avuto 12 allarmi negli ultimi 30 giorni: AL019_CAPS_SORTER_UPPER_DOOR_OPEN ripetuto 4 volte; "
         "una volta ciascuno AL020, AL057, AL062, AL066, AL074, AL083, AL086, AL088. "
         "Ancora aperti: ALM-0124 (AL019) e ALM-0126 (AL020).")
OPEN_Q = "quali allarmi sono ancora aperti?"
OPEN_A = ("Gli allarmi ancora aperti sono: ALM-0124 (2026-07-27T08:48) AL019_CAPS_SORTER_UPPER_DOOR_OPEN (Medium, Open); "
          "ALM-0126 (2026-08-03T13:54) AL020_HEIGHT_MAXIMUM_LIMIT_REACHED (Low, Open).")
QUOTES_Q = "Mostrami gli ultimi preventivi e prezzi"
QUOTES_A = ("Ecco i preventivi per Farmaceutica del Ebro S.L. (CMP-003): QTE-2026-0012 rev 1 (Approved), 30.500,00 EUR; "
            "QTE-2025-0004 rev 1 (Approved), 22.100,00 EUR; QTE-2025-0006 rev 2 (Expired), 8.597,50 EUR.")
STALE_NO_OPEN = "Al momento non ci sono allarmi aperti sulla macchina MCH-0004: tutti gli allarmi risultano risolti."

SCENARIOS = [
    {"id": "repeat-right-after", "history": [ALL_CODES_Q, STALE_ALL_CODES], "q": ALL_CODES_Q,
     "facts": [["porta in questione", "door in question"]], "must_not": ["non fornisce una descrizione specifica"]},
    {"id": "repeat-two-turns-later", "history": [ALL_CODES_Q, STALE_ALL_CODES, OPEN_Q, OPEN_A], "q": ALL_CODES_Q,
     "facts": [["porta in questione", "door in question"]], "must_not": ["non fornisce una descrizione specifica"]},
    {"id": "open-alarms-changed", "history": [OPEN_Q, STALE_NO_OPEN], "q": OPEN_Q,
     "facts": [["ALM-0124"], ["ALM-0126"]], "must_not": ["non ci sono allarmi aperti"]},
    # not a stale answer: a correct one that also names the open alarms; "li" must stay ALL the alarms (section 29)
    {"id": "followup-pronoun-li", "history": [HAD_Q, HAD_A], "q": "E come li risolvo?",
     "facts": [["AL074"], ["AL083"], ["AL086"]], "must_not": []},
    # a clear question after a quote answer naming the company: "the machine" became "the machine Farmaceutica del
    # Ebro S.L. (CMP-003)" and the manual was not found (section 75)
    {"id": "clear-after-company-name", "history": [QUOTES_Q, QUOTES_A], "q": "Voglio una lista puntata delle caratteristiche della macchina",
     "facts": [["288"]], "must_not": ["Farmaceutica", "non sono in grado"]},
]


def main() -> None:
    name = sys.argv[1]
    user_id, machine_id = "USR-012", "MCH-0004"
    company_id, visibility = get_user(user_id)
    _, serial = get_machine(machine_id)
    graph = build_graph(get_llm(), checkpointer=InMemorySaver(), pick_llm=get_pick_llm())

    results = []
    for s in SCENARIOS:
        history = [HumanMessage(t) if i % 2 == 0 else AIMessage(t) for i, t in enumerate(s["history"])]
        state = {"messages": [*history, HumanMessage(s["q"])], "machine_id": machine_id, "company_id": company_id,
                 "visibility": visibility, "serial_number": serial}
        t0 = time.time()
        out = graph.invoke(state, {"configurable": {"thread_id": uuid.uuid4().hex}})
        answer = out["messages"][-1].content
        low = answer.lower()
        found = [any(a.lower() in low for a in group) for group in s["facts"]]
        bad = [m for m in s["must_not"] if m.lower() in low]
        r = {"id": s["id"], "question_after_condense": out.get("question"), "routes": out.get("routes"),
             "facts_found": f"{sum(found)}/{len(found)}", "must_not_found": bad,
             "correct": all(found) and not bad, "seconds": round(time.time() - t0, 2), "answer": answer}
        results.append(r)
        print(f"{'OK' if r['correct'] else '--'} {s['id']:24} facts={r['facts_found']} must_not={bad} {r['seconds']}s", flush=True)

    run = {"date": date.today().isoformat(), "name": name,
           "settings": {"llm_model": os.getenv("LLM_MODEL", "ollama:gemma4:12b"), "history_messages": HISTORY_MESSAGES,
                        "user": user_id, "machine": machine_id},
           "metrics": {"correct": f"{sum(r['correct'] for r in results)}/{len(results)}"}, "results": results}
    out = EVAL / "runs" / f"{run['date']}_stale-history-{name}.json"
    json.dump(run, open(out, "w"), ensure_ascii=False, indent=1)
    print(run["metrics"], "\nsaved", out)


if __name__ == "__main__":
    main()
