# Existing Host Adapter

**File:** `backend/app/hardware/existing_host_adapter.py` (738 lines)

## Purpose

`HardwareDevice` implementation that wraps the shared `OLSDeviceSPI` host driver
(`host/driver/ols_spi_device.py`). Delegates capture modes to mode-specific
`CaptureStrategy` classes (per ADR-001). The web backend and classic tkinter
application use the same transport and register implementation; hardware
feature additions must update the shared driver contract as well as the adapter.

## Key Constants

| Constant | Value | Description |
|---|---|---|
| `ADC_SCAN_FRAME_RATE_HZ` | 49,700.0 | Mixed-mode frame rate (ADC-paced, measured from the ring producer); maximum-analog mode uses packed samples at about 24 kS/s per lane |
| `ADC_FAST_FRAME_RATE_HZ` | 99,400.0 | High-speed single-analog frame rate (ADC-paced, 11.93 MHz / 120), whatever capture rate is requested |
| `LIVE_DIGITAL_MAX_RATE_HZ` | 1,250,000.0 | Gap-free Live ceiling for 16-channel digital; a Live start above it is rejected |
| `LIVE_NARROW_MAX_RATE_HZ` | 20,000,000.0 | Gap-free Live ceiling for one-channel narrow digital |
| `LIVE_WINDOW_MIN` / `LIVE_WINDOW_MAX` / `LIVE_WINDOW_SECONDS` | 1,024 / 65,536 / 0.05 | Live window size bounds in samples and target window length (about 50 ms) |
| `DIGITAL_FAST_BRAM_SAMPLES` | 1,024 | BRAM fast capture depth |
| `DIGITAL_SDRAM_WORDS` | 4,194,304 | Full SDRAM depth (hardware-validated) |
| `DIGITAL_NARROW_LOGICAL_SAMPLES` | 67,108,864 | Narrow digital: words × 16 |

## Architecture

```
ExistingHostAdapter
  │
  ├── holds OLSDeviceSPI instance
  │
  ├── capture(settings)
  │     └── _strategy_for(settings) → CaptureStrategy
  │           └── strategy.capture(dev, settings, ...)
  │                 └── template method with retry/recovery
  │
  ├── generator_configure/capture_with_generator
  ├── self_test()
  └── get_debug_info()
```

## Key Methods

### `capture(settings)`

1. Validates settings
2. Calls `_strategy_for(settings)` to get the appropriate `CaptureStrategy`
3. Delegates to `strategy.capture(dev, settings, progress, stop_evt)`
4. Returns `CaptureResult`

Strategy dispatch is a simple `if/elif` chain mapping mode strings to strategy instances:

| Mode | Strategy | Class |
|---|---|---|
| `"digital"` single-shot/rolling | `DigitalCaptureStrategy` | `strategies/digital.py` |
| `"mixed"` | `MixedCaptureStrategy` | `strategies/mixed.py` |
| `"analog_fast"` | `AnalogCaptureStrategy` | `strategies/analog.py` |
| `"analog_all"` | `AnalogAllCaptureStrategy` | `strategies/analog_all.py` |
| `"digital_narrow"` | `NarrowDigitalCaptureStrategy` | `strategies/narrow_digital.py` |

### `stream_capture(settings, stop_evt)`

Live (auto-rearm) path. Streams the SDRAM ring with raw readback and numpy
decode instead of repeating finite captures, so no time is lost reading each
chunk back. Modes: 16-channel digital (`rolling`/`continuous`), one-channel
narrow (`digital_narrow`), one-channel analog (`analog_continuous`) and mixed
(`mixed_continuous`). Rates above `LIVE_DIGITAL_MAX_RATE_HZ` or
`LIVE_NARROW_MAX_RATE_HZ` are rejected; readback is always uncompressed (RLE
throughput is data dependent). Four-channel analog (`analog_all_continuous`)
still repeats finite captures, because its packed-stream Python decoder is
about 20x too slow for Live, and is labelled as gapped in the UI. See "Live
throughput limits" in `../hardware-validation.md`.

### `self_test()`

Drives the same adapter path the web app uses:
1. Connect + sample-clock detect
2. Capabilities query
3. Bit Engine PWM loopback capture
4. 4096-sample digital capture + sanity checks
5. UART generator loopback (`CMD_GEN_CAPTURE`) decoded and byte-compared

PWM self-tests use the FPGA Bit Engine's two-output symbol path, the same path
used for normal raw Bit Banger and protocol generation.

### `generator_configure(cfg)`

Translates `GeneratorConfig` protocol to register writes:
- UART: set baud, load bitbang symbols, start
- I2C/SPI: set protocol, pins, load bitbang symbols
- PWM: encode a finite period/duty pattern and load it into the Bit Engine

## Hardware Availability Check

```python
def hardware_available() -> bool:
    try:
        from ftd2xx import FTD2XX
        # check for FTDI device present
        return True
    except Exception:
        return False
```

## Dependencies

| Module | File |
|---|---|
| `OLSDeviceSPI` | `host/driver/ols_spi_device.py` |
| `wire_format` | `host/driver/wire_format.py` |
| `CaptureStrategy` base + 5 implementations | `hardware/strategies/*.py` |
| `CaptureSettings`, `DeviceMetadata` | `capture/session.py` |
| `max1000_board` pin maps | `hardware/max1000_board.py` |

## Testing

| Test | What it covers |
|---|---|
| `test_existing_host_adapter.py` (19 tests) | Full adapter flow through mock driver |
| `hw_smoke_test.py` (7 tests) | Hardware smoke test driving adapter |
| `host/debug/hwt_test_bitbang_pwm.py` | Bit Engine PWM loopback and transition sanity |
| `host/debug/hwt_test_compression_matrix.py` | 12-case direct raw-vs-RLE payload matrix with lossless checks |
