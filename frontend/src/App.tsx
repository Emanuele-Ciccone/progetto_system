import React, { useEffect, useRef, useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes, useNavigate, useParams } from 'react-router-dom';
import { QrScannerModal } from './QrScannerModal';
import {
  Activity,
  AlertTriangle,
  BookOpen,
  Bot,
  Briefcase,
  Building2,
  Camera,
  Cpu,
  Download,
  ExternalLink,
  FileText,
  LogOut,
  MessageSquare,
  QrCode,
  Send,
  ShieldAlert,
  Sparkles,
  Trash2,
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

interface AuthUser {
  session_token: string;
  user_id: string;
  company_id: string;
  company_name: string;
  first_name: string;
  last_name: string;
  email: string;
  job_title: string;
  visibility: 'full' | 'technician' | 'commercial';
}

interface MachineItem {
  machineId: string;
  companyId: string;
  modelId: string;
  serialNumber: string;
  plantLocation: string;
  configurationProfile: string;
  modelCode?: string;
}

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

const AGENT_META: Record<
  AgentType,
  { label: string; badgeClass: string; icon: React.ReactNode }
> = {
  documentation: {
    label: 'Doc-Agent (Manuali)',
    badgeClass: 'bg-blue-600/20 text-blue-300 border-blue-500/40',
    icon: <BookOpen className="w-3.5 h-3.5" />,
  },
  telemetry: {
    label: 'Telemetry-Agent (IoT)',
    badgeClass: 'bg-emerald-600/20 text-emerald-300 border-emerald-500/40',
    icon: <Activity className="w-3.5 h-3.5" />,
  },
  commercial: {
    label: 'Commercial-Agent (Ordini)',
    badgeClass: 'bg-amber-600/20 text-amber-300 border-amber-500/40',
    icon: <Briefcase className="w-3.5 h-3.5" />,
  },
};

const QUICK_TEST_ACCOUNTS = [
  { label: 'USR-011 (Full · CMP-003)', email: 'nuria.castellon@ebro.example' },
  { label: 'USR-012 (Tech · CMP-003)', email: 'joaquin.peralta@ebro.example' },
  { label: 'USR-014 (Comm · CMP-003)', email: 'ignacio.rueda@ebro.example' },
  { label: 'USR-018 (No Macchine · CMP-005)', email: 'mariana.esteves@cascais.example' },
];

// --- SCHERMATA DI LOGIN ---
function LoginScreen({
  onLoginSuccess,
  onOpenScanner,
  pendingMachineId,
}: {
  onLoginSuccess: (user: AuthUser) => void;
  onOpenScanner: () => void;
  pendingMachineId: string | null;
}) {
  const [email, setEmail] = useState('nuria.castellon@ebro.example');
  const [password, setPassword] = useState('arol2026');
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
        body: JSON.stringify({ email: email.trim(), password }),
      });

      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || 'Credenziali non valide');
      }

      const data = (await res.json()) as AuthUser;
      onLoginSuccess(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Errore di connessione al Gateway');
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="flex items-center justify-center min-h-screen bg-slate-950 px-4 py-8">
      <div className="w-full max-w-md bg-slate-900 border border-slate-800 p-8 rounded-2xl shadow-xl space-y-6">
        <div className="text-center space-y-2">
          <div className="inline-flex p-3 rounded-xl bg-blue-600/20 text-blue-400 border border-blue-500/30">
            <Cpu className="w-9 h-9" />
          </div>
          <h2 className="text-2xl font-bold text-white">AROL Fleet Assistant</h2>
          <p className="text-xs text-slate-400">
            Accedi con la tua email aziendale (password di test:{' '}
            <code className="text-blue-300">arol2026</code>)
          </p>
        </div>

        {pendingMachineId && (
          <div className="p-3 bg-blue-950/60 border border-blue-700/60 text-blue-200 text-xs rounded-xl text-center">
            Macchina rilevata: <strong className="font-mono">{pendingMachineId}</strong>. Effettua il
            login per aprirla.
          </div>
        )}

        {error && (
          <div className="p-3 bg-red-900/40 border border-red-800 text-red-200 text-sm rounded-xl text-center">
            {error}
          </div>
        )}

        <form onSubmit={handleLogin} className="space-y-4">
          <div>
            <label className="block text-xs font-medium text-slate-400 mb-1.5">
              Email aziendale
            </label>
            <input
              type="email"
              placeholder="es. joaquin.peralta@ebro.example"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="w-full bg-slate-950 text-slate-100 px-4 py-3 rounded-xl border border-slate-800 focus:border-blue-500 outline-none text-sm"
              required
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-400 mb-1.5">Password</label>
            <input
              type="password"
              placeholder="arol2026"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full bg-slate-950 text-slate-100 px-4 py-3 rounded-xl border border-slate-800 focus:border-blue-500 outline-none text-sm"
              required
            />
          </div>

          <button
            type="submit"
            disabled={isLoading}
            className="w-full py-3 bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white font-bold rounded-xl transition cursor-pointer"
          >
            {isLoading ? 'Autenticazione...' : 'Accedi'}
          </button>
        </form>

        <button
          type="button"
          onClick={onOpenScanner}
          className="w-full py-2.5 px-4 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 text-sm font-semibold flex items-center justify-center gap-2 transition cursor-pointer"
        >
          <Camera className="w-4 h-4 text-blue-400" />
          <span>Scansiona QR Macchina</span>
        </button>

        {/* Selezione rapida account per test */}
        <div className="pt-4 border-t border-slate-800 space-y-2">
          <p className="text-[11px] uppercase tracking-wider text-slate-500 font-semibold">
            Account rapidi di test
          </p>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            {QUICK_TEST_ACCOUNTS.map((acc) => (
              <button
                key={acc.email}
                type="button"
                onClick={() => {
                  setEmail(acc.email);
                  setPassword('arol2026');
                  setError('');
                }}
                className="text-left text-xs px-3 py-2 rounded-lg bg-slate-950 hover:bg-slate-800 text-slate-300 border border-slate-800 transition cursor-pointer"
              >
                {acc.label}
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

// --- WORKSPACE PRINCIPALE ---
function MachineWorkspace({
  user,
  onLogout,
  setShowScanner,
  installPrompt,
  onInstallPwa,
}: {
  user: AuthUser;
  onLogout: () => void;
  showScanner: boolean;
  setShowScanner: React.Dispatch<React.SetStateAction<boolean>>;
  installPrompt: any;
  onInstallPwa: () => void;
}) {
  const { id } = useParams<{ id?: string }>();
  const navigate = useNavigate();

  const [machines, setMachines] = useState<MachineItem[]>([]);
  const [loadingMachines, setLoadingMachines] = useState<boolean>(true);
  const [machinesError, setMachinesError] = useState<string>('');

  const [useMock, setUseMock] = useState<boolean>(true);
  const [mobileTab, setMobileTab] = useState<'chat' | 'pdf'>('chat');
  const [pdfPage, setPdfPage] = useState<number>(1);
  const [showQrModal, setShowQrModal] = useState<boolean>(false);

  const [sessionId, setSessionId] = useState<string>(`sess-${Date.now()}`);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState<string>('');
  const [isSending, setIsSending] = useState<boolean>(false);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  // Carica le macchine autorizzate per l'azienda dell'utente
  useEffect(() => {
    let active = true;
    setLoadingMachines(true);
    setMachinesError('');

    fetch(`${GATEWAY_URL}/api/machines?user_id=${encodeURIComponent(user.user_id)}`)
      .then(async (res) => {
        if (!res.ok) throw new Error(`Errore caricamento macchine (${res.status})`);
        return res.json();
      })
      .then((data) => {
        if (!active) return;
        const list: MachineItem[] = data.machines || [];
        setMachines(list);
        // Se non c'è un :id nell'URL ma l'azienda ha macchine, apre la prima
        if (!id && list.length > 0) {
          navigate(`/machines/${list[0].machineId}`, { replace: true });
        }
      })
      .catch((err) => {
        if (!active) return;
        setMachinesError(err instanceof Error ? err.message : 'Errore caricamento macchine');
      })
      .finally(() => {
        if (active) setLoadingMachines(false);
      });

    return () => {
      active = false;
    };
  }, [user.user_id, id, navigate]);

  const activeMachine = machines.find((m) => m.machineId === id) || null;
  const isUnauthorizedMachine =
    !loadingMachines && Boolean(id) && machines.length > 0 && !activeMachine;

  // Carica sessione e cronologia persistente quando cambia macchina
  useEffect(() => {
    if (!activeMachine) return;
    let active = true;

    const storageKey = `arol_session_${user.user_id}_${activeMachine.machineId}`;
    const existing = localStorage.getItem(storageKey) || `sess-${Date.now()}`;
    localStorage.setItem(storageKey, existing);
    setSessionId(existing);
    setPdfPage(1);

    const welcomeMsg: ChatMessage = {
      id: `welcome-${activeMachine.machineId}`,
      role: 'assistant',
      content: `Connesso a ${activeMachine.machineId} (S/N ${activeMachine.serialNumber} · ${
        activeMachine.modelCode || activeMachine.modelId
      }) come ${user.first_name} ${user.last_name} [${user.visibility}].`,
      agent: 'documentation',
    };

    fetch(
      `${GATEWAY_URL}/api/history/${encodeURIComponent(existing)}?user_id=${encodeURIComponent(
        user.user_id
      )}`
    )
      .then((res) => (res.ok ? res.json() : { history: [] }))
      .then((data) => {
        if (!active) return;
        const saved: ChatMessage[] = data.history || [];
        setMessages(saved.length > 0 ? [welcomeMsg, ...saved] : [welcomeMsg]);
      })
      .catch(() => {
        if (active) setMessages([welcomeMsg]);
      });

    return () => {
      active = false;
    };
  }, [activeMachine?.machineId, user.user_id]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  const handleJumpToPage = (page: number) => {
    setPdfPage(page);
    setMobileTab('pdf');
  };

  const handleClearChat = async () => {
    if (!activeMachine || isSending) return;
    try {
      await fetch(
        `${GATEWAY_URL}/api/history/${encodeURIComponent(sessionId)}?user_id=${encodeURIComponent(
          user.user_id
        )}`,
        { method: 'DELETE' }
      );
    } catch {
      // Anche se il gateway non risponde, puliamo comunque la UI
    }
    setMessages([
      {
        id: `welcome-${activeMachine.machineId}-${Date.now()}`,
        role: 'assistant',
        content: `Connesso a ${activeMachine.machineId} (S/N ${activeMachine.serialNumber} · ${
          activeMachine.modelCode || activeMachine.modelId
        }) come ${user.first_name} ${user.last_name} [${user.visibility}].`,
        agent: 'documentation',
      },
    ]);
  };

  const handleSend = async (customPrompt?: string) => {
    if (!activeMachine) return;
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
          if (ev.type === 'agent') return { ...m, agent: ev.name };
          if (ev.type === 'token') return { ...m, content: m.content + ev.text };
          if (ev.type === 'denied') {
            return {
              ...m,
              content: `ACCESSO NEGATO (${ev.domain}): ${ev.message}`,
              isDenied: true,
            };
          }
          if (ev.type === 'source') {
            const exists = m.sources?.some((s) => s.doc === ev.doc && s.page === ev.page);
            const nextSources = exists
              ? m.sources
              : [...(m.sources || []), { doc: ev.doc, page: ev.page }];
            return { ...m, sources: nextSources };
          }
          if (ev.type === 'done') return { ...m, isStreaming: false };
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
          {
            sessionId,
            userId: user.user_id,
            machineId: activeMachine.machineId,
            message: textToSend,
          },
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
                content: `Errore Gateway: ${err instanceof Error ? err.message : 'errore di rete'}`,
                isStreaming: false,
              }
            : m
        )
      );
    } finally {
      setIsSending(false);
    }
  };

  // --- HEADER COMUNE ---
  const headerBar = (
    <header className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 bg-slate-900 border-b border-slate-800 shrink-0">
      <div className="flex flex-wrap items-center gap-2.5">
        <div className="p-2 rounded-lg bg-blue-600 text-white">
          <Cpu className="w-5 h-5" />
        </div>

        {machines.length > 0 && (
          <select
            value={activeMachine?.machineId || ''}
            onChange={(e) => navigate(`/machines/${e.target.value}`)}
            className="bg-slate-800 text-xs font-mono font-semibold px-2.5 py-1.5 rounded-lg border border-slate-700 text-blue-400 cursor-pointer"
          >
            {isUnauthorizedMachine && <option value="">Seleziona macchina...</option>}
            {machines.map((m) => (
              <option key={m.machineId} value={m.machineId}>
                {m.machineId} · S/N {m.serialNumber}
              </option>
            ))}
          </select>
        )}

        <div className="bg-slate-800 text-xs font-mono font-semibold px-3 py-1.5 rounded-lg border border-slate-700 text-amber-400 flex items-center gap-2">
          <span>{user.user_id}</span>
          <span className="opacity-40">|</span>
          <span className="text-slate-300">{user.company_id}</span>
          <span className="opacity-40">|</span>
          <span className="uppercase text-[10px] tracking-wider">{user.visibility}</span>
        </div>
      </div>

      <div className="flex items-center gap-2">
        {activeMachine && (
          <>
            <button
              onClick={() => setUseMock(!useMock)}
              className={`flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-semibold border transition cursor-pointer ${
                useMock
                  ? 'bg-amber-500/15 text-amber-300 border-amber-500/40'
                  : 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
              }`}
              title="Passa tra stream simulato (Mock) e Gateway reale"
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

            <button
              onClick={() => setShowScanner(true)}
              className="hidden lg:inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-blue-600 hover:bg-blue-500 text-white text-xs font-semibold transition cursor-pointer"
              title="Scansiona il QR code di una macchina"
            >
              <Camera className="w-4 h-4" />
              <span>Scansiona QR</span>
            </button>

            {installPrompt && (
              <button
                onClick={onInstallPwa}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold transition cursor-pointer"
                title="Installa AROL Mobile sulla schermata Home"
              >
                <Download className="w-4 h-4" />
                <span className="hidden sm:inline">Installa App</span>
              </button>
            )}
          </>
        )}

        <button
          onClick={onLogout}
          className="flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-red-950/60 text-slate-300 hover:text-red-200 border border-slate-700 transition cursor-pointer"
          title="Esci dalla sessione"
        >
          <LogOut className="w-4 h-4" />
          <span className="hidden sm:inline">Esci</span>
        </button>
      </div>
    </header>
  );

  // --- STATO: CARICAMENTO ---
  if (loadingMachines) {
    return (
      <div className="flex flex-col h-screen bg-slate-950 text-slate-100">
        {headerBar}
        <div className="flex-1 flex items-center justify-center text-slate-400 text-sm">
          Caricamento flotta aziendale ({user.company_name})...
        </div>
      </div>
    );
  }

  // --- STATO: ERRORE DI RETE ---
  if (machinesError) {
    return (
      <div className="flex flex-col h-screen bg-slate-950 text-slate-100">
        {headerBar}
        <div className="flex-1 flex items-center justify-center p-6">
          <div className="max-w-md w-full bg-slate-900 border border-red-800/60 rounded-2xl p-6 text-center space-y-3">
            <AlertTriangle className="w-10 h-10 text-red-400 mx-auto" />
            <h2 className="text-lg font-bold">Errore Gateway</h2>
            <p className="text-sm text-slate-400">{machinesError}</p>
          </div>
        </div>
      </div>
    );
  }

  // --- STATO: AZIENDA SENZA MACCHINE (ES. CMP-005: USR-018, USR-019) ---
  if (machines.length === 0) {
    return (
      <div className="flex flex-col h-screen bg-slate-950 text-slate-100">
        {headerBar}
        <div className="flex-1 flex items-center justify-center p-6">
          <div className="max-w-md w-full bg-slate-900 border border-slate-800 rounded-2xl p-8 text-center space-y-4">
            <div className="inline-flex p-3 rounded-xl bg-slate-800 text-amber-400">
              <Building2 className="w-8 h-8" />
            </div>
            <h2 className="text-xl font-bold">Nessuna macchina installata</h2>
            <p className="text-sm text-slate-400 leading-relaxed">
              L&apos;azienda <strong className="text-slate-200">{user.company_name}</strong> (
              {user.company_id}) non ha ancora macchine registrate nel parco installato.
            </p>
            <p className="text-xs text-slate-500">
              Utente: {user.first_name} {user.last_name} ({user.job_title})
            </p>
            <button
              onClick={onLogout}
              className="w-full py-2.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-sm font-semibold transition cursor-pointer"
            >
              Cambia account
            </button>
          </div>
        </div>
      </div>
    );
  }

  // --- STATO: MACCHINA DI UN'ALTRA AZIENDA (403) ---
  if (isUnauthorizedMachine) {
    return (
      <div className="flex flex-col h-screen bg-slate-950 text-slate-100">
        {headerBar}
        <div className="flex-1 flex items-center justify-center p-6">
          <div className="max-w-md w-full bg-slate-900 border border-red-800/60 rounded-2xl p-8 text-center space-y-4">
            <ShieldAlert className="w-10 h-10 text-red-400 mx-auto" />
            <h2 className="text-xl font-bold text-red-200">Accesso negato (403)</h2>
            <p className="text-sm text-slate-400">
              La macchina <code className="text-red-300">{id}</code> non appartiene a{' '}
              <strong className="text-slate-200">{user.company_name}</strong>.
            </p>
            <button
              onClick={() => navigate(`/machines/${machines[0].machineId}`, { replace: true })}
              className="w-full py-2.5 rounded-xl bg-blue-600 hover:bg-blue-500 text-white text-sm font-semibold transition cursor-pointer"
            >
              Vai alla tua macchina ({machines[0].machineId})
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (!activeMachine) return null;

  const pdfUrl = `${GATEWAY_URL}/api/machines/${encodeURIComponent(
    activeMachine.machineId
  )}/manual?user_id=${encodeURIComponent(user.user_id)}#page=${pdfPage}`;

  return (
    <div className="flex flex-col h-dvh bg-slate-950 text-slate-100 font-sans pb-14 lg:pb-0">
      {headerBar}

      {/* CONTENUTO PRINCIPALE */}
      <main className="flex-1 grid grid-cols-1 lg:grid-cols-12 overflow-hidden">
        {/* COLONNA SINISTRA: PDF MANUALE REALE */}
        <section
          className={`lg:col-span-6 xl:col-span-7 flex-col bg-slate-900 border-r border-slate-800 h-full overflow-hidden ${
            mobileTab === 'pdf' ? 'flex' : 'hidden lg:flex'
          }`}
        >
          <div className="flex items-center justify-between gap-2 px-4 py-2.5 bg-slate-900 border-b border-slate-800 text-xs text-slate-300">
            <div className="flex items-center gap-2 truncate">
              <FileText className="w-4 h-4 text-blue-400 shrink-0" />
              <span className="truncate">
                <strong className="text-white">{activeMachine.serialNumber}_manual_EN.pdf</strong>{' '}
                <span className="text-slate-400">· {activeMachine.plantLocation}</span>
              </span>
            </div>
            <div className="flex items-center gap-1.5 shrink-0">
              <span className="px-2 py-0.5 rounded bg-blue-500/20 text-blue-300 font-mono">
                Pag. {pdfPage}
              </span>
              <button
                onClick={() => setPdfPage((p) => Math.max(1, p - 1))}
                className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700 cursor-pointer"
                aria-label="Pagina precedente"
              >
                -
              </button>
              <button
                onClick={() => setPdfPage((p) => p + 1)}
                className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700 cursor-pointer"
                aria-label="Pagina successiva"
              >
                +
              </button>
              <a
                href={pdfUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-blue-300 font-medium border border-slate-700"
                title="Apri manuale PDF a schermo intero"
              >
                <ExternalLink className="w-3.5 h-3.5" />
                <span>Apri PDF</span>
              </a>
            </div>
          </div>

          <div className="flex-1 bg-slate-950 relative">
            <embed key={pdfUrl} src={pdfUrl} type="application/pdf" className="w-full h-full" />
          </div>
        </section>

        {/* COLONNA DESTRA: CHAT MULTI-AGENTE */}
        <section
          className={`lg:col-span-6 xl:col-span-5 flex-col h-full bg-slate-950 overflow-hidden ${
            mobileTab === 'chat' ? 'flex' : 'hidden lg:flex'
          }`}
        >
          <div className="px-4 py-2.5 bg-slate-900/60 border-b border-slate-800 flex items-center gap-2 overflow-x-auto shrink-0">
            <Sparkles className="w-4 h-4 text-blue-400 shrink-0" />
            <button
              onClick={() => handleSend('Quali sono le procedure di sicurezza dal manuale?')}
              className="text-xs px-3 py-1.5 rounded-full bg-slate-800 hover:bg-slate-700 border border-slate-700 whitespace-nowrap cursor-pointer"
            >
              📘 Manuale (Doc)
            </button>
            <button
              onClick={() => handleSend('Perché ci sono allarmi ripetuti nella telemetria?')}
              className="text-xs px-3 py-1.5 rounded-full bg-slate-800 hover:bg-slate-700 border border-slate-700 whitespace-nowrap cursor-pointer"
            >
              📊 Allarmi (Telemetry)
            </button>
            <button
              onClick={() => handleSend('Mostrami gli ultimi preventivi e prezzi')}
              className="text-xs px-3 py-1.5 rounded-full bg-slate-800 hover:bg-slate-700 border border-slate-700 whitespace-nowrap cursor-pointer"
            >
              📦 Preventivi (Commercial)
            </button>
            <button
              onClick={handleClearChat}
              disabled={isSending}
              className="ml-auto inline-flex items-center gap-1.5 text-xs px-3 py-1.5 rounded-full bg-slate-800 hover:bg-red-950/60 text-slate-300 hover:text-red-200 border border-slate-700 whitespace-nowrap transition cursor-pointer shrink-0"
              title="Svuota la cronologia della sessione"
            >
              <Trash2 className="w-3.5 h-3.5" />
              <span>Nuova chat</span>
            </button>
          </div>

          <div className="flex-1 overflow-y-auto p-4 space-y-4">
            {messages.map((msg) => {
              const isUser = msg.role === 'user';
              const agentInfo = msg.agent ? AGENT_META[msg.agent] : null;
              return (
                <div
                  key={msg.id}
                  className={`flex flex-col ${isUser ? 'items-end' : 'items-start'}`}
                >
                  {!isUser && agentInfo && !msg.isDenied && (
                    <div
                      className={`inline-flex items-center gap-1.5 px-2.5 py-1 mb-1.5 rounded-full text-xs font-semibold border ${agentInfo.badgeClass}`}
                    >
                      {agentInfo.icon}
                      <span>{agentInfo.label}</span>
                    </div>
                  )}

                  <div
                    className={`max-w-[90%] sm:max-w-[85%] rounded-2xl px-4 py-3 text-sm leading-relaxed ${
                      isUser
                        ? 'bg-blue-600 text-white rounded-br-none'
                        : msg.isDenied
                        ? 'bg-red-900/40 text-red-200 border border-red-800 rounded-bl-none'
                        : 'bg-slate-900 text-slate-100 border border-slate-800 rounded-bl-none'
                    }`}
                  >
                    {msg.isDenied && <AlertTriangle className="w-4 h-4 inline mr-2 text-red-400" />}
                    <p className="whitespace-pre-wrap inline">
                      {msg.content || (msg.isStreaming ? 'Elaborazione in corso...' : '')}
                    </p>
                    {msg.isStreaming && (
                      <span className="inline-block w-2 h-4 ml-1 bg-blue-400 animate-pulse align-middle" />
                    )}

                    {msg.sources && msg.sources.length > 0 && (
                      <div className="mt-3 pt-2.5 border-t border-slate-800 flex flex-wrap gap-2">
                        {msg.sources.map((src, idx) => (
                          <button
                            key={`${src.doc}-${src.page}-${idx}`}
                            onClick={() => handleJumpToPage(src.page)}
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
              placeholder={`Chiedi per ${activeMachine.machineId}...`}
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

      {/* BOTTOM NAVIGATION MOBILE-FIRST (< lg) */}
      <nav className="lg:hidden fixed bottom-0 inset-x-0 z-40 bg-slate-900/95 backdrop-blur border-t border-slate-800 grid grid-cols-3 h-14">
        <button
          onClick={() => setMobileTab('chat')}
          className={`flex flex-col items-center justify-center gap-0.5 text-[11px] font-medium cursor-pointer ${
            mobileTab === 'chat' ? 'text-blue-400' : 'text-slate-400'
          }`}
        >
          <MessageSquare className="w-5 h-5" />
          <span>Assistente</span>
        </button>
        <button
          onClick={() => setMobileTab('pdf')}
          className={`flex flex-col items-center justify-center gap-0.5 text-[11px] font-medium cursor-pointer ${
            mobileTab === 'pdf' ? 'text-blue-400' : 'text-slate-400'
          }`}
        >
          <FileText className="w-5 h-5" />
          <span>Manuale (p.{pdfPage})</span>
        </button>
        <button
          onClick={() => setShowScanner(true)}
          className="flex flex-col items-center justify-center gap-0.5 text-[11px] font-medium text-emerald-400 cursor-pointer"
        >
          <Camera className="w-5 h-5" />
          <span>Scansiona QR</span>
        </button>
      </nav>

      {/* MODALE QR CODE MACCHINA */}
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
              <span>QR Code Macchina {activeMachine.machineId}</span>
            </div>
            <p className="text-xs text-slate-400">
              Scansiona per aprire{' '}
              <code className="text-blue-300">/machines/{activeMachine.machineId}</code>
            </p>
            <div className="bg-white p-4 rounded-xl inline-block">
              <img
                src={`${GATEWAY_URL}/api/qr/${activeMachine.machineId}`}
                alt={`QR ${activeMachine.machineId}`}
                className="w-48 h-48 mx-auto"
              />
            </div>
            <button
              onClick={() => setShowQrModal(false)}
              className="w-full py-2.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-sm font-semibold cursor-pointer"
            >
              Chiudi
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

// --- ROUTER WRAPPER CON SCANNER QR GLOBALE ---
function AppRoutes({
  currentUser,
  onLoginSuccess,
  onLogout,
  installPrompt,
  onInstallPwa,
}: {
  currentUser: AuthUser | null;
  onLoginSuccess: (user: AuthUser) => void;
  onLogout: () => void;
  installPrompt: any;
  onInstallPwa: () => void;
}) {
  const navigate = useNavigate();
  const [showScanner, setShowScanner] = useState(false);
  const [pendingMachineId, setPendingMachineId] = useState<string | null>(null);

  const handleQrScanned = (scannedId: string) => {
    setShowScanner(false);
    if (currentUser) {
      navigate(`/machines/${scannedId}`);
    } else {
      setPendingMachineId(scannedId);
    }
  };

  const handleLoginAndRedirect = (user: AuthUser) => {
    onLoginSuccess(user);
    if (pendingMachineId) {
      const target = pendingMachineId;
      setPendingMachineId(null);
      navigate(`/machines/${target}`);
    }
  };

  return (
    <>
      {!currentUser ? (
        <LoginScreen
          onLoginSuccess={handleLoginAndRedirect}
          onOpenScanner={() => setShowScanner(true)}
          pendingMachineId={pendingMachineId}
        />
      ) : (
        <Routes>
          <Route
            path="/machines/:id"
            element={
              <MachineWorkspace
                user={currentUser}
                onLogout={onLogout}
                showScanner={showScanner}
                setShowScanner={setShowScanner}
                installPrompt={installPrompt}
                onInstallPwa={onInstallPwa}
              />
            }
          />
          <Route
            path="/machines"
            element={
              <MachineWorkspace
                user={currentUser}
                onLogout={onLogout}
                showScanner={showScanner}
                setShowScanner={setShowScanner}
                installPrompt={installPrompt}
                onInstallPwa={onInstallPwa}
              />
            }
          />
          <Route path="*" element={<Navigate to="/machines" replace />} />
        </Routes>
      )}

      {showScanner && (
        <QrScannerModal
          onScanMachineId={handleQrScanned}
          onClose={() => setShowScanner(false)}
        />
      )}

      
    </>
  );
}

// --- APP PRINCIPALE ---
export default function App() {
  const [currentUser, setCurrentUser] = useState<AuthUser | null>(() => {
    const saved = localStorage.getItem('arol_auth_user');
    if (!saved) return null;
    try {
      const parsed = JSON.parse(saved);
      return parsed && parsed.user_id ? parsed : null;
    } catch {
      return null;
    }
  });

  const [installPrompt, setInstallPrompt] = useState<any>(null);

  useEffect(() => {
    const handler = (e: Event) => {
      e.preventDefault();
      setInstallPrompt(e);
    };
    window.addEventListener('beforeinstallprompt', handler);
    return () => window.removeEventListener('beforeinstallprompt', handler);
  }, []);

  const handleInstallPwa = async () => {
    if (!installPrompt) return;
    installPrompt.prompt();
    await installPrompt.userChoice;
    setInstallPrompt(null);
  };

  const handleLoginSuccess = (user: AuthUser) => {
    localStorage.setItem('arol_auth_user', JSON.stringify(user));
    setCurrentUser(user);
  };

  const handleLogout = () => {
    localStorage.removeItem('arol_auth_user');
    setCurrentUser(null);
  };

  return (
    <BrowserRouter>
      <AppRoutes
        currentUser={currentUser}
        onLoginSuccess={handleLoginSuccess}
        onLogout={handleLogout}
        installPrompt={installPrompt}
        onInstallPwa={handleInstallPwa}
      />
    </BrowserRouter>
  );
}