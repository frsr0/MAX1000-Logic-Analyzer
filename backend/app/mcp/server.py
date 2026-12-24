"""MCP tools for the MAX1000 analyser.

The tools call the same process-wide stores and capture manager as the REST
API, so an AI client sees the sessions and device state already visible in the
browser.  The HTTP endpoint is mounted by ``app.main`` at ``/mcp``; the same
server can also be launched over stdio with ``python -m app.mcp.server``.
"""
from __future__ import annotations

import functools
import time
from typing import Any, Optional

from fastapi import HTTPException
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from ..api import exports as exports_api
from ..api.replay import (ReplayPlayRequest, ReplayRequest, play_replay,
                          preview_replay)
from ..api import sessions as sessions_api
from ..capture.session import CaptureSettings, DecoderInstance, TriggerConfig, new_id
from ..capture.waveform_query import WaveformQuery
from ..capture.sample_format import find_edges
from ..build_info import APP_COMMIT
from ..config import APP_NAME, APP_VERSION
from ..decoders import registry
from ..decoders.detect import suggest_decoders as detect_decoders
from ..decoders.service import decoder_service
from ..generator.controller import loopback_self_test, validate_generator_payload
from ..hardware.base import HardwareError
from ..hardware.device_models import GeneratorConfig
from ..serial import (ftdi_interface_layout, list_ftdi_devices,
                      list_serial_ports, virtual_com_manager)
from ..state import capture_manager, store
from ..api.mil import max6675_logger
from ..mil.gp8600 import (Gp8600PatternRequest, Gp8600Request,
                          Gp8600ScopeRequest, gp8600_pattern, run_when_free)
from ..mil import i2c_tool, spi_tool
from ..mil.max6675 import Max6675Busy, Max6675Config
from ..api.mil import modbus_transaction, rs485_run_result
from ..mil import modbus_request as modbus
from ..mil.rs485 import Rs485ModuleRequest
from ..mil.rs485_bridge import (SEND_IDLE_BITS, Rs485BridgeConfig,
                                rs485_bridge, send_chunk)
from ..mil.rs485_monitor import Rs485MonitorConfig, rs485_monitor
from ..mil.uart_format import frame_symbols, format_words, parse_words, words_text
from ..websocket.manager import manager
from . import gateway, ui_bridge
from .activity import watched


MCP_CLIENT_ID = "mcp-agent"

mcp = MCPServer(
    "MAX1000 Mixed-Signal Analyser",
    instructions=(
        "Use these tools to operate a MAX1000 logic/mixed-signal analyser. "
        "Captures are saved as sessions. Start with analyser_status or "
        "list_devices, then capture, wait_for_capture, inspect the session, "
        "decode it, and use measurements or waveform queries for evidence. "
        "Hardware-changing tools require explicit control acquisition. "
        "The MAX6675 thermocouple logger has its own tools: max6675_status, "
        "max6675_set_config, max6675_read_once (needs connect_analyser), "
        "max6675_start/stop/clear, max6675_add_note/notes and max6675_data. "
        "A MAX485 RS-485 module has two kinds of tool (connect_analyser "
        "first): rs485_scope captures and decodes the A/B voltages once; "
        "rs485_open, then rs485_send and rs485_receive, talk on the bus like "
        "a serial port until rs485_close. modbus_request builds a Modbus RTU "
        "request, sends it once and reads the reply. To only watch the bus, use "
        "rs485_monitor_start, rs485_monitor_log and rs485_monitor_stop. "
        "show_app_page switches the app window to a page (capture, sessions, "
        "device, generator, mil, diagnostics) so the user can watch; for mil "
        "(the Hardware lab launchpad) pass app to open one of its apps "
        "(accelerometer, mcp4725, gp8600, max6675, rs485, i2c, spi, emulator). "
        "For an I2C device on the external pins use i2c_scan, i2c_read, "
        "i2c_write and i2c_bus_clear; for an SPI device use spi_transfer. "
        "To play a captured digital range back out of a pin, use "
        "replay_preview, then replay_play (it drives whatever is wired there). "
        "Everything else the app can do is reached with app_api (lists the "
        "app's operations) and app_request (calls one): accelerometer, "
        "MCP4725, emulator, markers, measurements, analysis views, capture "
        "arm and more. What exists only in the window (view settings, a live "
        "view, any button or field) is reached with app_ui (lists the "
        "controls on screen) and app_ui_act (clicks and sets them), so the "
        "screen never needs to be driven by mouse."
    ),
)
# Streamable HTTP settings (mcp 2 takes these where the app is built, not in
# the constructor): no per-client sessions, plain JSON replies, and the
# endpoint at the mount root so app.main serves /mcp/ rather than /mcp/mcp.
#
# mcp's own DNS-rebinding guard is off: left on, it allows only loopback Host
# headers, so an MCP client on the LAN got 421 even with the token (1.x did
# the same). app.security.AccessGuard runs first and already checks the Host
# (including the machine's LAN names), refuses cross-origin writes and
# requires the token on /mcp.
HTTP_APP_OPTIONS = {
    "stateless_http": True,
    "json_response": True,
    "streamable_http_path": "/",
    "transport_security": TransportSecuritySettings(
        enable_dns_rebinding_protection=False),
}

# Failures a tool expects (no session, no device, control held elsewhere,
# com0com missing, a bad argument). mcp 2 shows the model the message of a
# ToolError only; any other exception reaches it as a bare "Error executing
# tool <name>". These messages tell the agent what to do next, as they did
# on mcp 1.x, so pass them through. Anything else (TypeError, KeyError, ...)
# is a bug: it stays generic for the model and is logged with a traceback.
_EXPECTED_ERRORS = (ValueError, HardwareError, RuntimeError, OSError)


def _tool():
    """Register a tool like ``@mcp.tool()``, reporting expected failures."""
    def register(fn):
        @functools.wraps(fn)
        def run(*args, **kwargs):
            try:
                return watched(fn.__name__, fn, args, kwargs)
            except HTTPException as exc:
                raise ToolError(str(exc.detail)) from exc
            except _EXPECTED_ERRORS as exc:
                raise ToolError(str(exc)) from exc
        return mcp.tool()(run)
    return register


def _claim_control(force: bool = False) -> dict:
    info = capture_manager.control.info()
    if info.get("holder") not in (None, MCP_CLIENT_ID):
        if not force:
            raise ValueError(
                "The analyser control lock is held by another client. "
                "Call acquire_analyser_control(force=true) only if it is safe "
                "to take control from the browser."
            )
    if info.get("holder") != MCP_CLIENT_ID:
        ok = capture_manager.control.acquire(MCP_CLIENT_ID, "MCP agent", force=force)
        if not ok:
            raise ValueError("Unable to acquire analyser control lock")
    return capture_manager.control.info()


