# Existing Host Adapter

**File:** `backend/app/hardware/existing_host_adapter.py` (738 lines)

## Purpose

`HardwareDevice` implementation that wraps the shared `OLSDeviceSPI` host driver
(`host/driver/ols_spi_device.py`). Delegates capture modes to mode-specific
`CaptureStrategy` classes (per ADR-001). The web backend and the hardware
validation suite use the same transport and register implementation; hardware
feature additions must update the shared driver contract as well as the adapter.

## Key Constants

| Constant | Value | Description |
|---|---|---|
| `adc_rates.ADC_LEGACY_FRAME_RATE_HZ` | 99,400.0 | One-channel ADC frame rate before generation 7 (11.93 MHz / 120); mixed is half (49,700) and packed four-channel a quarter per lane (24,850) |
| `adc_rates.ADC_FAST_FRAME_RATE_HZ` | 992,080.0 | One-channel ADC frame rate on generation 7 (9.92 MHz clock, ADC IP divide-by-10); `adc_frame_rate_hz`, `scan_frame_rate_hz` and `packed_lane_rate_hz` pick the connected image's rates (mixed 496,040, four-channel 248,020 per lane) |
| `LIVE_DIGITAL_MAX_RATE_HZ` | 1,500,000.0 | Gap-free Live ceiling for 16-channel digital; a Live start above it is rejected |
| `LIVE_NARROW_MAX_RATE_HZ` | 24,000,000.0 | Gap-free Live ceiling for one-channel narrow digital; with L packed channels the ceiling is this value / L (24, 12, 6, 3 MHz for 1, 2, 4, 8) |
| `LIVE_READ_AHEAD` / `LIVE_READ_AHEAD_MIN_WORDS_S` | 4 / 1,300,000.0 | Above this many ring words per second a thread reads up to 4 windows ahead, so the link carries the next window while this one is unpacked and stored |
| `LIVE_WINDOW_MIN` / `LIVE_WINDOW_MAX` / `LIVE_WINDOW_SECONDS` | 1,024 / 65,536 / 0.05 | Live window size bounds in samples and target window length (about 50 ms) |
| `DIGITAL_FAST_BRAM_SAMPLES` | 1,024 | BRAM fast capture depth |
| `DIGITAL_SDRAM_WORDS` | 4,194,304 | Full SDRAM depth (hardware-validated) |
| `DIGITAL_NARROW_LOGICAL_SAMPLES` | 67,108,864 | Narrow digital with one lane: words × 16 (packed depth is 4,194,304 words × 16 / lanes) |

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
| `"digital_narrow"`, `"digital_narrow_single"` | `NarrowDigitalCaptureStrategy` | `strategies/narrow_digital.py` |

### `stream_capture(settings, stop_evt)`

Live (auto-rearm) path. Streams the SDRAM ring with raw readback and numpy
decode instead of repeating finite captures, so no time is lost reading each
chunk back. Modes: 16-channel digital (`rolling`/`continuous`), packed narrow
digital for 1, 2, 4 or 8 channels (`digital_narrow`), one-channel analog (`analog_continuous`) and mixed
(`mixed_continuous`). Rates above `LIVE_DIGITAL_MAX_RATE_HZ` or
`LIVE_NARROW_MAX_RATE_HZ` / lanes are rejected; readback is uncompressed (RLE
throughput is data dependent). The exception is `settings.fast_live` on
`rolling`/`continuous`: the ceiling becomes `LIVE_FAST_MAX_RATE_HZ` (5 MHz) and
above 1.5 MHz the ring is read back `rle` in chunks of up to
`LIVE_FAST_WINDOW_MAX` samples; readback returns to raw when it ends. When the
first chunk needs more than the link has, the stream restarts raw at 1.5 MHz
before it is shown. Later the driver slows the running capture instead
(`slow_factor`, image generation 14): chunks keep the first sample rate, and each
sample from `slow_from` on is held `slow_factor` long. Older images restart raw
with one flagged gap. Four-channel analog (`analog_all_continuous`)
streams the ring on a generation-6 image: it sets the packed and packed-analog-only
flags (`REG_FLAGS` bit 23, so the digital RLE packets are dropped in the FPGA)
and decodes the analog blocks with `PackedAnalogStream` into lanes a1-a4. The
stream's `observed_fraction` is the decoded time plus the skipped words at the
observed seconds per word. Older images keep repeated finite captures and the
UI labels them as gapped; capabilities `image_features` lists
`packed_analog_stream` when the image can stream. See "Live throughput limits"
in `../hardware-validation.md`.

