# AROL multi-agent assistant (SDP project Q2)

Operator scans the QR code on the machine -> opens the user manual + an AI chatbot.
The chatbot routes each question to a specialized agent:

- doc       : RAG over the PDF manuals (answers with page citations)
- telemetry : machine health from IoT data
- business  : orders, quotes, contracts from the corporate DB (not connected yet)

## Layout

    frontend/      React UI (QR route, PDF viewer, chat)      owner: A
    gateway/       sessions, proxy to orchestrator, QR, PDFs  owner: A
    orchestrator/  LangGraph router + agents, SSE API         owner: B
    data/manuals/  PDF manuals to index (not generated)
    data/telemetry synthetic telemetry CSV (generated)
    docs/API_CONTRACT.md   the interface between the two halves

## Orchestrator: run

Requirements: uv (https://docs.astral.sh/uv/), Ollama with the models:

    ollama pull qwen3.5:9b
    ollama pull nomic-embed-text

Then:

    cd orchestrator
    cp .env.example .env              # pick LLM / embedding model
    uv sync
    uv run python -m app.gen_telemetry  # synthetic telemetry
    uv run python -m app.ingest         # index data/manuals/*.pdf
    uv run --env-file .env fastapi dev --port 8001

Try it:

    curl -N -X POST localhost:8001/chat -H 'content-type: application/json' \
      -d '{"session_id":"t1","machine_id":"EQ-002","message":"torque status?"}'

Tests (no LLM needed, use a fake model):

    uv run pytest

## Data formats

- data/manuals/*.pdf : any PDF; chunks keep {doc: file name, page: 1-based}.
- data/telemetry/telemetry.csv :
  timestamp,machine_id,head,torque_nm,angle_deg,speed_cpm,alarm
  (alarm empty = none). Machines EQ-001 (healthy) and EQ-002 (torque drift).
