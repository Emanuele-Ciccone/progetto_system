import { type FormEvent, useState } from 'react';
import { Activity, BookOpen, Briefcase, Camera, Eye, EyeOff } from 'lucide-react';
import type { AuthUser } from '../types';
import { Wordmark } from './Wordmark';

const QUICK_TEST_ACCOUNTS = [
  { name: 'Nuria Castellon', role: 'Accesso completo', note: 'USR-011 · CMP-003', email: 'nuria.castellon@ebro.example' },
  { name: 'Joaquin Peralta', role: 'Tecnico', note: 'USR-012 · CMP-003', email: 'joaquin.peralta@ebro.example' },
  { name: 'Ignacio Rueda', role: 'Commerciale', note: 'USR-014 · CMP-003', email: 'ignacio.rueda@ebro.example' },
  { name: 'Mariana Esteves', role: 'Azienda senza macchine', note: 'USR-018 · CMP-005', email: 'mariana.esteves@cascais.example' },
];

const FEATURES = [
  { icon: BookOpen, text: 'Risposte dal manuale della macchina, con la pagina citata' },
  { icon: Activity, text: 'Telemetria, allarmi e interventi di manutenzione' },
  { icon: Briefcase, text: 'Preventivi e ordini, secondo il tuo profilo' },
];

const inputClass =
  'w-full min-h-12 bg-surface text-ink text-base px-4 rounded-xl shadow-card ring-1 ring-line focus:ring-2 focus:ring-brand focus:outline-none';

export function LoginScreen({
  onLoginSuccess,
  onOpenScanner,
  canScan,
  pendingMachineId,
}: {
  onLoginSuccess: (user: AuthUser) => void;
  onOpenScanner: () => void;
  canScan: boolean;
  pendingMachineId: string | null;
}) {
  const [email, setEmail] = useState('nuria.castellon@ebro.example');
  const [password, setPassword] = useState('arol2026');
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState('');
  const [isLoading, setIsLoading] = useState(false);

  const handleLogin = async (e: FormEvent) => {
    e.preventDefault();
    setIsLoading(true);
    setError('');
    try {
      const res = await fetch('/api/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: email.trim(), password }),
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || 'Credenziali non valide');
      }
      onLoginSuccess((await res.json()) as AuthUser);
    } catch (err) {
      setError(
        err instanceof TypeError
          ? 'Gateway non raggiungibile. Controlla che sia avviato e riprova.'
          : err instanceof Error
            ? err.message
            : 'Errore di connessione al Gateway'
      );
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
      {/* pannello di presentazione, solo su schermi larghi */}
      <aside className="hidden lg:flex flex-col justify-between bg-night text-white p-12">
        <Wordmark inverted />
        <div className="space-y-8 max-w-md">
          <h1 className="text-4xl font-semibold tracking-tight leading-[1.1]">
            L&apos;assistente tecnico per le macchine della tua flotta
          </h1>
          <ul className="space-y-4">
            {FEATURES.map(({ icon: Icon, text }) => (
              <li key={text} className="flex items-start gap-3 text-night-ink">
                <span className="w-8 h-8 grid place-items-center rounded-lg bg-white/10 text-white shrink-0"><Icon className="w-4 h-4" aria-hidden="true" /></span>
                <span className="pt-1">{text}</span>
              </li>
            ))}
          </ul>
        </div>
        <p className="text-sm text-night-ink">Inquadra il QR code sulla macchina per aprire la sua pagina.</p>
      </aside>

      <main className="flex items-center justify-center px-5 pt-[max(2.5rem,env(safe-area-inset-top))] pb-[max(2.5rem,env(safe-area-inset-bottom))]">
        <div className="w-full max-w-sm space-y-7">
          <div className="lg:hidden">
            <Wordmark />
          </div>

          <div className="space-y-1.5">
            <h2 className="text-3xl font-semibold tracking-tight">Accedi</h2>
            <p className="text-sm text-ink-muted">
              Usa la tua email aziendale. Password di test: <code className="font-mono">arol2026</code>
            </p>
          </div>

          {pendingMachineId && (
            <p className="px-4 py-3 rounded-2xl bg-brand-soft text-brand text-sm">
              Macchina <strong className="font-mono font-medium">{pendingMachineId}</strong> rilevata: accedi
              per aprirla.
            </p>
          )}

          {error && (
            <p role="alert" className="px-4 py-3 rounded-2xl bg-danger-soft text-danger text-sm">
              {error}
            </p>
          )}

          <form onSubmit={handleLogin} className="space-y-4">
            <div className="space-y-1.5">
              <label htmlFor="login-email" className="block text-sm font-medium">
                Email aziendale
              </label>
              <input
                id="login-email"
                type="email"
                autoComplete="username"
                placeholder="nome.cognome@azienda.example"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className={`${inputClass} placeholder:text-ink-subtle`}
                required
              />
            </div>

            <div className="space-y-1.5">
              <label htmlFor="login-password" className="block text-sm font-medium">
                Password
              </label>
              <div className="relative">
                <input
                  id="login-password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className={`${inputClass} pr-12`}
                  required
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((v) => !v)}
                  aria-label={showPassword ? 'Nascondi password' : 'Mostra password'}
                  aria-pressed={showPassword}
                  className="absolute inset-y-0 right-0 w-11 flex items-center justify-center text-ink-subtle hover:text-ink cursor-pointer"
                >
                  {showPassword ? <EyeOff className="w-5 h-5" /> : <Eye className="w-5 h-5" />}
                </button>
              </div>
            </div>

            <button
              type="submit"
              disabled={isLoading}
              className="w-full min-h-12 bg-brand hover:bg-brand-hover disabled:opacity-60 text-white font-medium rounded-full transition-colors cursor-pointer disabled:cursor-wait"
            >
              {isLoading ? 'Accesso in corso...' : 'Accedi'}
            </button>
          </form>

          {canScan && (
            <button
              type="button"
              onClick={onOpenScanner}
              className="w-full min-h-12 px-4 rounded-full bg-subtle hover:bg-subtle-hover text-sm font-medium flex items-center justify-center gap-2 transition-colors cursor-pointer"
            >
              <Camera className="w-4 h-4" aria-hidden="true" />
              <span>Scansiona il QR della macchina</span>
            </button>
          )}

          <section className="space-y-2">
            <h3 className="text-xs font-medium uppercase tracking-wider text-ink-subtle">Account di prova</h3>
            <ul className="rounded-2xl bg-surface shadow-card divide-y divide-line overflow-hidden">
              {QUICK_TEST_ACCOUNTS.map((acc) => {
                const selected = email === acc.email;
                return (
                  <li key={acc.email}>
                    <button
                      type="button"
                      aria-pressed={selected}
                      onClick={() => {
                        setEmail(acc.email);
                        setPassword('arol2026');
                        setError('');
                      }}
                      className={`w-full min-h-12 px-3 py-2 flex items-center justify-between gap-3 text-left transition-colors cursor-pointer ${
                        selected ? 'bg-brand-soft' : 'hover:bg-app'
                      }`}
                    >
                      <span className="min-w-0">
                        <span className="block text-sm font-medium truncate">{acc.name}</span>
                        <span className="block text-xs text-ink-subtle">{acc.role}</span>
                      </span>
                      <span className="shrink-0 font-mono text-xs text-ink-subtle">{acc.note}</span>
                    </button>
                  </li>
                );
              })}
            </ul>
          </section>
        </div>
      </main>
    </div>
  );
}
