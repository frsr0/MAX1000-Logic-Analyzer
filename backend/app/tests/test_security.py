"""Access control: token, pairing cookie, Host/Origin checks, ASGI guard."""
import asyncio
import importlib

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import security
from app.main import app

AUTH = {"Authorization": "Bearer test-token"}


def client(**kw):
    return TestClient(app, base_url="http://localhost:8000", **kw)


# ── token ──────────────────────────────────────────────────────────────

def test_token_comes_from_the_environment_first(tmp_path, monkeypatch):
    monkeypatch.setenv("MSA_TOKEN", " env-token ")
    assert security.load_or_create_token(tmp_path / "t") == "env-token"
    assert not (tmp_path / "t").exists()


def test_token_file_is_created_once_and_reused(tmp_path, monkeypatch):
    monkeypatch.delenv("MSA_TOKEN", raising=False)
    path = tmp_path / "sub" / "access_token"
    first = security.load_or_create_token(path)
    assert len(first) >= 32 and path.read_text().strip() == first
    assert security.load_or_create_token(path) == first


def test_empty_token_file_is_replaced(tmp_path, monkeypatch):
    monkeypatch.delenv("MSA_TOKEN", raising=False)
    path = tmp_path / "access_token"
    path.write_text("  \n")
    token = security.load_or_create_token(path)
    assert token and path.read_text().strip() == token


def test_token_comparison_and_pairing_url():
    assert security.token_matches("test-token")
    assert not security.token_matches("wrong")
    assert not security.token_matches(None)
    assert not security.token_matches("")
    assert security.pairing_url("http://h:1/") == "http://h:1/pair?token=test-token"
    assert security.banner_urls(["http://a", "http://b"]) == [
        "http://a/pair?token=test-token", "http://b/pair?token=test-token"]


# ── Host and Origin ────────────────────────────────────────────────────

@pytest.mark.parametrize("host,ok", [
    ("localhost:8000", True), ("127.0.0.1", True), ("[::1]:8000", True),
    ("::1", True), ("LOCALHOST", True), ("testserver", True),
    ("evil.example:8000", False), ("", False), (None, False),
    ("[::1", False),
])
def test_host_allowlist(host, ok):
    assert security.host_allowed(host) is ok


def test_extra_hosts_and_origins_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("MSA_CORS_ORIGINS", "http://dev:5173/, ,http://x")
    assert security.extra_origins() == ["http://dev:5173", "http://x"]
    assert security.origin_allowed("http://dev:5173", "localhost:8000")


@pytest.mark.parametrize("origin,host,ok", [
    (None, "localhost:8000", True),
    ("", "localhost:8000", True),
    ("http://localhost:8000", "localhost:8000", True),
    ("http://LOCALHOST:8000", "localhost:8000", True),
    ("http://evil.example", "localhost:8000", False),
    ("null", "localhost:8000", False),
    ("garbage", "localhost:8000", False),
    ("http://localhost:8000", None, False),
])
def test_origin_rules(origin, host, ok, monkeypatch):
    monkeypatch.delenv("MSA_CORS_ORIGINS", raising=False)
    assert security.origin_allowed(origin, host) is ok


def test_request_token_and_protected_paths():
    assert security.request_token({"authorization": "Bearer abc "}) == "abc"
    assert security.request_token({"cookie": "a=1; msa_auth=xyz; b=2"}) == "xyz"
    assert security.request_token({"cookie": "a=1"}) is None
    assert security.request_token({}) is None
    for path in ("/api/status", "/ws/status", "/mcp", "/mcp/", "/connect",
                 "/openapi.json", "/docs"):
        assert security.is_protected(path), path
    for path in ("/", "/assets/app.js", "/pair", "/apiary", "/index.html"):
        assert not security.is_protected(path), path


# ── guard, through the real app ────────────────────────────────────────

def test_api_needs_the_token():
    c = client()
    r = c.get("/api/status")
    assert r.status_code == 401
    assert "pairing link" in r.json()["detail"]
    assert client(headers=AUTH).get("/api/status").status_code == 200
    bad = client(headers={"Authorization": "Bearer nope"})
    assert bad.get("/api/status").status_code == 401


def test_unknown_host_is_refused():
    c = TestClient(app, base_url="http://evil.example:8000", headers=AUTH)
    assert c.get("/api/status").status_code == 421


