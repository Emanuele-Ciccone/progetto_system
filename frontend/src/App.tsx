import { Suspense, lazy, useEffect, useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes, useNavigate } from 'react-router-dom';
import { LoginScreen } from './components/LoginScreen';
import { MachineWorkspace } from './components/MachineWorkspace';
import { apiFetch, AUTH_STORAGE_KEY } from './sseClient';
import type { AuthUser, BeforeInstallPromptEvent } from './types';

// lo scanner (html5-qrcode) si scarica solo quando lo si apre
const QrScannerModal = lazy(() => import('./QrScannerModal'));

// il browser da' la fotocamera solo su HTTPS o localhost: altrove lo scanner non si mostra
// (dal telefono in HTTP si inquadra il QR con l'app Fotocamera)
const CAN_SCAN = window.isSecureContext;

// --- ROUTER CON SCANNER QR GLOBALE ---
function AppRoutes({
  currentUser,
  onLoginSuccess,
  onLogout,
  canInstall,
  onInstallPwa,
}: {
  currentUser: AuthUser | null;
  onLoginSuccess: (user: AuthUser) => void;
  onLogout: () => void;
  canInstall: boolean;
  onInstallPwa: () => void;
}) {
  const navigate = useNavigate();
  const [showScanner, setShowScanner] = useState(false);
  const [pendingMachineId, setPendingMachineId] = useState<string | null>(null);

  const handleQrScanned = (scannedId: string) => {
    setShowScanner(false);
    if (currentUser) navigate(`/machines/${scannedId}`);
    else setPendingMachineId(scannedId);
  };

  const handleLoginAndRedirect = (user: AuthUser) => {
    onLoginSuccess(user);
    if (pendingMachineId) {
      navigate(`/machines/${pendingMachineId}`);
      setPendingMachineId(null);
    }
  };

  const workspace = currentUser && (
    <MachineWorkspace
      user={currentUser}
      onLogout={onLogout}
      onOpenScanner={CAN_SCAN ? () => setShowScanner(true) : null}
      canInstall={canInstall}
      onInstallPwa={onInstallPwa}
    />
  );

  return (
    <>
      {!currentUser ? (
        <LoginScreen
          onLoginSuccess={handleLoginAndRedirect}
          onOpenScanner={() => setShowScanner(true)}
          canScan={CAN_SCAN}
          pendingMachineId={pendingMachineId}
        />
      ) : (
        <Routes>
          <Route path="/machines/:id" element={workspace} />
          <Route path="/machines" element={workspace} />
          <Route path="*" element={<Navigate to="/machines" replace />} />
        </Routes>
      )}

      {showScanner && (
        <Suspense fallback={null}>
          <QrScannerModal onScanMachineId={handleQrScanned} onClose={() => setShowScanner(false)} />
        </Suspense>
      )}
    </>
  );
}

// --- APP PRINCIPALE ---
export default function App() {
  const [currentUser, setCurrentUser] = useState<AuthUser | null>(() => {
    try {
      const parsed = JSON.parse(localStorage.getItem(AUTH_STORAGE_KEY) || 'null');
      return parsed?.user_id ? parsed : null;
    } catch {
      return null;
    }
  });
  const [installPrompt, setInstallPrompt] = useState<BeforeInstallPromptEvent | null>(null);

  useEffect(() => {
    const handler = (e: Event) => {
      e.preventDefault();
      setInstallPrompt(e as BeforeInstallPromptEvent);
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
    localStorage.setItem(AUTH_STORAGE_KEY, JSON.stringify(user));
    setCurrentUser(user);
  };

  const handleLogout = () => {
    apiFetch('/api/logout', { method: 'POST' }).catch(() => {});
    localStorage.removeItem(AUTH_STORAGE_KEY);
    setCurrentUser(null);
  };

  return (
    <BrowserRouter>
      <AppRoutes
        currentUser={currentUser}
        onLoginSuccess={handleLoginSuccess}
        onLogout={handleLogout}
        canInstall={Boolean(installPrompt)}
        onInstallPwa={handleInstallPwa}
      />
    </BrowserRouter>
  );
}
