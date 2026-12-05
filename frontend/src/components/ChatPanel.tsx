import { type KeyboardEvent, type ReactNode, useEffect, useLayoutEffect, useRef } from 'react';
import { Activity, ArrowUp, BookOpen, Briefcase, ChevronRight, SquarePen, Square } from 'lucide-react';
import type { AuthUser, ChatMessage, MachineItem, Visibility } from '../types';
import { ChatMessageView } from './ChatMessageView';
import { MachineCard } from './MachineCard';

// suggerimenti per dominio; si mostrano solo quelli che il profilo puo' usare
// (il controllo vero lo fanno gateway e orchestrator, questo evita solo di proporre un divieto)
const QUICK_PROMPTS: { label: string; prompt: string; icon: ReactNode; tint: string; roles: Visibility[] }[] = [
  {
    label: 'Procedure di sicurezza',
    prompt: 'Quali sono le procedure di sicurezza dal manuale?',
    icon: <BookOpen className="w-4 h-4" aria-hidden="true" />,
    tint: 'bg-agent-doc-soft text-agent-doc',
    roles: ['full', 'technician', 'commercial'],
  },
  {
    label: 'Allarmi ripetuti',
    prompt: 'Perché ci sono allarmi ripetuti nella telemetria?',
    icon: <Activity className="w-4 h-4" aria-hidden="true" />,
    tint: 'bg-agent-tel-soft text-agent-tel',
    roles: ['full', 'technician'],
  },
  {
    label: 'Ultimi preventivi',
    prompt: 'Mostrami gli ultimi preventivi e prezzi',
    icon: <Briefcase className="w-4 h-4" aria-hidden="true" />,
    tint: 'bg-agent-com-soft text-agent-com',
    roles: ['full', 'commercial'],
  },
];

export function ChatPanel({
  user,
  machine,
  machines,
  onSelectMachine,
  messages,
  input,
  onInputChange,
  isSending,
  onSend,
  onStop,
  onNewChat,
  onCite,
  visible,
}: {
  user: AuthUser;
  machine: MachineItem;
  machines: MachineItem[];
  onSelectMachine: (machineId: string) => void;
  messages: ChatMessage[];
  input: string;
  onInputChange: (value: string) => void;
  isSending: boolean;
  onSend: (text?: string) => void;
  onStop: () => void;
  onNewChat: () => void;
  onCite: (page: number) => void;
  visible: boolean;
}) {
  const logRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const stickToBottom = useRef(true); // segue i nuovi messaggi solo se l'utente e' gia' in fondo
  const prompts = QUICK_PROMPTS.filter((p) => p.roles.includes(user.visibility));

  useLayoutEffect(() => {
    const log = logRef.current;
    if (log && stickToBottom.current) log.scrollTop = log.scrollHeight;
  }, [messages, visible]);

  // il campo cresce fino a 5 righe, poi scorre
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 140)}px`;
  }, [input]);

  const send = (text?: string) => {
    stickToBottom.current = true;
    onSend(text);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    // Invio manda, Maiusc+Invio va a capo (sul telefono c'e' il tasto "invia")
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      send();
    }
  };

  return (
    <>
      {/* fuori dall'area che scorre: resta sempre visibile senza coprire i messaggi */}
      <div className="px-4 sm:px-6 pt-2 pb-3 shrink-0">
        <div className="max-w-2xl mx-auto">
          <MachineCard machine={machine} machines={machines} onSelectMachine={onSelectMachine} />
        </div>
      </div>
      <div
        ref={logRef}
        role="log"
        aria-live="polite"
        aria-label="Conversazione"
        onScroll={(e) => {
          const el = e.currentTarget;
          stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        }}
        className="flex-1 overflow-y-auto overscroll-contain"
      >
        <div className="max-w-2xl mx-auto px-4 sm:px-6 pt-1 pb-6 space-y-6">

          {messages.length === 0 && (
            <section className="pt-4 space-y-5">
              <div className="space-y-1">
                <h2 className="text-2xl font-semibold tracking-tight">Come posso aiutarti?</h2>
                <p className="text-ink-muted">
                  Chiedi del manuale, degli allarmi o degli ordini di {machine.machineId}.
                </p>
              </div>
              <ul className="space-y-2">
                {prompts.map((p) => (
                  <li key={p.label}>
                    <button
                      type="button"
                      onClick={() => send(p.prompt)}
                      disabled={isSending}
                      className="group w-full flex items-center gap-3 p-3 rounded-2xl bg-surface shadow-card text-left hover:shadow-float disabled:opacity-50 transition-shadow cursor-pointer"
                    >
                      <span className={`w-9 h-9 grid place-items-center rounded-xl ${p.tint}`}>{p.icon}</span>
                      <span className="flex-1 min-w-0">
                        <span className="block text-sm font-medium">{p.label}</span>
                        <span className="block text-xs text-ink-subtle truncate">{p.prompt}</span>
                      </span>
                      <ChevronRight
                        className="w-4 h-4 text-ink-subtle group-hover:translate-x-0.5 transition-transform"
                        aria-hidden="true"
                      />
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {messages.map((msg) => (
            <ChatMessageView key={msg.id} msg={msg} onCite={onCite} onRetry={(q) => send(q)} />
          ))}
        </div>
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          send();
        }}
        className="px-3 sm:px-6 pt-1 pb-[max(0.75rem,env(safe-area-inset-bottom))] shrink-0"
      >
        <div className="max-w-2xl mx-auto flex items-end gap-1 rounded-[22px] bg-surface shadow-float ring-1 ring-line focus-within:ring-brand/40 p-1.5">
          <button
            type="button"
            onClick={onNewChat}
            disabled={isSending || messages.length === 0}
            title="Nuova chat"
            className="shrink-0 w-11 h-11 grid place-items-center rounded-full text-ink-subtle hover:bg-subtle hover:text-ink disabled:opacity-35 disabled:hover:bg-transparent transition-colors cursor-pointer disabled:cursor-not-allowed"
          >
            <SquarePen className="w-[18px] h-[18px]" aria-hidden="true" />
            <span className="sr-only">Nuova chat</span>
          </button>
          <label htmlFor="chat-input" className="sr-only">
            Domanda per {machine.machineId}
          </label>
          <textarea
            id="chat-input"
            ref={inputRef}
            rows={1}
            enterKeyHint="send"
            autoComplete="off"
            value={input}
            onChange={(e) => onInputChange(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder={`Chiedi qualcosa su ${machine.machineId}`}
            className="flex-1 min-w-0 resize-none bg-transparent text-base leading-6 py-2.5 placeholder:text-ink-subtle focus:outline-none focus-visible:outline-none"
          />
          {isSending ? (
            <button
              type="button"
              onClick={onStop}
              title="Interrompi"
              className="shrink-0 w-11 h-11 grid place-items-center rounded-full bg-ink text-white hover:bg-ink/85 transition-colors cursor-pointer"
            >
              <Square className="w-3.5 h-3.5 fill-current" aria-hidden="true" />
              <span className="sr-only">Interrompi</span>
            </button>
          ) : (
            <button
              type="submit"
              disabled={!input.trim()}
              aria-label="Invia"
              className="shrink-0 w-11 h-11 grid place-items-center rounded-full bg-brand hover:bg-brand-hover disabled:bg-subtle disabled:text-ink-subtle text-white transition-colors cursor-pointer disabled:cursor-not-allowed"
            >
              <ArrowUp className="w-5 h-5" aria-hidden="true" />
            </button>
          )}
        </div>
      </form>
    </>
  );
}
