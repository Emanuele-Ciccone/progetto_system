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

function MachineWorkspace() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const machineId = id || 'MCH-0004';
  
  const [userId, setUserId] = useState<string>('USR-012');
  const [sessionId, setSessionId] = useState<string>(() => localStorage.getItem(`arol_session_${machineId}`) || `sess-${Date.now()}`);
  const [useMock, setUseMock] = useState<boolean>(true);
  const [mobileTab, setMobileTab] = useState<'chat' | 'pdf'>('chat');
  const [pdfPage, setPdfPage] = useState<number>(1);
  const [pdfDoc, setPdfDoc] = useState<string>('17478_manual_EN.pdf');
  const [showQrModal, setShowQrModal] = useState<boolean>(false);

  const [messages, setMessages] = useState<ChatMessage[]>([
    { id: 'welcome', role: 'assistant', content: `Connesso alla macchina ${machineId} come utente ${userId}.`, agent: 'documentation' },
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
      else await streamGatewayChat({ sessionId, userId, machineId, message: textToSend }, handleSSEEvent, handleLatency);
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
              <select value={userId} onChange={(e) => setUserId(e.target.value)} className="bg-slate-800 text-xs font-mono font-semibold px-2 py-1 rounded border border-slate-700 text-amber-400">
                <option value="USR-001">USR-001 (Full)</option>
                <option value="USR-012">USR-012 (Tech)</option>
              </select>
            </div>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button onClick={() => setUseMock(!useMock)} className={`flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-semibold border ${useMock ? 'bg-amber-500/15 text-amber-300 border-amber-500/40' : 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'}`}>
            {useMock ? <WifiOff className="w-4 h-4" /> : <Wifi className="w-4 h-4" />} {useMock ? 'Mock' : 'Live'}
          </button>
          <button onClick={() => setShowQrModal(true)} className="flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs bg-slate-800 border border-slate-700"><QrCode className="w-4 h-4 text-blue-400" /> QR</button>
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

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/machines/:id" element={<MachineWorkspace />} />
        <Route path="*" element={<Navigate to="/machines/MCH-0004" replace />} />
      </Routes>
    </BrowserRouter>
  );
}