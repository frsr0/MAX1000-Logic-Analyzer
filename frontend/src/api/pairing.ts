// The backend refuses /api, /ws and /mcp without its access token (HTTP 401).
// A browser gets the token as a cookie from the pairing link the backend
// prints at startup (or the phone QR code). The API client reports a 401
// here, and the app shows a "pair this browser" screen.
export const UNPAIRED_EVENT = 'msa:unpaired';

export function reportUnpaired(): void {
  window.dispatchEvent(new Event(UNPAIRED_EVENT));
}

// Another screen took the control lock; the app refreshes its status.
export const CONTROL_LOST_EVENT = 'msa:control-lost';

export function reportControlLost(): void {
  window.dispatchEvent(new Event(CONTROL_LOST_EVENT));
}

/** The pairing URL for a pasted access token (trimmed), or null if empty. */
export function pairingHref(token: string): string | null {
  const t = token.trim();
  return t ? `/pair?token=${encodeURIComponent(t)}` : null;
}
