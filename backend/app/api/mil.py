"""Machine-in-loop emulator endpoints."""
from __future__ import annotations

import threading
from functools import partial
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ValidationError

from ..mil.model import MilLoadRequest, MilTransactionRequest
from ..mil.gp8600 import (Gp8600PatternRequest, Gp8600Request,
                          Gp8600ScopeRequest, HardwareBusy,
                          gp8600_pattern, run_when_free)
from ..mil.mcp4725 import (Mcp4725Route, Mcp4725TestRequest,
                           Mcp4725WaveformRequest, run_waveform, test_mcp4725)
from ..mil.rs485 import Rs485ModuleRequest, decode_rs485, run_rs485
from ..mil.rs485_bridge import Rs485BridgeConfig, rs485_bridge
from ..mil.rs485_monitor import Rs485MonitorConfig, rs485_monitor
from ..mil.rs485_trace import ro_trace
from ..mil import (i2c_tool, lis3dh_registers, mcp4725_eeprom,
                   modbus_request, spi_tool)
from ..mil.uart_format import UartFormat, parse_words
from ..mil.accelerometer import AccelerometerConfig, accelerometer
from ..mil.max6675 import (Max6675Busy, Max6675Config, Max6675Logger,
                             Max6675NoteRequest)
from ..config import DATA_DIR
from ..hardware.base import HardwareError
from ..mil.service import emulator
from ..state import capture_manager
from ..websocket.manager import manager as websocket_manager
from .deps import client_id_header, require_control

router = APIRouter(tags=["machine-in-loop"])

max6675_logger = Max6675Logger(
    capture_manager,
    accelerometer_running=lambda: bool(accelerometer.status().get("running")),
    store_dir=DATA_DIR / "max6675")


def _check_dac_available() -> None:
    if capture_manager.capture_state in ("armed", "capturing"):
        raise HTTPException(409, "Stop the current capture before using the DAC")
    if capture_manager._accelerometer_reserved:
        raise HTTPException(
            409, f"{capture_manager.hardware_owner} is using the hardware: "
                 "stop it before using the DAC")


@router.post("/api/mil/mcp4725/test")
def mil_mcp4725_test(req: Mcp4725TestRequest,
                     client_id: str = Depends(client_id_header)):
    require_control(client_id)
    if accelerometer.status().get("running"):
        raise HTTPException(409, "Stop the live accelerometer before testing the DAC")
    with capture_manager._cap_lock:
        _check_dac_available()
        try:
            return test_mcp4725(capture_manager.require_device(), req)
        except HardwareError as exc:
            raise HTTPException(502, str(exc)) from exc


@router.post("/api/mil/mcp4725/waveform")
def mil_mcp4725_waveform(req: Mcp4725WaveformRequest,
                         client_id: str = Depends(client_id_header)):
    require_control(client_id)
    if accelerometer.status().get("running"):
        raise HTTPException(
            409, f"{capture_manager.hardware_owner} is using the hardware: "
                 "stop it before using the DAC")
    with capture_manager._cap_lock:
        _check_dac_available()
        try:
            device = capture_manager.require_device()
            result = run_waveform(device, req, capture_manager.store)
        except HardwareError as exc:
            raise HTTPException(502, str(exc)) from exc
        capture_manager.last_session_id = result["session_id"]
        session = capture_manager.store.get(result["session_id"])
        if session is not None:
            websocket_manager.publish_threadsafe(
                "status", "session_created", session.summary())
        return result


def _eeprom_call(action, request, client_id: str):
    require_control(client_id)
    if accelerometer.status().get("running"):
        raise HTTPException(409, "Stop the live accelerometer before using the DAC")
    try:
        return _gp8600_call(lambda: action(capture_manager, request))
    except mcp4725_eeprom.NotConfirmed as exc:
        raise HTTPException(403, str(exc)) from exc


