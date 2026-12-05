import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { VitePWA } from 'vite-plugin-pwa';

export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    VitePWA({
      registerType: 'autoUpdate',
      includeAssets: ['icon.svg', 'apple-touch-icon.png'],
      manifest: {
        name: 'AROL Fleet Assistant',
        short_name: 'AROL Mobile',
        description: 'Assistente AI multi-agente e manuali tecnici per macchine AROL',
        theme_color: '#ffffff',
        background_color: '#f3f4f6',
        display: 'standalone',
        orientation: 'portrait',
        start_url: '/machines',
        // PNG per Android e iOS, SVG per i browser che lo accettano
        icons: [
          { src: '/icon-192.png', sizes: '192x192', type: 'image/png' },
          { src: '/icon-512.png', sizes: '512x512', type: 'image/png', purpose: 'any maskable' },
          { src: '/icon.svg', sizes: 'any', type: 'image/svg+xml' },
        ],
      },
      workbox: {
        navigateFallbackDenylist: [/^\/api\//],
      },
    }),
  ],
  // pdf.js (~650 kB) e' in un pezzo a parte, scaricato solo quando si apre il manuale
  build: { chunkSizeWarningLimit: 900 },
  // versione "legacy" di pdf.js: funziona anche su iPhone non aggiornati (Safari e Chrome usano WebKit)
  resolve: {
    alias: [
      { find: /^pdfjs-dist$/, replacement: 'pdfjs-dist/legacy/build/pdf.mjs' },
      { find: /^pdfjs-dist\/web\/pdf_viewer\.mjs$/, replacement: 'pdfjs-dist/legacy/web/pdf_viewer.mjs' },
    ],
  },
  server: {
    host: true,
    port: 5173,
    // il telefono parla solo con Vite: le chiamate /api passano al gateway sul Mac
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
});