def test_cross_origin_writes_are_refused_even_with_the_token():
    c = client(headers=AUTH)
    r = c.post("/api/control/acquire", json={"client_id": "x"},
               headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    # a cross-origin GET carries no side effects and is left to the token
    assert c.get("/api/status", headers={"Origin": "http://evil.example"}
                 ).status_code == 200


@pytest.mark.parametrize("path", ["/mcp", "/mcp/"])
def test_cross_origin_mcp_reads_are_refused_too(path):
    """The MCP SDK's Origin check is off (it refuses LAN Hosts), so the
    guard checks Origin on MCP GETs (the event stream) as well as writes."""
    r = client(headers=AUTH).get(path, headers={"Origin": "http://evil.example"},
                                 follow_redirects=False)
    assert r.status_code == 403
    # Same-origin and script (no Origin) requests still reach the MCP app.
    from starlette.responses import PlainTextResponse
    reached = TestClient(security.AccessGuard(PlainTextResponse("mcp")),
                         base_url="http://localhost:8000", headers=AUTH)
    for headers in ({"Origin": "http://localhost:8000"}, {}):
        r = reached.get(path, headers=headers)
        assert (r.status_code, r.text) == (200, "mcp"), headers


def test_pairing_sets_a_strict_http_only_cookie_and_redirects():
    c = TestClient(app, base_url="http://127.0.0.1:8000")
    r = c.get("/pair?token=test-token", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    cookie = r.headers["set-cookie"]
    for part in ("msa_auth=test-token", "HttpOnly", "SameSite=Strict", "Path=/"):
        assert part in cookie
    assert "Secure" not in cookie
    assert r.headers["referrer-policy"] == "no-referrer"
    # the cookie now signs the browser in
    assert c.get("/api/status").status_code == 200


def test_pairing_over_https_marks_the_cookie_secure():
    c = TestClient(app, base_url="https://127.0.0.1:8443")
    r = c.get("/pair?token=test-token", follow_redirects=False)
    assert "Secure" in r.headers["set-cookie"]


def test_pairing_with_a_wrong_token_is_refused():
    c = TestClient(app, base_url="http://127.0.0.1:8000")
    assert c.get("/pair?token=nope", follow_redirects=False).status_code == 401
    assert c.get("/pair", follow_redirects=False).status_code == 401


def test_page_shell_is_served_without_a_token():
    r = client().get("/some/client/route")
    assert r.status_code in (200, 404)   # SPA shell when the build exists


def test_websocket_needs_the_token_and_a_matching_origin():
    with pytest.raises(WebSocketDisconnect) as no_token:
        with client().websocket_connect("/ws/status"):
            pass
    assert no_token.value.code == 4401
    with pytest.raises(WebSocketDisconnect) as cross:
        with client(headers=AUTH).websocket_connect(
                "/ws/status", headers={"Origin": "http://evil.example"}):
            pass
    assert cross.value.code == 4403
    with client(headers=AUTH).websocket_connect("/ws/status") as ws:
        assert ws.receive_json()["type"]


def test_guard_passes_lifespan_events_through():
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope["type"])

    asyncio.run(security.AccessGuard(inner)({"type": "lifespan"}, None, None))
    assert seen == ["lifespan"]


def test_extra_origins_enable_credentialed_cors(monkeypatch):
    """A browser preflight carries no credentials; it must reach the CORS
    middleware (inside the guard) for an allowed origin instead of a 401."""
    import app.main as main
    dev = "http://dev.example:5173"
    # configured with capitals and a slash; browsers send the lowercase form
    monkeypatch.setenv("MSA_CORS_ORIGINS", "http://Dev.Example:5173/")
    try:
        reloaded = importlib.reload(main)
        names = [m.cls.__name__ for m in reloaded.app.user_middleware]
        assert "CORSMiddleware" in names and "AccessGuard" in names
        c = TestClient(reloaded.app, base_url="http://localhost:8000")
        preflight = {"Origin": dev, "Access-Control-Request-Method": "POST",
                     "Access-Control-Request-Headers": "authorization"}
        r = c.options("/api/control/acquire", headers=preflight)
        assert r.status_code == 200
        assert r.headers["access-control-allow-origin"] == dev
        assert r.headers["access-control-allow-credentials"] == "true"
        # the real request still needs the token
        assert c.get("/api/status", headers={"Origin": dev}).status_code == 401
        r = c.get("/api/status", headers={"Origin": dev, **AUTH})
        assert r.status_code == 200
        assert r.headers["access-control-allow-origin"] == dev
        # a preflight from any other origin, or a bare OPTIONS, is not exempt
        other = dict(preflight, Origin="http://evil.example")
        assert c.options("/api/status", headers=other).status_code == 401
        assert c.options("/api/status", headers={"Origin": dev}).status_code == 401
    finally:
        monkeypatch.delenv("MSA_CORS_ORIGINS")
        importlib.reload(main)


def test_a_new_lan_address_is_learned_without_a_restart(monkeypatch):
    calls = []

    def names():
        calls.append(1)
        return {"192.168.7.20"}

    monkeypatch.setattr(security, "_machine_names", names)
    monkeypatch.setattr(security, "ALLOWED_HOSTS", set(security.ALLOWED_HOSTS))
    monkeypatch.setattr(security, "_last_host_refresh", -1e9)
    assert security.host_allowed("192.168.7.20:8000")
    assert calls == [1]
    # an unknown host inside the refresh interval is refused without a lookup
    assert not security.host_allowed("evil.example")
    assert calls == [1]
    monkeypatch.setattr(security, "_last_host_refresh", -1e9)
    assert not security.host_allowed("evil.example")
    assert calls == [1, 1]


def test_chunked_body_over_the_limit_is_refused(monkeypatch):
    """No Content-Length, so only the streaming count can stop it."""
    monkeypatch.setattr(security, "MAX_REQUEST_BYTES", 16)
    c = client(headers=AUTH)
    r = c.post("/api/sessions",
               content=iter([b'{"json_text": "', b"x" * 32, b'"}']),
               headers={"Content-Type": "application/json"})
    assert r.status_code == 413
    # under the limit the body reaches the route as usual
    r = c.post("/api/sessions", content=iter([b"{}"]),
               headers={"Content-Type": "application/json"})
    assert r.status_code not in (401, 413)


def test_body_limit_after_the_response_started_drops_the_rest(monkeypatch):
    monkeypatch.setattr(security, "MAX_REQUEST_BYTES", 4)
    sent, seen = [], []
    chunks = iter([{"type": "http.request", "body": b"abcdef",
                    "more_body": False}])

    async def receive():
        return next(chunks)

    async def send(message):
        sent.append(message)

    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200,
                    "headers": []})
        seen.append(await receive())
        seen.append(await receive())
        await send({"type": "http.response.body", "body": b"late"})

    scope = {"type": "http", "method": "POST", "path": "/page",
             "headers": [(b"host", b"localhost:8000")]}
    asyncio.run(security.AccessGuard(inner)(scope, receive, send))
    assert [m["type"] for m in seen] == ["http.disconnect", "http.disconnect"]
    assert sent == [{"type": "http.response.start", "status": 200,
                     "headers": []}]


