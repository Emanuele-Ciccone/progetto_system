import { type FormEvent, useEffect, useRef, useState } from 'react';
import { Html5Qrcode } from 'html5-qrcode';
import { AlertCircle, Camera } from 'lucide-react';
import { Dialog } from './components/Dialog';

function extractMachineIdFromQr(rawText: string): string | null {
  const cleaned = rawText.trim();
  const urlMatch = cleaned.match(/\/machines\/([A-Za-z0-9_-]+)/i);
  if (urlMatch?.[1]) return urlMatch[1].toUpperCase();
  if (/^MCH-\d+$/i.test(cleaned)) return cleaned.toUpperCase();
  return null;
}

// caricato solo quando si apre (html5-qrcode pesa): export default per React.lazy
export default function QrScannerModal({
  onScanMachineId,
  onClose,
}: {
  onScanMachineId: (machineId: string) => void;
  onClose: () => void;
}) {
  const [errorMsg, setErrorMsg] = useState('');
  const [manualCode, setManualCode] = useState('');
  const handledRef = useRef(false);
  // la fotocamera parte una volta sola: il callback del genitore cambia a ogni render
  const onScanRef = useRef(onScanMachineId);

  useEffect(() => {
    onScanRef.current = onScanMachineId;
  });

  useEffect(() => {
    const scanner = new Html5Qrcode('arol-qr-reader');
    let cancelled = false; // chiuso prima che la fotocamera fosse pronta
    scanner
      .start(
        { facingMode: 'environment' },
        { fps: 10, qrbox: { width: 230, height: 230 } },
        (decodedText) => {
          if (handledRef.current) return;
          const machineId = extractMachineIdFromQr(decodedText);
          if (machineId) {
            handledRef.current = true;
            scanner
              .stop()
              .catch(() => {})
              .finally(() => onScanRef.current(machineId));
          } else {
            setErrorMsg(`QR non riconosciuto: "${decodedText}"`);
          }
        },
        () => {}
      )
      .then(() => {
        if (cancelled) scanner.stop().catch(() => {});
      })
      .catch(() => {
        if (cancelled) return;
        setErrorMsg(
          'Fotocamera non disponibile o permesso negato (serve HTTPS o localhost). Inquadra il QR con l’app Fotocamera del telefono, oppure scrivi il codice qui sotto.'
        );
      });

    return () => {
      cancelled = true;
      if (scanner.isScanning) scanner.stop().catch(() => {});
    };
  }, []);

  const handleManualSubmit = (e: FormEvent) => {
    e.preventDefault();
    const machineId = extractMachineIdFromQr(manualCode);
    if (machineId) onScanRef.current(machineId);
    else setErrorMsg('Inserisci un codice valido (es. MCH-0004).');
  };

  return (
    <Dialog title="Scansiona QR Macchina" icon={<Camera className="w-5 h-5" aria-hidden="true" />} onClose={onClose}>
      <div
        id="arol-qr-reader"
        className="w-full overflow-hidden rounded-2xl bg-night min-h-[240px]"
      />

      {errorMsg && (
        <p
          role="alert"
          className="flex items-start gap-2 px-4 py-3 rounded-2xl bg-warn-soft text-warn text-sm"
        >
          <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
          <span>{errorMsg}</span>
        </p>
      )}

      <form onSubmit={handleManualSubmit} className="flex gap-2">
        <label htmlFor="manual-machine-code" className="sr-only">
          Codice macchina
        </label>
        <input
          id="manual-machine-code"
          type="text"
          autoCapitalize="characters"
          autoComplete="off"
          value={manualCode}
          onChange={(e) => setManualCode(e.target.value)}
          placeholder="Oppure digita MCH-0004"
          className="flex-1 min-w-0 min-h-11 bg-subtle text-ink placeholder:text-ink-subtle text-base px-4 rounded-full font-mono focus:outline-2 focus:outline-brand"
        />
        <button
          type="submit"
          className="min-h-11 px-5 rounded-full bg-brand hover:bg-brand-hover text-white text-sm font-medium cursor-pointer"
        >
          Apri
        </button>
      </form>
    </Dialog>
  );
}
