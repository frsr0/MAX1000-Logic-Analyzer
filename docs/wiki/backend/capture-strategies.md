# Capture Strategies

**Directory:** `backend/app/hardware/strategies/`

## Purpose

Strategy pattern (per ADR-001) that decomposes the monolithic `capture()` method into one class per capture mode. Each strategy implements a single-attempt capture; the base class handles retry and recovery via a template method.

## Architecture

```mermaid
classDiagram
    class CaptureStrategy {
        <<abstract>>
        +modes: ClassVar[Set[str]]
        +capture(dev, settings, progress, stop_evt) CaptureResult
        #_pre_capture(dev, settings)
        #_do_capture(dev, settings, trigger, progress, stop_evt) CaptureResult*
        #_recover(dev)
    }
    class DigitalCaptureStrategy {
        +modes = {"digital"}
        #_do_capture() CaptureResult
    }
    class MixedCaptureStrategy {
        +modes = {"mixed"}
        #_do_capture() CaptureResult
    }
    class AnalogCaptureStrategy {
        +modes = {"analog_fast", "analog"}
        #_do_capture() CaptureResult
    }
    class AnalogAllCaptureStrategy {
        +modes = {"analog_all"}
        #_do_capture() CaptureResult
    }
    class NarrowDigitalCaptureStrategy {
        +modes = {"digital_narrow"}
        #_do_capture() CaptureResult
    }
    CaptureStrategy <|-- DigitalCaptureStrategy
    CaptureStrategy <|-- MixedCaptureStrategy
    CaptureStrategy <|-- AnalogCaptureStrategy
    CaptureStrategy <|-- AnalogAllCaptureStrategy
    CaptureStrategy <|-- NarrowDigitalCaptureStrategy
```

## `CaptureDevice` Protocol

A narrow interface extracted from the 5 methods `OLSDeviceSPI` actually uses during capture:

```python
class CaptureDevice(Protocol):
    sample_clk: float
    def capture(self, mode: int, num_samples: int, start_offset: int,
                rate_divider: int, trigger_mask: int, trigger_value: int,
                progress: ProgressCb = None,
                stop_evt: threading.Event = None) -> bytes: ...
    def set_analog_config(self, mode: int, adc_channel: int = 1) -> None: ...
    def set_readback_compression(self, mode: str) -> None: ...
    def reset(self) -> None: ...
    def flush(self) -> None: ...
    raw_flags: int (property)
    fast_mode_enabled: bool (property)
```

## Template Method

```python
class CaptureStrategy(ABC):
    def capture(self, dev, settings, trigger, progress, stop_evt):
        try:
            self._pre_capture(dev, settings)     # configure device
            return self._do_capture(dev, settings, trigger, progress, stop_evt)
        except Exception:
            self._recover(dev)                    # recovery (reset + flush)
            # retry once
            return self._do_capture(dev, settings, trigger, progress, stop_evt)
```

## Strategy Details

### `DigitalCaptureStrategy` (digital.py)

- Configures: `MODE_DIGITAL`, set divider, sample count, trigger
- Handles: single-shot captures; Live (rolling/continuous with auto-rearm)
  streams the SDRAM ring through `ExistingHostAdapter.stream_capture` (raw
  readback, up to 1.25 MHz) rather than repeating finite captures
- Readback: `raw`, direct `rle`, or packed-delta-plus-RLE `delta_rle`
- BRAM fast path for ≤1024 samples

### `MixedCaptureStrategy` (mixed.py)

Readback compression is digital-only. `delta_rle` expands packed delta words
after RLE; `rle` expands full words directly. Mixed/analog readback remains raw.

- Configures: `MODE_MIXED`, ADC scan profile
- Captures: 16 digital channels + two physical ADC results (`a1` = ADC1/AIN3 and `a2` = ADC2/AIN1)
- Frame rate: half the ADC rate from `adc_rates.py`: 496,040 frames/s on a
  generation-7 image (49,700 before; `scan_frame_rate_hz`). The requested rate
  is mapped to a decimation K (`REG_FLAGS` bits 31:24) and the capture is stamped
  full / K
- Live streams the ring through `stream_capture`. A mixed frame is three words, so
  the link (1.25 M words/s) limits Live to 416.7 kHz; the full 496 kHz scan needs
  K >= 2, and the Live mixed maximum is 248.02 kHz
