"""MCP reaches every operation of the app."""
import asyncio
import json

import httpx
import pytest
from mcp import Client

from app.mcp import gateway
from app.mcp import server as mcp_server
from app.mcp.server import app_api, app_request, mcp as MCP_SERVER
from app.state import capture_manager


@pytest.fixture(autouse=True)
def free_lock():
    capture_manager.control.release(capture_manager.control.info().get("holder") or "")
    yield
    capture_manager.control.release(capture_manager.control.info().get("holder") or "")


def test_every_app_route_can_be_reached_from_mcp():
    from app.main import app

    documented = {(method.upper(), path)
                  for path, item in app.openapi()["paths"].items()
                  if path.startswith("/api/") for method in item}
    reachable = {(op["method"], op["path"]) for op in gateway.operations()}
    assert documented - reachable == {
        ("GET", "/api/qr"),
        # the window's answers to app_ui
        ("POST", "/api/ui/claim/{request_id}"),
        ("POST", "/api/ui/reply/{request_id}")}
    for _, path in reachable:
        assert gateway.check_path(path) == path
    # a route added without OpenAPI documentation would be invisible here
    hidden = [route.path for route in app.routes
              if getattr(route, "path", "").startswith("/api/")
              and not getattr(route, "include_in_schema", True)]
    assert hidden == []


def test_app_api_lists_and_details_operations():
    lines = app_api()["operations"]
    assert any(line.startswith("POST /api/mil/gp8600/pattern ") for line in lines)
    detail = app_api("mil/gp8600/pattern")["operations"]
    body = next(op for op in detail if op["path"] == "/api/mil/gp8600/pattern")
    assert "frequency_hz" in body["body"]["properties"]
    assert "$ref" not in json.dumps(detail)
    marker = app_api("markers")["operations"]
    assert any(op.get("parameters") for op in marker)


def test_schema_references_are_cut_off_when_they_nest():
    schemas = {"Node": {"title": "Node", "properties": {"next": {"$ref": "#/x/Node"}}}}
    out = gateway._resolve([{"$ref": "#/x/Node"}], schemas)
    assert json.dumps(out).count("next") == 4 and '"type": "Node"' in json.dumps(out)


def test_app_request_reads_and_changes_through_a_real_mcp_client():
    async def round_trip():
        async with Client(MCP_SERVER, raise_exceptions=True) as client:
            return await client.call_tool(
                "app_request", {"method": "get", "path": "/api/mil/gp8600/status"})

    result = asyncio.run(round_trip())
    assert result.is_error is False
    assert json.loads(result.content[0].text)["json"]["points"] == 6

    made = app_request("POST", "/api/sessions", body={
        "source_format": "csv", "source_text": "D0\n0\n1\n",
        "sample_rate": 1000})
    session_id = made["json"]["id"]
    app_request("PATCH", f"/api/sessions/{session_id}", body={"name": "from mcp"})
    found = app_request("GET", "/api/sessions", query={"search": "from mcp"})
    assert session_id in json.dumps(found)
    app_request("DELETE", f"/api/sessions/{session_id}")
    with pytest.raises(Exception, match="404"):
        app_request("GET", f"/api/sessions/{session_id}")


@pytest.mark.parametrize("path", [
    "/api/qr", "/api/qr/", "/api/QR", "/connect", "/api/../connect",
    "/api/%2e%2e/connect", "/mcp/", "/api/status?x=1", "/api/status#x"])
def test_app_request_never_returns_the_pairing_link(path):
    with pytest.raises(Exception, match="/api/|not available"):
        app_request("GET", path)


def test_app_request_refuses_an_unknown_method():
    with pytest.raises(Exception, match="method must be"):
        app_request("TRACE", "/api/status")


def test_app_request_respects_the_control_lock():
    assert capture_manager.control.acquire("browser", "A browser")
    app_request("GET", "/api/status")                     # reading is fine
    with pytest.raises(Exception, match="held by another client"):
        app_request("POST", "/api/capture/stop")
    app_request("POST", "/api/capture/stop", force_control=True)
    assert capture_manager.control.info()["holder"] == mcp_server.MCP_CLIENT_ID


def _answer(monkeypatch, content, headers):
    monkeypatch.setattr(gateway, "_run", lambda *args: httpx.Response(
        200, content=content, headers=headers))


def test_results_that_are_not_small_json_or_text(monkeypatch, tmp_path):
    monkeypatch.setattr(gateway, "DOWNLOADS", tmp_path)
    _answer(monkeypatch, b"a,b", {"content-type": "text/csv; charset=utf-8"})
    assert app_request("GET", "/api/x")["text"] == "a,b"

    _answer(monkeypatch, b"\x00\x01", {
        "content-type": "application/octet-stream",
        "content-disposition": 'attachment; filename="../run 1.npz"'})
    saved = app_request("GET", "/api/x")
    assert saved["bytes"] == 2
    assert (tmp_path / ".._run_1.npz").read_bytes() == b"\x00\x01"

    monkeypatch.setattr(gateway, "MAX_TEXT", 3)
    _answer(monkeypatch, b'{"a": 1}', {"content-type": "application/json"})
    assert app_request("GET", "/api/big")["file"].endswith("api_big.json")
    _answer(monkeypatch, b"long text", {"content-type": "text/plain"})
    assert app_request("GET", "/api/big")["file"].endswith("api_big")


def test_a_refused_request_is_an_error_with_the_reason(monkeypatch):
    monkeypatch.setattr(gateway, "_run", lambda *args: httpx.Response(
        409, content=b"held elsewhere"))
    with pytest.raises(Exception, match="HTTP 409: held elsewhere"):
        app_request("GET", "/api/x")


def test_the_windows_own_channel_is_not_reachable():
    assert not [o for o in gateway.operations() if o["path"].startswith("/api/ui/")]
    with pytest.raises(ValueError, match="not available"):
        gateway.check_path("/api/ui/reply/abc")
