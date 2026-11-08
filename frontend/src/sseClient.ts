export type AgentType = 'doc' | 'telemetry' | 'business';

export interface SourceCitation {
  doc: string;
  page: number;
}

export type SSEEvent =
  | { type: 'agent'; name: AgentType }
  | { type: 'token'; text: string }
  | { type: 'source'; doc: string; page: number }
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

  // Scegliamo quale agente simulare in base alle parole chiave della domanda
  let agent: AgentType = 'doc';
  let replyText =
    'Per sostituire la testa di tappatura sulla Equatorque, arrestare la macchina in sicurezza, allentare la ghiera di fissaggio superiore e sfilare il mandrino magnetico seguendo le coppie di serraggio indicate a pagina 12 e 42.';
  let sources: SourceCitation[] = [
    { doc: 'equatorque_manual.pdf', page: 12 },
    { doc: 'equatorque_manual.pdf', page: 42 },
  ];

  if (lower.includes('coppia') || lower.includes('torque') || lower.includes('allarme') || lower.includes('telemetria')) {
    agent = 'telemetry';
    replyText =
      'Analisi telemetria in tempo reale: la testa 1 mostra una coppia media di 18.4 Nm (in deriva rispetto al target di 16.0 Nm). Velocità attuale: 320 cpm. Si consiglia verifica taratura testa.';
    sources = [];
  } else if (lower.includes('ordine') || lower.includes('contratto') || lower.includes('ricambi') || lower.includes('preventivo')) {
    agent = 'business';
    replyText =
      'Contratto attivo: piano Gold Maintenance (scadenza 12/2026). Ultimo ordine ricambi #ORD-9941 consegnato il mese scorso (kit guarnizioni e ghiera testa).';
    sources = [];
  }

  const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

  // 1. Evento agent
  await sleep(180);
  onEvent({ type: 'agent', name: agent });

  // 2. Eventi token (parola per parola)
  const words = replyText.split(' ');
  let ttftRecorded = false;
  let ttft = 0;

  for (let i = 0; i < words.length; i++) {
    await sleep(45);
    if (!ttftRecorded) {
      ttft = Math.round(performance.now() - start);
      ttftRecorded = true;
    }
    const piece = (i === 0 ? '' : ' ') + words[i];
    onEvent({ type: 'token', text: piece });
  }

  // 3. Eventi source (solo se presenti, es. agente doc)
  for (const s of sources) {
    await sleep(80);
    onEvent({ type: 'source', doc: s.doc, page: s.page });
  }

  // 4. Evento done
  await sleep(50);
  onEvent({ type: 'done' });

  const total = Math.round(performance.now() - start);
  if (onLatency) onLatency(ttft, total);
}

/**
 * Chiama il Gateway reale (POST /api/chat) e fa il parsing dello stream SSE (text/event-stream)
 */
export async function streamGatewayChat(
  params: { sessionId: string; machineId: string; message: string },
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
      machine_id: params.machineId,
      message: params.message,
    }),
  });

  if (!response.ok || !response.body) {
    throw new Error(`Errore Gateway: ${response.status}`);
  }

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
        const jsonStr = line.slice(5).trim();
        if (!jsonStr) continue;
        try {
          const parsed = JSON.parse(jsonStr) as SSEEvent;
          if (parsed.type === 'token' && !ttftRecorded) {
            ttft = Math.round(performance.now() - start);
            ttftRecorded = true;
          }
          onEvent(parsed);
        } catch {
          // Ignora righe JSON parziali o malformate
        }
      }
    }
  }

  const total = Math.round(performance.now() - start);
  if (onLatency) onLatency(ttft, total);
}

export { GATEWAY_URL };