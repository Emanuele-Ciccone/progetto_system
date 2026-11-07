# API contract: gateway <-> orchestrator

This file is the only coupling point between the two halves of the project.
Change it only by agreement, then update both sides.

## POST /chat  (orchestrator, default http://localhost:8001)

Request body (JSON):

```json
{ "session_id": "abc123", "machine_id": "EQ-001", "message": "How do I change the capping head?" }
```

- `session_id`: same value for the whole conversation; the orchestrator keeps chat memory per session.
- `machine_id`: from the QR code (`/machine/:id/manual`).

Response: `text/event-stream` (Server-Sent Events). Each event has `event: <type>` and a JSON `data:` line.

| event    | data                                              | when                              |
|----------|---------------------------------------------------|-----------------------------------|
| `agent`  | `{"type":"agent","name":"doc"}`                   | once, after routing. name: `doc`, `telemetry`, `business` |
| `token`  | `{"type":"token","text":"..."}`                   | many, answer text in pieces       |
| `source` | `{"type":"source","doc":"manual.pdf","page":12}`  | 0..n, only from `doc` agent; frontend can jump the PDF viewer to `page` |
| `done`   | `{"type":"done"}`                                 | last event                        |

Example:

```
event: agent
data: {"type":"agent","name":"doc"}

event: token
data: {"type":"token","text":"Loosen the"}

event: source
data: {"type":"source","doc":"equatorque_manual.pdf","page":42}

event: done
data: {"type":"done"}
```

Quick test:

```
curl -N -X POST localhost:8001/chat -H 'content-type: application/json' \
  -d '{"session_id":"t1","machine_id":"EQ-001","message":"current torque status?"}'
```

## GET /health

`{"status":"ok"}`
