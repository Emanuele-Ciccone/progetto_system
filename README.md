# AROL multi-agent assistant (SDP project Q2)

Operator scans the QR code on the machine -> opens the machine page (manual + chatbot).
The chatbot answers using specialized agents over heterogeneous sources:

- documentation : RAG over the machine-specific PDF manuals (answers with page citations)
- telemetry     : telemetry snapshots, alarms, maintenance tickets
- commercial    : quotes, revisions, orders

Every request is scoped to the user's company and visibility (full / technician / commercial).
Rules and API: docs/API_CONTRACT.md.

## Layout

    frontend/        React UI (QR route, PDF viewer, chat)
    gateway/         sessions, users, proxy, QR, manuals
    orchestrator/    agents, routing, access control, SSE API
    scripts/         shared tools (DB build)
    docs/            documentation, API contract, plots
    data/            generated files (DB, vector index), not committed
    Project-Q2-DataBase/   AROL dataset, not committed

## Setup (both)

1. Copy the AROL dataset folder to `Project-Q2-DataBase/` in the repo root.
   It must contain `AROL_Q2_synthetic_fleet_dataset.xlsx` and `manuals/`.
   Never commit it (already in .gitignore).

2. Build the shared SQLite DB `data/arol.db`:

       uv run scripts/build_db.py

   or, without uv:

       pip install pandas openpyxl
       python scripts/build_db.py

   Rebuild it whenever the dataset changes.

## Dataset format

Input (`Project-Q2-DataBase/`, from the course):

- `AROL_Q2_synthetic_fleet_dataset.xlsx`: one sheet per domain: Companies, Users,
  MachineModels, Machines, TelemetrySnapshots, Alarms, MaintenanceTickets, Quotes,
  QuoteRevisions, QuoteLines, Orders, OrderLines.
- `manuals/<serialNumber>_manual_EN.pdf`: one manual per machine, named after
  `Machines.serialNumber`.

`scripts/build_db.py` turns the workbook into `data/arol.db` (SQLite): one table per sheet with the
same table and column names, dates as ISO text, empty cells as NULL.
Columns, keys, relationships and edge cases of every table: `data/DATA_DICTIONARY.md`.
Access rules (company, visibility) and the chat API: `docs/API_CONTRACT.md`.

## Orchestrator: run

Without `app.summarize` the chatbot works but finds fewer pages of the manuals.

