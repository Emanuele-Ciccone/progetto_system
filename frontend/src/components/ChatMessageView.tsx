import { Activity, AlertTriangle, BookOpen, Briefcase, Lock, type LucideIcon, RotateCcw } from 'lucide-react';
import { Markdown } from '../Markdown';
import type { AgentType } from '../sseClient';
import type { ChatMessage } from '../types';

const AGENT_META: Record<AgentType, { label: string; working: string; chip: string; icon: LucideIcon }> = {
  documentation: {
    label: 'Manuali',
    working: 'Cerco nel manuale',
    chip: 'bg-agent-doc-soft text-agent-doc',
    icon: BookOpen,
  },
  telemetry: {
    label: 'Telemetria',
    working: 'Leggo telemetria e allarmi',
    chip: 'bg-agent-tel-soft text-agent-tel',
    icon: Activity,
  },
  commercial: {
    label: 'Commerciale',
    working: 'Consulto preventivi e ordini',
    chip: 'bg-agent-com-soft text-agent-com',
    icon: Briefcase,
  },
};

// dominio dell'evento denied -> etichetta
const DENIED_LABEL: Record<string, string> = {
  company: 'Altra azienda',
  commercial: 'Commerciale',
  telemetry: 'Telemetria',
  documentation: 'Manuali',
};

const chip = 'inline-flex items-center gap-1.5 h-6 px-2.5 rounded-full text-xs font-medium';
const seconds = (ms: number) => `${(ms / 1000).toFixed(1).replace('.', ',')} s`;

// attesa della prima parola: con i modelli locali puo' durare decine di secondi
function Waiting({ agents }: { agents?: AgentType[] }) {
  const text = agents?.length ? agents.map((a) => AGENT_META[a].working).join(' · ') : 'Analizzo la domanda';
  return (
    <div className="space-y-2.5 py-1">
      <p className="text-ink-muted">{text}…</p>
      <div className="h-1 w-48 overflow-hidden rounded-full bg-subtle" aria-hidden="true">
        <div className="h-full w-1/3 rounded-full bg-brand animate-indeterminate" />
      </div>
    </div>
  );
}

export function ChatMessageView({
  msg,
  onCite,
  onRetry,
}: {
  msg: ChatMessage;
  onCite: (page: number) => void;
  onRetry: (question: string) => void;
}) {
  if (msg.role === 'user') {
    return (
      <div className="flex justify-end">
        <p className="max-w-[85%] rounded-[20px] rounded-br-md px-4 py-2.5 bg-brand text-white whitespace-pre-wrap break-words">
          {msg.content}
        </p>
      </div>
    );
  }

  const question = msg.question;
  const onlyDenied = !msg.content && !msg.isStreaming && !msg.error && (msg.denials?.length ?? 0) > 0;
  const hasChips = (msg.agents?.length ?? 0) > 0 || (msg.denials?.length ?? 0) > 0;

  return (
    <div className="space-y-2.5" aria-busy={msg.isStreaming}>
      {hasChips && (
        <ul className="flex flex-wrap gap-1.5" aria-label="Agenti">
          {msg.agents?.map((agent) => {
            const { label, chip: colors, icon: Icon } = AGENT_META[agent];
            return (
              <li key={agent} className={`${chip} ${colors}`}>
                <Icon className="w-3.5 h-3.5" aria-hidden="true" />
                {label}
              </li>
            );
          })}
          {msg.denials?.map((d, i) => (
            <li key={`${d.domain}-${i}`} className={`${chip} bg-danger-soft text-danger`} title={d.message}>
              <Lock className="w-3.5 h-3.5" aria-hidden="true" />
              {DENIED_LABEL[d.domain] ?? d.domain}: non autorizzato
            </li>
          ))}
        </ul>
      )}

      {/* solo divieti: il motivo al posto della risposta */}
      {onlyDenied &&
        msg.denials?.map((d, i) => (
          <p key={i} className="rounded-2xl bg-danger-soft text-danger px-4 py-3 text-sm">
            {d.message}
          </p>
        ))}

      {!onlyDenied && (
        <div className="leading-relaxed">
          {msg.content ? (
            <Markdown text={msg.content} onCite={onCite} />
          ) : (
            msg.isStreaming && <Waiting agents={msg.agents} />
          )}
          {msg.isStreaming && msg.content && (
            <span className="inline-block w-1.5 h-4 ml-0.5 rounded-sm bg-brand animate-pulse align-text-bottom" aria-hidden="true" />
          )}
        </div>
      )}

      {msg.stopped && <p className="text-xs text-ink-subtle">Risposta interrotta.</p>}

      {msg.error && (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-warn-soft px-4 py-3 text-sm">
          <p className="flex items-start gap-2 text-warn">
            <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
            <span>{msg.error}</span>
          </p>
          {question && (
            <button
              type="button"
              onClick={() => onRetry(question)}
              className="min-h-10 inline-flex items-center gap-1.5 px-3.5 rounded-full bg-surface shadow-card font-medium hover:bg-subtle cursor-pointer"
            >
              <RotateCcw className="w-4 h-4" aria-hidden="true" />
              Riprova
            </button>
          )}
        </div>
      )}

      {((msg.sources?.length ?? 0) > 0 || (msg.totalMs !== undefined && !msg.error)) && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          {msg.sources?.map((src) => (
            <button
              key={`${src.doc}-${src.page}`}
              type="button"
              onClick={() => onCite(src.page)}
              title={src.doc}
              className="min-h-9 inline-flex items-center gap-1.5 px-3 rounded-full bg-brand-soft text-brand text-xs font-medium hover:bg-brand/15 transition-colors cursor-pointer"
            >
              <BookOpen className="w-3.5 h-3.5" aria-hidden="true" />
              Manuale, pagina {src.page}
            </button>
          ))}
          {msg.totalMs !== undefined && !msg.error && (
            <span className="text-xs text-ink-subtle tabular-nums">
              {seconds(msg.ttftMs ?? 0)} alla prima parola · {seconds(msg.totalMs)} in tutto
            </span>
          )}
        </div>
      )}
    </div>
  );
}
