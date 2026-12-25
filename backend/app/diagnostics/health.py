"""Readable link health: each counter with its meaning and a verdict.

Only the adapter's ``read_health`` touches the board, and it never waits for
it. A counter is flagged only where the HDL or driver shows that a nonzero
value means lost data or a failed exchange; everything else is information.
A value the image or driver does not give is None, never 0.
"""
from __future__ import annotations

from typing import Any, Optional

PROBLEMS = ("warning", "bad")


def _item(key: str, label: str, value: Any, meaning: str, unit: str = "",
          status: Optional[str] = None, reason: str = "") -> dict:
    """``status``/``reason`` apply only to a value that is there."""
    if value is None:
        status, reason = "info", ""
    return {"id": key, "label": label, "value": value, "unit": unit,
            "meaning": meaning, "status": status or "info", "reason": reason}


def _count(key: str, label: str, value: Any, meaning: str, why: str,
           unit: str = "") -> dict:
    """A counter for which anything above zero is worth a warning."""
    bad = bool(value)
    return _item(key, label, value, meaning, unit,
                 "warning" if bad else "ok", why if bad else "")


def _yes_no(value: Any) -> Optional[str]:
    return None if value is None else ("yes" if value else "no")


def _busy_reason(manager) -> str:
    """Why the board must be left alone right now ('' = it may be read)."""
    if manager.capture_state in ("capturing", "armed"):
        return "a capture is running"
    if manager.hardware_owner:
        return f"{manager.hardware_owner} is using the hardware"
    if manager.disconnecting:
        return "the board is being disconnected"
    return ""


def _link_group(connected: bool, kind: Optional[str], data: dict) -> list:
    info, host, reply = data.get("info", {}), data.get("host", {}), data.get("reply")
    items = [_item(
        "connection", "Connection",
        ("mock device" if kind == "mock" else "connected") if connected
        else "not connected",
        "Whether the app holds an open link to a board.")]
    if not connected:
        return items
    items.append(_item(
        "board_reply", "Board answers",
        None if reply is None else ("yes" if reply else "no"),
        "Whether the FPGA answered the last status request.",
        status="ok" if reply else "bad",
        reason="" if reply else "No answer to a status request. Check the USB "
        "cable, then disconnect and connect again."))
    items.append(_count(
        "link_errors", "Failed link reads", host.get("link_errors"),
        "USB/SPI reads that failed in a command exchange since the link was "
        "opened. The driver resynchronises and carries on. Failures inside a "
        "sample stream stop that capture instead and are not counted here.",
        "Some reads failed since connecting. Each one was recovered; a rising "
        "number points at the USB cable or port."))
    clock = info.get("sample_clock_hz")
    error = info.get("last_error")
    items += [
        _item("image_generation", "FPGA image generation",
              info.get("image_generation"),
              "Version number the FPGA image reports; 0 is an image from "
              "before the number existed."),
        _item("sample_clock", "Sample clock",
              None if clock is None else round(clock / 1e6, 1),
              "Fastest sample rate of this image.", "MHz"),
        _item("readback_codec", "Readback codec", info.get("readback_codec"),
              "How captured samples are compressed on the way back."),
        _item("driver_last_error", "Last driver error",
              None if error is None else (error or "none"),
              "Text of the most recent driver error since connecting. It is "
              "kept after a later success, so it may be old."),
    ]
    return items


