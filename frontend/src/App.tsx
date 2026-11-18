import React, { useEffect, useRef, useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes, useNavigate, useParams } from 'react-router-dom';
import { Activity, BookOpen, Bot, Briefcase, Cpu, FileText, MessageSquare, QrCode, Send, Sparkles, Wifi, WifiOff, AlertTriangle } from 'lucide-react';
import { type AgentType, GATEWAY_URL, type SourceCitation, type SSEEvent, streamGatewayChat, streamMockChat } from './sseClient';

interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  agent?: AgentType;
  sources?: SourceCitation[];
  isStreaming?: boolean;
  isDenied?: boolean;
  ttftMs?: number;
  totalMs?: number;
}

const AGENT_META: Record<AgentType, { label: string; badgeClass: string; icon: React.ReactNode }> = {
  documentation: { label: 'Doc-Agent (Manuali)', badgeClass: 'bg-blue-600/20 text-blue-300 border-blue-500/40', icon: <BookOpen className="w-3.5 h-3.5" /> },
  telemetry: { label: 'Telemetry-Agent (IoT)', badgeClass: 'bg-emerald-600/20 text-emerald-300 border-emerald-500/40', icon: <Activity className="w-3.5 h-3.5" /> },
  commercial: { label: 'Commercial-Agent (Ordini)', badgeClass: 'bg-amber-600/20 text-amber-300 border-amber-500/40', icon: <Briefcase className="w-3.5 h-3.5" /> },
};