def _session(session_id: str):
    session = store.get(session_id)
    if session is None:
        raise ValueError(f"Session not found: {session_id}")
    return session


def _waveform(session_id: str):
    _session(session_id)
    waveform = store.load_waveform(session_id)
    if waveform is None:
        raise ValueError(f"Session has no waveform data: {session_id}")
    return waveform


@_tool()
def analyser_status() -> dict:
    """Return app, hardware, capture, lock, and session status."""
    return capture_manager.status()


@_tool()
def list_devices() -> dict:
    """List the mock and real MAX1000 device backends and availability."""
    return {"devices": capture_manager.list_devices()}


@_tool()
def acquire_analyser_control(force: bool = False) -> dict:
    """Acquire the analyser control lock before hardware-changing actions."""
    return {"acquired": True, **_claim_control(force)}


@_tool()
def release_analyser_control() -> dict:
    """Release the MCP agent's analyser control lock."""
    return {"released": capture_manager.control.release(MCP_CLIENT_ID),
            **capture_manager.control.info()}


@_tool()
def connect_analyser(device_id: str = "hardware", force_control: bool = False) -> dict:
    """Connect ``mock`` for synthetic work or ``hardware`` for a MAX1000 board."""
    _claim_control(force_control)
    return {"connected": True, "metadata": capture_manager.connect(device_id)}


@_tool()
def disconnect_analyser(force_control: bool = False) -> dict:
    """Stop capture and disconnect the current analyser device."""
    _claim_control(force_control)
    capture_manager.disconnect()
    return {"connected": False}


@_tool()
def capture(
    sample_rate: float = 1_000_000.0,
    num_samples: int = 10_000,
    mode: str = "single",
    scenario: Optional[str] = None,
    enabled_digital: Optional[list[int]] = None,
    analog_enabled: bool = False,
    name: str = "",
    repeat_count: int = 1,
    trigger: Optional[dict[str, Any]] = None,
    force_control: bool = False,
    copy_decoders_from: Optional[str] = None,
    copy_channels_from: Optional[str] = None,
    analog_channel: int = 1,
) -> dict:
    """Queue a capture and return a job id for wait_for_capture.

    ``copy_decoders_from`` is a session id: its decoders are re-created and run
    on the new capture (those whose channels all exist there; the rest are
    noted in the new session's diagnostics).  Single-shot modes only.
    ``copy_channels_from`` is a session id: its channel names, colours,
    hidden lines, analog settings, order and buses are copied onto the new
    capture first (every mode).

    ``scenario`` selects a mock signal such as ``uart``, ``i2c``, ``spi``,
    ``pwm``, ``analog_demo`` or ``demo_mixed``.  A trigger can be supplied as
    the same object accepted by the REST API.
    ``analog_channel`` 1-4 (AIN3, AIN1, AIN4, AIN6) is the input of the
    one-channel modes ``analog``, ``analog_fast`` and ``analog_continuous``.
    ``mode`` ``digital_narrow_single`` captures 1, 2, 4 or 8 adjacent lines
    once: ``enabled_digital`` must lie in one aligned group inside D0-D7 or
    D8-D15, the rate goes to the full sample clock and ``num_samples`` to
    4,194,304 x 16 / lanes. ``digital_narrow`` is the Live form (24 MHz /
    lanes at most); stop it with ``stop_capture``.
    """
    _claim_control(force_control)
    capture_manager.require_device()
    trigger_model = TriggerConfig.model_validate(trigger or {})
    settings = CaptureSettings(
        sample_rate=sample_rate,
        num_samples=num_samples,
        mode=mode,  # type: ignore[arg-type]
        mock_scenario=scenario,
        enabled_digital=(enabled_digital if enabled_digital is not None
                         else list(range(16))),
        analog_enabled=analog_enabled,
        analog_channel=analog_channel,
        repeat_count=repeat_count,
        trigger=trigger_model,
    )
    return capture_manager.submit_capture_job(
        settings, name, copy_decoders_from=copy_decoders_from,
        copy_channels_from=copy_channels_from)


@_tool()
def wait_for_capture(job_id: str, timeout_s: float = 30.0) -> dict:
    """Poll a queued capture until it finishes or the timeout expires."""
    deadline = time.time() + max(0.1, min(timeout_s, 300.0))
    while time.time() < deadline:
        job = capture_manager.job_status(job_id)
        if job is None:
            raise ValueError(f"Capture job not found: {job_id}")
        if job.get("state") in ("done", "error", "cancelled"):
            return job
        time.sleep(0.05)
    return {"id": job_id, "timed_out": True,
            "job": capture_manager.job_status(job_id)}


@_tool()
def stop_capture(force_control: bool = False) -> dict:
    """Request cancellation of the active capture."""
    _claim_control(force_control)
    stopped = capture_manager.stop_capture()
    return {"stopping": stopped, "state": capture_manager.capture_state}


@_tool()
def generator_capabilities() -> dict:
    """List the connected device's UART/RS-485/I2C/SPI/SWD routes."""
    device = capture_manager.require_device()
    caps = device.get_capabilities()
    return {"protocols": caps.generator_protocols,
            "routes": [route.model_dump() for route in caps.generator_routes],
            "status": device.generator_status().model_dump()}


@_tool()
def send_generator(config: dict[str, Any], capture: bool = False,
                   capture_rate: float = 2_000_000,
                   capture_samples: int = 4_000,
                   expected_hex: Optional[str] = None,
                   force_control: bool = False) -> dict:
    """Drive a protocol generator directly, without requiring a COM port.

    ``config`` follows the GeneratorConfig shape: protocol, data_hex, baud,
    tx_pin, scl_pin, i2c_address, i2c_register, and optional extra settings.
    Set capture=true for the atomic send/capture/decode loopback workflow.
    For protocol "swd", extra.requests is a list of {ap, read, addr, data}
    (addr 0, 4, 8 or 12) and a capture returns one answer per request in
    "swd". There baud is SWCLK (100000 if left out); SWDIO (tx_pin) and SWCLK
    (scl_pin) are open drain and need external pull-ups to the target's
    supply, never above 3.3 V. A capture that does not pass is retried, which sends again,
    writes included.
    """
    _claim_control(force_control)
    capture_manager.check_generator_free()
    device = capture_manager.require_device()
    cfg = GeneratorConfig.model_validate(config)
    device.validate_generator_config(cfg)
    validate_generator_payload(cfg)
    if capture:
        outcome = loopback_self_test(capture_manager, cfg, capture_rate,
                                     capture_samples, expected_hex)
        return {"sent": True, "captured": True, **outcome.model_dump()}
    device.generator_configure(cfg)
    device.generator_start()
    return {"sent": True, "captured": False, "config": cfg.model_dump()}


