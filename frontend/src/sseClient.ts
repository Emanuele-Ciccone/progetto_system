export type AgentType = 'documentation' | 'telemetry' | 'commercial';

export interface SourceCitation {
  doc: string;
  page: number;
}

export type SSEEvent =
  | { type: 'agent'; name: AgentType }
  | { type: 'token'; text: string }
  | { type: 'source'; doc: string; page: number }
  | { type: 'denied'; domain: string; message: string }
  | { type: 'done' };

export const AUTH_STORAGE_KEY = 'arol_auth_user';

export function getSessionToken(): string {
  try {
    return JSON.parse(localStorage.getItem(AUTH_STORAGE_KEY) || '{}').session_token || '';
  } catch {
    return '';
  }
}

/** fetch verso il gateway con il token di sessione; 401 = sessione scaduta, si torna al login */
export async function apiFetch(path: string, init: RequestInit = {}) {
  // percorso relativo: il server di Vite inoltra /api al gateway (vite.config.ts)
  const res = await fetch(path, {
    ...init,
    headers: { ...init.headers, Authorization: `Bearer ${getSessionToken()}` },
  });
  if (res.status === 401) {
    localStorage.removeItem(AUTH_STORAGE_KEY);
    window.location.reload();
  }
  return res;
}
// il gateway chiude dopo 120 s verso l'orchestrator: oltre questo margine la connessione e' appesa
const CHAT_TIMEOUT_MS = 150_000;

/** risposta HTTP di errore del gateway prima dello stream (403, 404, 5xx...) */
export class GatewayHttpError extends Error {
  status: number;
  constructor(status: number) {
    super(`Errore Gateway: ${status}`);
    this.status = status;
  }
}

/**
 * Chiama il Gateway reale (POST /api/chat) e fa il parsing dello stream SSE (text/event-stream)
 */
export async function streamGatewayChat(
  params: { sessionId: string; machineId: string; message: string; signal?: AbortSignal },
  onEvent: (ev: SSEEvent) => void,
  onLatency?: (ttftMs: number, totalMs: number) => void
) {
  const start = performance.now();
  let ttft = 0;
  let ttftRecorded = false;

  const response = await apiFetch('/api/chat', {
    method: 'POST',
    // "Interrompi" dell'utente oppure timeout, il primo che arriva
    signal: params.signal
      ? AbortSignal.any([params.signal, AbortSignal.timeout(CHAT_TIMEOUT_MS)])
      : AbortSignal.timeout(CHAT_TIMEOUT_MS),
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      session_id: params.sessionId,
      machine_id: params.machineId,
      message: params.message,
    }),
  });

  if (!response.ok || !response.body) throw new GatewayHttpError(response.status);

  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';

  const handleLine = (rawLine: string) => {
    const line = rawLine.trim();
    if (!line.startsWith('data:')) return;
    let parsed: SSEEvent;
    try {
      parsed = JSON.parse(line.slice(5).trim()) as SSEEvent;
    } catch {
      return; // riga malformata: si salta
    }
    if ((parsed.type === 'token' || parsed.type === 'denied') && !ttftRecorded) {
      ttft = Math.round(performance.now() - start);
      ttftRecorded = true;
    }
    onEvent(parsed);
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop() || '';
    lines.forEach(handleLine);
  }
  // ultimo pezzo, se lo stream finisce senza "\n"
  buffer += decoder.decode();
  if (buffer) handleLine(buffer);
  if (onLatency) onLatency(ttft, Math.round(performance.now() - start));
}
