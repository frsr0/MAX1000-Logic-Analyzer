"""Tell open app windows what an MCP agent is doing, as it does it.

Only tools that act are listed; reading and listing stay quiet. Each entry is
(what to say, the page to show, the Hardware lab app to open).
"""
from __future__ import annotations

import itertools

from ..websocket.manager import manager

_CAPTURE = ("capture", None)
_GENERATOR = ("generator", None)
_RS485 = ("mil", "rs485")
_THERMO = ("mil", "max6675")
_NOWHERE = (None, None)

ACTIONS = {
    "connect_analyser": ("Connecting to the analyser", *_NOWHERE),
    "disconnect_analyser": ("Disconnecting the analyser", *_NOWHERE),
    "capture": ("Starting a capture", *_CAPTURE),
    "wait_for_capture": ("Waiting for the capture", *_CAPTURE),
    "stop_capture": ("Stopping the capture", *_CAPTURE),
    "add_decoder": ("Decoding a capture", *_CAPTURE),
    "send_generator": ("Driving the signal generator", *_GENERATOR),
    "generator_self_test": ("Testing the signal generator", *_GENERATOR),
    "max6675_read_once": ("Reading the thermocouple", *_THERMO),
    "max6675_start": ("Starting the thermocouple logger", *_THERMO),
    "max6675_stop": ("Stopping the thermocouple logger", *_THERMO),
    "rs485_open": ("Opening the RS-485 bus", *_RS485),
    "rs485_send": ("Sending on RS-485", *_RS485),
    "rs485_receive": ("Listening on RS-485", *_RS485),
    "rs485_close": ("Closing the RS-485 bus", *_RS485),
    "rs485_scope": ("Scoping the RS-485 bus", *_RS485),
    "rs485_monitor_start": ("Starting the RS-485 monitor", *_RS485),
    "rs485_monitor_send": ("Sending on RS-485", *_RS485),
    "rs485_monitor_stop": ("Stopping the RS-485 monitor", *_RS485),
}
# Tools whose session the app should open once they finish.
SHOWS_SESSION = {"wait_for_capture", "add_decoder", "send_generator",
                 "generator_self_test"}

_ids = itertools.count(1)


def _publish(event: dict) -> None:
    manager.publish_threadsafe("status", "agent_activity", event)


def watched(name: str, run, args: tuple, kwargs: dict):
    """Call *run*, announcing it first and how it ended after."""
    if name not in ACTIONS:
        return run(*args, **kwargs)
    label, page, app = ACTIONS[name]
    event = {"id": next(_ids), "tool": name, "label": label, "page": page,
             "app": app}
    _publish({**event, "state": "running"})
    try:
        result = run(*args, **kwargs)
    except Exception as exc:
        _publish({**event, "state": "error",
                  "error": str(getattr(exc, "detail", exc))})
        raise
    extra = {}
    if isinstance(result, dict):
        if result.get("capture_id"):
            extra["capture_id"] = result["capture_id"]
        if name in SHOWS_SESSION:
            session = result.get("session_id") or kwargs.get("session_id")
            if session:
                extra["session_id"] = session
    _publish({**event, "state": "done", **extra})
    return result