@_tool()
def generator_self_test(protocol: str = "uart", data_hex: str = "48656c6c6f21",
                        baud: int = 115200, tx_pin: int = 3,
                        scl_pin: int = 1, force_control: bool = False) -> dict:
    """Run a bounded generator loopback and return the decoded result/session."""
    _claim_control(force_control)
    capture_manager.check_generator_free()
    cfg = GeneratorConfig(protocol=protocol, data_hex=data_hex, baud=baud,
                          tx_pin=tx_pin, scl_pin=scl_pin)
    outcome = loopback_self_test(capture_manager, cfg, 2_000_000, 4_000)
    return outcome.model_dump()


@_tool()
def replay_preview(session_id: str, channel: str, channel2: Optional[str] = None,
                   start: Optional[int] = None, end: Optional[int] = None,
                   loop: bool = False) -> dict:
    """Plan the replay of a captured digital channel (optionally two) without
    touching the hardware.

    Channels are ids such as "d0"; start and end are sample numbers (end not
    included) and default to the whole capture. The reply gives the symbol
    count (at most 1024), the symbol rate, how far edges move and any
    warnings; a range that cannot be replayed faithfully is refused.
    """
    replay = preview_replay(ReplayRequest(
        session_id=session_id, channel=channel, channel2=channel2,
        start=start, end=end, loop=loop))
    replay.pop("lanes")          # the edge times only draw the app's picture
    return replay


@_tool()
def replay_play(session_id: str, channel: str, pin: int,
                channel2: Optional[str] = None, pin2: Optional[int] = None,
                start: Optional[int] = None, end: Optional[int] = None,
                loop: bool = False, force_control: bool = False) -> dict:
    """Play a captured digital channel (optionally two) out of a pin.

    This DRIVES the pin (push-pull, pins 0-22): bytes in the capture reach
    whatever is wired to it. With loop=false it plays once and the pins float;
    with loop=true it repeats until the generator is stopped (app_request
    POST /api/generator/stop). The arguments are those of replay_preview.
    """
    _claim_control(force_control)
    capture_manager.check_generator_free()
    replay = play_replay(ReplayPlayRequest(
        session_id=session_id, channel=channel, channel2=channel2,
        start=start, end=end, loop=loop, pin=pin, pin2=pin2))
    replay.pop("lanes")
    return replay


@_tool()
def list_sessions(search: str = "", offset: int = 0, limit: int = 100) -> dict:
    """List saved capture sessions, newest/available according to the store."""
    sessions = store.list_sessions()
    if search.strip():
        needle = search.strip().casefold()
        sessions = [s for s in sessions if needle in s.name.casefold()
                    or needle in s.id.casefold()
                    or any(needle in tag.casefold() for tag in s.tags)]
    offset = max(0, offset)
    limit = max(1, min(limit, 500))
    return {"sessions": [s.summary() for s in sessions[offset:offset + limit]],
            "total": len(sessions), "offset": offset, "limit": limit}


@_tool()
def get_session(session_id: str) -> dict:
    """Return complete session metadata, decoder state, markers, and measurements."""
    return _session(session_id).model_dump()


@_tool()
def get_waveform_raw(session_id: str, start: int = 0, end: int = -1,
                     channels: Optional[list[str]] = None) -> dict:
    """Return a bounded raw waveform window as JSON (maximum 8192 samples)."""
    waveform = _waveform(session_id)
    if end < 0:
        end = waveform.num_samples
    query = WaveformQuery(waveform)
    return query.raw_window(session_id, start, end, channels=channels)


@_tool()
def get_waveform_edges(session_id: str, channel: str, start: int = 0,
                       end: int = -1, kind: str = "any",
                       limit: int = 5000) -> dict:
    """Return edge sample indexes and times for one digital/derived channel."""
    waveform = _waveform(session_id)
    if end < 0:
        end = waveform.num_samples
    start = max(0, min(start, waveform.num_samples))
    end = max(start, min(end, waveform.num_samples))
    try:
        bits = waveform.channel_bits(channel)[start:end]
    except KeyError as exc:
        raise ValueError(str(exc)) from exc
    edges = find_edges(bits, kind) + start
    total_edges = len(edges)
    limit = max(1, min(limit, 50_000))
    edges = edges[:limit]
    return {"channel": channel, "kind": kind, "count": int(len(edges)),
            "truncated": total_edges > limit,
            "edges": [int(e) for e in edges],
            "times": [float(e / waveform.sample_rate) for e in edges]}


@_tool()
def get_waveform_value(session_id: str, sample: int,
                       channels: list[str]) -> dict:
    """Read digital, analog, derived, and bus values at one sample."""
    from ..capture.chunk_store import value_at
    session = _session(session_id)
    waveform = _waveform(session_id)
    values = value_at(waveform, sample, channels)
    buses = {}
    for channel in session.channels:
        if channel.type == "bus" and channel.id in channels:
            from ..waveform.bus import bus_values, format_bus_value
            value = int(bus_values(waveform, channel.members, sample, sample + 1)[0])
            buses[channel.id] = {"value": value,
                                 "formatted": format_bus_value(value,
                                                                channel.display_base,
                                                                len(channel.members))}
    return {"sample": sample, "time_s": sample / waveform.sample_rate,
            "values": values, "buses": buses}


@_tool()
def session_dashboard(session_id: str, bins: int = 32) -> dict:
    """Summarise protocol activity, errors, and bus health for a session."""
    return sessions_api.session_dashboard(session_id, bins=bins)


@_tool()
def list_decoders() -> dict:
    """List available protocol decoders and their channel/settings schemas."""
    return {"decoders": registry.list_decoders()}


@_tool()
def suggest_decoders(session_id: str) -> dict:
    """Suggest verified decoders (protocol, channels, settings) for a session's capture."""
    session = _session(session_id)
    return {"suggestions": detect_decoders(session, store.load_waveform(session_id))}


@_tool()
def add_decoder(session_id: str, decoder_id: str, channels: dict[str, str],
                settings: Optional[dict[str, Any]] = None,
                name: str = "", region: Optional[list[int]] = None,
                run: bool = True) -> dict:
    """Add a decoder to a session and optionally run it asynchronously."""
    session = _session(session_id)
    if registry.get(decoder_id) is None:
        raise ValueError(f"Unknown decoder type: {decoder_id}")
    instance = DecoderInstance(
        id=new_id("dec"), decoder_id=decoder_id,
        name=name or decoder_id.upper(), channels=channels,
        settings=settings or {}, region=region)
    session.decoders.append(instance)
    store.save(session)
    if run:
        decoder_service.run(session, instance)
    return instance.model_dump()


