"""MAX1000 Mixed-Signal Analyser — backend server.

Run:  python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
 or:  cd backend && python run.py

Every /api, /ws and /mcp request needs the install's access token; open the
pairing link the startup banner prints (see security.py).
"""
from __future__ import annotations

import asyncio
import logging
import socket
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from .api import (capture, decoders, devices, diagnostics, exports, generator,
                  measurements, mil, replay, serial, sessions, status, ui,
                  validation, waveform)
from .api.mil import max6675_logger
from .build_info import APP_COMMIT
from .config import APP_NAME, APP_VERSION, FRONTEND_DIST, PORT
from .diagnostics.logger import setup_logging
from .hardware.base import HardwareError
from .state import capture_manager
from .mil.accelerometer import accelerometer
from .mil.gp8600 import gp8600_pattern
from .generator.sweep_job import generator_sweep
from .security import TOKEN_FILE, AccessGuard, extra_origins, pairing_url
from .mil.rs485_bridge import rs485_bridge
from .mil.rs485_monitor import rs485_monitor
from .serial import virtual_com_manager
from .static_assets import hashed_assets
from .websocket import status_ws
from .websocket.manager import manager

try:
    from .mcp.server import HTTP_APP_OPTIONS as MCP_HTTP_OPTIONS
    from .mcp.server import mcp as MCP_SERVER
except ImportError as exc:  # MCP stays optional for API-only installs.
    MCP_SERVER = None
    # Keep the reason: an outdated mcp (1.x has no mcp.server.mcpserver)
    # fails here exactly like a missing one.
    MCP_IMPORT_ERROR = str(exc)

log = logging.getLogger("msa")
if MCP_SERVER is None:
    log.warning("MCP support is unavailable (%s); install backend/requirements.txt "
                "(mcp 2.x) to enable /mcp/", MCP_IMPORT_ERROR)


def lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    manager.set_loop(asyncio.get_running_loop())
    log.info("%s v%s (%s) starting", APP_NAME, APP_VERSION,
             APP_COMMIT or "commit unknown")
    urls = [f"http://127.0.0.1:{PORT}"]  # not localhost: see security._pair
    ip = lan_ip()
    if ip:
        urls.append(f"http://{ip}:{PORT}")
    banner = "\n".join([
        "",
        "=" * 60,
        f"  {APP_NAME} v{APP_VERSION}",
        f"  Built from commit {APP_COMMIT or 'unknown'}",
        "=" * 60,
        "  Open the app (pairing link: it signs this browser in):",
        *[f"    {pairing_url(u)}" for u in urls],
        f"  Phone/tablet QR code (in a paired browser):  {urls[-1]}/connect",
        f"  Scripts and MCP: Authorization: Bearer <token in {TOKEN_FILE}>",
        "=" * 60,
        "",
    ])
    print(banner, flush=True)
    max6675_logger.resume_if_needed()
    if MCP_SERVER is not None:
        async with MCP_SERVER.session_manager.run():
            yield
    else:
        yield
    gp8600_pattern.stop()       # finishes its pass before the device closes
    generator_sweep.stop()
    max6675_logger.shutdown()
    accelerometer.stop()
    rs485_bridge.stop()
    rs485_monitor.stop()
    virtual_com_manager.stop()
    capture_manager.disconnect()
    capture_manager.store.flush_live()
    log.info("Backend stopped")


# FastAPI instruments every request with OpenTelemetry by default. This app
# exports no telemetry, and the instrumentation broke every request when
# opentelemetry-api 1.46.0 changed get_logger() under FastAPI 0.165 (2026-12-04),
# so it is turned off: requests then skip FastAPI's telemetry middleware.
TELEMETRY_OFF = {"tracing": False, "metrics": False, "logs": False}

app = FastAPI(title=APP_NAME, version=APP_VERSION, lifespan=lifespan,
              telemetry=TELEMETRY_OFF)

# The backend listens on the LAN, so every /api, /ws and /mcp request must
# carry the install's access token (security.py). CORS is same-origin: the app
# is served from here (Vite proxies in development). Extra origins are opt-in
# through MSA_CORS_ORIGINS.
if extra_origins():
    app.add_middleware(
        CORSMiddleware,
        allow_origins=extra_origins(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
app.add_middleware(AccessGuard)


@app.exception_handler(HardwareError)
async def hardware_error_handler(request: Request, exc: HardwareError):
    return JSONResponse(status_code=502, content={"detail": str(exc)})


for r in (status, devices, capture, sessions, waveform, decoders,
          measurements, exports, generator, replay, mil, diagnostics,
          validation, serial, ui):
    app.include_router(r.router)
app.include_router(status_ws.router)

# MCP uses the recommended Streamable HTTP transport.  The server's path is
# configured as "/" so the public endpoint is /mcp/ rather than /mcp/mcp when
# mounted into this existing FastAPI application.
if MCP_SERVER is not None:
    app.mount("/mcp", MCP_SERVER.streamable_http_app(**MCP_HTTP_OPTIONS))

    @app.api_route("/mcp", methods=["GET", "POST", "DELETE"],
                   include_in_schema=False)
    async def mcp_root_redirect():
        # Starlette mounts match /mcp/ as the child root; preserve the
        # conventional no-slash URL as a redirect for MCP clients.
        return RedirectResponse(url="/mcp/", status_code=307)


# Serve the built frontend (frontend/dist) when present; SPA fallback to
# index.html so client-side routes work on refresh.
if FRONTEND_DIST.exists():
    app.mount("/assets", hashed_assets(FRONTEND_DIST / "assets"),
              name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):
        if path:
            # Confine to FRONTEND_DIST: resolve both sides and reject any
            # escape (e.g. "../" or an absolute path) before touching disk.
            root = FRONTEND_DIST.resolve()
            candidate = (root / path).resolve()
            if candidate.is_relative_to(root) and candidate.is_file():
                return FileResponse(candidate)
        # Hashed assets are cacheable, but the SPA entry point must always be
        # revalidated. Otherwise a browser can retain an older index that
        # points at a worker bundle already removed by the next build.
        return FileResponse(
            FRONTEND_DIST / "index.html",
            headers={"Cache-Control": "no-store"},
        )
else:
    @app.get("/", include_in_schema=False)
    async def root():
        return {"app": APP_NAME, "version": APP_VERSION,
                "note": "Frontend not built — run `npm run build` in "
                        "frontend/, or use the API directly (/docs)."}
