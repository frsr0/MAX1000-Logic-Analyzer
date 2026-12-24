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
        +modes = {"digital_narrow", "digital_narrow_single"}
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
  readback, up to 1.5 MHz; RLE up to 5 MHz with `fast_live`,
  slowed to 1.25 to 1.5 MHz for signals too busy to compress) rather than
  repeating finite captures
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
  the full 496 kHz scan is 1.488 M words/s, just inside the link budget (1.5 M)
- Readback: raw (no compression on analog frames)

### `AnalogCaptureStrategy` (analog.py)

- Configures: `MODE_ANALOG_FAST`, one ADC lane
- Input: `settings.analog_channel` 1-4 (AIN3, AIN1, AIN4, AIN6; default 1),
  written to `REG_FLAGS` bits 12:8. The result is keyed `a<n>`, and the retry
  after a failed attempt selects the same input. The other modes write
  `REG_FLAGS` without this select, so it does not carry over to them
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
  4,194,304 SDRAM words. The budget runs out at the sample clock, so one finite
  capture ends after about 21 ms (`finite_limit`, samples per lane; about 5,200
  here and 10,300 for the pair on generation 8). A complete capture is about 25
  samples short per lane, because the ADC starts late inside the window
- Longer single captures do not use the strategy when they can stream: see
  "Long single analog captures" in `existing-host-adapter.md`
- Packed deltas wrap modulo 4096 on generation 8 (block width 0..12), so a step
  over 1023 codes between two samples of one lane decodes exactly; before that
  such a step decoded wrong until the next block's anchor (up to three samples)
- Readback: raw

### `AnalogPairCaptureStrategy` (analog_pair.py)

- A subclass of the four-channel strategy; modes `analog_pair` (single capture) and
  `analog_pair_continuous` (Live)
- Configures: the packed MSO mode with `REG_FLAGS` bit 7 (Packed_Pair), so the
  sweep converts lanes A, B, A, B; bits 9:8 name lane A and bits 11:10 lane B
  (lane i is ADC mux channel i+1: 0 = AIN3 `a1`, 1 = AIN1 `a2`, 2 = AIN4 `a3`,
  3 = AIN6 `a4`)
- Settings: `CaptureSettings.analog_pair` is `[int, int]`, two different analog
  channel numbers 1..4 (default `[1, 2]`)
- Captures: each input is converted every other ADC slot, evenly spaced, at half
  the ADC rate: 496,040 Hz per channel on generation 8 (`adc_rates.pair_rate_hz`).
  The host merges packed lanes 0+2 into A and 1+3 into B (driver
  `merge_pair_lanes`, `packed_pair_flags`)
- Live streams the packed ring with the digital packets dropped through
  `REG_FLAGS` bit 23, like four-channel Live
- Validation: `adc_rates` has `PACKED_PAIR_MIN_GENERATION = 8` and
  `packed_pair(dev)`; capabilities `image_features` has `packed_pair`; an older
  image gets "Two-channel analog needs FPGA image generation 8 or later"
- Readback: raw packed blocks; the decoder accepts block width up to 12

### `NarrowDigitalCaptureStrategy` (narrow_digital.py)

- Configures: `MODE_NARROW_DIGITAL`, channel select and lane count
  (`narrow_group`: the smallest aligned group of 1, 2, 4 or 8 channels that
  holds `settings.enabled_digital`; channels that are not enabled are masked)
- Captures: packed high-speed digital at 200 MHz
- Modes: `digital_narrow` (Live) and `digital_narrow_single` (one finite
  capture, never streamed). The single mode triggers like the 16-channel one: a
  register trigger starts the capture (`trigger_sample` 0, no pre-trigger),
  `NoTriggerError` when nothing fires, software triggers afterwards. The FPGA
  clears the packer on the run edge, so the first sample is bit 0 of word 0.
  Its timeout covers the capture's duration, and progress and truncation are
  counted in samples
- Depth: 4,194,304 words × 16 / lanes logical samples (67 million for one lane)
- Validation: channels spanning both halves are rejected, and so is more than
  one lane on an image without `narrow_lanes` ("needs FPGA image generation 5")
- Live streams the ring through `stream_capture` (raw readback, numpy decode),
  gap-free up to `LIVE_NARROW_MAX_RATE_HZ` / lanes: 24, 12, 6 and 3 MHz for 1,
  2, 4 and 8 channels
- Readback: Live raw; a finite capture uses `settings.readback_compression`
  (words come back losslessly; boundary repair, glitch filter and leading-zero
  trimming skip narrow data). `packed_mode` does not apply to the single mode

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
    elif mode in ('digital_narrow', 'digital_narrow_single'):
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
| `analog_pair.py` | Two-channel analog capture strategy (subclass of the four-channel strategy) |
| `narrow_digital.py` | Narrow packed digital capture strategy |
| `__init__.py` | Re-exports all strategy classes |

## Testing

Covered by `test_existing_host_adapter.py` (19 tests) which exercises each strategy through a mock `CaptureDevice`.