// --- NUOVO COMPONENTE: Schermata di Login ---
function LoginScreen({ onLoginSuccess }: { onLoginSuccess: (userId: string, role: string) => void }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [isLoading, setIsLoading] = useState(false);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsLoading(true);
    setError('');

    try {
      const res = await fetch(`${GATEWAY_URL}/api/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password })
      });

      if (!res.ok) throw new Error('Credenziali non valide');

      const data = await res.json();
      onLoginSuccess(data.user_id, data.role);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Errore di login');
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="flex items-center justify-center h-screen bg-slate-950 px-4">
      <form onSubmit={handleLogin} className="w-full max-w-sm bg-slate-900 border border-slate-800 p-8 rounded-2xl shadow-xl">
        <div className="flex justify-center mb-6 text-blue-500">
          <Cpu className="w-12 h-12" />
        </div>
        <h2 className="text-2xl font-bold text-white text-center mb-6">AROL Accesso Flotta</h2>
        
        {error && <div className="mb-4 p-3 bg-red-900/40 border border-red-800 text-red-300 text-sm rounded-lg text-center">{error}</div>}

        <div className="space-y-4 mb-6">
          <input
            type="text"
            placeholder="Nome Utente (es. tech)"
            value={username}
            onChange={e => setUsername(e.target.value)}
            className="w-full bg-slate-950 text-slate-100 px-4 py-3 rounded-xl border border-slate-800 focus:border-blue-500 outline-none"
            required
          />
          <input
            type="password"
            placeholder="Password (es. tech123)"
            value={password}
            onChange={e => setPassword(e.target.value)}
            className="w-full bg-slate-950 text-slate-100 px-4 py-3 rounded-xl border border-slate-800 focus:border-blue-500 outline-none"
            required
          />
        </div>
        <button
          type="submit"
          disabled={isLoading}
          className="w-full py-3 bg-blue-600 hover:bg-blue-500 text-white font-bold rounded-xl transition"
        >
          {isLoading ? 'Autenticazione...' : 'Accedi'}
        </button>
      </form>
    </div>
  );
}

function MachineWorkspace({ user }: { user: { id: string, role: string } }) {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const machineId = id || 'MCH-0004';
  
// 2. RIMUOVAMO: const [userId, setUserId] = useState<string>('USR-012');
  // Usiamo direttamente user.id passato dalle props

  const [sessionId, setSessionId] = useState<string>(() => localStorage.getItem(`arol_session_${machineId}`) || `sess-${Date.now()}`);
  const [useMock, setUseMock] = useState<boolean>(true);
  const [mobileTab, setMobileTab] = useState<'chat' | 'pdf'>('chat');
  const [pdfPage, setPdfPage] = useState<number>(1);
  const [pdfDoc, setPdfDoc] = useState<string>('17478_manual_EN.pdf');
  const [showQrModal, setShowQrModal] = useState<boolean>(false);

  // 3. Aggiorniamo il messaggio di benvenuto per usare user.id e user.role reali
  const [messages, setMessages] = useState<ChatMessage[]>([
    { id: 'welcome', role: 'assistant', content: `Connesso alla macchina ${machineId} come utente ${user.id} (Ruolo: ${user.role}).`, agent: 'documentation' },
  ]);
  const [input, setInput] = useState<string>('');
  const [isSending, setIsSending] = useState<boolean>(false);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    localStorage.setItem(`arol_session_${machineId}`, sessionId);
  }, [machineId, sessionId]);

  useEffect(() => { messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' }); }, [messages]);

  const handleSend = async (customPrompt?: string) => {
    const textToSend = (customPrompt ?? input).trim();
    if (!textToSend || isSending) return;

    const userMsg: ChatMessage = { id: `u-${Date.now()}`, role: 'user', content: textToSend };
    const assistantMsgId = `a-${Date.now() + 1}`;
    const placeholderAssistant: ChatMessage = { id: assistantMsgId, role: 'assistant', content: '', sources: [], isStreaming: true };

    setMessages((prev) => [...prev, userMsg, placeholderAssistant]);
    if (!customPrompt) setInput('');
    setIsSending(true);

    const handleSSEEvent = (ev: SSEEvent) => {
      setMessages((prev) => prev.map((m) => {
        if (m.id !== assistantMsgId) return m;
        if (ev.type === 'agent') return { ...m, agent: ev.name };
        if (ev.type === 'token') return { ...m, content: m.content + ev.text };
        if (ev.type === 'denied') return { ...m, content: `ACCESSO NEGATO (${ev.domain}): ${ev.message}`, isDenied: true };
        if (ev.type === 'source') return { ...m, sources: [...(m.sources || []), { doc: ev.doc, page: ev.page }] };
        if (ev.type === 'done') return { ...m, isStreaming: false };
        return m;
      }));
    };

    const handleLatency = (ttftMs: number, totalMs: number) => {
      setMessages((prev) => prev.map((m) => m.id === assistantMsgId ? { ...m, ttftMs, totalMs, isStreaming: false } : m));
    };

    try {
      if (useMock) await streamMockChat(textToSend, handleSSEEvent, handleLatency);
      else await streamGatewayChat({ sessionId, userId: user.id, machineId, message: textToSend }, handleSSEEvent, handleLatency);
    } catch (err) {
      setMessages((prev) => prev.map((m) => m.id === assistantMsgId ? { ...m, content: `Errore Gateway: ${err}`, isStreaming: false } : m));
    } finally {
      setIsSending(false);
    }
  };

  return (
    <div className="flex flex-col h-screen bg-slate-950 text-slate-100 font-sans">
      <header className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 bg-slate-900 border-b border-slate-800 shrink-0">
        <div className="flex items-center gap-3">
          <div className="p-2 rounded-lg bg-blue-600 text-white"><Cpu className="w-5 h-5" /></div>
          <div className="flex flex-col gap-1">
            <div className="flex items-center gap-2">
              <select value={machineId} onChange={(e) => navigate(`/machines/${e.target.value}`)} className="bg-slate-800 text-xs font-mono font-semibold px-2 py-1 rounded border border-slate-700 text-blue-400">
                <option value="MCH-0001">MCH-0001</option>
                <option value="MCH-0004">MCH-0004</option>
                <option value="MCH-0008">MCH-0008</option>
              </select>
                  <div className="bg-slate-800 text-xs font-mono font-semibold px-3 py-1.5 rounded border border-slate-700 text-amber-400 flex items-center gap-2">
                <span>{user.id}</span>
                <span className="opacity-50">|</span>
                <span className="uppercase text-[10px] tracking-wider">{user.role}</span>
              </div>
            </div>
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

      <main className="flex-1 grid grid-cols-1 lg:grid-cols-12 overflow-hidden">
        <section className="hidden lg:flex lg:col-span-7 flex-col bg-slate-900 border-r border-slate-800 h-full">
           <embed src={`${GATEWAY_URL}/api/manuals/${encodeURIComponent(pdfDoc)}#page=${pdfPage}`} type="application/pdf" className="w-full h-full" />
        </section>

        <section className="flex-1 flex flex-col h-full bg-slate-950 lg:col-span-5">
          <div className="px-4 py-2 bg-slate-900 border-b border-slate-800 flex gap-2 overflow-x-auto shrink-0">
            <button onClick={() => handleSend('Come risolvo gli allarmi?')} className="text-xs px-3 py-1.5 rounded-full bg-slate-800 border border-slate-700 whitespace-nowrap">📘 Allarmi</button>
            <button onClick={() => handleSend('Mostrami i prezzi dei ricambi')} className="text-xs px-3 py-1.5 rounded-full bg-slate-800 border border-slate-700 whitespace-nowrap">📦 Prezzi (Test Denied)</button>
          </div>

          <div className="flex-1 overflow-y-auto p-4 space-y-4">
            {messages.map((msg) => {
              const isUser = msg.role === 'user';
              const agentInfo = msg.agent ? AGENT_META[msg.agent] : null;
              return (
                <div key={msg.id} className={`flex flex-col ${isUser ? 'items-end' : 'items-start'}`}>
                  {!isUser && agentInfo && !msg.isDenied && (
                    <div className={`inline-flex items-center gap-1.5 px-2.5 py-1 mb-1.5 rounded-full text-xs font-semibold border ${agentInfo.badgeClass}`}>{agentInfo.icon} {agentInfo.label}</div>
                  )}
                  <div className={`max-w-[85%] rounded-2xl px-4 py-3 text-sm leading-relaxed ${isUser ? 'bg-blue-600 text-white rounded-br-none' : msg.isDenied ? 'bg-red-900/40 text-red-200 border border-red-800 rounded-bl-none' : 'bg-slate-900 text-slate-100 border border-slate-800 rounded-bl-none'}`}>
                    {msg.isDenied && <AlertTriangle className="w-4 h-4 inline mr-2 text-red-400" />}
                    <p className="whitespace-pre-wrap">{msg.content}</p>
                  </div>
                </div>
              );
            })}
            <div ref={messagesEndRef} />
          </div>

          <form onSubmit={(e) => { e.preventDefault(); handleSend(); }} className="p-3 bg-slate-900 border-t border-slate-800 flex gap-2">
            <input type="text" value={input} onChange={(e) => setInput(e.target.value)} placeholder="Messaggio..." className="flex-1 bg-slate-950 text-slate-100 px-4 py-3 rounded-xl border border-slate-800" />
            <button type="submit" disabled={isSending || !input.trim()} className="px-5 rounded-xl bg-blue-600 text-white font-semibold flex items-center"><Send className="w-5 h-5" /></button>
          </form>
        </section>
      </main>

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
        Scansiona per aprire <code className="text-blue-300">/machines/{machineId}</code>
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

// --- AGGIORNAMENTO: App Principale ---
export default function App() {
  const [currentUser, setCurrentUser] = useState<{ id: string, role: string } | null>(null);

  return (
    <BrowserRouter>
      {/* Se l'utente non è loggato, mostra sempre il Login, indipendentemente dall'URL del QR */}
      {!currentUser ? (
        <LoginScreen onLoginSuccess={(id, role) => setCurrentUser({ id, role })} />
      ) : (
        <Routes>
          {/* Passiamo l'utente loggato al Workspace */}
          <Route path="/machines/:id" element={<MachineWorkspace user={currentUser} />} />
          <Route path="*" element={<Navigate to="/machines/MCH-0004" replace />} />
        </Routes>
      )}
    </BrowserRouter>
  );
}