@_tool()
def get_decoder_events(session_id: str, decoder_id: Optional[str] = None,
                       start: int = 0, end: int = -1,
                       limit: int = 5000) -> dict:
    """Return decoded protocol events, optionally filtered to a sample region."""
    session = _session(session_id)
    instances = session.decoders
    if decoder_id:
        instances = [d for d in instances if d.id == decoder_id]
        if not instances:
            raise ValueError(f"Decoder instance not found: {decoder_id}")
    events = []
    for instance in instances:
        if decoder_id is None and (not instance.enabled or instance.status != "done"):
            continue
        part = store.load_decoder_events(session_id, instance.id)
        if end >= 0:
            part = [event for event in part
                    if event.get("end_sample", 0) >= start
                    and event.get("start_sample", 0) < end]
        events.extend(part)
    events.sort(key=lambda event: int(event.get("start_sample", 0)))
    limit = max(1, min(limit, 50_000))
    return {"count": len(events), "truncated": len(events) > limit,
            "events": events[:limit]}


@_tool()
def get_measurements(session_id: str, cursor_a: Optional[int] = None,
                     cursor_b: Optional[int] = None) -> dict:
    """Recompute and return all configured measurements for a session."""
    from ..api.measurements import measurement_results
    return measurement_results(session_id, cursor_a=cursor_a, cursor_b=cursor_b)


@_tool()
def export_session(session_id: str, format: str = "json",
                   include_raw: bool = False,
                   decoder_instance: Optional[str] = None,
                   start: int = 0, end: int = -1,
                   channels: Optional[list[str]] = None) -> dict:
    """Return a text export for AI inspection: json, csv, vcd, or report.

    Raw CSV is bounded to 50,000 samples for tool safety. Use the session and
    waveform tools for larger captures; binary NPZ/PDF exports remain browser
    download features.
    """
    session = _session(session_id)
    fmt = format.lower().strip()
    if fmt == "json":
        waveform = store.load_waveform(session_id)
        events = {d.id: store.load_decoder_events(session_id, d.id)
                  for d in session.decoders if d.status == "done"}
        content = exports_api.session_to_json(session, waveform, events,
                                              include_raw=include_raw)
        return {"format": fmt, "content": content}
    if fmt == "csv":
        if decoder_instance:
            events = store.load_decoder_events(session_id, decoder_instance)
            content = exports_api.decoder_csv(events)
        else:
            waveform = _waveform(session_id)
            if end < 0:
                end = waveform.num_samples
            if end - start > 50_000:
                raise ValueError("CSV tool export is limited to 50,000 samples")
            content = exports_api.samples_csv(session, waveform, start, end, channels)
        return {"format": fmt, "content": content}
    if fmt == "vcd":
        waveform = _waveform(session_id)
        content = "".join(exports_api.vcd_export_iter(session, waveform, channels))
        return {"format": fmt, "content": content}
    if fmt == "report":
        waveform = store.load_waveform(session_id)
        events = {d.id: store.load_decoder_events(session_id, d.id)
                  for d in session.decoders if d.status == "done"}
        return {"format": fmt, "content": exports_api.html_report(session, waveform, events)}
    raise ValueError("format must be json, csv, vcd, or report")


@_tool()
def serial_ports() -> dict:
    """List OS-visible COM/tty ports without opening or changing them."""
    return list_serial_ports()


@_tool()
def ftdi_devices() -> dict:
    """Inspect FTDI D2XX endpoints, COM assignment, and channel hints."""
    return list_ftdi_devices()


@_tool()
def debugger_status() -> dict:
    """Combine analyser status with COM-port, FTDI, and active-device debug info."""
    result: dict[str, Any] = {
        "app": {"name": APP_NAME, "version": APP_VERSION, "commit": APP_COMMIT},
        "analyser": capture_manager.status(),
        "serial": list_serial_ports(),
        "ftdi": list_ftdi_devices(),
        "virtual_bridge": virtual_com_manager.status(),
    }
    device = capture_manager.device
    if device is not None and device.is_connected():
        try:
            result["device_debug"] = device.get_debug_info().model_dump()
        except Exception as exc:
            result["device_debug_error"] = str(exc)
    return result


@_tool()
def serial_interface_layout() -> dict:
    """Explain fixed FTDI roles and whether extra COM interfaces are possible."""
    return ftdi_interface_layout()


@_tool()
def virtual_serial_status() -> dict:
    """Return virtual-COM driver and active software SWD-bridge status."""
    return virtual_com_manager.status()


@_tool()
def create_virtual_com_pair(port_a: str = "COM20", port_b: str = "COM21",
                            force_control: bool = False) -> dict:
    """Create a host-only paired COM port through com0com, if installed.

    This never touches the MAX1000 FTDI EEPROM or either physical interface.
    """
    _claim_control(force_control)
    return virtual_com_manager.create_com_pair(port_a, port_b)


@_tool()
def start_swd_bridge(transport: str = "tcp", app_port: str = "",
                     baud: int = 115200, force_control: bool = False) -> dict:
    """Start the app-only JSON-lines SWD bridge over TCP or a virtual COM port."""
    _claim_control(force_control)
    return virtual_com_manager.start(transport, MCP_CLIENT_ID, app_port, baud)


@_tool()
def stop_swd_bridge(force_control: bool = False) -> dict:
    """Stop the active app-only SWD bridge."""
    _claim_control(force_control)
    return virtual_com_manager.stop()


@_tool()
def gp8600_status() -> dict:
    """GP8600 DAC: whether a looping pattern runs, plus the presets and limits."""
    return gp8600_pattern.status()


@_tool()
def gp8600_run(action: str, mode: str = "6v", value: float = 0.0,
               shunt_fitted: bool = False, address: int = 0x58,
               sda_pin: int = 15, scl_pin: int = 16, adc_channel: int = 1,
               read_back: bool = True, force_control: bool = False) -> dict:
    """Drive the GP8600 DAC module over I2C.

    ``action``: "probe" (does it ACK), "set" (one output), "sweep" (five
    levels checked through the ADC divider) or "off" (zero, and stop any
    pattern). ``mode``: "5v", "6v", "10v", "12v" or "20ma"; ``value`` is in
    volts or mA. Set ``shunt_fitted`` only if the user says the 150 ohm shunt
    is across OUT and GND: required for 20ma, forbidden for voltage modes.
    Pins are 0-22 (PMOD 1 = 15). ``adc_channel`` 1-4 is where the 6.8k/2.32k
    divider tap is wired (1 = AIN3). Never wire OUT straight to an input.
    """
    _claim_control(force_control)
    return run_when_free(capture_manager, Gp8600Request(
        action=action, mode=mode, value=value, shunt_fitted=shunt_fitted,
        address=address, sda_pin=sda_pin, scl_pin=scl_pin,
        adc_channel=adc_channel, read_back=read_back))


