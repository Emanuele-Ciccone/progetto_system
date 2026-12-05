import { Component, type ReactNode, Suspense, lazy, useEffect, useRef, useState } from 'react';
import { Check, ChevronDown, Factory, MapPin } from 'lucide-react';
import { apiFetch } from '../sseClient';
import type { MachineItem } from '../types';

const MachineThumb = lazy(() => import('./MachineThumb'));

interface MachineStatus {
  visible: boolean;
  status?: string | null;
  alarms_30d?: number;
  open_alarms?: number;
}

// stato di telemetria -> etichetta e colori
const STATUS: Record<string, { label: string; dot: string }> = {
  Running: { label: 'In produzione', dot: 'bg-emerald-400' },
  Idle: { label: 'In attesa', dot: 'bg-sky-300' },
  Alarm: { label: 'In allarme', dot: 'bg-red-400' },
  Stopped: { label: 'Ferma', dot: 'bg-zinc-400' },
  Maintenance: { label: 'In manutenzione', dot: 'bg-amber-300' },
  'Size change': { label: 'Cambio formato', dot: 'bg-amber-300' },
};

// se l'anteprima non si carica resta l'icona
class ThumbBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? null : this.props.children;
  }
}

const badge = 'inline-flex items-center gap-1.5 h-6 px-2 rounded-full bg-white/8 text-xs text-night-ink whitespace-nowrap';

export function MachineCard({
  machine,
  machines,
  onSelectMachine,
}: {
  machine: MachineItem;
  machines: MachineItem[];
  onSelectMachine: (machineId: string) => void;
}) {
  const [status, setStatus] = useState<MachineStatus | null>(null);
  const [picking, setPicking] = useState(false);
  const cardRef = useRef<HTMLElement>(null);

  useEffect(() => {
    let active = true;
    apiFetch(`/api/machines/${encodeURIComponent(machine.machineId)}/status`)
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => active && setStatus(data))
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [machine.machineId]);

  const state = status?.visible && status.status ? STATUS[status.status] : null;

  // il menu si chiude toccando fuori o con Esc
  useEffect(() => {
    if (!picking) return;
    const onDown = (e: PointerEvent) => {
      if (!cardRef.current?.contains(e.target as Node)) setPicking(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setPicking(false);
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [picking]);

  return (
    <section ref={cardRef} aria-label="Macchina" className="rounded-2xl bg-night text-white p-2.5">
      <div className="flex items-center gap-3 pr-1.5">
        <div className="relative w-14 h-14 shrink-0 overflow-hidden rounded-xl bg-white grid place-items-center">
          <Factory className="w-6 h-6 text-night/30" aria-hidden="true" />
          <ThumbBoundary key={machine.machineId}>
            <Suspense fallback={null}>
              <MachineThumb machineId={machine.machineId} />
            </Suspense>
          </ThumbBoundary>
        </div>

        <div className="min-w-0 flex-1">
          <p className="text-xs text-night-ink truncate">
            {machine.modelCode || machine.modelId} · {machine.plantLocation}
          </p>

          {/* il codice apre il menu a tendina con le macchine dell'azienda */}
          <button
            type="button"
            onClick={() => setPicking((v) => !v)}
            disabled={machines.length < 2}
            aria-expanded={picking}
            aria-controls="machine-menu"
            className="inline-flex items-center gap-1 max-w-full -ml-1 px-1 rounded-md hover:bg-white/10 disabled:hover:bg-transparent transition-colors cursor-pointer disabled:cursor-default"
          >
            <span className="font-mono text-lg font-semibold tracking-tight truncate">{machine.machineId}</span>
            {machines.length > 1 && (
              <ChevronDown
                className={`w-4 h-4 text-night-ink shrink-0 transition-transform duration-200 ${picking ? 'rotate-180' : ''}`}
                aria-hidden="true"
              />
            )}
            <span className="sr-only">: cambia macchina</span>
          </button>

          <div className="flex flex-wrap gap-1.5 mt-1">
            {state && (
              <span className={badge}>
                <span className={`w-1.5 h-1.5 rounded-full ${state.dot}`} aria-hidden="true" />
                {state.label}
              </span>
            )}
            {status?.visible && (status.open_alarms ?? 0) > 0 && (
              <span className={`${badge} text-amber-200`}>{status.open_alarms} allarmi aperti</span>
            )}
            <span className={badge}>S/N {machine.serialNumber}</span>
          </div>
        </div>
      </div>

      {/* tendina: la scheda si allunga verso il basso */}
      <div
        id="machine-menu"
        className={`grid transition-[grid-template-rows] duration-200 ease-out ${picking ? 'grid-rows-[1fr]' : 'grid-rows-[0fr]'}`}
      >
        <div className="overflow-hidden">
          <ul className="mt-2.5 pt-2.5 border-t border-white/10 space-y-1 max-h-[45dvh] overflow-y-auto" inert={!picking}>
            {machines.map((m) => {
              const current = m.machineId === machine.machineId;
              return (
                <li key={m.machineId}>
                  <button
                    type="button"
                    aria-current={current ? 'true' : undefined}
                    onClick={() => {
                      setPicking(false);
                      if (!current) onSelectMachine(m.machineId);
                    }}
                    className={`w-full flex items-center gap-3 px-3 py-2 rounded-xl text-left transition-colors cursor-pointer ${
                      current ? 'bg-white/10' : 'hover:bg-white/5'
                    }`}
                  >
                    <span className="flex-1 min-w-0">
                      <span className="block font-mono font-semibold">{m.machineId}</span>
                      <span className="flex items-center gap-1 text-xs text-night-ink truncate">
                        {m.modelCode || m.modelId}
                        <span aria-hidden="true">·</span>
                        <MapPin className="w-3 h-3 shrink-0" aria-hidden="true" />
                        {m.plantLocation}
                      </span>
                    </span>
                    {current && <Check className="w-4 h-4 text-white shrink-0" aria-label="Aperta ora" />}
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      </div>
    </section>
  );
}