def _memory_group(data: dict, capture_dropped: Optional[int]) -> list:
    hw, host = data.get("hw", {}), data.get("host", {})
    dropped = hw.get("dropped_register")
    # The same loss is already flagged under "last capture".
    flag_dropped = bool(dropped) and not capture_dropped
    return [
        _item("capture_state", "Capture engine", hw.get("capture_state"),
              "What the FPGA capture engine said it was doing."),
        _item("capture_seq", "Captures armed", hw.get("capture_seq"),
              "Captures started since the FPGA was configured. 32-bit, wraps."),
        _item("producer_index", "Words written", hw.get("producer_index"),
              "16-bit words the current or latest run has written to capture "
              "memory. Cleared when the next run starts.", "words"),
        _item("oldest_index", "Words overwritten", hw.get("oldest_index"),
              "Words the ring buffer has already written over in this run "
              "(the FPGA also reports this as its overrun count). Normal once "
              "a continuous capture has filled the memory.", "words"),
        _item("done_latched", "Finished, not yet collected",
              _yes_no(hw.get("done_latched")),
              "Set when a capture finishes, until the next one starts."),
        _count("overflow_count", "Capture memory overflows",
               hw.get("overflow_count"),
               "Times the latest run filled its input buffer faster than the "
               "SDRAM could take it and stopped early. Counts to 255, cleared "
               "when the next run starts.",
               "The latest run stopped early. Use a lower sample rate.",
               "times"),
        _item("dropped_register", "FPGA dropped-sample counter", dropped,
              "Samples the FPGA skipped in the latest continuous capture "
              "(16-sample words in narrow mode). Stops at 65535, cleared when "
              "the next capture is set up.",
              status="warning" if flag_dropped else ("info" if dropped else "ok"),
              reason="The FPGA skipped samples." if flag_dropped else ""),
        _item("read_starved", "Last block read starved",
              _yes_no(host.get("read_starved")),
              "Whether the latest block readback got only idle replies from "
              "the FPGA.",
              status="warning" if host.get("read_starved") else "ok",
              reason="The FPGA could not supply the data of the last block "
              "read." if host.get("read_starved") else ""),
        _item("pump_stall_cycles", "Memory pump stall cycles", None,
              "Not available: this counter is compiled out of the FPGA image."),
    ]


def _capture_group(manager) -> list:
    health = manager.capture_health
    mode = health.get("mode") or None
    failed = manager.capture_state == "error"
    fraction = health.get("observed_fraction")

    def since(key):
        return health.get(key) if mode else None

    items = [
        _item("result", "Result", manager.capture_state,
              "How the latest capture ended, as the app saw it.",
              status="bad" if failed else "info",
              reason=(manager.last_error or "The capture failed.")
              if failed else ""),
        _item("mode", "Mode", mode, "Mode of the latest capture."),
        _count("dropped_samples", "Samples dropped", since("dropped_samples"),
               "Samples lost during the latest run (the app's total, stops at "
               "65535).", "Samples are missing from this capture.", "samples"),
        _count("gaps", "Breaks in the record", since("gaps"),
               "Places where the record jumps because samples were skipped.",
               "The record is not continuous.", "breaks"),
        _count("truncated", "Cut short", since("truncated_captures"),
               "Captures in the latest run that the FPGA ended early because "
               "the input outran the SDRAM.",
               "Fewer samples than asked for. Use a lower sample rate.",
               "captures"),
        _item("observed", "Time covered",
              None if fraction is None else round(fraction * 100, 1),
              "Share of the Live run's time that is in the record.", "%"),
    ]
    held = health.get("held_from_rate")
    if held:
        items.append(_item(
            "held_from_rate", "Sampled at", held,
            "The samples were taken at this lower rate and repeated.", "Hz"))
    return items


def _generator_group(data: dict) -> list:
    hw, host = data.get("hw", {}), data.get("host", {})
    failed = host.get("generator_capture_error")
    return [
        _item("gen_busy", "Generator running", _yes_no(hw.get("gen_busy")),
              "Whether the signal generator was sending."),
        _item("gen_start_req", "Start pending", _yes_no(hw.get("gen_start_req")),
              "A start was asked for and the generator has not begun yet."),
        _item("gen_fifo", "Bytes queued", hw.get("fifo_level"),
              "Entries waiting in the generator buffer.", "bytes"),
        _item("gen_load_events", "Bytes loaded", hw.get("gen_load_events"),
              "Bytes written to the generator since the last abort. Stops "
              "at 255."),
        _item("gen_capture_error", "Generator capture error", _yes_no(failed),
              "Whether the latest capture of the generator's own output was "
              "flagged by the FPGA.",
              status="warning" if failed else "ok",
              reason="The burst did not finish in time, so the looped-back "
              "channels may be cut off." if failed else ""),
    ]