- Readback: raw (no compression on analog frames)

### `AnalogCaptureStrategy` (analog.py)

- Configures: `MODE_ANALOG_FAST`, one ADC lane
- Captures: single analog channel, one frame per conversion at the image's ADC
  rate from `adc_rates.py`: 992,080 Hz on generation 7, 99,400 Hz before
  (`adc_frame_rate_hz`; the generation-7 constant is `ADC_FAST_FRAME_RATE_HZ` in
  `adc_rates.py`). The requested rate is mapped to a decimation K and
  the capture is stamped full / K (so 99,208 Hz is K = 10)
- Single-shot analog and mixed use the vectorised decoders
- Live streams the ring through `stream_capture`; one-channel analog fits the
  link at the full rate (992 k words/s)
- Readback: raw

### `AnalogAllCaptureStrategy` (analog_all.py)

- Configures: packed MSO mode rather than the legacy raw `MODE_ANALOG_ALL` frame
- Captures: four genuinely distinct physical ADC lanes (ADC1-ADC4) at a quarter of
  the ADC rate per lane: 248,020 Hz on generation 7 (24,850 Hz on generation 6;
  24,000 before that, which put the time axis 3.5% off). The decimation does not
  apply to the packed path
- Live streams the ring gap-free on a generation-6 image (capabilities
  `image_features` has `packed_analog_stream`): the packed-analog-only flag
  (`REG_FLAGS` bit 23) drops the digital RLE packets, leaving about 61 k
  words/s, and `PackedAnalogStream` decodes the analog blocks into lanes a1-a4.
  Coverage (`observed_fraction`) is the decoded time plus the skipped words at
  the observed seconds per word. Older images repeat finite captures and are
  gapped
- Derives a packed-word budget from the requested per-lane window, capped by
  4,194,304 SDRAM words
- Readback: raw

### `NarrowDigitalCaptureStrategy` (narrow_digital.py)

- Configures: `MODE_NARROW_DIGITAL`, channel select and lane count
  (`narrow_group`: the smallest aligned group of 1, 2, 4 or 8 channels that
  holds `settings.enabled_digital`; channels that are not enabled are masked)
- Captures: packed high-speed digital at 200 MHz
- Depth: 4,194,304 words × 16 / lanes logical samples (67 million for one lane)
- Validation: channels spanning both halves are rejected, and so is more than
  one lane on an image without `narrow_lanes` ("needs FPGA image generation 5")
- Live streams the ring through `stream_capture` (raw readback, numpy decode),
  gap-free up to `LIVE_NARROW_MAX_RATE_HZ` / lanes: 20, 10, 5 and 2.5 MHz for 1,
  2, 4 and 8 channels
- Readback: raw

## Retry / Recovery

- 2 capture attempts before propagating the error
- `_recover()`: calls `dev.reset()` followed by `dev.flush()`
- Each strategy can override `_pre_capture()` for mode-specific setup
- Base class catches `HardwareError` and `Exception`

## Factory Dispatch

In `ExistingHostAdapter`:

```python
def _strategy_for(self, settings: CaptureSettings) -> CaptureStrategy:
    mode = settings.mode
    if mode in ('digital',):
        return DigitalCaptureStrategy()
    elif mode == 'mixed':
        return MixedCaptureStrategy()
    elif mode in ('analog_fast', 'analog'):
        return AnalogCaptureStrategy()
    elif mode == 'analog_all':
        return AnalogAllCaptureStrategy()
    elif mode == 'digital_narrow':
        return NarrowDigitalCaptureStrategy()
    else:
        raise ValueError(f"Unknown capture mode: {mode}")
```

## Dependencies

| File | Purpose |
|---|---|
| `base.py` | `CaptureStrategy` ABC, `CaptureDevice` protocol |
| `digital.py` | Digital capture strategy |
| `mixed.py` | Mixed capture strategy |
| `analog.py` | Analog-fast capture strategy |
| `analog_all.py` | Maximum analog capture strategy |
| `narrow_digital.py` | Narrow packed digital capture strategy |
| `__init__.py` | Re-exports all strategy classes |

## Testing

Covered by `test_existing_host_adapter.py` (19 tests) which exercises each strategy through a mock `CaptureDevice`.
