"""Application startup, fallback, and entrypoint contracts."""
from __future__ import annotations

import asyncio
import builtins
import runpy
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from app import main
from app import config
from app.hardware.base import HardwareError
from app.mcp import server as mcp_server


def test_lan_ip_success_closes_probe_socket(monkeypatch):
    probe = MagicMock()
    probe.__enter__.return_value = probe
    probe.getsockname.return_value = ("192.168.1.25", 54321)
    monkeypatch.setattr(main.socket, "socket", Mock(return_value=probe))
    assert main.lan_ip() == "192.168.1.25"
    probe.connect.assert_called_once_with(("8.8.8.8", 80))
    probe.__exit__.assert_called_once()


def test_lan_ip_closes_probe_socket_when_connect_fails(monkeypatch):
    probe = MagicMock()
    probe.__enter__.return_value = probe
    probe.connect.side_effect = OSError("network unreachable")
    monkeypatch.setattr(main.socket, "socket", Mock(return_value=probe))
    assert main.lan_ip() is None
    probe.__exit__.assert_called_once()


def test_lifespan_without_mcp_initialises_and_always_stops_services(monkeypatch, capsys):
    setup = Mock()
    set_loop = Mock()
    stop_bridge = Mock()
    disconnect = Mock()
    logger = Mock()
    order = []
    logger.resume_if_needed.side_effect = lambda: order.append("resume") or False
    logger.shutdown.side_effect = lambda: order.append("logger shutdown")
    stop_bridge.side_effect = lambda: order.append("serial stop")
    disconnect.side_effect = lambda: order.append("disconnect")
    monkeypatch.setattr(main, "setup_logging", setup)
    monkeypatch.setattr(main.manager, "set_loop", set_loop)
    monkeypatch.setattr(main, "lan_ip", lambda: "10.0.0.2")
    monkeypatch.setattr(main, "MCP_SERVER", None)
    monkeypatch.setattr(main, "max6675_logger", logger)
    monkeypatch.setattr(main.virtual_com_manager, "stop", stop_bridge)
    monkeypatch.setattr(main.capture_manager, "disconnect", disconnect)

    async def exercise():
        async with main.lifespan(main.app):
            assert setup.call_count == 1
            assert set_loop.call_args.args[0] is asyncio.get_running_loop()
            # Resume runs at startup, before the app serves requests.
            assert order == ["resume"]
            logger.resume_if_needed.assert_called_once_with()
            logger.shutdown.assert_not_called()

    asyncio.run(exercise())
    banner = capsys.readouterr().out
    assert "http://10.0.0.2" in banner
    logger.shutdown.assert_called_once_with()
    stop_bridge.assert_called_once_with()
    disconnect.assert_called_once_with()
    # The MAX6675 run thread stops before the device is disconnected.
    assert order == ["resume", "logger shutdown", "serial stop", "disconnect"]


def test_hardware_error_handler_maps_device_failure_to_502():
    response = asyncio.run(main.hardware_error_handler(Mock(), HardwareError("offline")))
    assert response.status_code == 502
    assert response.body == b'{"detail":"offline"}'


def test_lifespan_banner_uses_localhost_when_lan_address_is_unavailable(monkeypatch, capsys):
    monkeypatch.setattr(main, "lan_ip", lambda: None)
    monkeypatch.setattr(main, "MCP_SERVER", None)
    monkeypatch.setattr(main, "max6675_logger", Mock())
    monkeypatch.setattr(main.virtual_com_manager, "stop", Mock())
    monkeypatch.setattr(main.capture_manager, "disconnect", Mock())
    async def exercise():
        async with main.lifespan(main.app):
            pass
    asyncio.run(exercise())
    output = capsys.readouterr().out
    assert output.count("Open the app (pairing link") == 1
    assert "http://127.0.0.1:8000/pair?token=test-token" in output
    assert "Phone/tablet QR code (in a paired browser):  http://127.0.0.1" in output
    assert "Authorization: Bearer" in output


def test_spa_returns_existing_asset_or_index(monkeypatch, tmp_path):
    asset = tmp_path / "asset.txt"
    index = tmp_path / "index.html"
    asset.write_text("asset", encoding="utf-8")
    index.write_text("index", encoding="utf-8")
    monkeypatch.setattr(main, "FRONTEND_DIST", tmp_path)
    existing = asyncio.run(main.spa("asset.txt"))
    fallback = asyncio.run(main.spa("missing"))
    assert Path(existing.path) == asset
    assert Path(fallback.path) == index
    assert fallback.headers["cache-control"] == "no-store"
    # An empty path and any traversal outside FRONTEND_DIST both fall back to
    # index.html instead of serving arbitrary files.
    assert Path(asyncio.run(main.spa("")).path) == index
    assert Path(asyncio.run(main.spa("../escape.txt")).path) == index


def test_main_module_loads_api_fallback_when_optional_mcp_import_fails(monkeypatch, caplog):
    original_import = builtins.__import__

    def import_without_mcp(name, globals=None, locals=None, fromlist=(), level=0):
        if name in ("app.mcp.server", "mcp.server") or (
                name == "mcp" and "server" in fromlist):
            raise ImportError("MCP intentionally unavailable")
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", import_without_mcp)
    with caplog.at_level("WARNING", logger="msa"), \
            pytest.warns(RuntimeWarning, match="found in sys.modules"):
        namespace = runpy.run_module("app.main", run_name="app._main_without_mcp")
    assert namespace["MCP_SERVER"] is None
    # The warning says why, so an outdated mcp is not mistaken for a missing one.
    assert "MCP support is unavailable (MCP intentionally unavailable)" in caplog.text
    assert "mcp_root_redirect" not in namespace
    assert "spa" in namespace


def test_main_module_exposes_api_root_when_frontend_is_not_built(monkeypatch, tmp_path):
    missing_dist = tmp_path / "frontend-not-built"
    monkeypatch.setattr(config, "FRONTEND_DIST", missing_dist)
    with pytest.warns(RuntimeWarning, match="found in sys.modules"):
        namespace = runpy.run_module("app.main", run_name="app._main_without_frontend")

    response = asyncio.run(namespace["root"]())
    assert response == {
        "app": main.APP_NAME,
        "version": main.APP_VERSION,
        "note": "Frontend not built — run `npm run build` in frontend/, "
                "or use the API directly (/docs).",
    }
    assert "spa" not in namespace


def test_mcp_stdio_entrypoint_invokes_mcp_run(monkeypatch):
    run = Mock()
    monkeypatch.setattr(type(mcp_server.mcp), "run", run)
    with pytest.warns(RuntimeWarning, match="found in sys.modules"):
        runpy.run_module("app.mcp.server", run_name="__main__")
    run.assert_called_once_with(transport="stdio")


def test_fastapi_telemetry_is_off_so_requests_skip_its_middleware():
    # FastAPI's telemetry middleware raised TypeError on every request with
    # opentelemetry-api 1.46.0; with every signal off it never runs.
    assert {key: main.app._telemetry[key] for key in ("tracing", "metrics", "logs")} == {
        "tracing": False, "metrics": False, "logs": False}
    assert main.app._native_telemetry.enabled() is False
