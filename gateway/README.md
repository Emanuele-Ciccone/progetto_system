# gateway

Backend between frontend and orchestrator (FastAPI, port 8000). Run, tests and environment
variables: see the main README. No CORS: the browser reaches it only through the Vite `/api` proxy.

- `POST /api/login`: email from the `Users` table + test password, returns a `session_token`.
  `POST /api/logout` deletes it.
- Every other call identifies the user only from `Authorization: Bearer <session_token>`
  (the manual PDF also takes `?token=`, for the "Apri PDF" link opened in a new tab). Unknown token: 401.
- `GET /api/machines`: machines of the user's company.
- `GET /api/machines/{id}/manual`: PDF manual of that machine, 403 if it belongs to another company.
- `POST /api/chat`: checks the machine, then forwards the SSE stream of the orchestrator
  (`docs/API_CONTRACT.md`) and saves the conversation.
- `GET|DELETE /api/history/{session_id}`: saved messages of a session, with agents, sources and
  refusals kept apart from the answer text.
- `GET /api/qr/{machine_id}?base_url=...`: PNG QR code with `<base_url>/machines/<machine_id>`.