@router.post("/api/mil/mcp4725/eeprom/read")
def mil_mcp4725_eeprom_read(req: Mcp4725Route,
                            client_id: str = Depends(client_id_header)):
    """The DAC register and the EEPROM's power-up value. Writes nothing."""
    return _eeprom_call(mcp4725_eeprom.read_eeprom, req, client_id)


@router.post("/api/mil/mcp4725/eeprom")
def mil_mcp4725_eeprom_write(req: mcp4725_eeprom.Mcp4725EepromRequest,
                             client_id: str = Depends(client_id_header)):
    """Store code and power_down as the DAC's power-up value (and set it now).

    The output shows it at every power-up from then on, and the EEPROM wears
    out (1 million writes), so it needs confirm=true. One call sends one write
    and never retries: do not call it in a loop.
    """
    return _eeprom_call(mcp4725_eeprom.write_eeprom, req, client_id)


@router.post("/api/mil/gp8600/run")
def mil_gp8600_run(req: Gp8600Request,
                   client_id: str = Depends(client_id_header)):
    require_control(client_id)
    if accelerometer.status().get("running"):
        raise HTTPException(409, "Stop the live accelerometer before using the DAC")
    return _gp8600_call(lambda: run_when_free(capture_manager, req))


@router.post("/api/mil/gp8600/scope")
def mil_gp8600_scope(req: Gp8600ScopeRequest):
    """Sample the divider input. Looks only, so it needs no control lock."""
    return _gp8600_call(lambda: gp8600_pattern.scope(req))


@router.post("/api/mil/safe-stop")
def mil_safe_stop():
    """End any looping output cleanly, whoever holds control: the desktop app
    calls this before it stops the backend."""
    return _gp8600_call(gp8600_pattern.stop)


def _gp8600_call(action):
    try:
        return action()
    except HardwareBusy as exc:
        raise HTTPException(409, str(exc)) from exc
    except HardwareError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.get("/api/mil/gp8600/status")
def mil_gp8600_status():
    return gp8600_pattern.status()


@router.post("/api/mil/gp8600/pattern")
def mil_gp8600_pattern_start(req: Gp8600PatternRequest,
                             client_id: str = Depends(client_id_header)):
    require_control(client_id)
    if accelerometer.status().get("running"):
        raise HTTPException(409, "Stop the live accelerometer before using the DAC")
    return _gp8600_call(lambda: gp8600_pattern.start(req))


@router.post("/api/mil/gp8600/pattern/stop")
def mil_gp8600_pattern_stop(client_id: str = Depends(client_id_header)):
    require_control(client_id)
    return _gp8600_call(gp8600_pattern.stop)


def _i2c_call(action, request, client_id: str):
    require_control(client_id)
    if accelerometer.status().get("running"):
        raise HTTPException(409, "Stop the live accelerometer before using I2C")
    return _gp8600_call(lambda: action(capture_manager, request))


@router.post("/api/mil/i2c/scan")
def mil_i2c_scan(req: i2c_tool.I2cScanRequest,
                 client_id: str = Depends(client_id_header)):
    """Which addresses answer. Only address bytes are sent."""
    return _i2c_call(i2c_tool.scan, req, client_id)


@router.post("/api/mil/i2c/read")
def mil_i2c_read(req: i2c_tool.I2cReadRequest,
                 client_id: str = Depends(client_id_header)):
    return _i2c_call(i2c_tool.read, req, client_id)


@router.post("/api/mil/i2c/write")
def mil_i2c_write(req: i2c_tool.I2cWriteRequest,
                  client_id: str = Depends(client_id_header)):
    """Write bytes to a device. This can change it."""
    return _i2c_call(i2c_tool.write, req, client_id)


@router.post("/api/mil/i2c/clear")
def mil_i2c_clear(req: i2c_tool.I2cRoute,
                  client_id: str = Depends(client_id_header)):
    """Clock a device that holds SDA low until it lets go."""
    return _i2c_call(i2c_tool.bus_clear, req, client_id)


