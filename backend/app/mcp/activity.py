"""Tell open app windows what an MCP agent is doing, as it does it.

Every tool is announced. A tool in ACTIONS has its own wording and the page to
show (with the Hardware lab app to open); any other is named after itself.
"""
from __future__ import annotations

import itertools
import json

from ..websocket.manager import manager

_CAPTURE = ("capture", None)
_GENERATOR = ("generator", None)
_RS485 = ("mil", "rs485")
_THERMO = ("mil", "max6675")
_GP8600 = ("mil", "gp8600")
_I2C = ("mil", "i2c")
_SPI = ("mil", "spi")
_NOWHERE = (None, None)
_DETAIL_LIMIT = 300

ACTIONS = {
    "app_ui_act": ("Using the app's controls", None, None),
    "gp8600_run": ("Setting the GP8600 output", *_GP8600),
    "gp8600_pattern_start": ("Starting a GP8600 pattern", *_GP8600),
    "gp8600_pattern_stop": ("Stopping the GP8600 pattern", *_GP8600),
    "gp8600_waveform": ("Reading the GP8600 output", *_GP8600),
    "i2c_scan": ("Scanning the I2C bus", *_I2C),
    "i2c_read": ("Reading an I2C device", *_I2C),
    "i2c_write": ("Writing an I2C device", *_I2C),
    "i2c_bus_clear": ("Clearing the I2C bus", *_I2C),
    "spi_transfer": ("Talking to an SPI device", *_SPI),
    "connect_analyser": ("Connecting to the analyser", *_NOWHERE),
    "disconnect_analyser": ("Disconnecting the analyser", *_NOWHERE),
    "capture": ("Starting a capture", *_CAPTURE),
    "wait_for_capture": ("Waiting for the capture", *_CAPTURE),
    "stop_capture": ("Stopping the capture", *_CAPTURE),
    "add_decoder": ("Decoding a capture", *_CAPTURE),
    "send_generator": ("Driving the signal generator", *_GENERATOR),
    "generator_self_test": ("Testing the signal generator", *_GENERATOR),
    "replay_preview": ("Previewing a waveform replay", *_CAPTURE),
    "replay_play": ("Replaying a captured waveform", *_CAPTURE),
    "max6675_read_once": ("Reading the thermocouple", *_THERMO),
    "max6675_start": ("Starting the thermocouple logger", *_THERMO),
    "max6675_stop": ("Stopping the thermocouple logger", *_THERMO),
    "modbus_request": ("Making a Modbus request", *_RS485),
    "rs485_open": ("Opening the RS-485 bus", *_RS485),
    "rs485_send": ("Sending on RS-485", *_RS485),
    "rs485_receive": ("Listening on RS-485", *_RS485),
    "rs485_close": ("Closing the RS-485 bus", *_RS485),
    "rs485_scope": ("Scoping the RS-485 bus", *_RS485),
    "rs485_monitor_start": ("Starting the RS-485 monitor", *_RS485),
    "rs485_monitor_send": ("Sending on RS-485", *_RS485),
    "rs485_monitor_stop": ("Stopping the RS-485 monitor", *_RS485),
    "rs485_monitor_log": ("Reading the RS-485 monitor log", *_RS485),
    "rs485_status": ("Checking the RS-485 bus", *_RS485),
    "max6675_data": ("Reading the thermocouple log", *_THERMO),
    "get_session": ("Looking at a capture", *_CAPTURE),
    "get_waveform_raw": ("Reading a waveform", *_CAPTURE),
    "get_waveform_edges": ("Reading waveform edges", *_CAPTURE),
    "get_waveform_value": ("Reading waveform values", *_CAPTURE),
    "session_dashboard": ("Looking at a capture", *_CAPTURE),
    "get_measurements": ("Measuring a capture", *_CAPTURE),
    "get_decoder_events": ("Reading decoded events", *_CAPTURE),
}
# Tools whose session the app should open once they finish.
SHOWS_SESSION = {"wait_for_capture", "add_decoder", "send_generator",
                 "generator_self_test", "get_session", "get_waveform_raw",
                 "replay_preview", "replay_play",
                 "get_waveform_edges", "get_waveform_value",
                 "session_dashboard", "get_measurements", "get_decoder_events"}

# It only moves the window itself.
QUIET = {"show_app_page", "app_ui"}

_ids = itertools.count(1)


def _publish(event: dict) -> None:
    manager.publish_threadsafe("status", "agent_activity", event)


def _brief(value) -> str:
    """Arguments or a result on one short line."""
    if isinstance(value, dict):
        value = {key: item for key, item in value.items()
                 if item is not None and key != "force_control"}
        if not value:
            return ""
    text = json.dumps(value, default=str, separators=(", ", ": "))
    return (text if len(text) <= _DETAIL_LIMIT
            else text[:_DETAIL_LIMIT - 1] + "\u2026")


def watched(name: str, run, args: tuple, kwargs: dict):
    """Call *run*, announcing it first and how it ended after."""
    if name in QUIET:
        return run(*args, **kwargs)
    label, page, app = ACTIONS.get(
        name, (name.replace("_", " ").capitalize(), None, None))
    event = {"id": next(_ids), "tool": name, "label": label, "page": page,
             "app": app, "detail": _brief(kwargs)}
    _publish({**event, "state": "running"})
    try:
        result = run(*args, **kwargs)
    except Exception as exc:
        _publish({**event, "state": "error",
                  "error": str(getattr(exc, "detail", exc))})
        raise
    extra = {"result": _brief(result)} if result is not None else {}
    if isinstance(result, dict) and result.get("capture_id"):
        extra["capture_id"] = result["capture_id"]
    if name in SHOWS_SESSION:
        session = (isinstance(result, dict) and result.get("session_id")
                   or kwargs.get("session_id"))
        if session:
            extra["session_id"] = session
    _publish({**event, "state": "done", **extra})
    return result