def _sensor_group(data: dict) -> list:
    host = data.get("host", {})
    stats = host.get("fifo_stats") or {}
    fifo = host.get("fifo_status") or {}
    overrun = fifo.get("overrun")
    return [
        _count("i2c_recoveries", "Sensor bus clears",
               host.get("i2c_recoveries"),
               "Times since connecting the driver had to free a sensor that "
               "was holding the data line low.",
               "The sensor bus got stuck and was recovered.", "times"),
        _item("fifo_reads", "FIFO status reads", stats.get("status_reads"),
              "Times since connecting the sensor's buffer was checked."),
        _item("fifo_samples", "FIFO samples read", stats.get("samples"),
              "Sensor readings taken from its buffer since connecting.",
              "samples"),
        _count("fifo_errors", "FIFO read errors", stats.get("errors"),
               "Buffer checks since connecting that got no answer from the "
               "sensor.", "The sensor did not answer some reads."),
        _item("fifo_overrun", "FIFO overflowed", _yes_no(overrun),
              "Whether the sensor's buffer was full at the last check.",
              status="warning" if overrun else "ok",
              reason="Sensor readings were overwritten before they were "
              "read." if overrun else ""),
    ]


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _overall(connected: bool, groups: list, source: str) -> dict:
    if not connected:
        return {"status": "info", "text": "Not connected"}
    found = [i["status"] for g in groups for i in g["items"]
             if i["status"] in PROBLEMS]
    bad, warnings = found.count("bad"), found.count("warning")
    parts = []
    if bad:
        parts.append(_plural(bad, "problem"))
    if warnings:
        parts.append(_plural(warnings, "warning"))
    if parts:
        return {"status": "bad" if bad else "warning", "text": ", ".join(parts)}
    text = "No problems found"
    if source == "none":
        return {"status": "info", "text": text + " (board not read yet)"}
    return {"status": "ok", "text": text}


def _note(source: str, age: Optional[float], busy: str) -> str:
    if source == "live":
        return "Read from the board just now."
    why = busy or "it is busy"
    if source == "cached":
        return (f"The board was not read because {why}. Board values are "
                f"{age:.0f} s old.")
    return (f"The board has not been read because {why}. Board values appear "
            "once it is free.")


def build_health(manager) -> dict:
    """The health answer for ``GET /api/device/health``."""
    device = manager.device
    connected = device is not None and device.is_connected()
    busy = _busy_reason(manager) if connected else ""
    data: dict = {}
    if connected:
        try:
            data = device.read_health(may_read=not busy)
        except Exception:
            # e.g. the board was unplugged part-way through
            data = {"source": "live", "age_s": 0.0, "reply": False}
    source = data.get("source", "none")
    age = data.get("age_s")
    capture = _capture_group(manager)
    groups = [("link", "Link",
               _link_group(connected, manager.device_kind, data))]
    if connected:
        groups.append(("memory", "Capture memory", _memory_group(
            data, manager.capture_health.get("dropped_samples"))))
    groups.append(("capture", "Last capture", capture))
    if connected:
        groups.append(("generator", "Generator", _generator_group(data)))
        groups.append(("sensor", "Sensor", _sensor_group(data)))
    groups = [{"id": g, "label": label, "items": items}
              for g, label, items in groups]
    return {"connected": connected, "source": source, "age_s": age,
            "note": _note(source, age, busy) if connected
            else "Connect a board to see its counters.",
            "overall": _overall(connected, groups, source), "groups": groups}
