# gateway (owner: partner A)

Backend between frontend and orchestrator.

To do:
- user sessions (generate `session_id`), chat history
- proxy `POST /api/chat` -> orchestrator `POST /chat`, forwarding the SSE stream unchanged
- QR code generation for `/machine/:id/manual`
- serve the PDF manuals

Contract: `../docs/API_CONTRACT.md`.
