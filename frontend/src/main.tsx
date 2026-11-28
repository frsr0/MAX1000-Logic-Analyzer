import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import { localOriginRedirect } from './api/endpoint';
import './styles/global.css';

// A localhost:8000 page moves to 127.0.0.1:8000 before anything talks to the
// backend (see endpoint.ts): same-origin requests, no IPv6 fallback stall.
const moved = localOriginRedirect();
if (moved) {
  window.location.replace(moved);
} else {
  ReactDOM.createRoot(document.getElementById('root')!).render(
    <React.StrictMode>
      <App />
    </React.StrictMode>,
  );
}
