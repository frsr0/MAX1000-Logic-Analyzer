import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// Keep the browser's Host header (changeOrigin: false): the backend checks
// that a request's Origin matches its Host, and the string shorthand would
// rewrite Host to 127.0.0.1:8000 while Origin stays the dev server's.
const backend = (target: string, ws = false) => ({ target, changeOrigin: false, ws });

export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    proxy: {
      '/api': backend('http://127.0.0.1:8000'),
      '/connect': backend('http://127.0.0.1:8000'),
      '/pair': backend('http://127.0.0.1:8000'),
      '/mcp': backend('http://127.0.0.1:8000'),
      '/ws': backend('ws://127.0.0.1:8000', true),
    },
  },
  build: { chunkSizeWarningLimit: 800 },
});
