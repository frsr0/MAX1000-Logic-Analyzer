"""WebSocket endpoints. Topics map 1:1 to the manager's broadcast topics:

  /ws/status              device + session lifecycle events
  /ws/accelerometer       lossless decoded live XYZ samples
  /ws/accelerometer/pose  latest decoded pose target
  /ws/accelerometer/waveform ordered raw accelerometer bus waveform chunks
  /ws/capture             capture progress
  /ws/logs                live log stream
  /ws/session/{id}        waveform_ready / measurement_updated for a session
  /ws/decoder/{id}        decoder progress for a session

Clients may send {"type": "ping"} keepalives; everything else is ignored —
hardware is only controllable via REST (with the control lock)."""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..state import capture_manager
from .manager import manager

router = APIRouter()
WEBSOCKET_HEARTBEAT_S = 1.0
WEBSOCKET_MAX_MISSED_HEARTBEATS = 3


async def _serve(ws: WebSocket, topic: str, hello: dict | None = None) -> None:
    # The page's id (?client=...) lets the manager count windows, not sockets.
    if not await manager.connect(ws, topic, ws.query_params.get("client")):
        return
    try:
        if hello is not None:
            await ws.send_text(json.dumps(hello))
        missed_heartbeats = 0
        while True:
            try:
                msg = await asyncio.wait_for(
                    ws.receive_text(), timeout=WEBSOCKET_HEARTBEAT_S)
            except asyncio.TimeoutError:
                # Browser navigation does not always deliver the close event
                # to the ASGI receive task promptly. A small server-side send
                # makes dead sockets observable and keeps the topic sets from
                # accumulating stale waveform consumers.
                missed_heartbeats += 1
                if missed_heartbeats >= WEBSOCKET_MAX_MISSED_HEARTBEATS:
                    await ws.close(code=1000)
                    break
                await ws.send_text('{"type":"ping"}')
                continue
            missed_heartbeats = 0
            try:
                data = json.loads(msg)
                if data.get("type") == "ping":
                    await ws.send_text(json.dumps({"type": "pong"}))
            except json.JSONDecodeError:
                pass
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        manager.disconnect(ws, topic)


@router.websocket("/ws/status")
async def ws_status(ws: WebSocket):
    await _serve(ws, "status", hello={
        "type": "status_snapshot", "ts": 0,
        "data": capture_manager.status()})


@router.websocket("/ws/capture")
async def ws_capture(ws: WebSocket):
    await _serve(ws, "capture", hello={
        "type": "capture_state", "ts": 0,
        "data": {"state": capture_manager.capture_state,
                 "progress": capture_manager.capture_progress}})


@router.websocket("/ws/accelerometer")
async def ws_accelerometer(ws: WebSocket):
    """Stream the lossless decoded LIS3DH history."""
    await _serve(ws, "accelerometer")


@router.websocket("/ws/accelerometer/pose")
async def ws_accelerometer_pose(ws: WebSocket):
    """Stream the newest LIS3DH pose target without an archival backlog."""
    await _serve(ws, "accelerometer_pose")


@router.websocket("/ws/accelerometer/waveform")
async def ws_accelerometer_waveform(ws: WebSocket):
    """Stream ordered raw accelerometer bus waveform chunks."""
    await _serve(ws, "accelerometer_waveform")


@router.websocket("/ws/accelerometer/waveform-binary")
async def ws_accelerometer_waveform_binary(ws: WebSocket):
    """Stream ordered raw accelerometer samples without JSON/base64."""
    await _serve(ws, "accelerometer_waveform_binary")


@router.websocket("/ws/logs")
async def ws_logs(ws: WebSocket):
    await _serve(ws, "logs")


@router.websocket("/ws/session/{session_id}")
async def ws_session(ws: WebSocket, session_id: str):
    await _serve(ws, f"session:{session_id}")


@router.websocket("/ws/decoder/{session_id}")
async def ws_decoder(ws: WebSocket, session_id: str):
    await _serve(ws, f"decoder:{session_id}")
