import { afterEach, expect, test, vi } from 'vitest';
import { type SSEEvent, streamGatewayChat } from './sseClient';

// risposta del gateway spezzata in pezzi arbitrari, come arriva dalla rete
function streamResponse(chunks: string[]) {
  const encoder = new TextEncoder();
  const body = new ReadableStream({
    start(controller) {
      chunks.forEach((c) => controller.enqueue(encoder.encode(c)));
      controller.close();
    },
  });
  return new Response(body, { status: 200 });
}

afterEach(() => vi.unstubAllGlobals());

test('ricompone eventi spezzati e legge anche l\'ultimo pezzo senza "\\n"', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      streamResponse([
        'event: denied\ndata: {"type":"denied","domain":"commercial","message":"no"}\n\n',
        'event: agent\ndata: {"type":"agent","na',
        'me":"documentation"}\n\nevent: token\ndata: {"type":"token","text":"6 bar"}\n\n',
        'data: non-json\n\n',
        'event: done\ndata: {"type":"done"}',
      ])
    )
  );

  const events: SSEEvent[] = [];
  await streamGatewayChat({ sessionId: 's', machineId: 'MCH-0004', message: 'q' }, (ev) =>
    events.push(ev)
  );

  expect(events).toEqual([
    { type: 'denied', domain: 'commercial', message: 'no' },
    { type: 'agent', name: 'documentation' },
    { type: 'token', text: '6 bar' },
    { type: 'done' },
  ]);
});

test('errore HTTP del gateway diventa un errore', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response('x', { status: 403 })));
  await expect(
    streamGatewayChat({ sessionId: 's', machineId: 'MCH-0001', message: 'q' }, () => {})
  ).rejects.toThrow('403');
});
