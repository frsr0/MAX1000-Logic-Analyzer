/**
 * Backend URLs are same-origin: the backend serves this app (Vite proxies in
 * development) and its access cookie and Origin check are per origin.
 *
 * The packaged app is reached as http://localhost:8000 by habit, but Uvicorn
 * listens on IPv4 only and Windows resolves `localhost` to ::1 first, so every
 * request would wait for the IPv6 refusal before retrying 127.0.0.1 (seconds
 * of apparent UI lag). Rather than send requests cross-origin to 127.0.0.1
 * (which would lose the pairing cookie and fail the Origin check), the page
 * moves itself to 127.0.0.1 once at startup; see localOriginRedirect.
 */
export function backendUrl(path: string): string {
  return path;
}

export function backendWebSocketUrl(path: string): string {
  const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${protocol}//${location.host}${path}`;
}

/** Append one query parameter to a path that may or may not have a query. */
export function withQueryParam(path: string, key: string, value: string): string {
  return `${path}${path.includes('?') ? '&' : '?'}${encodeURIComponent(key)}=${encodeURIComponent(value)}`;
}

type Loc = Pick<Location, 'hostname' | 'port' | 'protocol' | 'pathname' | 'search' | 'hash'>;

/** The 127.0.0.1 URL to move a localhost:8000 page to, or null. */
export function localOriginRedirect(loc: Loc = location): string | null {
  if (loc.hostname !== 'localhost' || loc.port !== '8000') return null;
  return `${loc.protocol}//127.0.0.1:8000${loc.pathname}${loc.search}${loc.hash}`;
}