@router.post("/api/mil/spi/transfer")
def mil_spi_transfer(req: spi_tool.SpiTransferRequest,
                     client_id: str = Depends(client_id_header)):
    """Clock bytes to an SPI device and return the reply. This can change it."""
    require_control(client_id)
    if accelerometer.status().get("running"):
        raise HTTPException(409, "Stop the live accelerometer before using SPI")
    return _gp8600_call(lambda: spi_tool.transfer(capture_manager, req))


class Rs485DecodeRequest(BaseModel):
    capture_id: str
    config: Rs485ModuleRequest


@router.post("/api/mil/rs485/decode")
def mil_rs485_decode(body: Rs485DecodeRequest,
                     client_id: str = Depends(client_id_header)):
    """The last run's samples again, with another format or to be saved."""
    require_control(client_id)
    try:
        result = decode_rs485(body.capture_id, body.config,
                              capture_manager.store)
    except HardwareError as exc:
        raise HTTPException(409, str(exc)) from exc
    return JSONResponse(_announce(result))


class Rs485SendRequest(BaseModel):
    data_hex: str


@router.post("/api/mil/rs485/run")
def mil_rs485_run(req: Rs485ModuleRequest,
                  client_id: str = Depends(client_id_header)):
    # The waveform is up to a million numbers, all plain floats already:
    # FastAPI's value-by-value conversion of a returned dict took longer than
    # everything else in the request.
    return JSONResponse(rs485_run_result(req, client_id))


class ModbusBuildRequest(BaseModel):
    request: modbus_request.ModbusRequest
    # Refuse a frame this send path could not send whole.
    path: Optional[modbus_request.SendPath] = None
    format: UartFormat = UartFormat()


class ModbusParseRequest(BaseModel):
    request: modbus_request.ModbusRequest
    reply_hex: str = ""


class ModbusTransactRequest(BaseModel):
    request: modbus_request.ModbusRequest
    # The RS-485 run's settings; action and data_hex come from the request.
    config: Dict[str, Any] = {}


@router.post("/api/mil/modbus/build")
def mil_modbus_build(body: ModbusBuildRequest):
    """The bytes of a request. Touches no hardware: no control needed."""
    try:
        return modbus_request.build(body.request, body.path, body.format)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/api/mil/modbus/parse")
def mil_modbus_parse(body: ModbusParseRequest):
    """A reply's bytes read against its request. Touches no hardware."""
    try:
        data = bytes(parse_words(body.reply_hex, 8))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return modbus_request.parse_reply(body.request, data)


@router.post("/api/mil/modbus/transact")
def mil_modbus_transact(body: ModbusTransactRequest,
                        client_id: str = Depends(client_id_header)):
    """Send a request once over an RS-485 exchange run and read the reply."""
    return JSONResponse(modbus_transaction(body.request, body.config, client_id))


def modbus_transaction(request: modbus_request.ModbusRequest, config: dict,
                       client_id: str) -> dict:
    try:
        fmt = UartFormat.model_validate(config)
        frame = modbus_request.checked_frame(request, "exchange", fmt)
        run = Rs485ModuleRequest.model_validate(
            {**config, "action": "exchange", "data_hex": frame.hex()})
    except ValidationError as exc:
        raise HTTPException(400, "; ".join(
            error["msg"].removeprefix("Value error, ")
            for error in exc.errors())) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    result = rs485_run_result(run, client_id,
                              modbus_request.simulated_reply(request))
    return {"frame_hex": modbus_request.hex_text(frame), "result": result,
            "reply": modbus_request.parse_exchange(request, result)}


