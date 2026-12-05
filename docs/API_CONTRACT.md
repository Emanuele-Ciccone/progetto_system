# API contract and shared conventions

This file is the only coupling point between the two halves of the project
(frontend + gateway / orchestrator). Change it only by agreement, then update both sides.

---

## 1. Shared conventions

### Data
- Dataset: `Project-Q2-DataBase/` in the repo root (gitignored, AROL material, course use only).
- Shared DB: `data/arol.db` (SQLite, gitignored), built with `uv run scripts/build_db.py`.
  One table per Excel sheet, same table and column names. Dates are ISO text, empty cells are NULL.
- "Today" for the dataset: **2026-08-05** (open items, overdue work, expiry dates).

### Identifiers
- Machine: `machineId` (`MCH-0001` ... `MCH-0008`). Used in URLs, QR codes and API calls.
- User: `userId` (`USR-001` ... `USR-019`). Determines company and visibility.
- Manual of a machine: `Project-Q2-DataBase/manuals/<serialNumber>_manual_EN.pdf`,
  with `serialNumber` from the `Machines` table (manuals are per machine, not per model).

### QR code
- Encodes `<FRONTEND_BASE_URL>/machines/<machineId>`, e.g. `http://localhost:5173/machines/MCH-0004`.

### Access control (both gateway and orchestrator enforce it)
1. **Company**: a user only reaches rows of their own `companyId`. Never crossed.
2. **Visibility** inside the company:

| visibility   | machines, models, manuals | telemetry, alarms, maintenance | quotes, orders |
|--------------|---------------------------|--------------------------------|----------------|
| `full`       | yes                       | yes                            | yes            |
| `technician` | yes                       | yes                            | no             |
| `commercial` | yes                       | no                             | yes            |

- Gateway: serves machine pages and manuals only for machines of the user's company.
  Never fall back to another machine's manual.
- Orchestrator: declines out-of-scope requests explicitly (see `denied` event),
  never answers with an empty result as if no data existed.

---

## 2. POST /chat  (orchestrator, default http://localhost:8001)

Request body (JSON):

```json
{ "session_id": "abc123", "user_id": "USR-002", "machine_id": "MCH-0004", "message": "Why is this machine raising repeated alarms?" }
```

- `session_id`: same value for the whole conversation; the orchestrator keeps chat memory per session.
- `user_id`: logged-in user (from the gateway session).
- `machine_id`: machine the user opened (from the QR code / URL).

Errors (plain HTTP, before streaming starts):
- `404` unknown `user_id` or `machine_id`
- `403` machine does not belong to the user's company

Response: `text/event-stream` (Server-Sent Events). Each event has `event: <type>` and a JSON `data:` line.

| event    | data                                                        | when                                   |
|----------|-------------------------------------------------------------|----------------------------------------|
| `agent`  | `{"type":"agent","name":"documentation"}`                   | for each agent used: `documentation`, `telemetry`, `commercial` |
| `token`  | `{"type":"token","text":"..."}`                             | many, answer text in pieces            |
| `source` | `{"type":"source","doc":"17478_manual_EN.pdf","page":42}`   | 0..n, manual pages used; frontend can jump the PDF viewer to `page` |
| `denied` | `{"type":"denied","domain":"commercial","message":"..."}`   | part of the request is refused; `message` is shown to the user. `domain`: `telemetry` / `commercial` (outside the user's visibility) or `company` (the question names another company or one of its machines) |
| `done`   | `{"type":"done"}`                                           | always last                            |

Example:

```
event: agent
data: {"type":"agent","name":"documentation"}

event: token
data: {"type":"token","text":"Check the air supply"}

event: source
data: {"type":"source","doc":"17478_manual_EN.pdf","page":42}

event: done
data: {"type":"done"}
```

Denied example (technician asking for prices):

```
event: denied
data: {"type":"denied","domain":"commercial","message":"Your profile (technician) cannot access quotes and orders."}

event: done
data: {"type":"done"}
```

Partial refusal: `denied` events come first, then `agent`, `token` and `source` for the part
the user may see. The frontend shows each refusal on its own, not mixed with the answer text.
Technician asking for the air pressure and the price:

```
event: denied
data: {"type":"denied","domain":"commercial","message":"Your profile (technician) cannot access commercial data."}

event: agent
data: {"type":"agent","name":"documentation"}

event: token
data: {"type":"token","text":"The minimum sterile air pressure is 6 bar"}

event: source
data: {"type":"source","doc":"17478_manual_EN.pdf","page":23}

event: done
data: {"type":"done"}
```

Another company (`company`): only the refusal, no answer.

```
event: denied
data: {"type":"denied","domain":"company","message":"You can only access the machines, data and documents of your own company."}

event: done
data: {"type":"done"}
```

Quick test:

```
curl -N -X POST localhost:8001/chat -H 'content-type: application/json' \
  -d '{"session_id":"t1","user_id":"USR-012","machine_id":"MCH-0004","message":"current status?"}'
```

## 3. GET /health

`{"status":"ok"}`
