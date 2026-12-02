"""Access control for the backend: a per-install token, cookie pairing, and
an ASGI guard for every HTTP, WebSocket and MCP request.

The backend listens on the LAN by default (phones and tablets open it from a
QR code), so it must not trust the network. Every request has to carry the
install's access token:

- browsers get it once from a pairing link (``/pair?token=...``) printed in
  the startup banner and encoded in the QR code; the link sets an HttpOnly,
  SameSite=Strict cookie and redirects to the app, so the token does not stay
  in the address bar;
- scripts, MCP clients and tests send ``Authorization: Bearer <token>``.

The token comes from ``MSA_TOKEN`` or, failing that, from
``DATA_DIR/access_token`` (created on first start, readable by the user only).

Besides the token, the guard rejects requests whose Host header is not one of
this machine's names or addresses (DNS rebinding) and requests whose Origin
header names another site (a page elsewhere driving the board through the
user's browser). CORS stays same-origin: the app is served by this backend
(and proxied by Vite in development), so no cross-origin access is needed.
"""
from __future__ import annotations

import hmac
import logging
import os
import secrets
import socket
import time
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import parse_qs, urlsplit

from .config import DATA_DIR, MAX_REQUEST_BYTES, PORT

log = logging.getLogger("msa.security")

COOKIE_NAME = "msa_auth"
TOKEN_FILE = DATA_DIR / "access_token"
PAIR_PATH = "/pair"

# Paths served without a token: the pairing link itself and the page shell
# (index.html and its hashed assets), so an unpaired browser can show the
# "open the pairing link" screen. Every /api, /ws and /mcp path needs a token.
_PROTECTED_PREFIXES = ("/api", "/ws", "/mcp", "/connect", "/docs",
                       "/redoc", "/openapi.json")


