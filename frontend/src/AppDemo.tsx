import React, { useEffect, useRef, useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes, useNavigate, useParams } from 'react-router-dom';
import {
  Activity,
  BookOpen,
  Bot,
  Briefcase,
  Cpu,
  FileText,
  MessageSquare,
  QrCode,
  Send,
  Sparkles,
  Wifi,
  WifiOff,
} from 'lucide-react';
import {
  type AgentType,
  GATEWAY_URL,
  type SourceCitation,
  type SSEEvent,
  streamGatewayChat,
  streamMockChat,
} from './sseClient';

interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  agent?: AgentType;
  sources?: SourceCitation[];
  isStreaming?: boolean;
  ttftMs?: number;
  totalMs?: number;
}

const AGENT_META: Record<
  AgentType,
  { label: string; badgeClass: string; icon: React.ReactNode }
> = {
  doc: {
    label: 'Doc-Agent (Manuali PDF)',
    badgeClass: 'bg-blue-600/20 text-blue-300 border-blue-500/40',
    icon: <BookOpen className="w-3.5 h-3.5" />,
  },
  telemetry: {
    label: 'Telemetry-Agent (IoT)',
    badgeClass: 'bg-emerald-600/20 text-emerald-300 border-emerald-500/40',
    icon: <Activity className="w-3.5 h-3.5" />,
  },
  business: {
    label: 'Business-Agent (DB/Ordini)',
    badgeClass: 'bg-amber-600/20 text-amber-300 border-amber-500/40',
    icon: <Briefcase className="w-3.5 h-3.5" />,
  },
};

