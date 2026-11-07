# frontend (owner: partner A)

React + TypeScript + Tailwind, mobile first.

To do:
- init: `npm create vite@latest . -- --template react-ts`
- route `/machine/:id/manual` opened by the QR code
- PDF viewer (native `<embed>` first; `react-pdf` only if jump-to-page is needed)
- chat UI consuming the SSE stream described in `../docs/API_CONTRACT.md`
  (until the backend is ready, mock the stream with a fixed list of events)
