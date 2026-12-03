# AROL multi-agent assistant (SDP project Q2)

Operator scans the QR code on the machine -> opens the machine page (manual + chatbot).
The chatbot answers using specialized agents over heterogeneous sources:

- documentation : RAG over the machine-specific PDF manuals (answers with page citations)
- telemetry     : telemetry snapshots, alarms, maintenance tickets
- commercial    : quotes, revisions, orders

Every request is scoped to the user's company and visibility (full / technician / commercial).
Rules and API: docs/API_CONTRACT.md.

## Layout

    frontend/        React UI (QR route, PDF viewer, chat)        owner: A
    gateway/         sessions, users, proxy, QR, manuals          owner: A
    orchestrator/    agents, routing, access control, SSE API     owner: B
    scripts/         shared tools (DB build)
    docs/            API contract and shared conventions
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
