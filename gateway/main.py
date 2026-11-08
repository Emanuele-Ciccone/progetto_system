import io
import json
import os
import uuid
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
    allow_origins=["*"],  # In sviluppo permette chiamate da localhost:5173 e IP locale (telefono)
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Configurazione URL e percorsi
ORCHESTRATOR_URL = os.getenv("ORCHESTRATOR_URL", "http://localhost:8001")
FRONTEND_BASE_URL = os.getenv("FRONTEND_BASE_URL", "http://localhost:5173")
MANUALS_DIR = Path(__file__).resolve().parent.parent / "data" / "manuals"

# 2. Storage in-memory per sessioni e cronologia chat
# Struttura: { session_id: [ { "role": "user"|"assistant", "content": "...", "agent": "...", "sources": [...] } ] }
chat_sessions: Dict[str, List[dict]] = {}


# --- Modelli Pydantic ---
class ChatRequest(BaseModel):
    session_id: Optional[str] = None
    machine_id: str
    message: str


class SessionResponse(BaseModel):
    session_id: str
    machine_id: str
    history: List[dict]


# --- Endpoint ---

@app.get("/health")
async def health():
    """Healthcheck del Gateway."""
    return {"status": "ok"}


@app.post("/api/session", response_model=SessionResponse)
async def create_or_get_session(machine_id: str, session_id: Optional[str] = None):
    """
    Genera un nuovo session_id (se non fornito) o restituisce la cronologia
    di una sessione esistente.
    """
    if not session_id or session_id not in chat_sessions:
        session_id = str(uuid.uuid4())
        chat_sessions[session_id] = []

    return {
        "session_id": session_id,
        "machine_id": machine_id,
        "history": chat_sessions[session_id],
    }


@app.get("/api/history/{session_id}")
async def get_chat_history(session_id: str):
    """Restituisce la cronologia dei messaggi per una specifica sessione."""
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
    chat_sessions[session_id].append({
        "role": "user",
        "content": req.message,
    })

    payload = {
        "session_id": session_id,
        "machine_id": req.machine_id,
        "message": req.message,
    }

    async def event_generator():
        assistant_text = ""
        active_agent = None
        sources = []

        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                async with client.stream(
                    "POST", f"{ORCHESTRATOR_URL}/chat", json=payload
                ) as response:
                    response.raise_for_status()

                    async for line in response.aiter_lines():
                        # Inoltriamo ogni riga dello stream SSE al frontend
                        yield f"{line}\n"

                        # Se è una riga 'data:', la leggiamo anche per salvare la cronologia
                        if line.startswith("data:"):
                            raw_data = line[len("data:"):].strip()
                            try:
                                event_data = json.loads(raw_data)
                                ev_type = event_data.get("type")
                                if ev_type == "agent":
                                    active_agent = event_data.get("name")
                                elif ev_type == "token":
                                    assistant_text += event_data.get("text", "")
                                elif ev_type == "source":
                                    sources.append({
                                        "doc": event_data.get("doc"),
                                        "page": event_data.get("page"),
                                    })
                            except json.JSONDecodeError:
                                pass

            # A fine stream, salviamo la risposta completa nella cronologia della sessione
            if assistant_text:
                chat_sessions[session_id].append({
                    "role": "assistant",
                    "content": assistant_text,
                    "agent": active_agent,
                    "sources": sources,
                })

        except httpx.RequestError as exc:
            # Se l'orchestrator su 8001 è spento, mandiamo un evento SSE informativo
            err_msg = f"Impossibile contattare l'Orchestrator su {ORCHESTRATOR_URL} ({exc})."
            yield 'event: agent\ndata: {"type":"agent","name":"doc"}\n\n'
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


@app.get("/api/manuals")
async def list_manuals():
    """Elenca i PDF disponibili in data/manuals/."""
    if not MANUALS_DIR.exists():
        return {"manuals": []}
    files = [f.name for f in MANUALS_DIR.glob("*.pdf")]
    return {"manuals": files}


@app.get("/api/manuals/{filename}")
async def serve_manual(filename: str):
    """
    Serve il file PDF del manuale richiesto.
    Se viene passato l'ID macchina (es. EQ-001) e non esiste EQ-001.pdf,
    restituisce il primo PDF disponibile in data/manuals/ come fallback.
    """
    MANUALS_DIR.mkdir(parents=True, exist_ok=True)
    target_path = MANUALS_DIR / filename

    if not target_path.exists() and not filename.endswith(".pdf"):
        target_path = MANUALS_DIR / f"{filename}.pdf"

    # Fallback intelligente: se non c'è un PDF con il nome esatto, prende il primo PDF presente in data/manuals/
    if not target_path.exists():
        pdf_files = list(MANUALS_DIR.glob("*.pdf"))
        if pdf_files:
            target_path = pdf_files[0]
        else:
            raise HTTPException(
                status_code=404,
                detail=f"Nessun manuale PDF trovato in {MANUALS_DIR}. Inserisci almeno un file .pdf in data/manuals/.",
            )

    return FileResponse(
        path=target_path,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{target_path.name}"'},
    )


@app.get("/api/qr/{machine_id}")
async def generate_machine_qr(machine_id: str, base_url: Optional[str] = None):
    """
    Genera l'immagine PNG del QR code che punta alla route del frontend:
    /machine/:id/manual
    """
    frontend_url = (base_url or FRONTEND_BASE_URL).rstrip("/")
    target_url = f"{frontend_url}/machine/{machine_id}/manual"

    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=4,
    )
    qr.add_data(target_url)
    qr.make(fit=True)

    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    return Response(content=buf.getvalue(), media_type="image/png")