@_tool()
def gp8600_pattern_start(mode: str = "6v", values: Optional[list[float]] = None,
                         preset: Optional[str] = None, low: float = 0.0,
                         high: Optional[float] = None, frequency_hz: float = 1.0,
                         shunt_fitted: bool = False, address: int = 0x58,
                         sda_pin: int = 15, scl_pin: int = 16,
                         force_control: bool = False) -> dict:
    """Loop six output values on the GP8600 from the FPGA's own buffer.

    Give exactly six ``values`` (volts or mA), or a ``preset`` ("sine",
    "triangle", "sawtooth", "square", "pulse") between ``low`` and ``high``
    (default: full scale). ``frequency_hz`` is pattern repeats per second,
    0.1 to 396. The output keeps looping until gp8600_pattern_stop, and the
    board is reserved for it meanwhile. ``mode``, ``shunt_fitted``, the pins are as for gp8600_run.
    """
    _claim_control(force_control)
    return gp8600_pattern.start(Gp8600PatternRequest(
        mode=mode, values=values, preset=preset, low=low, high=high,
        frequency_hz=frequency_hz, shunt_fitted=shunt_fitted, address=address,
        sda_pin=sda_pin, scl_pin=scl_pin))


@_tool()
def gp8600_waveform(mode: str = "6v", window_s: float = 0.2,
                    adc_channel: int = 1, shunt_fitted: bool = False) -> dict:
    """The output over the last ``window_s`` seconds, read on the divider input.

    Works while a pattern loops, without disturbing it. ``values`` are in volts
    or milliamps of the module's output. On an FPGA image before generation 7,
    inputs 3 and 4 cover at most 20 ms.
    ``input_confirmed`` is false until a set or sweep with read-back has shown
    that the divider is on this input.
    """
    return gp8600_pattern.scope(Gp8600ScopeRequest(
        mode=mode, window_s=window_s, adc_channel=adc_channel,
        shunt_fitted=shunt_fitted))


@_tool()
def gp8600_pattern_stop(force_control: bool = False) -> dict:
    """Stop the looping pattern and set the GP8600 output to zero."""
    _claim_control(force_control)
    return gp8600_pattern.stop()


@_tool()
def i2c_scan(sda_pin: int = 15, scl_pin: int = 16, speed_hz: int = 100_000,
             first_address: int = 0x08, last_address: int = 0x77,
             allow_reserved: bool = False, force_control: bool = False) -> dict:
    """Which I2C addresses on the external pins acknowledge.

    Sends address+W then STOP, no data byte. Pins are 0-22 (PMOD 1 = 15),
    ``speed_hz`` 10,000 to 400,000. SDA and SCL need pull-ups. ``found`` is a
    list of 7-bit addresses; a stuck or unpulled line is an error, not an empty
    list. ``allow_reserved`` permits addresses outside 0x08-0x77. ``mock``
    true means a simulated bus.
    """
    _claim_control(force_control)
    return i2c_tool.scan(capture_manager, i2c_tool.I2cScanRequest(
        sda_pin=sda_pin, scl_pin=scl_pin, speed_hz=speed_hz,
        first_address=first_address, last_address=last_address,
        allow_reserved=allow_reserved))


@_tool()
def i2c_read(address: int, register_address: Optional[int] = None,
             register_bytes: int = 1, length: int = 1, sda_pin: int = 15,
             scl_pin: int = 16, speed_hz: int = 100_000,
             allow_reserved: bool = False, force_control: bool = False) -> dict:
    """Read bytes from an I2C device (7-bit ``address``) on the external pins.

    With ``register_address`` (``register_bytes`` 1 or 2, high byte first) it
    is written, then a repeated START reads; without it, a plain read.
    ``length`` is at most 27 without a register, 25 with a 1-byte one, 24 with
    2. ``ok`` false with ``error`` means a NACK and ``data_hex`` is null.
    Clock stretching is not supported.
    """
    _claim_control(force_control)
    return i2c_tool.read(capture_manager, i2c_tool.I2cReadRequest(
        address=address, register_address=register_address,
        register_bytes=register_bytes, length=length, sda_pin=sda_pin,
        scl_pin=scl_pin, speed_hz=speed_hz, allow_reserved=allow_reserved))


@_tool()
def i2c_write(address: int, data_hex: str,
              register_address: Optional[int] = None, register_bytes: int = 1,
              sda_pin: int = 15, scl_pin: int = 16, speed_hz: int = 100_000,
              allow_reserved: bool = False,
              force_control: bool = False) -> dict:
    """Write bytes to an I2C device. This can change the device: check the
    address, register and bytes with the user first if unsure.

    ``data_hex`` is hex bytes ("0A FF"): at most 27 without a register, 26
    with a 1-byte one, 25 with 2. The message is sent in one burst, so bytes
    after a NACKed one still go out. ``ok`` false with ``error`` means a NACK.
    """
    _claim_control(force_control)
    return i2c_tool.write(capture_manager, i2c_tool.I2cWriteRequest(
        address=address, data_hex=data_hex,
        register_address=register_address, register_bytes=register_bytes,
        sda_pin=sda_pin, scl_pin=scl_pin, speed_hz=speed_hz,
        allow_reserved=allow_reserved))


@_tool()
def i2c_bus_clear(sda_pin: int = 15, scl_pin: int = 16,
                  speed_hz: int = 100_000, force_control: bool = False) -> dict:
    """Free an I2C device that holds SDA low: nine clocks and a STOP.

    ``sda_high`` and ``scl_high`` say whether the lines are free afterwards.
    """
    _claim_control(force_control)
    return i2c_tool.bus_clear(capture_manager, i2c_tool.I2cRoute(
        sda_pin=sda_pin, scl_pin=scl_pin, speed_hz=speed_hz))


