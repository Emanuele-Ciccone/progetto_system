import { useMemo } from 'react';
import { Document, Page } from 'react-pdf';
import { getSessionToken } from '../sseClient';
import './pdfWorker';

// disegno della macchina ritagliato dalla copertina del suo manuale (in alto a destra)
export default function MachineThumb({ machineId }: { machineId: string }) {
  const token = getSessionToken();
  const file = useMemo(
    () => ({
      url: `/api/machines/${encodeURIComponent(machineId)}/manual`,
      httpHeaders: { Authorization: `Bearer ${token}` },
    }),
    [machineId, token]
  );
  return (
    <Document file={file} loading={null} error={null}>
      <div className="absolute -left-[38px] -top-[1px]">
        <Page pageNumber={1} width={92} renderTextLayer={false} renderAnnotationLayer={false} loading={null} />
      </div>
    </Document>
  );
}