function MachineWorkspace() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const machineId = id || 'EQ-001';

  // Stato sessione e modalità Mock/Live
  const [sessionId, setSessionId] = useState<string>(() => {
    return localStorage.getItem(`arol_session_${machineId}`) || `sess-${Date.now()}`;
  });
  const [useMock, setUseMock] = useState<boolean>(true);

  // Stato vista mobile ('chat' | 'pdf') e controllo pagina PDF
  const [mobileTab, setMobileTab] = useState<'chat' | 'pdf'>('chat');
  const [pdfPage, setPdfPage] = useState<number>(1);
  const [pdfDoc, setPdfDoc] = useState<string>(machineId);
  const [showQrModal, setShowQrModal] = useState<boolean>(false);

  // Stato messaggi chat
  const [messages, setMessages] = useState<ChatMessage[]>([
    {
      id: 'welcome',
      role: 'assistant',
      content: `Connesso alla macchina ${machineId}. Chiedimi procedure dal manuale PDF, stato della coppia/telemetria o informazioni su ordini e contratti.`,
      agent: 'doc',
    },
  ]);
  const [input, setInput] = useState<string>('');
  const [isSending, setIsSending] = useState<boolean>(false);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  // Inizializza sessione col Gateway quando si passa in modalità Live
  useEffect(() => {
    localStorage.setItem(`arol_session_${machineId}`, sessionId);
    if (!useMock) {
      fetch(`${GATEWAY_URL}/api/session?machine_id=${machineId}&session_id=${sessionId}`, {
        method: 'POST',
      })
        .then((r) => r.json())
        .then((data) => {
          if (data.session_id) setSessionId(data.session_id);
        })
        .catch(() => {
          // Gateway non raggiungibile, resta con sessionId locale
        });
    }
  }, [machineId, useMock]);

  // Scroll automatico in fondo alla chat
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  // Salto alla pagina del PDF cliccando una citazione (source)
  const handleJumpToPage = (docName: string, page: number) => {
    setPdfDoc(docName || machineId);
    setPdfPage(page);
    setMobileTab('pdf'); // Su smartphone porta subito l'operatore sul PDF
  };

  // Invio messaggio
  const handleSend = async (customPrompt?: string) => {
    const textToSend = (customPrompt ?? input).trim();
    if (!textToSend || isSending) return;

    const userMsg: ChatMessage = {
      id: `u-${Date.now()}`,
      role: 'user',
      content: textToSend,
    };

    const assistantMsgId = `a-${Date.now() + 1}`;
    const placeholderAssistant: ChatMessage = {
      id: assistantMsgId,
      role: 'assistant',
      content: '',
      sources: [],
      isStreaming: true,
    };

    setMessages((prev) => [...prev, userMsg, placeholderAssistant]);
    if (!customPrompt) setInput('');
    setIsSending(true);

    const handleSSEEvent = (ev: SSEEvent) => {
      setMessages((prev) =>
        prev.map((m) => {
          if (m.id !== assistantMsgId) return m;
          if (ev.type === 'agent') {
            return { ...m, agent: ev.name };
          }
          if (ev.type === 'token') {
            return { ...m, content: m.content + ev.text };
          }
          if (ev.type === 'source') {
            const exists = m.sources?.some(
              (s) => s.doc === ev.doc && s.page === ev.page
            );
            const updatedSources = exists
              ? m.sources
              : [...(m.sources || []), { doc: ev.doc, page: ev.page }];
            return { ...m, sources: updatedSources };
          }
          if (ev.type === 'done') {
            return { ...m, isStreaming: false };
          }
          return m;
        })
      );
    };

    const handleLatency = (ttftMs: number, totalMs: number) => {
      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantMsgId ? { ...m, ttftMs, totalMs, isStreaming: false } : m
        )
      );
    };

    try {
      if (useMock) {
        await streamMockChat(textToSend, handleSSEEvent, handleLatency);
      } else {
        await streamGatewayChat(
          { sessionId, machineId, message: textToSend },
          handleSSEEvent,
          handleLatency
        );
      }
    } catch (err) {
      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantMsgId
            ? {
                ...m,
                content: `Errore di connessione col Gateway (${err instanceof Error ? err.message : 'errore'}). Prova ad attivare la modalità Mock SSE in alto.`,
                isStreaming: false,
              }
            : m
        )
      );
    } finally {
      setIsSending(false);
    }
  };

  // Costruzione URL del PDF con parametro #page=N per salto diretto alla pagina
  const pdfUrl = `${GATEWAY_URL}/api/manuals/${encodeURIComponent(pdfDoc)}#page=${pdfPage}`;

  return (
    <div className="flex flex-col h-screen bg-slate-950 text-slate-100 font-sans">
      {/* HEADER INDUSTRIALE */}
      <header className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 bg-slate-900 border-b border-slate-800 shrink-0">
        <div className="flex items-center gap-3">
          <div className="p-2 rounded-lg bg-blue-600 text-white">
            <Cpu className="w-5 h-5" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="font-bold text-base sm:text-lg tracking-tight">
                AROL Assistant
              </h1>
              <select
                value={machineId}
                onChange={(e) => navigate(`/machine/${e.target.value}/manual`)}
                className="bg-slate-800 text-xs font-mono font-semibold px-2.5 py-1 rounded border border-slate-700 text-blue-400 cursor-pointer"
              >
                <option value="EQ-001">EQ-001 (Healthy)</option>
                <option value="EQ-002">EQ-002 (Torque Drift)</option>
              </select>
            </div>
            <p className="text-xs text-slate-400 hidden sm:block">
              Sessione: <span className="font-mono">{sessionId.slice(0, 12)}</span>
            </p>
          </div>
        </div>

        {/* Controlli Mock / Live Gateway + QR Code */}
        <div className="flex items-center gap-2">
          <button
            onClick={() => setUseMock(!useMock)}
            className={`flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-semibold border transition cursor-pointer ${
              useMock
                ? 'bg-amber-500/15 text-amber-300 border-amber-500/40'
                : 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
            }`}
            title="Passa tra stream simulato (Mock) e Gateway FastAPI reale"
          >
            {useMock ? <WifiOff className="w-4 h-4" /> : <Wifi className="w-4 h-4" />}
            <span>{useMock ? 'Mock SSE' : 'Live Gateway'}</span>
          </button>

          <button
            onClick={() => setShowQrModal(true)}
            className="flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 border border-slate-700 transition cursor-pointer"
          >
            <QrCode className="w-4 h-4 text-blue-400" />
            <span className="hidden sm:inline">QR Macchina</span>
          </button>
        </div>
      </header>

      {/* TAB BAR MOBILE (Visibile solo su smartphone per uso comodo in fabbrica) */}
      <div className="grid grid-cols-2 lg:hidden bg-slate-900 border-b border-slate-800 shrink-0">
        <button
          onClick={() => setMobileTab('chat')}
          className={`flex items-center justify-center gap-2 py-3 text-sm font-semibold border-b-2 transition ${
            mobileTab === 'chat'
              ? 'border-blue-500 text-blue-400 bg-slate-800/50'
              : 'border-transparent text-slate-400'
          }`}
        >
          <MessageSquare className="w-4 h-4" />
          Assistente AI
        </button>
        <button
          onClick={() => setMobileTab('pdf')}
          className={`flex items-center justify-center gap-2 py-3 text-sm font-semibold border-b-2 transition ${
            mobileTab === 'pdf'
              ? 'border-blue-500 text-blue-400 bg-slate-800/50'
              : 'border-transparent text-slate-400'
          }`}
        >
          <FileText className="w-4 h-4" />
          Manuale PDF (Pag. {pdfPage})
        </button>
      </div>

      {/* CONTENUTO PRINCIPALE: SPLIT SCREEN SU DESKTOP, TAB SU MOBILE */}
      <main className="flex-1 grid grid-cols-1 lg:grid-cols-12 overflow-hidden">
        {/* COLONNA SINISTRA: VISUALIZZATORE PDF MANUALE */}
        <section
          className={`lg:col-span-6 xl:col-span-7 flex-col bg-slate-900 border-r border-slate-800 h-full overflow-hidden ${
            mobileTab === 'pdf' ? 'flex' : 'hidden lg:flex'
          }`}
        >
          <div className="flex items-center justify-between px-4 py-2.5 bg-slate-900 border-b border-slate-800 text-xs text-slate-300">
            <div className="flex items-center gap-2">
              <FileText className="w-4 h-4 text-blue-400" />
              <span className="font-medium truncate">
                Manuale: <strong className="text-white">{pdfDoc}</strong>
              </span>
            </div>
            <div className="flex items-center gap-2">
              <span className="px-2 py-0.5 rounded bg-blue-500/20 text-blue-300 font-mono">
                Pagina {pdfPage}
              </span>
              <button
                onClick={() => setPdfPage((p) => Math.max(1, p - 1))}
                className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700"
              >
                -
              </button>
              <button
                onClick={() => setPdfPage((p) => p + 1)}
                className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700"
              >
                +
              </button>
            </div>
          </div>

          <div className="flex-1 bg-slate-950 relative">
            {/* key={pdfUrl} forza il tag <embed> a ricaricare alla pagina esatta #page=N */}
            <embed
              key={pdfUrl}
              src={pdfUrl}
              type="application/pdf"
              className="w-full h-full"
            />
          </div>
        </section>

        {/* COLONNA DESTRA: CHAT MULTI-AGENTE IN STREAMING */}
        <section
          className={`lg:col-span-6 xl:col-span-5 flex-col h-full bg-slate-950 overflow-hidden ${
            mobileTab === 'chat' ? 'flex' : 'hidden lg:flex'
          }`}
        >
          {/* Domande rapide per testare i 3 agenti con un tocco in fabbrica */}
          <div className="px-4 py-2.5 bg-slate-900/60 border-b border-slate-800 flex items-center gap-2 overflow-x-auto shrink-0">
            <Sparkles className="w-4 h-4 text-blue-400 shrink-0" />
            <button
              onClick={() => handleSend('Come sostituisco la testa di tappatura?')}
              className="text-xs px-3 py-1.5 rounded-full bg-slate-800 hover:bg-slate-700 border border-slate-700 whitespace-nowrap cursor-pointer"
            >
              📘 Sostituzione testa (Doc)
            </button>
            <button
              onClick={() => handleSend('Qual è lo stato attuale della coppia?')}
              className="text-xs px-3 py-1.5 rounded-full bg-slate-800 hover:bg-slate-700 border border-slate-700 whitespace-nowrap cursor-pointer"
            >
              📊 Stato coppia (Telemetry)
            </button>
            <button
              onClick={() => handleSend('Quali sono gli ultimi ordini e il contratto?')}
              className="text-xs px-3 py-1.5 rounded-full bg-slate-800 hover:bg-slate-700 border border-slate-700 whitespace-nowrap cursor-pointer"
            >
              📦 Ordini e contratto (Business)
            </button>
          </div>

          {/* Lista Messaggi */}
          <div className="flex-1 overflow-y-auto p-4 space-y-4">
            {messages.map((msg) => {
              const isUser = msg.role === 'user';
              const agentInfo = msg.agent ? AGENT_META[msg.agent] : null;

              return (
                <div
                  key={msg.id}
                  className={`flex flex-col ${isUser ? 'items-end' : 'items-start'}`}
                >
                  {/* Badge Agente sopra la bolla dell'assistente */}
                  {!isUser && agentInfo && (
                    <div
                      className={`inline-flex items-center gap-1.5 px-2.5 py-1 mb-1.5 rounded-full text-xs font-semibold border ${agentInfo.badgeClass}`}
                    >
                      {agentInfo.icon}
                      <span>{agentInfo.label}</span>
                    </div>
                  )}

                  {/* Bolla del messaggio */}
                  <div
                    className={`max-w-[90%] sm:max-w-[85%] rounded-2xl px-4 py-3 text-sm leading-relaxed ${
                      isUser
                        ? 'bg-blue-600 text-white rounded-br-none'
                        : 'bg-slate-900 text-slate-100 border border-slate-800 rounded-bl-none'
                    }`}
                  >
                    <p className="whitespace-pre-wrap">
                      {msg.content || (msg.isStreaming ? ' Elaborazione in corso...' : '')}
                      {msg.isStreaming && (
                        <span className="inline-block w-2 h-4 ml-1 bg-blue-400 animate-pulse align-middle" />
                      )}
                    </p>

                    {/* Citazioni cliccabili (Eventi 'source') */}
                    {msg.sources && msg.sources.length > 0 && (
                      <div className="mt-3 pt-2.5 border-t border-slate-800 flex flex-wrap gap-2">
                        {msg.sources.map((src, idx) => (
                          <button
                            key={`${src.doc}-${src.page}-${idx}`}
                            onClick={() => handleJumpToPage(src.doc, src.page)}
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-blue-600/20 hover:bg-blue-600/30 text-blue-300 border border-blue-500/30 transition cursor-pointer"
                          >
                            <BookOpen className="w-3.5 h-3.5" />
                            <span>
                              {src.doc} • Vai a Pag. {src.page}
                            </span>
                          </button>
                        ))}
                      </div>
                    )}

                    {/* Metriche di latenza (TTFT e Tempo Totale) */}
                    {!isUser && msg.totalMs !== undefined && (
                      <div className="mt-2 text-[11px] text-slate-500 font-mono">
                        TTFT: {msg.ttftMs} ms • Totale: {msg.totalMs} ms
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
            <div ref={messagesEndRef} />
          </div>

          {/* Barra di Input (Pulsanti grandi per uso su smartphone in fabbrica) */}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              handleSend();
            }}
            className="p-3 bg-slate-900 border-t border-slate-800 flex items-center gap-2 shrink-0"
          >
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder={`Chiedi per ${machineId} (es. coppia, manuale, ordini)...`}
              disabled={isSending}
              className="flex-1 bg-slate-950 text-slate-100 placeholder-slate-500 text-sm sm:text-base px-4 py-3.5 rounded-xl border border-slate-800 focus:outline-none focus:border-blue-500"
            />
            <button
              type="submit"
              disabled={isSending || !input.trim()}
              className="px-5 py-3.5 rounded-xl bg-blue-600 hover:bg-blue-500 disabled:opacity-40 text-white font-semibold flex items-center gap-2 transition cursor-pointer"
            >
              <Send className="w-5 h-5" />
              <span className="hidden sm:inline">Invia</span>
            </button>
          </form>
        </section>
      </main>

      {/* MODALE QR CODE */}
      {showQrModal && (
        <div
          className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"
          onClick={() => setShowQrModal(false)}
        >
          <div
            className="bg-slate-900 border border-slate-800 rounded-2xl p-6 max-w-sm w-full text-center space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-center gap-2 text-blue-400 font-bold">
              <Bot className="w-5 h-5" />
              <span>QR Code Macchina {machineId}</span>
            </div>
            <p className="text-xs text-slate-400">
              Scansiona per aprire <code className="text-blue-300">/machine/{machineId}/manual</code>
            </p>
            <div className="bg-white p-4 rounded-xl inline-block">
              <img
                src={`${GATEWAY_URL}/api/qr/${machineId}`}
                alt={`QR ${machineId}`}
                className="w-48 h-48 mx-auto"
              />
            </div>
            <div>
              <button
                onClick={() => setShowQrModal(false)}
                className="w-full py-2.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-sm font-semibold cursor-pointer"
              >
                Chiudi
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/machine/:id/manual" element={<MachineWorkspace />} />
        <Route path="*" element={<Navigate to="/machine/EQ-001/manual" replace />} />
      </Routes>
    </BrowserRouter>
  );
}