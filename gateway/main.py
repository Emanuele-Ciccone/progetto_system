import io
import json
import os
import uuid
import hashlib
from pathlib import Path
from typing import Dict, List, Optional

import httpx
import qrcode
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel

app = FastAPI(title="AROL Industrial Gateway", version="1.0.0")
# 1. Configurazione CORS (fondamentale per il Frontend in sviluppo su Vite)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# Configurazione URL e percorsi

ORCHESTRATOR_URL = os.getenv("ORCHESTRATOR_URL", "http://localhost:8001")
FRONTEND_BASE_URL = os.getenv("FRONTEND_BASE_URL", "http://localhost:5173")
MANUALS_DIR = Path(__file__).resolve().parent.parent / "Project-Q2-DataBase" / "manuals"

# 2. Storage in-memory per sessioni e cronologia chat
# Struttura: { session_id: [ { "role": "user"|"assistant", "content": "...", "agent": "...", "sources": [...] } ] }

chat_sessions: Dict[str, List[dict]] = {}

# --- Modelli Pydantic ---
class ChatRequest(BaseModel):
    session_id: Optional[str] = None
    user_id: str
    machine_id: str
    message: str

class SessionResponse(BaseModel):
    session_id: str
    machine_id: str
    user_id: str
    history: List[dict]

class LoginRequest(BaseModel):
    username: str
    password: str

# Database fittizio con password protette da hash (SHA-256) per simulare un sistema sicuro.
# In produzione, queste query andrebbero fatte su data/arol.db
MOCK_USERS_DB = {
    "admin": {
        "user_id": "USR-001", 
        "role": "full",
        # Hash di 'admin123'
        "password_hash": hashlib.sha256("admin123".encode()).hexdigest() 
    },
    "tech": {
        "user_id": "USR-012", 
        "role": "technician",
        # Hash di 'tech123'
        "password_hash": hashlib.sha256("tech123".encode()).hexdigest()
    }
}

# --- Endpoint ---

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.post("/api/session", response_model=SessionResponse)
async def create_or_get_session(machine_id: str, user_id: str, session_id: Optional[str] = None):
    if not session_id or session_id not in chat_sessions:
        session_id = str(uuid.uuid4())
        chat_sessions[session_id] = []
    return {
        "session_id": session_id,
        "machine_id": machine_id,
        "user_id": user_id,
        "history": chat_sessions[session_id],
    }

@app.get("/api/history/{session_id}")
async def get_chat_history(session_id: str):
    if session_id not in chat_sessions:
        return {"session_id": session_id, "history": []}
    return {"session_id": session_id, "history": chat_sessions[session_id]}

@app.post("/api/chat")
async def proxy_chat(req: ChatRequest):
    """
    Proxy verso l'Orchestrator (porta 8001).
    Inoltra lo stream SSE così com'è al frontend e salva i messaggi nella cronologia.
    """
    session_id = req.session_id or str(uuid.uuid4())
    if session_id not in chat_sessions:
        chat_sessions[session_id] = []
    
    # Salviamo subito il messaggio dell'utente nella cronologia
    chat_sessions[session_id].append({"role": "user", "content": req.message})

    payload = {
        "session_id": session_id,
        "user_id": req.user_id,
        "machine_id": req.machine_id,
        "message": req.message,
    }

    async def event_generator():
        assistant_text = ""
        active_agent = None
        sources = []
        is_denied = False

        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                async with client.stream("POST", f"{ORCHESTRATOR_URL}/chat", json=payload) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        # Inoltriamo ogni riga dello stream SSE al frontend
                        yield f"{line}\n"
                         # Se è una riga 'data:', la leggiamo anche per salvare la cronologia
                        if line.startswith("data:"):
                            try:
                                event_data = json.loads(line[5:].strip())
                                ev_type = event_data.get("type")
                                if ev_type == "agent":
                                    active_agent = event_data.get("name")
                                elif ev_type == "token":
                                    assistant_text += event_data.get("text", "")
                                elif ev_type == "source":
                                    sources.append({"doc": event_data.get("doc"), "page": event_data.get("page")})
                                elif ev_type == "denied":
                                    is_denied = True
                                    assistant_text += f"Accesso negato ({event_data.get('domain')}): {event_data.get('message')}"
                            except json.JSONDecodeError:
                                pass
            # A fine stream, salviamo la risposta completa nella cronologia della sessione
            if assistant_text:
                chat_sessions[session_id].append({
                    "role": "assistant",
                    "content": assistant_text,
                    "agent": active_agent,
                    "sources": sources,
                    "denied": is_denied
                })

        except httpx.RequestError as exc:
            # Se l'orchestrator su 8001 è spento, mandiamo un evento SSE informativo
            err_msg = f"Impossibile contattare l'Orchestrator ({exc})."
            yield f'event: token\ndata: {json.dumps({"type": "token", "text": err_msg})}\n\n'
            yield 'event: done\ndata: {"type":"done"}\n\n'

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Session-Id": session_id},
    )

@app.get("/api/manuals/{filename}")
async def serve_manual(filename: str):
    target_path = MANUALS_DIR / filename
    if not target_path.exists():
        raise HTTPException(status_code=404, detail="Manuale non trovato.")
    return FileResponse(path=target_path, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{target_path.name}"'})

@app.get("/api/qr/{machine_id}")
async def generate_machine_qr(machine_id: str, base_url: Optional[str] = None):
    frontend_url = (base_url or FRONTEND_BASE_URL).rstrip("/")
    target_url = f"{frontend_url}/machines/{machine_id}"
    
    qr = qrcode.QRCode(version=1, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=4)
    qr.add_data(target_url)
    qr.make(fit=True)

    buf = io.BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png")

@app.post("/api/login")
async def login(credentials: LoginRequest):
    """
    Autentica l'utente confrontando l'hash della password fornita 
    con l'hash salvato nel sistema.
    """
    user = MOCK_USERS_DB.get(credentials.username)
    
    if not user:
        raise HTTPException(status_code=401, detail="Utente non trovato")
        
    input_hash = hashlib.sha256(credentials.password.encode()).hexdigest()
    
    if input_hash != user["password_hash"]:
        raise HTTPException(status_code=401, detail="Password errata")
        
    # Generiamo un token di sessione univoco per questo login
    session_token = str(uuid.uuid4())
    
    return {
        "session_token": session_token,
        "user_id": user["user_id"],
        "role": user["role"]
    }