def rs485_run_result(req: Rs485ModuleRequest, client_id: str,
                     mock_reply: Optional[bytes] = None) -> dict:
    require_control(client_id)
    if rs485_bridge.running:
        raise HTTPException(409, "Stop the RS-485 bridge first (Stop bridge, "
                                 "or rs485_close over MCP)")
    if rs485_monitor.running:
        raise HTTPException(409, "Stop the RS-485 monitor first")
    if accelerometer.status().get("running"):
        raise HTTPException(409, "Stop the live accelerometer before using RS-485")
    # A run can wait a minute for a signal. It reserves the hardware rather
    # than holding the capture lock, so Stop and disconnect can end it.
    if capture_manager.capture_state in ("armed", "capturing"):
        raise HTTPException(409, "Stop the current capture before using RS-485")
    cancel = threading.Event()
    if not capture_manager.reserve_accelerometer(
            "An RS-485 capture", stop=cancel.set, capture=True):
        owner = capture_manager.hardware_owner or "Another user"
        raise HTTPException(409, f"{owner} is using the hardware: stop it first")
    try:
        device = capture_manager.require_device()
        status = getattr(device, "generator_status", None)
        if callable(status) and getattr(status(), "running", False):
            raise HTTPException(409, "Stop the signal generator before using RS-485")
        # Only a Modbus request says what the mock device should answer.
        run = (run_rs485 if mock_reply is None
               else partial(run_rs485, mock_reply=mock_reply))
        result = run(device, req, capture_manager.store, cancel)
    except HardwareError as exc:
        raise HTTPException(502, str(exc)) from exc
    finally:
        capture_manager.release_accelerometer()
    return _announce(result)


# The latest run or decode, for a window that did not ask for it (an MCP agent's).
_last_result: dict | None = None


@router.get("/api/mil/rs485/last")
def mil_rs485_last():
    if _last_result is None:
        raise HTTPException(404, "Nothing has been scoped yet")
    return JSONResponse(_last_result)


@router.get("/api/mil/rs485/trace")
def mil_rs485_trace():
    """The latest RO waveform of the open bus (bridge or monitor)."""
    return JSONResponse(ro_trace.snapshot())


def _announce(result: dict) -> dict:
    """Tell open pages about a session an RS-485 run or decode saved."""
    global _last_result
    _last_result = result
    if result["session_id"] is None:
        return result
    capture_manager.last_session_id = result["session_id"]
    session = capture_manager.store.get(result["session_id"])
    if session is not None:
        websocket_manager.publish_threadsafe(
            "status", "session_created", session.summary())
    return result


@router.get("/api/mil/rs485/bridge")
def mil_rs485_bridge_status():
    return rs485_bridge.status()


@router.post("/api/mil/rs485/bridge/start")
def mil_rs485_bridge_start(config: Rs485BridgeConfig,
                           client_id: str = Depends(client_id_header)):
    require_control(client_id)
    try:
        return rs485_bridge.start(config, capture_manager)
    except HardwareError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/api/mil/rs485/bridge/stop")
def mil_rs485_bridge_stop(client_id: str = Depends(client_id_header)):
    require_control(client_id)
    return rs485_bridge.stop()


@router.get("/api/mil/rs485/monitor")
def mil_rs485_monitor_log(since: int = 0, limit: int = 500):
    return rs485_monitor.log(since, limit)


@router.post("/api/mil/rs485/monitor/start")
def mil_rs485_monitor_start(config: Rs485MonitorConfig,
                            client_id: str = Depends(client_id_header)):
    require_control(client_id)
    try:
        return rs485_monitor.start(config, capture_manager)
    except HardwareError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/api/mil/rs485/monitor/send")
def mil_rs485_monitor_send(body: Rs485SendRequest,
                           client_id: str = Depends(client_id_header)):
    require_control(client_id)
    try:
        return rs485_monitor.send(body.data_hex)
    except HardwareError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/api/mil/rs485/monitor/stop")
def mil_rs485_monitor_stop(client_id: str = Depends(client_id_header)):
    require_control(client_id)
    return rs485_monitor.stop()