Requirements: uv (https://docs.astral.sh/uv/), Ollama with the models:

    ollama pull gemma4:12b
    ollama pull qwen3-embedding:0.6b

Then:

    cd orchestrator
    cp .env.example .env
    uv sync
    uv run --env-file .env python -m app.ingest    # once: index the PDF manuals (a few minutes)
    uv run --env-file .env python -m app.summarize # once, after ingest: what every page answers (about 20 minutes)
    uv run --env-file .env fastapi dev --port 8001

Tests:

    uv run pytest

## Orchestrator: evaluation

Needs the orchestrator set up as above (index, page summaries, Ollama running). Stop the servers
first: the evaluation uses the same Ollama models, and its timings are not reliable while the chat
is in use. Each script calls the real models, without the gateway. Run from `orchestrator/`:

    uv run --env-file .env python -m app.eval_answers <name>                  # 50 questions, eval/answers.json
    uv run --env-file .env python -m app.eval_answers <name> regression.json  # 65 questions answered wrong in the past
    uv run --env-file .env python -m app.eval_router <name>                   # 35 questions: domains chosen by the router
    uv run --env-file .env python -m app.eval_retrieval <name> [k]            # 33 questions: manual pages found
    uv run --env-file .env python -m app.eval_stale_history <name>            # follow-up questions and chat memory
    PYTHONPATH=. uv run python eval/find_pages.py <serial> <word> [<word> ...]  # candidate pages for a new retrieval question

`<name>` labels the run. `eval_answers` can repeat every question: add the number of repeats
after the file name. To try another model: `LLM_MODEL=ollama:<model> uv run --env-file .env python -m app.eval_answers <name>`.

What `eval_answers` checks for every question: HTTP status, agents used, refusals (`denied`), the
expected facts in the answer (each group is satisfied by any of its alternatives), the cited manual
pages, forbidden text, the language of the answer, time to the first word and total time. A question
in the JSON files has `user`, `machine`, `q` and, when checked, `domains`, `denied`, `facts`, `pages`,
`must_not`.

Results are saved in `eval/runs/<date>_<kind>-<name>.json` with the settings used. That folder is not
committed: the answers contain text taken from the AROL manuals.

The automatic check only searches for the expected words. A right answer written with other words can
fail it, and a wrong one can pass it: read the answers too, the run file keeps each of them in full.

## Gateway: run

Needs `data/arol.db` (see Setup) and the orchestrator on port 8001.

    cd gateway
    uv run --with-requirements requirements.txt uvicorn main:app --reload --port 8000

Chat history and login sessions are kept in `gateway/gateway.db` (created on start, not committed).

Tests (login, company and history checks; need `data/arol.db`):

    uv run --with-requirements requirements.txt --with pytest pytest

## Frontend: run

Requirements: Node.js 20+.

    cd frontend
    npm install
    npm run dev        # http://localhost:5173

Vite forwards `/api` to the gateway on `127.0.0.1:8000`, so the browser only talks to port 5173.

Checks:

    npm run lint
    npm run build
    npm test

Login: every user in the `Users` table, password `arol2026`.
The login page has quick buttons for some test accounts (full, technician, commercial,
company without machines).

## Execution parameters

Ports: orchestrator 8001, gateway 8000, frontend 5173 (Vite, forwards `/api` to 8000).
Ollama must be running on its default address (`http://localhost:11434`).

Orchestrator (`orchestrator/.env`, template in `orchestrator/.env.example`):

| variable       | default                      | meaning                                          |
|----------------|------------------------------|--------------------------------------------------|
| `LLM_MODEL`    | `ollama:gemma4:12b`          | model that routes and writes the answers         |
| `PICK_MODEL`   | same as `LLM_MODEL`          | model that picks the manual sections             |
| `EMBED_MODEL`  | `ollama:qwen3-embedding:0.6b`| embedding model for the manual index             |
| `LLM_NUM_CTX`, `PICK_NUM_CTX`, `EMBED_NUM_CTX` | `16384`, `6144`, `2048` | context size reserved by Ollama |
| `DATA_DIR`     | `data/`                      | DB, vector index, summaries                      |
| `DATASET_DIR`  | `Project-Q2-DataBase/`       | AROL workbook and manuals                        |

Gateway (environment variables, all optional):

| variable                | default                  | meaning                                     |
|-------------------------|--------------------------|---------------------------------------------|
| `ORCHESTRATOR_URL`      | `http://localhost:8001`  | where `/api/chat` is forwarded              |
| `FRONTEND_BASE_URL`     | `http://localhost:5173`  | QR code address when the page sends none    |
| `GATEWAY_TEST_PASSWORD` | `arol2026`               | the one password accepted at login          |
| `GATEWAY_DB_PATH`       | `gateway/gateway.db`     | login sessions and chat history             |

Frontend: no variables. To move the gateway, change the `/api` proxy target in
`frontend/vite.config.ts`.

## Demo from a phone

For the demo use the production build instead of the dev server (fewer, smaller files; more
reliable on phones):

    cd frontend
    npm run demo       # build + preview on port 5173, /api still forwarded to the gateway

1. Phone and computer on the same Wi-Fi. University networks such as eduroam block connections
   between devices: there, connect the computer to the phone's personal hotspot.
2. On the computer open the site with its network address, e.g. `http://192.168.1.3:5173`
   (`ipconfig getifaddr en0` on macOS), not `localhost`: the machine QR code uses the address
   the page was opened from.
3. Open "QR Macchina" and scan it with the phone camera app, then log in on the phone.

The in-app QR scanner needs the camera, which browsers only allow on HTTPS (or `localhost`):
over plain HTTP from the phone use the camera app instead.
