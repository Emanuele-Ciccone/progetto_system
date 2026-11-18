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

const GATEWAY_URL = import.meta.env.VITE_GATEWAY_URL || 'http://localhost:8000';
/**
 * Simula uno stream SSE (Mock) rispettando esattamente docs/API_CONTRACT.md
 * Utile per testare il frontend in autonomia senza l'orchestrator attivo.
 */
export async function streamMockChat(
  message: string,
  onEvent: (ev: SSEEvent) => void,
  onLatency?: (ttftMs: number, totalMs: number) => void
) {
  const start = performance.now();
  const lower = message.toLowerCase();
  const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

  // Simulazione Denied
  if (lower.includes('preventivo') || lower.includes('prezzi')) {
    await sleep(200);
    onEvent({ type: 'denied', domain: 'commercial', message: 'Your profile (technician) cannot access quotes and orders.' });
    onEvent({ type: 'done' });
    if (onLatency) onLatency(200, 250);
    return;
  }
  // Scegliamo quale agente simulare in base alle parole chiave della domanda
  let agent: AgentType = 'documentation';
  let replyText = 'Controllare la fornitura d\'aria della macchina.';
  let sources: SourceCitation[] = [{ doc: '17478_manual_EN.pdf', page: 42 }];

  if (lower.includes('allarme') || lower.includes('telemetria')) {
    agent = 'telemetry';
    replyText = 'Telemetria in tempo reale: la coppia è in deriva.';
    sources = [];
  }
 // 1. Evento agent
  await sleep(180);
  onEvent({ type: 'agent', name: agent });
 //2. Eventi token (parola per parola)
  const words = replyText.split(' ');
  let ttftRecorded = false;
  let ttft = 0;

  for (let i = 0; i < words.length; i++) {
    await sleep(45);
    if (!ttftRecorded) {
      ttft = Math.round(performance.now() - start);
      ttftRecorded = true;
    }
    onEvent({ type: 'token', text: (i === 0 ? '' : ' ') + words[i] });
  }
  // 3. Eventi source (solo se presenti, es. agente doc)
  for (const s of sources) {
    await sleep(80);
    onEvent({ type: 'source', doc: s.doc, page: s.page });
  }
// 4. Evento done
  await sleep(50);
  onEvent({ type: 'done' });
  if (onLatency) onLatency(ttft, Math.round(performance.now() - start));
}
/**
 * Chiama il Gateway reale (POST /api/chat) e fa il parsing dello stream SSE (text/event-stream)
 */
export async function streamGatewayChat(
  params: { sessionId: string; userId: string; machineId: string; message: string },
  onEvent: (ev: SSEEvent) => void,
  onLatency?: (ttftMs: number, totalMs: number) => void
) {
  const start = performance.now();
  let ttft = 0;
  let ttftRecorded = false;

  const response = await fetch(`${GATEWAY_URL}/api/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      session_id: params.sessionId,
      user_id: params.userId,
      machine_id: params.machineId,
      message: params.message,
    }),
  });

  if (!response.ok || !response.body) throw new Error(`Errore Gateway: ${response.status}`);

  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop() || '';

    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (line.startsWith('data:')) {
        try {
          const parsed = JSON.parse(line.slice(5).trim()) as SSEEvent;
          if ((parsed.type === 'token' || parsed.type === 'denied') && !ttftRecorded) {
            ttft = Math.round(performance.now() - start);
            ttftRecorded = true;
          }
          onEvent(parsed);
        } catch { // Ignora righe JSON parziali o malformate
            }
      }
    }
  }
  if (onLatency) onLatency(ttft, Math.round(performance.now() - start));
}

export { GATEWAY_URL };