Long single analog captures: an `analog_all` or `analog_pair` `capture()` asking
for more than one packed capture holds (`finite_limit`, about 21 ms) reads exactly
`num_samples` per input from the matching `*_continuous` ring stream and returns
one result; the settings and session keep the single mode. The adapter lock is
held throughout and the stream is read on the calling thread (no read-ahead), so
no other capture interleaves. Ring gaps and dropped samples are warnings (and
`gaps` / `dropped_samples`), an early end returns what was read with a warning,
and `LONG_ANALOG_STALL_S` (3 s) without data ends it. A capture with a trigger,
with `analog_pair_digital`, or on an image that cannot stream stays finite:
`validate_settings` adds a `warning` finding and the short result carries a
"Short capture" warning with the samples returned and requested. Short
`analog_fast` single captures are warned about too.

One-channel analog, single and Live, captures `settings.analog_channel` and keys
the data `a<n>`.

`analog_trace(input, seconds)`, behind the GP8600 live view, uses the mixed
capture for inputs 1 and 2. For inputs 3 and 4 it uses one-channel capture with
frame decimation where the image has it (`fast_adc`), and otherwise the
four-input capture, limited to 20 ms.

The narrow modes (`digital_narrow` Live, `digital_narrow_single` finite) capture
the smallest aligned group that holds
`settings.enabled_digital` (an aligned group of 1, 2, 4 or 8 channels) and masks
channels that are not enabled. Validation errors: enabled channels that span both
halves (D0-D7 and D8-D15) or exceed 8 channels, and more than one lane on an
image without `narrow_lanes` ("needs FPGA image generation 5"; capabilities
`image_features` lists `narrow_lanes` when feature bit 7 is set). The mode note
reads e.g. "Packed 4-channel narrow digital mode on d8-d11". Both modes accept up
to 4,194,304 x 16 / lanes samples; only `digital_narrow` has the Live rate
ceiling, so the single mode goes up to the device maximum. The mixed-mode
capabilities note says about 49.7 kframes/s on older images (it said about 125); on a generation-7 image capabilities report `image_features.fast_adc` and an `analog_rate_note` with that image's rates.

`backend/app/hardware/adc_rates.py` holds the connected image's ADC rate: 992,080 Hz on generation 7 (99,400 before), mixed half of it (496,040 frames/s) and packed four-channel a quarter per lane (248,020). On generation 8 it also has `PACKED_PAIR_MIN_GENERATION = 8`, `packed_pair(dev)` and `pair_rate_hz(dev)` (496,040 Hz per channel for the two-channel analog modes `analog_pair` and `analog_pair_continuous`; capabilities `image_features.packed_pair`; older images get "Two-channel analog needs FPGA image generation 8 or later"). One-channel and mixed captures map the requested rate to a frame decimation K (written to `REG_FLAGS` bits 31:24: keep one ADC frame in K) and stamp the full rate / K. Single-shot analog and mixed use the vectorised decoders.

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

### External I2C (`external_i2c_*`)

`external_i2c_write`, `read`, `line_check`, `bus_clear` and `release` serve the
MCP4725, GP8600 and [I2C bus tool](../i2c-tool.md) paths on any two external
pins. Each call holds the device lock for that one transaction only and turns
driver errors into `HardwareError`.

### External SPI (`external_spi_*`)

`external_spi_transfer` runs one burst for the [SPI bus tool](../spi-tool.md)
under the same lock and error mapping, and `external_spi_release` takes the
generator off the pins (the driver's `external_release`, which I2C uses too).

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
