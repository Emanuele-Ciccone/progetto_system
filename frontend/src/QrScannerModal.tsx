import React, { useEffect, useRef, useState } from 'react';
import { Html5Qrcode } from 'html5-qrcode';
import { Camera, X, AlertCircle } from 'lucide-react';

interface QrScannerModalProps {
  onScanMachineId: (machineId: string) => void;
  onClose: () => void;
}

export function extractMachineIdFromQr(rawText: string): string | null {
  const cleaned = rawText.trim();
  const urlMatch = cleaned.match(/\/machines\/([A-Za-z0-9_-]+)/i);
  if (urlMatch?.[1]) return urlMatch[1].toUpperCase();
  if (/^MCH-\d+$/i.test(cleaned)) return cleaned.toUpperCase();
  return null;
}

export const QrScannerModal: React.FC<QrScannerModalProps> = ({
  onScanMachineId,
  onClose,
}) => {
  const [errorMsg, setErrorMsg] = useState<string>('');
  const [manualCode, setManualCode] = useState<string>('');
  const scannerRef = useRef<Html5Qrcode | null>(null);
  const handledRef = useRef<boolean>(false);

  useEffect(() => {
    const readerId = 'arol-qr-reader';
    const html5QrCode = new Html5Qrcode(readerId);
    scannerRef.current = html5QrCode;

    html5QrCode
      .start(
        { facingMode: 'environment' },
        { fps: 10, qrbox: { width: 230, height: 230 } },
        (decodedText) => {
          if (handledRef.current) return;
          const machineId = extractMachineIdFromQr(decodedText);
          if (machineId) {
            handledRef.current = true;
            html5QrCode
              .stop()
              .catch(() => {})
              .finally(() => onScanMachineId(machineId));
          } else {
            setErrorMsg(`QR non riconosciuto: "${decodedText}"`);
          }
        },
        () => {}
      )
      .catch(() => {
        setErrorMsg(
          'Fotocamera non disponibile o permesso negato (richiede HTTPS o localhost). Puoi inserire il codice macchina qui sotto.'
        );
      });

    return () => {
      if (scannerRef.current?.isScanning) {
        scannerRef.current.stop().catch(() => {});
      }
    };
  }, [onScanMachineId]);

  const handleManualSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const machineId = extractMachineIdFromQr(manualCode);
    if (machineId) {
      onScanMachineId(machineId);
    } else {
      setErrorMsg('Inserisci un codice valido (es. MCH-0004).');
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 bg-black/85 flex items-center justify-center p-4"
      onClick={onClose}
    >
      <div
        className="bg-slate-900 border border-slate-800 rounded-2xl p-5 max-w-sm w-full space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-blue-400 font-bold text-base">
            <Camera className="w-5 h-5" />
            <span>Scansiona QR Macchina</span>
          </div>
          <button
            onClick={onClose}
            className="p-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-300 cursor-pointer"
            aria-label="Chiudi scanner"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div
          id="arol-qr-reader"
          className="w-full overflow-hidden rounded-xl bg-slate-950 border border-slate-800 min-h-[240px]"
        />

        {errorMsg && (
          <div className="flex items-start gap-2 p-3 rounded-xl bg-amber-950/50 border border-amber-800/70 text-amber-200 text-xs">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-amber-400" />
            <span>{errorMsg}</span>
          </div>
        )}

        <form onSubmit={handleManualSubmit} className="flex gap-2">
          <input
            type="text"
            value={manualCode}
            onChange={(e) => setManualCode(e.target.value)}
            placeholder="Oppure digita MCH-0004..."
            className="flex-1 bg-slate-950 text-slate-100 text-sm px-3.5 py-2.5 rounded-xl border border-slate-800 focus:border-blue-500 outline-none"
          />
          <button
            type="submit"
            className="px-4 py-2.5 rounded-xl bg-blue-600 hover:bg-blue-500 text-white text-sm font-semibold cursor-pointer"
          >
            Apri
          </button>
        </form>
      </div>
    </div>
  );
};