@_tool()
def spi_transfer(data_hex: str = "", read_length: int = 0, mode: int = 0,
                 clock_hz: int = 1_000_000, sclk_pin: int = 8,
                 mosi_pin: Optional[int] = 9, miso_pin: Optional[int] = 10,
                 cs_pin: Optional[int] = 11, fill: int = 255,
                 bit_order: str = "msb", allow_extra_edge: bool = False,
                 force_control: bool = False) -> dict:
    """Clock bytes to an SPI device on the external pins and return the reply.
    Sending can change the device: check the bytes with the user if unsure.

    Sends ``data_hex`` ("9F"), then ``read_length`` bytes of ``fill`` (0 or
    255); at most 63 bytes together, in one burst with CS low. Pins are 0-22
    (PMOD 1 = 15), all different; ``mosi_pin``, ``miso_pin`` and ``cs_pin``
    may be null. ``mode`` 0-3, ``clock_hz`` 10,000 to 2,000,000, ``bit_order``
    "msb" or "lsb". ``received_hex`` is what came in while sending,
    ``read_hex`` during the read bytes; all FF or 00 is not an error, see
    ``hint``. Read ``warnings``: they say when the wiring or mode cannot give
    a clean transfer. ``mock`` true means a simulated device.

    Mode 1 (except with a CS pin and no MOSI) and mode 0 without a CS pin are
    refused: the device samples one extra SCLK edge and receives everything
    one bit off (in mode 0 from the second transfer on), so a write can hit
    the wrong register. Use another mode if the device supports it.
    ``allow_extra_edge`` sends anyway: only set it when the user has accepted
    that.
    """
    _claim_control(force_control)
    return spi_tool.transfer(capture_manager, spi_tool.SpiTransferRequest(
        data_hex=data_hex, read_length=read_length, mode=mode,
        clock_hz=clock_hz, sclk_pin=sclk_pin, mosi_pin=mosi_pin,
        miso_pin=miso_pin, cs_pin=cs_pin, fill=fill, bit_order=bit_order,
        allow_extra_edge=allow_extra_edge))


@_tool()
def max6675_status() -> dict:
    """Return the MAX6675 thermocouple logger status.

    Includes the saved config, shared bus, whether logging is running, the
    latest reading of each channel, alarms and the number of stored rows.
    """
    return max6675_logger.status()


@_tool()
def max6675_set_config(config: dict[str, Any], force_control: bool = False) -> dict:
    """Validate and apply the MAX6675 logger config; fails while logging runs.

    ``config`` keys: ``interval_s``, ``channels`` (4 items, each with name,
    enabled, so_pin, cs_pin, sck_pin, offset_c, alarm_high_c, alarm_low_c,
    alarm_on_fault), optional ``bus`` {so_pin, sck_pin} copied into every
    channel, ``sck_hz``, ``stop_after_s``, ``auto_resume`` and
    ``auto_reconnect``. ``sck_hz`` is the SPI clock of the fast reads, one of
    50000, 100000, 250000, 500000, 1000000 (default) or 2000000; a stored config
    without it loads with 1 MHz, and the status reports it. Pins are
    0-22 (D0-D14 = 0-14, PMOD 1-8 = 15-22). The shortest interval is the
    expected sweep time plus 30% (the error message names it): 4 sensors
    sharing one SO line with at most two PMOD CS pins need 0.6 s at 1 MHz, and
    a read without two other sensors to hold takes about 0.33 s. The clock
    adds under 1 ms to a fast read even at 50 kHz.
    """
    _claim_control(force_control)
    cfg = Max6675Config.model_validate(config)
    try:
        return max6675_logger.set_config(cfg)
    except Max6675Busy as exc:
        raise ValueError(str(exc)) from exc


@_tool()
def max6675_read_once(force_control: bool = False) -> dict:
    """Take one reading of every enabled MAX6675 channel; needs a device.

    Connect first with connect_analyser. Use it to check wiring before start.
    """
    _claim_control(force_control)
    if capture_manager.device is None:
        raise ValueError("Connect a device first")
    try:
        return max6675_logger.read_once()
    except Max6675Busy as exc:
        raise ValueError(str(exc)) from exc


@_tool()
def max6675_start(force_control: bool = False) -> dict:
    """Start continuous MAX6675 logging with the saved config."""
    _claim_control(force_control)
    return max6675_logger.start()


@_tool()
def max6675_stop(force_control: bool = False) -> dict:
    """Stop MAX6675 logging; the readings stay stored."""
    _claim_control(force_control)
    return max6675_logger.stop()


@_tool()
def max6675_clear(force_control: bool = False) -> dict:
    """Delete the stored MAX6675 readings and notes."""
    _claim_control(force_control)
    return max6675_logger.clear()


@_tool()
def max6675_add_note(text: str, force_control: bool = False) -> dict:
    """Add a timestamped note to the MAX6675 log (for example a test step)."""
    _claim_control(force_control)
    return max6675_logger.add_note(text)


@_tool()
def max6675_notes() -> dict:
    """List the notes saved with the MAX6675 log."""
    return {"notes": max6675_logger.notes()}


@_tool()
def max6675_data(since: int = 0, limit: int = 5000) -> dict:
    """Return stored MAX6675 readings from row ``since``; limit is 1-20000."""
    return max6675_logger.data(since=max(0, since), limit=max(1, min(limit, 20000)))


def _bus_bytes(data, data_bits: int = 8) -> dict:
    return {"count": len(data), "data_hex": format_words(data, data_bits),
            "text": words_text(data)}


def _receive(timeout_ms: int, quiet_ms: int, max_bytes: int) -> dict:
    port = rs485_bridge.memory_port()
    data = port.take(max(0, min(timeout_ms, 30_000)) / 1000,
                     # The stream delivers every 50 ms, so a shorter gap
                     # would split messages.
                     max(80, min(quiet_ms, 5_000)) / 1000,
                     max(1, min(max_bytes, 4096)))
    status = rs485_bridge.status()
    return {**_bus_bytes(data, rs485_bridge.data_bits),
            "rx_errors": status["rx_errors"],
            "unread_lost": port.lost, "simulated": status["mock"],
            "error": status["error"]}


@_tool()
def rs485_open(baud: int = 9600, parity: str = "none", stop_bits: float = 1,
               data_bits: int = 8, bit_order: str = "lsb",
               invert: bool = False, start_bits: int = 1,
               word_gap_bits: int = 0, lead_bits: int | None = None,
               trail_bits: int | None = None,
               di_pin: int = 18, de_pin: int | None = 17,
               re_pin: int | None = 16, ro_pin: int = 15, echo: bool = False,
               force_control: bool = False) -> dict:
    """Open the RS-485 bus through a MAX485 module, for send and receive.

    Pins are 0-22 (D0-D14 = 0-14, PMOD 1-8 = 15-22); RO must be 0-15. Set
    re_pin to null if RE is tied to DE or GND.
    Format: baud 50-500000; start_bits 1-16; data_bits 1-32; parity none,
    even, odd, mark or space; stop_bits 0.5-16 in halves; bit_order lsb or
    msb; invert for idle-low logic. word_gap_bits idles between words;
    lead_bits and trail_bits are how long the driver idles before and after a
    message. Over 8 data bits, words are spaced hex such as "101 03".
    echo also returns your own bytes, heard back on RO: it checks the wiring
    with nothing else on the bus. The bus is held until rs485_close, and
    captures and the other apps wait. Connect a device first.
    """
    _claim_control(force_control)
    config = Rs485BridgeConfig(
        port="mcp", baud=baud, parity=parity, stop_bits=stop_bits,
        data_bits=data_bits, bit_order=bit_order, invert=invert,
        start_bits=start_bits, word_gap_bits=word_gap_bits,
        lead_bits=lead_bits, trail_bits=trail_bits,
        di_pin=di_pin, de_pin=de_pin, re_pin=re_pin, ro_pin=ro_pin, echo=echo)
    return rs485_bridge.start(config, capture_manager)