def load_or_create_token(path: Path = TOKEN_FILE) -> str:
    """The install's access token: ``MSA_TOKEN``, else the token file."""
    env = os.environ.get("MSA_TOKEN", "").strip()
    if env:
        return env
    try:
        token = path.read_text(encoding="utf-8").strip()
        if token:
            return token
    except FileNotFoundError:
        pass
    token = secrets.token_urlsafe(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:  # pragma: no cover - Windows ACLs ignore POSIX modes
        pass
    log.info("Created access token at %s", path)
    return token


ACCESS_TOKEN = load_or_create_token()


def token_matches(candidate: Optional[str]) -> bool:
    return bool(candidate) and hmac.compare_digest(
        candidate.encode("utf-8"), ACCESS_TOKEN.encode("utf-8"))


def pairing_url(base: str) -> str:
    return f"{base.rstrip('/')}{PAIR_PATH}?token={ACCESS_TOKEN}"


def _machine_names() -> set[str]:
    names = {"localhost", "127.0.0.1", "::1", "[::1]"}
    try:
        host = socket.gethostname()
        names.update({host.lower(), f"{host.lower()}.local"})
        for info in socket.getaddrinfo(host, None):
            names.add(str(info[4][0]).lower())
    except OSError:  # pragma: no cover - resolver unavailable
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            names.add(s.getsockname()[0])
    except OSError:  # pragma: no cover - offline machine
        pass
    extra = os.environ.get("MSA_ALLOWED_HOSTS", "")
    names.update(h.strip().lower() for h in extra.split(",") if h.strip())
    return names


ALLOWED_HOSTS = _machine_names()
# A LAN address can change after startup (DHCP renewal, a new interface). An
# unknown Host re-reads the machine's names, at most this often, before it is
# refused, so a phone on the new address works without a restart.
HOST_REFRESH_INTERVAL_S = 30.0
_last_host_refresh = time.monotonic()


def _host_only(value: str) -> str:
    """'host:port' -> 'host'; '[::1]:8000' -> '::1'."""
    value = value.strip().lower()
    if value.startswith("["):
        return value[1:value.find("]")] if "]" in value else value
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


def host_allowed(host_header: Optional[str]) -> bool:
    global _last_host_refresh
    if not host_header:
        return False
    host = _host_only(host_header)
    if host in ALLOWED_HOSTS:
        return True
    now = time.monotonic()
    if now - _last_host_refresh < HOST_REFRESH_INTERVAL_S:
        return False
    _last_host_refresh = now
    ALLOWED_HOSTS.update(_machine_names())
    return host in ALLOWED_HOSTS


def extra_origins() -> list[str]:
    # An origin's scheme and host are case-insensitive and browsers send them
    # in lowercase, so a configured "http://Dev.example:5173" must match too
    # (here and in CORSMiddleware, which compares against this list exactly).
    raw = os.environ.get("MSA_CORS_ORIGINS", "")
    return [o.strip().rstrip("/").lower() for o in raw.split(",") if o.strip()]


def is_extra_origin(origin: Optional[str]) -> bool:
    return bool(origin) and origin.rstrip("/").lower() in extra_origins()


def origin_allowed(origin: Optional[str], host_header: Optional[str]) -> bool:
    """No Origin (a script or a same-origin GET) is fine; a browser Origin
    must be this backend itself or an explicitly allowed extra origin."""
    if not origin:
        return True
    if is_extra_origin(origin):
        return True
    if origin == "null":
        return False
    parts = urlsplit(origin)
    return bool(parts.netloc) and bool(host_header) and (
        parts.netloc.lower() == host_header.strip().lower())


def _headers(scope) -> dict[str, str]:
    return {k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in scope.get("headers", [])}


def _cookie(headers: dict[str, str], name: str) -> Optional[str]:
    for part in headers.get("cookie", "").split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            return value
    return None


def request_token(headers: dict[str, str]) -> Optional[str]:
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return _cookie(headers, COOKIE_NAME)


def is_protected(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") or path.startswith(p + "?")
               for p in _PROTECTED_PREFIXES)


def _cookie_header(token: str, secure: bool) -> bytes:
    parts = [f"{COOKIE_NAME}={token}", "Path=/", "HttpOnly", "SameSite=Strict",
             "Max-Age=31536000"]
    if secure:
        parts.append("Secure")
    return "; ".join(parts).encode("latin-1")


class AccessGuard:
    """Pure ASGI middleware so it covers HTTP, WebSockets and mounted apps
    (MCP) alike. FastAPI dependencies would miss the latter two."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        kind = scope["type"]
        if kind not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = _headers(scope)
        host = headers.get("host")
        path = scope.get("path", "")
        if not host_allowed(host):
            await self._deny(kind, send, 421, "Unknown host")
            return
        method = scope.get("method", "GET")
        # MCP's own Origin check (part of its DNS-rebinding guard) is off
        # because it refuses LAN Hosts, so check Origin here on every MCP
        # request, its GET event stream included, not only on writes.
        mcp = path == "/mcp" or path.startswith("/mcp/")
        unsafe = (kind == "websocket" or mcp
                  or method not in ("GET", "HEAD", "OPTIONS"))
        if unsafe and not origin_allowed(headers.get("origin"), host):
            await self._deny(kind, send, 403, "Cross-origin request refused")
            return
        if kind == "http" and path == PAIR_PATH:
            await self._pair(scope, send, host)
            return
        length = headers.get("content-length", "")
        if length.isdigit() and int(length) > MAX_REQUEST_BYTES:
            await self._deny(kind, send, 413, "Request body too large")
            return
        if (method == "OPTIONS" and kind == "http"
                and "access-control-request-method" in headers
                and is_extra_origin(headers.get("origin"))):
            # A CORS preflight never carries credentials. Let the CORS
            # middleware (inside this guard) answer it for an origin the
            # operator allowed; the real request still needs the token.
            # Only MSA_CORS_ORIGINS qualify: the CORS middleware exists only
            # for them, and the backend's own origin is same-origin, which
            # browsers never preflight.
            await self.app(scope, receive, send)
            return
        if is_protected(path) and not token_matches(request_token(headers)):
            await self._deny(kind, send, 401,
                             "Not paired: open the pairing link from the "
                             "backend console or QR code, or send "
                             "Authorization: Bearer <token>")
            return
        if kind == "http":
            receive, send = self._body_limited(kind, receive, send)
        await self.app(scope, receive, send)

    def _body_limited(self, kind, receive, send):
        """Enforce MAX_REQUEST_BYTES on the body as it arrives, so a chunked
        request with no Content-Length cannot get past the header check. Over
        the limit, answer 413 (if nothing was sent yet), tell the app the
        client went away, and drop whatever the app tries to send after."""
        received = 0
        started = False
        refused = False

        async def limited_receive():
            nonlocal received, refused
            if refused:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > MAX_REQUEST_BYTES:
                    refused = True
                    if not started:
                        await self._deny(kind, send, 413,
                                         "Request body too large")
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message):
            nonlocal started
            if refused:
                return
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        return limited_receive, guarded_send

    async def _pair(self, scope, send, host: str):
        query_string = scope.get("query_string", b"").decode("latin-1")
        query = parse_qs(query_string)
        token = (query.get("token") or [""])[0]
        if not token_matches(token):
            await self._deny("http", send, 401, "Wrong or missing pairing token")
            return
        if host.strip().lower() == f"localhost:{PORT}":
            # The app runs on 127.0.0.1 (Windows tries ::1 first for
            # "localhost" and stalls on an IPv4-only listener; the page moves
            # itself there). Set the cookie on the address the app will use.
            # Only on the backend's own port: the Vite dev server proxies
            # /pair from its own port and may listen on ::1 only.
            target = f"//127.0.0.1:{PORT}{PAIR_PATH}?{query_string}"
            await send({"type": "http.response.start", "status": 307,
                        "headers": [(b"location", target.encode("latin-1")),
                                    (b"cache-control", b"no-store"),
                                    (b"referrer-policy", b"no-referrer")]})
            await send({"type": "http.response.body", "body": b""})
            return
        secure = scope.get("scheme") == "https"
        await send({"type": "http.response.start", "status": 303,
                    "headers": [(b"location", b"/"),
                                (b"set-cookie", _cookie_header(token, secure)),
                                (b"cache-control", b"no-store"),
                                (b"referrer-policy", b"no-referrer")]})
        await send({"type": "http.response.body", "body": b""})

    @staticmethod
    async def _deny(kind, send, status, message):
        if kind == "websocket":
            # Close before accept: the client sees a failed handshake.
            await send({"type": "websocket.close", "code": 4401 if status == 401
                        else 4403, "reason": message[:120]})
            return
        body = ('{"detail": "%s"}' % message.replace('"', "'")).encode("utf-8")
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


def banner_urls(urls: Iterable[str]) -> list[str]:
    return [pairing_url(u) for u in urls]
