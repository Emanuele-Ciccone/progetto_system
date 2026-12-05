import { Component, type ReactNode, Suspense, lazy, useEffect, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { AlertTriangle, Building2, QrCode, ShieldAlert, SquarePen } from 'lucide-react';
import { apiFetch, GatewayHttpError, getSessionToken, type SSEEvent, streamGatewayChat } from '../sseClient';
import type { AuthUser, ChatMessage, MachineItem } from '../types';
import { ChatPanel } from './ChatPanel';
import { Dialog } from './Dialog';
import { type MobileTab, WorkspaceHeader } from './WorkspaceHeader';

// pdf.js pesa: si scarica solo quando serve il manuale
const ManualViewer = lazy(() => import('./ManualViewer'));

// sessionId della chat aperta, uno per utente e macchina
const sessionKey = (userId: string, machineId: string) => `arol_session_${userId}_${machineId}`;
const newSessionId = () => `sess-${Date.now()}`;

function chatErrorText(err: unknown): string {
  if (err instanceof DOMException && err.name === 'TimeoutError') {
    return 'La risposta sta impiegando troppo tempo. Riprova.';
  }
  if (err instanceof GatewayHttpError) {
    if (err.status === 403) return 'Questa macchina non appartiene alla tua azienda.';
    if (err.status === 404) return 'Macchina o utente non trovati.';
    return `Il servizio non ha risposto correttamente (errore ${err.status}). Riprova tra poco.`;
  }
  if (err instanceof TypeError) return 'Gateway non raggiungibile. Controlla la connessione e riprova.';
  return 'Qualcosa è andato storto. Riprova.';
}

// aggiorna il messaggio dell'assistente con un evento dello stream
function applyEvent(m: ChatMessage, ev: SSEEvent): ChatMessage {
  switch (ev.type) {
    case 'agent':
      return m.agents?.includes(ev.name) ? m : { ...m, agents: [...(m.agents || []), ev.name] };
    case 'token':
      return { ...m, content: m.content + ev.text };
    case 'denied':
      return { ...m, denials: [...(m.denials || []), { domain: ev.domain, message: ev.message }] };
    case 'source':
      return m.sources?.some((s) => s.doc === ev.doc && s.page === ev.page)
        ? m
        : { ...m, sources: [...(m.sources || []), { doc: ev.doc, page: ev.page }] };
    case 'done':
      return { ...m, isStreaming: false };
  }
}

// se pdf.js non parte (browser vecchio, rete) resta il link al PDF e la chat continua a funzionare
class ManualErrorBoundary extends Component<{ machineId: string; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    const url = `/api/machines/${encodeURIComponent(this.props.machineId)}/manual?token=${encodeURIComponent(getSessionToken())}`;
    return (
      <div className="flex-1 flex flex-col items-center justify-center gap-3 p-6 text-center">
        <p className="text-ink-muted">Il visualizzatore del manuale non è disponibile su questo dispositivo.</p>
        <a
          href={url}
          target="_blank"
          rel="noopener noreferrer"
          className="min-h-11 inline-flex items-center px-5 rounded-full bg-brand hover:bg-brand-hover text-white text-sm font-medium"
        >
          Apri il PDF
        </a>
      </div>
    );
  }
}

function CenteredCard({ children, tone = 'default' }: { children: ReactNode; tone?: 'default' | 'danger' }) {
  return (
    <div className="flex-1 flex items-center justify-center p-5">
      <div
        className={`max-w-md w-full bg-surface shadow-card rounded-2xl p-6 space-y-3 ${
          tone === 'danger' ? 'ring-1 ring-danger/20' : ''
        }`}
      >
        {children}
      </div>
    </div>
  );
}

