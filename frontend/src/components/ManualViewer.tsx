import { type FormEvent, useEffect, useMemo, useRef, useState } from 'react';
import { Document, Page } from 'react-pdf';
import 'react-pdf/dist/Page/TextLayer.css';
import { ChevronLeft, ChevronRight, ExternalLink, FileText } from 'lucide-react';
import { getSessionToken } from '../sseClient';
import type { MachineItem } from '../types';
import './pdfWorker';

// Il PDF viene disegnato da pdf.js e non dal visualizzatore del browser:
// Chrome su Android non mostra PDF dentro la pagina e Safari su iPhone ne mostra solo la prima pagina.

const navButton =
  'w-9 h-9 inline-flex items-center justify-center rounded-full text-brand hover:bg-brand/10 disabled:text-ink-subtle/50 disabled:hover:bg-transparent transition-colors cursor-pointer disabled:cursor-not-allowed';

function PageSkeleton() {
  return (
    <div className="mx-auto w-full max-w-[900px] aspect-[1/1.41] rounded-lg bg-subtle animate-pulse" />
  );
}

export default function ManualViewer({
  machine,
  page,
  onPageChange,
}: {
  machine: MachineItem;
  page: number;
  onPageChange: (page: number) => void;
}) {
  const [numPages, setNumPages] = useState(0);
  const [width, setWidth] = useState(0);
  const [pageDraft, setPageDraft] = useState<string | null>(null); // numero che l'utente sta scrivendo
  const boxRef = useRef<HTMLDivElement>(null);

  const url = `/api/machines/${encodeURIComponent(machine.machineId)}/manual`;
  const token = getSessionToken();
  // stesso oggetto finche' non cambia macchina: altrimenti react-pdf riscarica il file a ogni render
  const file = useMemo(() => ({ url, httpHeaders: { Authorization: `Bearer ${token}` } }), [url, token]);

  // la pagina occupa la larghezza del riquadro (fino a 900 px)
  useEffect(() => {
    const box = boxRef.current;
    if (!box) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    observer.observe(box);
    return () => observer.disconnect();
  }, []);

  const shown = numPages ? Math.min(Math.max(1, page), numPages) : page;
  const go = (target: number) => onPageChange(numPages ? Math.min(Math.max(1, target), numPages) : Math.max(1, target));

  const submitPage = (e: FormEvent) => {
    e.preventDefault();
    const target = Number(pageDraft);
    if (pageDraft && target > 0) go(target);
    setPageDraft(null);
  };

  return (
    <>
      <div className="flex items-center justify-between gap-3 px-4 py-2.5 border-b border-line shrink-0">
        <div className="hidden sm:flex items-center gap-2.5 min-w-0 leading-tight">
          <FileText className="w-4 h-4 text-ink-subtle shrink-0" aria-hidden="true" />
          <div className="min-w-0">
            <h2 className="text-sm font-medium truncate">Manuale d&apos;uso</h2>
            <p className="font-mono text-xs text-ink-subtle truncate">{machine.serialNumber}_manual_EN.pdf</p>
          </div>
        </div>

        {/* comandi pagina in una pillola blu */}
        <div className="flex items-center rounded-full bg-brand-soft p-0.5">
          <button type="button" onClick={() => go(shown - 1)} disabled={shown <= 1} className={navButton}>
            <ChevronLeft className="w-5 h-5" aria-hidden="true" />
            <span className="sr-only">Pagina precedente</span>
          </button>
          <form onSubmit={submitPage} className="flex items-center gap-1 px-1 text-sm text-brand">
            <label htmlFor="pdf-page" className="sr-only">
              Pagina
            </label>
            <input
              id="pdf-page"
              inputMode="numeric"
              value={pageDraft ?? String(shown)}
              onChange={(e) => setPageDraft(e.target.value.replace(/\D/g, ''))}
              onBlur={submitPage}
              className="w-11 h-8 text-center text-base font-medium tabular-nums text-brand bg-surface rounded-full focus:outline-2 focus:outline-brand"
            />
            <span className="tabular-nums whitespace-nowrap pr-1" aria-hidden="true">
              di {numPages || '…'}
            </span>
          </form>
          <button
            type="button"
            onClick={() => go(shown + 1)}
            disabled={numPages > 0 && shown >= numPages}
            className={navButton}
          >
            <ChevronRight className="w-5 h-5" aria-hidden="true" />
            <span className="sr-only">Pagina successiva</span>
          </button>
        </div>

        <a
          href={`${url}?token=${encodeURIComponent(token)}#page=${shown}`}
          target="_blank"
          rel="noopener noreferrer"
          className="min-h-11 inline-flex items-center gap-1.5 px-3 rounded-full text-sm font-medium text-ink-muted hover:bg-subtle hover:text-ink transition-colors whitespace-nowrap shrink-0"
        >
          <ExternalLink className="w-4 h-4" aria-hidden="true" />
          <span className="sr-only md:not-sr-only">Apri PDF</span>
        </a>
      </div>

      <div ref={boxRef} className="flex-1 overflow-auto overscroll-contain bg-subtle/60 p-3 sm:p-5">
        <Document
          file={file}
          onLoadSuccess={({ numPages: n }) => setNumPages(n)}
          loading={<PageSkeleton />}
          error={
            <p role="alert" className="m-4 px-4 py-3 rounded-xl bg-warn-soft text-warn text-sm">
              Manuale non disponibile. Riprova più tardi o usa «Apri PDF».
            </p>
          }
        >
          {width > 0 && (
            <Page
              pageNumber={shown}
              width={Math.min(width, 900)}
              renderAnnotationLayer={false}
              loading={<PageSkeleton />}
              className="mx-auto w-fit rounded-md overflow-hidden shadow-card"
            />
          )}
        </Document>
      </div>
    </>
  );
}
