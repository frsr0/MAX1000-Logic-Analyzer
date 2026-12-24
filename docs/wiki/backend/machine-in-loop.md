# Machine-In-Loop (MIL)

**Directory:** `backend/app/mil/`

## Purpose

Automated Machine-In-Loop subsystem for running predefined test scenarios. Configures the signal generator to transmit protocol frames, captures the response, decodes it, and validates against expected values. Designed for CI and automated regression testing.

![Machine-in-loop transaction](../../../frontend/test-results/screenshots/mil-transaction.png)

![Recorded Modbus RTU MIL transaction opened as a session, with decode](../../../frontend/test-results/screenshots/live-mil-session-waveform.png)

![MAX6675 thermocouple datalogger plotting channel 1](../../../frontend/test-results/screenshots/mil-max6675.png)

## Files

| File | Purpose |
|---|---|
| `service.py` (18.3 KB) | MIL orchestration logic, preset definitions |
| `model.py` (2.5 KB) | MIL Pydantic models and configuration |
| `mcp4725.py` | External DAC voltage tests and bounded waveform runs |
| `gp8600.py` | GP8600 voltage/current DAC: probe, set, sweep with read-back through a divider, FPGA-looped six-value patterns that finish their pass, live output scope ([guide](../gp8600.md)) |
| `max6675.py` | MAX6675 thermocouple datalogger: frame decoding, pin rules, polling, alarms, persistence and CSV export ([guide](../max6675.md)) |
| `i2c_tool.py` | I2C bus scan, register read and write, bus clear on external pins ([guide](../i2c-tool.md)) |
| `spi_tool.py` | One SPI transfer on external pins, with what the wiring and mode cannot do ([guide](../spi-tool.md)) |
| `accelerometer.py` | Live reader for the on-board LIS3DH, sharing the Bit_Engine with captures ([guide](../accelerometer.md)) |
| `rs485.py`, `rs485_monitor.py`, `rs485_bridge.py`, `rs485_trace.py`, `uart_format.py` | MAX485 module: send and scope A/B, bus monitor, COM-port bridge, recent RO trace, serial format ([guide](../rs485-module.md)) |

## Protocol Support

| Protocol | Description |
|---|---|
| `uart` | UART loopback: generate bytes → capture → verify |
| `modbus_uart` | Modbus RTU query/response: generate frame → capture → decode → validate CRC |
| `rs485_modbus` | RS-485 half-duplex Modbus: generate with direction control → capture → validate |

The Hardware lab device apps (MCP4725, GP8600, MAX6675, LIS3DH, MAX485, I2C and SPI;
see the files above) use their own `/api/mil/<device>/...` endpoints and are
not `MilConfig` protocol presets. The [MCP4725 DAC workflow](../mcp4725.md)
checks a wired I²C DAC against
the selected analogue input, or runs a short stepped waveform with a saved
scope session. The hardware trace replays preflight measured levels at the
timed write cadence.

## Models

### `MilConfig`

```python
class MilConfig(BaseModel):
    protocol: MilProtocol                    # uart | modbus_uart | rs485_modbus
    registers: List[MilRegister]             # register read/write definitions
    trigger: Optional[MilTrigger] = None     # trigger on specific register or value
    timing: MilTiming                        # inter-byte and inter-frame gaps
```

### `MilRegister`

```python
class MilRegister(BaseModel):
    address: int                             # device/register address
    value: Optional[int] = None              # expected or write value
    read_len: int = 1                        # number of registers to read
    description: str = ""
```

### `MilTiming`

```python
class MilTiming(BaseModel):
    inter_byte_gap_us: float = 0            # gap between bytes in a frame
    inter_frame_gap_us: float = 1000        # gap between frames (1 ms)
    response_timeout_ms: int = 100           # max wait for response
```

### `MilRuntimeStatus`

```python
class MilRuntimeStatus(BaseModel):
    running: bool
    current_step: int
    total_steps: int
    transactions: List[MilTransactionResponse]
```

## Presets

Pre-configured test scenarios for common devices:

| Preset | Protocol | Description |
|---|---|---|
| UART loopback | uart | Send bytes, capture loopback, compare |
| Modbus read holding registers | modbus_uart | Read 10 holding registers from slave 1 |
| Modbus write single register | modbus_uart | Write to single register, read back to verify |
| RS-485 Modbus poll | rs485_modbus | Poll sensor over RS-485 |

## Service

```python
class MilService:
    def list_presets() -> List[MilPresetSummary]
    def load_preset(preset_id: str) -> MilConfig
    def run(dev: HardwareDevice, config: MilConfig,
            progress: ProgressCb = None,
            stop_evt: threading.Event = None) -> MilRuntimeStatus
```

`run()` flow:
1. For each register in config:
   a. Configure generator with appropriate protocol frame
   b. Start generator
   c. Arm capture
   d. Wait for capture complete
   e. Decode captured data
   f. Validate decoded values against expectations
   g. Record transaction result
2. Return runtime status with all transaction results

## API Endpoints

```
GET  /api/mil/presets               → list available presets
POST /api/mil/load                  ← preset_id or MilConfig
POST /api/mil/start                 → start MIL run
POST /api/mil/stop                  → abort running test
GET  /api/mil/status                → runtime status
POST /api/mil/transaction           → one request/response transaction
POST /api/mil/safe-stop             → end any looping output cleanly, whoever holds control
POST /api/mil/mcp4725/test           → one-code or three-point DAC voltage/ACK test
POST /api/mil/mcp4725/waveform       → bounded waveform and saved trace session
```

The device apps add `/api/mil/accelerometer/*`, `/api/mil/gp8600/*`,
`/api/mil/max6675/*`, `/api/mil/rs485/*`, `/api/mil/i2c/*` and
`/api/mil/spi/*`; WEBAPP.md lists them all.
`safe-stop` is what the desktop app calls before it stops the backend, so a
GP8600 loop ends its pass instead of being cut.

## Dependencies

| Module | File |
|---|---|
| `HardwareDevice` | `hardware/base.py` |
| `GeneratorConfig` | `generator/model.py` |
| `MilConfig`, `MilPresetSummary` | `mil/model.py` |
| `CaptureSettings` | `capture/session.py` |
| `decoder_registry` | `decoders/registry.py` |