@_tool()
def rs485_send(data_hex: str = "", text: str = "", reply_timeout_ms: int = 1000,
               quiet_ms: int = 150, force_control: bool = False) -> dict:
    """Send bytes on the open RS-485 bus and return the reply.

    Give data_hex ("01 03 00 00 00 02 C4 0B"; over 8 data bits "101 03 A5")
    or text, at most 80 words as one unbroken frame (fewer for long formats). Unread bytes are discarded first. The reply ends after
    quiet_ms without a byte; reply_timeout_ms 0 does not wait for one. CRCs
    are not added: include them in data_hex.
    """
    _claim_control(force_control)
    if bool(data_hex) == bool(text):
        raise ValueError("Give either data_hex or text")
    port = rs485_bridge.memory_port()
    fmt = rs485_bridge.config
    data = (parse_words(data_hex, fmt.data_bits) if data_hex
            else list(text.encode()))
    if any(word > fmt.mask for word in data):
        raise ValueError(f"The text does not fit {fmt.data_bits} data bits")
    if len(data) > send_chunk(fmt):
        raise ValueError(f"At most {send_chunk(fmt)} words go out as one frame")
    _send_on_open_bus(port, fmt, data)
    result: dict = {"sent_hex": format_words(data, fmt.data_bits)}
    if reply_timeout_ms > 0:
        result["reply"] = _receive(reply_timeout_ms, quiet_ms, 4096)
    return result


def _send_on_open_bus(port, fmt, data) -> None:
    """Queue *data* on the open bus and wait until it has gone out."""
    before = rs485_bridge.tx_bytes
    port.clear()
    port.send(data)
    # Slow rates take seconds to play: allow for that.
    deadline = (time.monotonic() + 3
                + len(frame_symbols(data, fmt, 0, SEND_IDLE_BITS))
                / fmt.symbol_rate)
    while rs485_bridge.tx_bytes < before + len(data):
        if not rs485_bridge.running or time.monotonic() > deadline:
            raise ValueError(rs485_bridge.error or "The bytes were not sent")
        time.sleep(0.01)


@_tool()
def modbus_request(unit: int, function: int, address: int,
                   quantity: Optional[int] = None,
                   value: Optional[int] = None,
                   values: Optional[list[int]] = None, send: bool = True,
                   config: Optional[dict[str, Any]] = None,
                   reply_timeout_ms: int = 1000,
                   force_control: bool = False) -> dict:
    """Build a Modbus RTU request, send it once and read the reply.

    unit 0-247 (0 broadcasts, writes only); function 1, 2, 3, 4 (reads, give
    quantity), 5 (value 0 or 1), 6 (value 0-65535), 15 or 16 (values); address
    is zero-based (register 40001 is address 0). Functions 5, 6, 15 and 16
    change the device and are never repeated. send false only builds the frame.

    With the bus open (rs485_open) it goes out there, in that format. Else it
    is one rs485_scope exchange with *config* (the same keys), saved as a
    session. Both need 8 data bits.
    """
    request = modbus.ModbusRequest(
        unit=unit, function=function, address=address, quantity=quantity,
        value=value, values=values)
    if not send:
        return modbus.build(request)
    _claim_control(force_control)
    if not rs485_bridge.running:
        outcome = modbus_transaction(request, config or {}, MCP_CLIENT_ID)
        result = outcome["result"]
        return {"sent_hex": outcome["frame_hex"], "via": "exchange",
                "reply": outcome["reply"], "capture_id": result["capture_id"],
                "session_id": result["session_id"],
                "warnings": result["warnings"]}
    if config is not None:
        raise ValueError("The bus is open with its own settings: leave config "
                         "out, or rs485_close first")
    port = rs485_bridge.memory_port()
    fmt = rs485_bridge.config
    frame = modbus.checked_frame(request, "monitor", fmt)
    _send_on_open_bus(port, fmt, frame)
    heard = port.take(max(0, min(reply_timeout_ms, 30_000)) / 1000, 0.15, 4096)
    # With echo on, our own frame comes back first (none with RE tied to DE).
    if fmt.echo and fmt.re_pin is not None:
        heard = heard.removeprefix(frame)
    status = rs485_bridge.status()
    return {"sent_hex": modbus.hex_text(frame), "via": "open bus",
            "reply": {**modbus.parse_reply(request, heard),
                      "simulated": status["mock"]},
            "rx_errors": status["rx_errors"]}


@_tool()
def rs485_receive(timeout_ms: int = 5000, quiet_ms: int = 150,
                  max_bytes: int = 4096) -> dict:
    """Return the next bytes heard on the open RS-485 bus.

    Waits up to timeout_ms (30 s at most) for the first byte, then until
    quiet_ms pass without another. Bytes heard since the last read are kept.
    """
    return _receive(timeout_ms, quiet_ms, max_bytes)


@_tool()
def rs485_status() -> dict:
    """Whether the RS-485 bus is open, and its byte and error counts."""
    return rs485_bridge.status()


@_tool()
def rs485_close(force_control: bool = False) -> dict:
    """Close the RS-485 bus and release the hardware."""
    _claim_control(force_control)
    return rs485_bridge.stop()


@_tool()
def rs485_scope(config: dict[str, Any] | None = None,
                force_control: bool = False) -> dict:
    """Capture the RS-485 A/B voltages once, decode them and save a session.

    config keys, all optional: action "listen" (default), "send" with
    data_hex, or "exchange" to send once and capture the reply (reply_ms of
    quiet ends it); di_pin, de_pin, re_pin, ro_pin; a_adc and b_adc (1=AIN3,
    2=AIN1, 3=AIN4, 4=AIN6); divider (bus volts per ADC volt); baud,
    start_bits, data_bits, parity, stop_bits, bit_order, invert,
    word_gap_bits, lead_bits, trail_bits (as rs485_open); modbus; trigger true to wait for |A-B| to exceed trigger_v and
    stop after quiet_ms of quiet (max_ms, wait_s), else window_ms. Returns the
    decoded bytes and warnings; read the waveform from session_id.
    """
    _claim_control(force_control)
    request = Rs485ModuleRequest.model_validate(config or {})
    result = rs485_run_result(request, MCP_CLIENT_ID)
    bits = result.get("data_bits", 8)
    heard = [row["byte"] for row in result["bytes"] if not row["error"]]
    keys = ("mock", "session_id", "action", "sample_rate", "baud", "polarity",
            "triggered", "passed", "sent_hex", "warnings", "frames")
    ro = result["ro_bytes"]
    return {
        **{key: result[key] for key in keys},
        "capture_id": result["capture_id"],
        "captured_ms": round(len(result["a_v"]) / result["sample_rate"] * 1000, 2),
        "bus": _bus_bytes(heard, bits),
        "reply": (None if result.get("reply") is None else _bus_bytes(
            [r["byte"] for r in result["reply"] if not r["error"]], bits)),
        "reply_after_ms": result.get("reply_after_ms"),
        "bus_errors": sum(row["error"] for row in result["bytes"]),
        "ro": (None if ro is None else _bus_bytes(
            [row["byte"] for row in ro if not row["error"]], bits)),
    }


