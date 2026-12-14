"""Ask an open app window to list or operate its controls.

The request goes out on the status socket. One window claims it, does it and
posts the answer back, so a second window (a phone) never repeats a click.
"""
from __future__ import annotations

import secrets
import threading
from typing import Any

from ..websocket.manager import manager

TIMEOUT_S = 8.0
_lock = threading.Lock()
_pending: dict[str, dict] = {}


def ask(command: dict) -> Any:
    """Have a window carry out *command* and return what it answers."""
    if not manager.has_subscribers("status"):
        raise ValueError("No app window is open: open the app to use its controls")
    request_id = secrets.token_hex(8)
    waiting = {"claimed": False, "done": threading.Event(), "reply": None}
    with _lock:
        _pending[request_id] = waiting
    try:
        manager.publish_threadsafe(
            "status", "ui_command", {"id": request_id, **command})
        if not waiting["done"].wait(TIMEOUT_S):
            raise ValueError("The app window did not answer: reload it, or "
                             "restart the app if it is older than this backend")
    finally:
        with _lock:
            _pending.pop(request_id, None)
    reply = waiting["reply"]
    if reply.get("error"):
        raise ValueError(reply["error"])
    return reply.get("result")


def claim(request_id: str) -> bool:
    """True for the first window that asks to carry out a request."""
    with _lock:
        waiting = _pending.get(request_id)
        if waiting is None or waiting["claimed"]:
            return False
        waiting["claimed"] = True
        return True


def answer(request_id: str, reply: dict) -> bool:
    with _lock:
        waiting = _pending.get(request_id)
    if waiting is None:
        return False
    waiting["reply"] = reply
    waiting["done"].set()
    return True
