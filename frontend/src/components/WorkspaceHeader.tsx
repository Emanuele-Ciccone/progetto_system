import { useEffect, useRef, useState } from 'react';
import { Camera, Download, LogOut, QrCode } from 'lucide-react';
import { type AuthUser, ROLE_LABEL } from '../types';
import { Wordmark } from './Wordmark';

export type MobileTab = 'chat' | 'pdf';

const menuItem =
  'w-full min-h-11 flex items-center gap-3 px-3 rounded-lg text-sm text-left hover:bg-subtle transition-colors cursor-pointer';

// avatar con le iniziali: apre il menu con le azioni secondarie
function UserMenu({
  user,
  onShowQr,
  onOpenScanner,
  canInstall,
  onInstallPwa,
  onLogout,
}: {
  user: AuthUser;
  onShowQr: (() => void) | null;
  onOpenScanner: (() => void) | null;
  canInstall: boolean;
  onInstallPwa: () => void;
  onLogout: () => void;
}) {
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (!boxRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const run = (action: () => void) => () => {
    setOpen(false);
    action();
  };

  return (
    <div ref={boxRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`Menu di ${user.first_name} ${user.last_name}`}
        className="w-11 h-11 grid place-items-center rounded-full cursor-pointer"
      >
        <span className="w-8 h-8 grid place-items-center rounded-full bg-brand text-white text-xs font-semibold">
          {user.first_name[0]}
          {user.last_name[0]}
        </span>
      </button>

      {open && (
        <div
          role="menu"
          className="absolute right-0 top-full mt-1 z-50 w-64 rounded-2xl bg-surface shadow-float ring-1 ring-line p-1.5"
        >
          <div className="px-3 py-2.5">
            <p className="text-sm font-medium">
              {user.first_name} {user.last_name}
            </p>
            <p className="text-xs text-ink-subtle">
              {ROLE_LABEL[user.visibility]} · {user.company_name}
            </p>
          </div>
          <div className="h-px bg-line my-1" />
          {onShowQr && (
            <button type="button" role="menuitem" onClick={run(onShowQr)} className={menuItem}>
              <QrCode className="w-4 h-4 text-ink-muted" aria-hidden="true" />
              QR code della macchina
            </button>
          )}
          {onOpenScanner && (
            <button type="button" role="menuitem" onClick={run(onOpenScanner)} className={menuItem}>
              <Camera className="w-4 h-4 text-ink-muted" aria-hidden="true" />
              Scansiona un QR
            </button>
          )}
          {canInstall && (
            <button type="button" role="menuitem" onClick={run(onInstallPwa)} className={menuItem}>
              <Download className="w-4 h-4 text-ink-muted" aria-hidden="true" />
              Installa l&apos;app
            </button>
          )}
          <button type="button" role="menuitem" onClick={run(onLogout)} className={`${menuItem} text-danger`}>
            <LogOut className="w-4 h-4" aria-hidden="true" />
            Esci
          </button>
        </div>
      )}
    </div>
  );
}

export function WorkspaceHeader({
  user,
  mobileTab,
  onMobileTab,
  ...menu
}: {
  user: AuthUser;
  mobileTab: MobileTab | null; // null: niente interruttore (es. pagina senza macchina)
  onMobileTab: (tab: MobileTab) => void;
  onShowQr: (() => void) | null;
  onOpenScanner: (() => void) | null;
  canInstall: boolean;
  onInstallPwa: () => void;
  onLogout: () => void;
}) {
  return (
    <header className="flex items-center gap-3 px-3 sm:px-5 pt-[max(0.25rem,env(safe-area-inset-top))] pb-1 bg-app/80 backdrop-blur-md shrink-0">
      <Wordmark subtitle={false} />
      <span className="hidden sm:inline text-sm text-ink-subtle truncate">
        <span className="text-ink-subtle/60 mr-2">/</span>
        {user.company_name}
      </span>

      {/* interruttore Chat / Manuale: solo telefono e tablet, come i controlli segmentati di iOS */}
      {mobileTab && (
        <div role="tablist" aria-label="Sezione" className="lg:hidden mx-auto flex p-0.5 rounded-full bg-subtle">
          {(
            [
              ['chat', 'Chat'],
              ['pdf', 'Manuale'],
            ] as const
          ).map(([tab, label]) => (
            <button
              key={tab}
              type="button"
              role="tab"
              aria-selected={mobileTab === tab}
              onClick={() => onMobileTab(tab)}
              className={`min-h-9 px-4 rounded-full text-sm font-medium transition-colors cursor-pointer ${
                mobileTab === tab ? 'bg-surface shadow-card text-ink' : 'text-ink-subtle'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      )}

      <div className={mobileTab ? 'lg:ml-auto' : 'ml-auto'}>
        <UserMenu user={user} {...menu} />
      </div>
    </header>
  );
}
