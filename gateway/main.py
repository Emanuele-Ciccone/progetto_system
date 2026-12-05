import io
import json
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Annotated, List, Optional

import httpx
import qrcode
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel

# Niente CORS: il frontend chiama /api sulla sua stessa origine e Vite lo inoltra qui
app = FastAPI(title="AROL Industrial Gateway", version="2.0.0")

# Percorsi e configurazione URL
BASE_DIR = Path(__file__).resolve().parent.parent
ORCHESTRATOR_URL = os.getenv("ORCHESTRATOR_URL", "http://localhost:8001")
FRONTEND_BASE_URL = os.getenv("FRONTEND_BASE_URL", "http://localhost:5173")
MANUALS_DIR = BASE_DIR / "Project-Q2-DataBase" / "manuals"
AROL_DB_PATH = BASE_DIR / "data" / "arol.db"
TEST_PASSWORD = os.getenv("GATEWAY_TEST_PASSWORD", "arol2026")

# Sessioni di login e cronologia chat (SQLite)
GATEWAY_DB_PATH = Path(
    os.getenv("GATEWAY_DB_PATH", Path(__file__).resolve().parent / "gateway.db")
)


def get_gateway_db() -> sqlite3.Connection:
    conn = sqlite3.connect(GATEWAY_DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_gateway_db() -> None:
    conn = get_gateway_db()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                machine_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                agents_json TEXT,
                sources_json TEXT,
                denials_json TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        # DB creati prima di queste colonne: le aggiunge
        for column in ("denials_json", "agents_json"):
            try:
                conn.execute(f"ALTER TABLE chat_messages ADD COLUMN {column} TEXT")
            except sqlite3.OperationalError:
                pass
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_session_user ON chat_messages (session_id, user_id)"
        )
        # token rilasciato da /api/login: e' l'unica prova di chi sta facendo la richiesta
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def save_chat_message(
    session_id: str,
    user_id: str,
    machine_id: str,
    role: str,
    content: str,
    agents: Optional[List[str]] = None,
    sources: Optional[List[dict]] = None,
    denials: Optional[List[dict]] = None,
) -> None:
    conn = get_gateway_db()
    try:
        conn.execute(
            """
            INSERT INTO chat_messages (session_id, user_id, machine_id, role, content, agents_json, sources_json, denials_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                user_id,
                machine_id,
                role,
                content,
                json.dumps(agents or []),
                json.dumps(sources or []),
                json.dumps(denials or []),
            ),
        )
        conn.commit()
    finally:
        conn.close()


# Inizializza la tabella all'avvio del modulo
init_gateway_db()


# --- Modelli Pydantic ---
class LoginRequest(BaseModel):
    email: str
    password: str


class ChatRequest(BaseModel):
    session_id: Optional[str] = None
    machine_id: str
    message: str


# --- Helper DB (sola lettura su arol.db) ---
def get_arol_db() -> sqlite3.Connection:
    if not AROL_DB_PATH.exists():
        raise HTTPException(
            status_code=503,
            detail="Database data/arol.db non trovato. Copia il file in data/arol.db.",
        )
    conn = sqlite3.connect(f"file:{AROL_DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def get_user_or_404(conn: sqlite3.Connection, user_id: str) -> sqlite3.Row:
    row = conn.execute(
        """
        SELECT u.userId, u.companyId, u.firstName, u.lastName, u.email, u.jobTitle, u.visibility,
               c.companyName
        FROM Users u
        JOIN Companies c ON c.companyId = u.companyId
        WHERE u.userId = ?
        """,
        (user_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Utente {user_id} non trovato.")
    return row


def get_authorized_machine(
    conn: sqlite3.Connection, user_company_id: str, machine_id: str
) -> sqlite3.Row:
    machine = conn.execute(
        "SELECT * FROM Machines WHERE machineId = ?",
        (machine_id,),
    ).fetchone()
    if not machine:
        raise HTTPException(status_code=404, detail=f"Macchina {machine_id} non trovata.")
    if machine["companyId"] != user_company_id:
        raise HTTPException(
            status_code=403,
            detail="Accesso negato: la macchina non appartiene alla tua azienda.",
        )
    return machine


# --- Sessione: l'utente viene dal token, mai da un user_id scelto dal client ---
def bearer_token(authorization: Annotated[Optional[str], Header()] = None) -> str:
    return (authorization or "").removeprefix("Bearer ").strip()


Token = Annotated[str, Depends(bearer_token)]


def user_from_token(token: str) -> sqlite3.Row:
    conn = get_gateway_db()
    try:
        row = conn.execute("SELECT user_id FROM sessions WHERE token = ?", (token,)).fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(status_code=401, detail="Sessione non valida: effettua di nuovo il login.")
    conn = get_arol_db()
    try:
        return get_user_or_404(conn, row["user_id"])
    finally:
        conn.close()


def current_user(token: Token) -> sqlite3.Row:
    return user_from_token(token)


CurrentUser = Annotated[sqlite3.Row, Depends(current_user)]


# --- Endpoint ---

@app.get("/health")
async def health():
    return {"status": "ok", "db_ready": AROL_DB_PATH.exists()}


@app.post("/api/login")
async def login(req: LoginRequest):
    """Autentica tramite email presente in Users e password di test del gateway."""
    conn = get_arol_db()
    try:
        user = conn.execute(
            """
            SELECT u.userId, u.companyId, u.firstName, u.lastName, u.email, u.jobTitle, u.visibility,
                   c.companyName
            FROM Users u
            JOIN Companies c ON c.companyId = u.companyId
            WHERE LOWER(u.email) = LOWER(?)
            """,
            (req.email.strip(),),
        ).fetchone()

        if not user or req.password != TEST_PASSWORD:
            raise HTTPException(status_code=401, detail="Credenziali non valide.")

        token = str(uuid.uuid4())
        gw = get_gateway_db()
        try:
            gw.execute("INSERT INTO sessions (token, user_id) VALUES (?, ?)", (token, user["userId"]))
            gw.commit()
        finally:
            gw.close()

        return {
            "session_token": token,
            "user_id": user["userId"],
            "company_id": user["companyId"],
            "company_name": user["companyName"],
            "first_name": user["firstName"],
            "last_name": user["lastName"],
            "email": user["email"],
            "job_title": user["jobTitle"],
            "visibility": user["visibility"],
        }
    finally:
        conn.close()


@app.post("/api/logout")
async def logout(token: Token):
    conn = get_gateway_db()
    try:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        conn.commit()
    finally:
        conn.close()
    return {"status": "logged_out"}


@app.get("/api/machines")
async def list_user_machines(user: CurrentUser):
    """
    Restituisce solo le macchine dell'azienda dell'utente.
    Per CMP-005 (USR-018, USR-019) restituisce lista vuota [] senza errori.
    """
    conn = get_arol_db()
    try:
        rows = conn.execute(
            """
            SELECT m.machineId, m.companyId, m.modelId, m.serialNumber,
                   m.plantLocation, m.configurationProfile, mm.modelCode
            FROM Machines m
            LEFT JOIN MachineModels mm ON mm.modelId = m.modelId
            WHERE m.companyId = ?
            ORDER BY m.machineId
            """,
            (user["companyId"],),
        ).fetchall()

        return {
            "company_id": user["companyId"],
            "company_name": user["companyName"],
            "machines": [dict(r) for r in rows],
        }
    finally:
        conn.close()


@app.get("/api/machines/{machine_id}/manual")
async def serve_machine_manual(
    machine_id: str, bearer: Token, token: Annotated[Optional[str], Query()] = None
):
    """
    Serve il PDF del manuale solo se la macchina appartiene all'azienda dell'utente.
    Nessun fallback su altri manuali.
    Il visualizzatore manda il token nell'header; il link "Apri PDF" (nuova scheda) non puo', quindi
    accetta anche ?token=.
    """
    user = user_from_token(bearer or token or "")
    conn = get_arol_db()
    try:
        machine = get_authorized_machine(conn, user["companyId"], machine_id)
        serial = str(machine["serialNumber"]).strip()
    finally:
        conn.close()

    filename = f"{serial}_manual_EN.pdf"
    target_path = MANUALS_DIR / filename
    if not target_path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"Manuale {filename} non trovato in Project-Q2-DataBase/manuals/.",
        )

    return FileResponse(
        path=target_path,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


# "oggi" del dataset (docs/API_CONTRACT.md): gli allarmi recenti si contano da qui
DATASET_TODAY = "2026-08-05"


@app.get("/api/machines/{machine_id}/status")
async def machine_status(machine_id: str, user: CurrentUser):
    """
    Stato per la scheda della macchina: ultimo stato di telemetria e allarmi degli ultimi 30 giorni.
    Solo per chi vede la telemetria (full, technician); agli altri non dice nulla, come l'orchestrator.
    """
    conn = get_arol_db()
    try:
        get_authorized_machine(conn, user["companyId"], machine_id)
        if user["visibility"] not in ("full", "technician"):
            return {"visible": False}
        last = conn.execute(
            "SELECT operationalStatus, timestamp FROM TelemetrySnapshots WHERE machineId = ? "
            "ORDER BY timestamp DESC LIMIT 1",
            (machine_id,),
        ).fetchone()
        alarms = conn.execute(
            "SELECT COUNT(*) AS total, SUM(alarmStatus IN ('Open', 'Acknowledged')) AS open FROM Alarms "
            "WHERE machineId = ? AND timestamp >= date(?, '-30 days')",
            (machine_id, DATASET_TODAY),
        ).fetchone()
        return {
            "visible": True,
            "status": last["operationalStatus"] if last else None,
            "updated_at": last["timestamp"] if last else None,
            "alarms_30d": alarms["total"] or 0,
            "open_alarms": alarms["open"] or 0,
        }
    finally:
        conn.close()


@app.post("/api/chat")
async def proxy_chat(req: ChatRequest, user: CurrentUser):
    """Verifica companyId e inoltra lo stream SSE dall'Orchestrator (porta 8001)."""
    user_id = user["userId"]
    conn = get_arol_db()
    try:
        get_authorized_machine(conn, user["companyId"], req.machine_id)
    finally:
        conn.close()

    session_id = req.session_id or str(uuid.uuid4())

    save_chat_message(
    session_id=session_id,
    user_id=user_id,
    machine_id=req.machine_id,
    role="user",
    content=req.message,
)

    payload = {
        "session_id": session_id,
        "user_id": user_id,
        "machine_id": req.machine_id,
        "message": req.message,
    }

    async def event_generator():
        assistant_text = ""
        agents = []
        sources = []
        denials = []  # divieti tenuti fuori dal testo: la risposta permessa puo' arrivare dopo

        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                async with client.stream(
                    "POST", f"{ORCHESTRATOR_URL}/chat", json=payload
                ) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        yield f"{line}\n"
                        if line.startswith("data:"):
                            try:
                                event_data = json.loads(line[5:].strip())
                                ev_type = event_data.get("type")
                                if ev_type == "agent":
                                    agents.append(event_data.get("name"))
                                elif ev_type == "token":
                                    assistant_text += event_data.get("text", "")
                                elif ev_type == "source":
                                    sources.append(
                                        {
                                            "doc": event_data.get("doc"),
                                            "page": event_data.get("page"),
                                        }
                                    )
                                elif ev_type == "denied":
                                    denials.append(
                                        {
                                            "domain": event_data.get("domain"),
                                            "message": event_data.get("message"),
                                        }
                                    )
                            except json.JSONDecodeError:
                                pass

            if assistant_text or denials:
                save_chat_message(
                    session_id=session_id,
                    user_id=user_id,
                    machine_id=req.machine_id,
                    role="assistant",
                    content=assistant_text,
                    agents=agents,
                    sources=sources,
                    denials=denials,
                )
        except httpx.RequestError as exc:
            err_msg = f"Impossibile contattare l'Orchestrator ({exc})."
            yield f'event: token\ndata: {json.dumps({"type": "token", "text": err_msg})}\n\n'
            yield 'event: done\ndata: {"type":"done"}\n\n'
        except httpx.HTTPStatusError as exc:
            err_msg = f"L'Orchestrator ha rifiutato la richiesta (HTTP {exc.response.status_code})."
            yield f'event: token\ndata: {json.dumps({"type": "token", "text": err_msg})}\n\n'
            yield 'event: done\ndata: {"type":"done"}\n\n'

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Session-Id": session_id,
        },
    )