@router.post("/api/mil/rs485/monitor/clear")
def mil_rs485_monitor_clear(client_id: str = Depends(client_id_header)):
    require_control(client_id)
    return rs485_monitor.clear()


@router.get("/api/mil/accelerometer/status")
def mil_accelerometer_status():
    return accelerometer.status()


@router.post("/api/mil/accelerometer/start")
def mil_accelerometer_start(client_id: str = Depends(client_id_header)):
    require_control(client_id)
    return accelerometer.start()


@router.post("/api/mil/accelerometer/stop")
def mil_accelerometer_stop(client_id: str = Depends(client_id_header)):
    require_control(client_id)
    # The worker owns the FTDI/FPGA bus. Do not report a completed stop while
    # its continuous-stream teardown is still releasing that owner; the next
    # mode change would otherwise probe the LIS3DH mid-teardown and
    # intermittently report it as unavailable.
    return accelerometer.stop(wait_timeout=2.0)


@router.post("/api/mil/accelerometer/reconnect")
def mil_accelerometer_reconnect(client_id: str = Depends(client_id_header)):
    """Tear down and reopen the hardware owner after an I/O failure."""
    require_control(client_id)
    try:
        return capture_manager.reconnect_hardware(client_id)
    except HardwareError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.get("/api/mil/accelerometer/config")
def mil_accelerometer_config():
    return accelerometer.config()


@router.put("/api/mil/accelerometer/config")
def mil_accelerometer_config_update(
        config: AccelerometerConfig,
        client_id: str = Depends(client_id_header)):
    require_control(client_id)
    try:
        return accelerometer.update_config(config)
    except (ValueError, HardwareError) as exc:
        raise HTTPException(409, str(exc)) from exc


def _register_call(action):
    if accelerometer.status().get("running"):
        raise HTTPException(
            409, "Stop accelerometer tracking before using the registers: it "
                 "owns the sensor bus and relies on its own settings")
    try:
        return _gp8600_call(action)
    except lis3dh_registers.WriteRefused as exc:
        raise HTTPException(422, str(exc)) from exc


def _require_writes(allow_writes: bool) -> None:
    if not allow_writes:
        raise HTTPException(
            403, "Register writes are off: send allow_writes=true")


@router.get("/api/mil/accelerometer/registers")
def mil_accelerometer_registers(
        include_side_effects: bool = False,
        client_id: str = Depends(client_id_header)):
    """Every LIS3DH register with its fields in words.

    Registers whose read changes something (REFERENCE, the INT and CLICK
    sources, and the outputs while the FIFO is on) are listed without a value
    unless include_side_effects is true, which needs control.
    """
    if include_side_effects:
        require_control(client_id)
    return _register_call(lambda: lis3dh_registers.snapshot(
        capture_manager, include_side_effects))


@router.post("/api/mil/accelerometer/registers/restore")
def mil_accelerometer_registers_restore(
        req: lis3dh_registers.RestoreRequest,
        client_id: str = Depends(client_id_header)):
    """Write everything the app configures, undoing register writes.

    Needs allow_writes=true.
    """
    require_control(client_id)
    _require_writes(req.allow_writes)
    config = AccelerometerConfig.model_validate(accelerometer.config())
    return _register_call(
        lambda: lis3dh_registers.restore(capture_manager, config))


@router.get("/api/mil/accelerometer/registers/{address}")
def mil_accelerometer_register(address: str,
                               client_id: str = Depends(client_id_header)):
    """One register ("0x26" or "38"). Needs control if reading it changes
    something."""
    def read():
        register = lis3dh_registers.register_at(address)
        if register.side_effect:
            require_control(client_id)
        return lis3dh_registers.read_one(capture_manager, register)
    return _register_call(read)


