import { pdfjs } from 'react-pdf';

// worker di pdf.js (versione legacy, vedi vite.config.ts), condiviso da manuale e anteprima
pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  'pdfjs-dist/legacy/build/pdf.worker.min.mjs',
  import.meta.url
).toString();