def test_pairing_on_localhost_moves_to_127_0_0_1_first():
    """The app runs on 127.0.0.1 (Windows stalls on ::1 for localhost), so
    the cookie must be set there, not on localhost."""
    r = client().get("/pair?token=test-token", follow_redirects=False)
    assert r.status_code == 307
    assert r.headers["location"] == "//127.0.0.1:8000/pair?token=test-token"
    assert "set-cookie" not in r.headers
    # another port (the Vite dev server proxying /pair) pairs in place
    dev = TestClient(app, base_url="http://localhost:5173")
    r = dev.get("/pair?token=test-token", follow_redirects=False)
    assert r.status_code == 303 and "msa_auth=test-token" in r.headers["set-cookie"]
    wrong = client().get("/pair?token=nope", follow_redirects=False)
    assert wrong.status_code == 401


def test_destructive_and_driver_level_routes_need_the_control_lock():
    """Session delete/import, the debug bundle and COM-pair creation used to
    skip the control lock; another client's request is now refused."""
    from app.state import capture_manager
    capture_manager.control.acquire("holder", force=True)
    try:
        other = client(headers={**AUTH, "X-Client-Id": "other"})
        for method, path, body in (
                ("DELETE", "/api/sessions/ses_missing", None),
                ("POST", "/api/sessions", {"json_text": "{}"}),
                ("POST", "/api/diagnostics/debug-bundle", None),
                ("POST", "/api/serial/virtual/com-pair",
                 {"port_a": "COM20", "port_b": "COM21"})):
            r = other.request(method, path, json=body)
            assert r.status_code == 409, (path, r.status_code, r.text)
            assert "controlled by another client" in r.json()["detail"]
    finally:
        capture_manager.control.release("holder")