@app.get("/api/history/{session_id}")
async def get_chat_history(session_id: str, user: CurrentUser):
    conn = get_gateway_db()
    try:
        rows = conn.execute(
            """
            SELECT id, role, content, agents_json, sources_json, denials_json, created_at
            FROM chat_messages
            WHERE session_id = ? AND user_id = ?
            ORDER BY id ASC
            """,
            (session_id, user["userId"]),
        ).fetchall()

        history = [
            {
                "id": f"db-{r['id']}",
                "role": r["role"],
                "content": r["content"],
                "agents": json.loads(r["agents_json"]) if r["agents_json"] else [],
                "sources": json.loads(r["sources_json"]) if r["sources_json"] else [],
                "denials": json.loads(r["denials_json"]) if r["denials_json"] else [],
            }
            for r in rows
        ]
        return {"session_id": session_id, "history": history}
    finally:
        conn.close()


@app.delete("/api/history/{session_id}")
async def clear_chat_history(session_id: str, user: CurrentUser):
    conn = get_gateway_db()
    try:
        conn.execute(
            "DELETE FROM chat_messages WHERE session_id = ? AND user_id = ?",
            (session_id, user["userId"]),
        )
        conn.commit()
        return {"status": "deleted", "session_id": session_id}
    finally:
        conn.close()


@app.get("/api/qr/{machine_id}")
async def generate_machine_qr(machine_id: str, base_url: Optional[str] = None):
    frontend_url = (base_url or FRONTEND_BASE_URL).rstrip("/")
    target_url = f"{frontend_url}/machines/{machine_id}"

    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=4,
    )
    qr.add_data(target_url)
    qr.make(fit=True)

    buf = io.BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png")