@_tool()
def rs485_monitor_start(baud: int = 9600, parity: str = "none",
                        stop_bits: float = 1, data_bits: int = 8,
                        bit_order: str = "lsb", invert: bool = False,
                        start_bits: int = 1,
                        ro_pin: int = 15,
                        de_pin: int | None = 17, re_pin: int | None = 16,
                        di_pin: int | None = None,
                        gap_chars: float = 3.5, modbus: bool = True,
                        force_control: bool = False) -> dict:
    """Watch the RS-485 bus: log each frame with its time. With di_pin set,
    rs485_monitor_send can also put messages on it.

    DE and RE are held low. A frame ends after gap_chars character times of
    quiet. modbus adds the Modbus RTU address, function and CRC check (8 data
    bits only). The format settings are those of rs485_open. Holds
    the hardware until rs485_monitor_stop. Connect a device first.
    """
    _claim_control(force_control)
    return rs485_monitor.start(Rs485MonitorConfig(
        baud=baud, parity=parity, stop_bits=stop_bits, ro_pin=ro_pin,
        data_bits=data_bits, bit_order=bit_order, invert=invert,
        start_bits=start_bits, di_pin=di_pin,
        de_pin=de_pin, re_pin=re_pin, gap_chars=gap_chars, modbus=modbus),
        capture_manager)


@_tool()
def rs485_monitor_send(data_hex: str, force_control: bool = False) -> dict:
    """Send hex words on the bus while the monitor runs (started with di_pin).

    The message is logged as sent; read the replies with rs485_monitor_log.
    """
    _claim_control(force_control)
    return rs485_monitor.send(data_hex)


@_tool()
def rs485_monitor_log(since: int = 0, limit: int = 200) -> dict:
    """Frames the monitor has logged after sequence number *since*.

    Pass next_since from the last call to get only newer frames. The log keeps
    the latest 5000 and stays readable after the monitor stops.
    """
    return rs485_monitor.log(since, limit)


@_tool()
def rs485_monitor_stop(force_control: bool = False) -> dict:
    """Stop the RS-485 monitor and release the hardware."""
    _claim_control(force_control)
    return rs485_monitor.stop()


UI_PAGES = ("capture", "sessions", "device", "generator", "mil", "diagnostics")
# Hardware lab apps. Keep in step with MIL_APPS in frontend/src/mil/apps.tsx.
MIL_APPS = ("accelerometer", "mcp4725", "gp8600", "max6675", "rs485", "i2c",
            "spi", "emulator")


@_tool()
def show_app_page(page: str, app: str | None = None) -> dict:
    """Switch every open app window to a page.

    ``page`` is one of capture, sessions, device, generator, mil or
    diagnostics ("mil" is the Hardware lab launchpad). With page "mil",
    ``app`` opens one of its apps: accelerometer, mcp4725, gp8600, max6675,
    rs485, i2c, spi or emulator. Without ``app`` the Hardware lab opens as the
    user left it (the launchpad, or the app that was last open); ``app`` is an
    error for any other page. ``windows`` in the result is false when no window was
    listening.
    """
    if page not in UI_PAGES:
        raise ValueError(
            f"Unknown page {page!r}; valid pages: {', '.join(UI_PAGES)}")
    payload: dict = {"page": page}
    if app is not None:
        if page != "mil":
            raise ValueError("app is only valid with page 'mil'")
        if app not in MIL_APPS:
            raise ValueError(
                f"Unknown app {app!r}; valid apps: {', '.join(MIL_APPS)}")
        payload["app"] = app
    manager.publish_threadsafe("status", "ui_show_page", payload)
    return {**payload, "windows": manager.has_subscribers("status")}


@_tool()
def app_ui(search: str = "") -> dict:
    """List the controls on screen in the app window, and what the page says.

    Every button, field, drop-down, check box and clickable row of the page
    showing now (show_app_page changes page), each with an ``id`` for
    app_ui_act. ``search`` keeps those whose label or section contains it.
    A folded section (such as "More options" on Capture setup) lists only its
    summary until app_ui_act clicks it open. Use this for anything that exists only in the window, such as view
    settings; app_api covers the operations of the app.
    """
    return ui_bridge.ask({"action": "list", "search": search})


@_tool()
def app_ui_act(control: str = "", value: Any = None, key: str = "") -> dict:
    """Operate the app window: click a control, set a field, or press a key.

    ``control`` is an id from app_ui. Give ``value`` to fill a field, pick a
    drop-down option or set a check box; leave it out to click. ``key``
    presses a keyboard shortcut instead. The window acts as its user would,
    so it needs the control lock: release_analyser_control first if this
    client holds it.
    """
    if bool(control) == bool(key):
        raise ValueError("Give either a control id from app_ui or a key")
    return ui_bridge.ask(
        {"action": "key", "key": key} if key else
        {"action": "act", "control": control, "value": value})


@_tool()
def app_api(search: str = "") -> dict:
    """List what app_request can call: every operation of the app.

    Without ``search`` each is one line (method, path, summary). With it
    (part of a path or summary, e.g. "markers" or "accelerometer") the
    matching ones come with their parameters and JSON body schema.
    """
    return gateway.describe(search)


@_tool()
def app_request(method: str, path: str, query: Optional[dict[str, Any]] = None,
                body: Optional[Any] = None, force_control: bool = False) -> dict:
    """Call any operation of the app, as its own window does.

    Use app_api to find the method, path, query and body. A change is refused
    while another client holds the control lock, unless ``force_control``.
    Binary results are saved on the app's computer and their path returned.
    """
    if method.upper() != "GET" and not path.startswith("/api/control/"):
        holder = capture_manager.control.info().get("holder")
        if force_control:
            _claim_control(True)
        elif holder not in (None, MCP_CLIENT_ID):
            _claim_control()          # raises: somebody else is in control
    return gateway.request(method, path, query, body, MCP_CLIENT_ID)


if __name__ == "__main__":
    # MCP stdio is useful for local desktop agents. HTTP is the normal app
    # integration and is provided by the FastAPI mount in app.main.
    mcp.run(transport="stdio")