@router.post("/api/mil/accelerometer/registers/{address}")
def mil_accelerometer_register_write(
        address: str, req: lis3dh_registers.RegisterWriteRequest,
        client_id: str = Depends(client_id_header)):
    """Write one register and read it back. Needs allow_writes=true.

    Reserved addresses, read-only registers and reserved bits are refused. A
    tracking start, or the restore route, puts the app's settings back.
    """
    require_control(client_id)
    _require_writes(req.allow_writes)
    return _register_call(lambda: lis3dh_registers.write_one(
        capture_manager, lis3dh_registers.register_at(address), req.value))


@router.post("/api/mil/accelerometer/fifo/read")
def mil_accelerometer_fifo_read(client_id: str = Depends(client_id_header)):
    """Take what is in the sensor's FIFO, in g at its present settings."""
    require_control(client_id)
    return _register_call(lambda: lis3dh_registers.read_fifo(capture_manager))


@router.get("/api/mil/presets")
def mil_presets():
    return {"presets": [p.model_dump() for p in emulator.list_presets()]}


@router.get("/api/mil/status")
def mil_status():
    return emulator.status().model_dump()


@router.post("/api/mil/load")
def mil_load(req: MilLoadRequest, client_id: str = Depends(client_id_header)):
    require_control(client_id)
    try:
        return emulator.load(req).model_dump()
    except (OSError, ValueError) as e:
        raise HTTPException(400, str(e))


@router.post("/api/mil/start")
def mil_start(client_id: str = Depends(client_id_header)):
    require_control(client_id)
    try:
        return emulator.start().model_dump()
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/mil/stop")
def mil_stop(client_id: str = Depends(client_id_header)):
    require_control(client_id)
    capture_manager.stop_mil_live_capture()
    return emulator.stop().model_dump()


@router.post("/api/mil/transaction")
def mil_transaction(req: MilTransactionRequest,
                    client_id: str = Depends(client_id_header)):
    require_control(client_id)
    try:
        return emulator.handle_transaction(req).model_dump()
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/api/mil/max6675/status")
def mil_max6675_status():
    return max6675_logger.status()


@router.put("/api/mil/max6675/config")
def mil_max6675_config(config: Max6675Config,
                       client_id: str = Depends(client_id_header)):
    require_control(client_id)
    try:
        return max6675_logger.set_config(config)
    except Max6675Busy as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/api/mil/max6675/read")
def mil_max6675_read(client_id: str = Depends(client_id_header)):
    require_control(client_id)
    if capture_manager.device is None:
        raise HTTPException(409, "Connect a device first")
    try:
        return max6675_logger.read_once()
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Max6675Busy as exc:
        raise HTTPException(409, str(exc)) from exc
    except HardwareError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.post("/api/mil/max6675/start")
def mil_max6675_start(client_id: str = Depends(client_id_header)):
    require_control(client_id)
    try:
        return max6675_logger.start()
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except HardwareError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/api/mil/max6675/stop")
def mil_max6675_stop(client_id: str = Depends(client_id_header)):
    require_control(client_id)
    return max6675_logger.stop()


@router.post("/api/mil/max6675/clear")
def mil_max6675_clear(client_id: str = Depends(client_id_header)):
    require_control(client_id)
    return max6675_logger.clear()


@router.post("/api/mil/max6675/notes")
def mil_max6675_note(req: Max6675NoteRequest,
                     client_id: str = Depends(client_id_header)):
    require_control(client_id)
    try:
        return max6675_logger.add_note(req.text)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/mil/max6675/notes")
def mil_max6675_notes():
    return {"notes": max6675_logger.notes()}


@router.get("/api/mil/max6675/data")
def mil_max6675_data(since: int = Query(default=0, ge=0),
                     limit: int = Query(default=5000, ge=1, le=20000)):
    return max6675_logger.data(since=since, limit=limit)


@router.get("/api/mil/max6675/export.csv")
def mil_max6675_export():
    return StreamingResponse(
        max6675_logger.export_csv_chunks(), media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="max6675-log.csv"'})