export function MachineWorkspace({
  user,
  onLogout,
  onOpenScanner,
  canInstall,
  onInstallPwa,
}: {
  user: AuthUser;
  onLogout: () => void;
  onOpenScanner: (() => void) | null; // null: la fotocamera qui non e' disponibile (serve HTTPS)
  canInstall: boolean;
  onInstallPwa: () => void;
}) {
  const { id } = useParams<{ id?: string }>();
  const navigate = useNavigate();

  const [machines, setMachines] = useState<MachineItem[]>([]);
  const [loadingMachines, setLoadingMachines] = useState(true);
  const [machinesError, setMachinesError] = useState('');

  const [mobileTab, setMobileTab] = useState<MobileTab>('chat');
  const [pdfPage, setPdfPage] = useState(1);
  const [showQrModal, setShowQrModal] = useState(false);
  const [confirmNewChat, setConfirmNewChat] = useState(false);

  const [sessionId, setSessionId] = useState(newSessionId);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [isSending, setIsSending] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  // macchine dell'azienda dell'utente, una volta per utente
  useEffect(() => {
    let active = true;
    setLoadingMachines(true);
    setMachinesError('');
    apiFetch('/api/machines')
      .then((res) => {
        if (!res.ok) throw new Error(`Errore caricamento macchine (${res.status})`);
        return res.json();
      })
      .then((data) => {
        if (active) setMachines(data.machines || []);
      })
      .catch((err) => {
        if (!active) return;
        setMachinesError(
          err instanceof TypeError
            ? 'Gateway non raggiungibile. Controlla la connessione e ricarica la pagina.'
            : err instanceof Error
              ? err.message
              : 'Errore caricamento macchine'
        );
      })
      .finally(() => {
        if (active) setLoadingMachines(false);
      });
    return () => {
      active = false;
    };
  }, [user.user_id]);

  // senza :id nell'URL apre la prima macchina dell'azienda
  useEffect(() => {
    if (!id && machines.length > 0) navigate(`/machines/${machines[0].machineId}`, { replace: true });
  }, [id, machines, navigate]);

  const activeMachine = machines.find((m) => m.machineId === id) || null;
  const isUnauthorizedMachine = !loadingMachines && Boolean(id) && machines.length > 0 && !activeMachine;

  // sessione e cronologia salvata quando cambia macchina; una risposta in corso viene interrotta
  useEffect(() => {
    if (!activeMachine) return;
    let active = true;
    const storageKey = sessionKey(user.user_id, activeMachine.machineId);
    const existing = localStorage.getItem(storageKey) || newSessionId();
    localStorage.setItem(storageKey, existing);
    setSessionId(existing);
    setPdfPage(1);
    setMessages([]);

    apiFetch(`/api/history/${encodeURIComponent(existing)}`)
      .then((res) => (res.ok ? res.json() : { history: [] }))
      .then((data) => {
        if (active) setMessages(data.history || []);
      })
      .catch(() => {});

    return () => {
      active = false;
      abortRef.current?.abort();
    };
  }, [activeMachine, user]);

  const handleCite = (page: number) => {
    setPdfPage(page);
    setMobileTab('pdf');
  };

  const handleNewChat = () => {
    setConfirmNewChat(false);
    if (!activeMachine || isSending) return;
    // nuovo sessionId: l'orchestrator tiene la memoria per sessione, quindi riparte da zero
    const oldSessionId = sessionId;
    const fresh = newSessionId();
    localStorage.setItem(sessionKey(user.user_id, activeMachine.machineId), fresh);
    setSessionId(fresh);
    // la vecchia cronologia non e' piu' raggiungibile; niente await, cosi' un messaggio inviato subito non viene cancellato
    apiFetch(`/api/history/${encodeURIComponent(oldSessionId)}`, { method: 'DELETE' }).catch(() => {});
    setMessages([]);
  };

  const handleSend = async (text?: string) => {
    if (!activeMachine) return;
    const question = (text ?? input).trim();
    if (!question || isSending) return;

    const now = Date.now();
    const assistantId = `a-${now}`;
    setMessages((prev) => [
      ...prev,
      { id: `u-${now}`, role: 'user', content: question },
      { id: assistantId, role: 'assistant', content: '', sources: [], isStreaming: true, question },
    ]);
    if (text === undefined) setInput('');
    setIsSending(true);

    const controller = new AbortController();
    abortRef.current = controller;
    const update = (fn: (m: ChatMessage) => ChatMessage) =>
      setMessages((prev) => prev.map((m) => (m.id === assistantId ? fn(m) : m)));

    try {
      await streamGatewayChat(
        { sessionId, machineId: activeMachine.machineId, message: question, signal: controller.signal },
        (ev) => update((m) => applyEvent(m, ev)),
        (ttftMs, totalMs) => update((m) => ({ ...m, ttftMs, totalMs, isStreaming: false }))
      );
    } catch (err) {
      // "Interrompi" (o cambio macchina) non e' un errore: resta la parte gia' arrivata
      update((m) =>
        controller.signal.aborted
          ? { ...m, isStreaming: false, stopped: true }
          : { ...m, isStreaming: false, error: chatErrorText(err) }
      );
    } finally {
      if (abortRef.current === controller) abortRef.current = null;
      setIsSending(false);
    }
  };

  const header = (
    <WorkspaceHeader
      user={user}
      mobileTab={activeMachine ? mobileTab : null}
      onMobileTab={setMobileTab}
      onShowQr={activeMachine ? () => setShowQrModal(true) : null}
      onOpenScanner={onOpenScanner}
      canInstall={canInstall}
      onInstallPwa={onInstallPwa}
      onLogout={onLogout}
    />
  );

  if (loadingMachines || machinesError || machines.length === 0 || isUnauthorizedMachine || !activeMachine) {
    let body: ReactNode = null;
    if (loadingMachines) {
      body = (
        <div className="flex-1 flex items-center justify-center text-sm text-ink-muted">
          Caricamento delle macchine di {user.company_name}…
        </div>
      );
    } else if (machinesError) {
      body = (
        <CenteredCard tone="danger">
          <h1 className="flex items-center gap-2 text-lg font-semibold">
            <AlertTriangle className="w-5 h-5 text-danger" aria-hidden="true" />
            Servizio non raggiungibile
          </h1>
          <p role="alert" className="text-sm text-ink-muted">
            {machinesError}
          </p>
        </CenteredCard>
      );
    } else if (machines.length === 0) {
      // azienda con utenti ma senza macchine (es. CMP-005: USR-018, USR-019)
      body = (
        <CenteredCard>
          <h1 className="flex items-center gap-2 text-lg font-semibold">
            <Building2 className="w-5 h-5 text-ink-subtle" aria-hidden="true" />
            Nessuna macchina installata
          </h1>
          <p className="text-sm text-ink-muted leading-relaxed">
            L&apos;azienda <strong className="text-ink">{user.company_name}</strong> non ha ancora
            macchine registrate nel parco installato.
          </p>
          <button
            type="button"
            onClick={onLogout}
            className="min-h-11 px-5 rounded-full bg-subtle hover:bg-subtle-hover text-sm font-medium transition-colors cursor-pointer"
          >
            Cambia account
          </button>
        </CenteredCard>
      );
    } else if (isUnauthorizedMachine) {
      body = (
        <CenteredCard tone="danger">
          <h1 className="flex items-center gap-2 text-lg font-semibold">
            <ShieldAlert className="w-5 h-5 text-danger" aria-hidden="true" />
            Accesso negato
          </h1>
          <p className="text-sm text-ink-muted">
            La macchina <code className="font-mono text-ink">{id}</code> non appartiene a{' '}
            <strong className="text-ink">{user.company_name}</strong>.
          </p>
          <button
            type="button"
            onClick={() => navigate(`/machines/${machines[0].machineId}`, { replace: true })}
            className="min-h-11 px-5 rounded-full bg-brand hover:bg-brand-hover text-white text-sm font-medium transition-colors cursor-pointer"
          >
            Vai alla tua macchina ({machines[0].machineId})
          </button>
        </CenteredCard>
      );
    }
    return (
      <div className="flex flex-col min-h-dvh">
        {header}
        {body}
      </div>
    );
  }

  return (
    <div className="flex flex-col h-dvh">
      {header}

      <main className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] xl:grid-cols-[minmax(0,6fr)_minmax(0,5fr)] lg:gap-4 lg:px-4 lg:pb-4 lg:pt-1">
        <section
          aria-label="Manuale"
          className={`flex-col min-h-0 overflow-hidden bg-surface lg:rounded-2xl lg:shadow-card ${
            mobileTab === 'pdf' ? 'flex' : 'hidden lg:flex'
          }`}
        >
          <ManualErrorBoundary key={activeMachine.machineId} machineId={activeMachine.machineId}>
            <Suspense
              fallback={<div className="flex-1 flex items-center justify-center text-sm text-ink-muted">Caricamento manuale…</div>}
            >
              <ManualViewer machine={activeMachine} page={pdfPage} onPageChange={setPdfPage} />
            </Suspense>
          </ManualErrorBoundary>
        </section>

        <section
          aria-label="Assistente"
          className={`flex-col min-h-0 overflow-hidden ${mobileTab === 'chat' ? 'flex' : 'hidden lg:flex'}`}
        >
          <ChatPanel
            user={user}
            machine={activeMachine}
            machines={machines}
            onSelectMachine={(machineId) => navigate(`/machines/${machineId}`)}
            messages={messages}
            input={input}
            onInputChange={setInput}
            isSending={isSending}
            onSend={handleSend}
            onStop={() => abortRef.current?.abort()}
            onNewChat={() => setConfirmNewChat(true)}
            onCite={handleCite}
            visible={mobileTab === 'chat'}
          />
        </section>
      </main>

      {confirmNewChat && (
        <Dialog
          title="Iniziare una nuova chat?"
          icon={<SquarePen className="w-5 h-5 text-brand" aria-hidden="true" />}
          onClose={() => setConfirmNewChat(false)}
        >
          <p className="text-sm text-ink-muted">
            La conversazione su {activeMachine.machineId} verrà cancellata e l&apos;assistente non la ricorderà più.
            Il manuale resta alla pagina in cui sei.
          </p>
          <div className="flex flex-col-reverse sm:flex-row sm:justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={() => setConfirmNewChat(false)}
              className="min-h-11 px-5 rounded-full bg-subtle hover:bg-subtle-hover text-sm font-medium cursor-pointer"
            >
              Annulla
            </button>
            <button
              type="button"
              onClick={handleNewChat}
              className="min-h-11 px-5 rounded-full bg-brand hover:bg-brand-hover text-white text-sm font-medium cursor-pointer"
            >
              Nuova chat
            </button>
          </div>
        </Dialog>
      )}

      {showQrModal && (
        <Dialog
          title={`QR code ${activeMachine.machineId}`}
          icon={<QrCode className="w-5 h-5" aria-hidden="true" />}
          onClose={() => setShowQrModal(false)}
        >
          <p className="text-sm text-ink-muted">
            Inquadralo con la fotocamera del telefono per aprire questa macchina.
          </p>
          {/* da localhost il QR porterebbe il telefono su se stesso */}
          {['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname) && (
            <p className="px-4 py-3 rounded-2xl bg-warn-soft text-sm text-warn">
              Hai aperto il sito da <code className="font-mono">localhost</code>: il telefono non potrà usare
              questo QR. Apri il sito con l&apos;indirizzo di rete del computer (es.{' '}
              <code className="font-mono">http://192.168.x.x:5173</code>).
            </p>
          )}
          <div className="p-3 rounded-2xl bg-surface shadow-card mx-auto w-fit">
            <img
              src={`/api/qr/${activeMachine.machineId}?base_url=${encodeURIComponent(window.location.origin)}`}
              alt={`QR code della macchina ${activeMachine.machineId}`}
              width={192}
              height={192}
              className="w-48 h-48"
            />
          </div>
        </Dialog>
      )}
    </div>
  );
}
