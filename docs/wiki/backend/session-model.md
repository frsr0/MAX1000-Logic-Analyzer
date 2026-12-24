# Session Model

**File:** `backend/app/capture/session.py`

Every capture, import, and generated loopback is represented by a Pydantic
`Session`. Metadata and analysis state are JSON; large waveform arrays are
stored separately in `waveform.npz`.

## Session

```python
class Session(BaseModel):
    id: str                    # ses_<10 hex chars>
    name: str
    created_at: float
    modified_at: float
    app_version: str
    app_commit: str            # commit of the app that made it
    device: DeviceMetadata
    settings: CaptureSettings
    sample_rate: float
    divider: int | None
    sample_clk_hz: float
    num_samples: int
    trigger_sample: int | None
    channels: list[ChannelInfo]
    decoders: list[DecoderInstance]
    measurements: list[MeasurementInstance]
    markers: list[Marker]
    notes: str
    tags: list[str]
    exports: list[ExportRecord]
    diagnostics: list[dict]
    generator: dict | None
```

## Which build made a session

A new session records the app that made it: `app_version` and `app_commit`,
the full commit the backend was built from with `-dirty` when tracked files
had uncommitted changes (`backend/app/build_info.py`). `Session.__init__`
fills both in unless the caller passes them. Pydantic also runs `__init__`
when it loads a saved session, so the session store and the JSON importer
load inside `loading_saved_sessions()`: a session keeps what it was saved with,
and one saved before the field existed reads `""`. The Capture page's Loaded
session panel shows it as "Recorded by v3.0.0 · 2a6b5a0".

The commit comes from `build_info.json` in a desktop bundle, written by
`backend/ols_backend.spec` at build time with the build time, or from `git`
when the backend runs from a checkout; with neither it is `""`. The backend
also reports its own build in `/api/status` (`app_commit`, and `app_build`
with `commit`, `dirty`, `built_at` and `source`), in MCP `debugger_status`,
in the debug bundle's `environment.json` and in the startup banner, and the
status bar shows it next to the version.

`summary()` returns the bounded list-page representation, including duration,
channel/decoder/marker counts, notes preview, device name, and mock flag.

## Capture settings

```python
class CaptureSettings(BaseModel):
    sample_rate: float = 1_000_000.0
    num_samples: int = 10_000
    mode: Literal[
        "single", "continuous", "rolling", "triggered", "digital_narrow",
        "digital_narrow_single", "analog", "mixed", "analog_fast", "analog_all",
        "analog_continuous", "analog_all_continuous", "mixed_continuous",
    ] = "single"
    analog_enabled: bool = False
    analog_channel: int = 1   # input of one-channel analog, 1-4
    enabled_digital: list[int] = list(range(16))
    trigger: TriggerConfig
    auto_rearm: bool = False
    repeat_count: int = 1
    auto_save: bool = False
    readback_compression: Literal["raw", "delta_rle", "delta", "rle"] = "rle"
    fast_live: bool = False   # 16-channel Live up to 5 MHz over RLE readback
    packed_mode: bool = False
    mock_scenario: str | None = None
```

The source/acquisition selector in the frontend maps its simpler choices onto
these wire-facing modes. In particular, maximum-analog and mixed live capture
use `analog_all_continuous` and `mixed_continuous`.

## Channels

`ChannelInfo` supports digital, analog, derived, decoder, and bus rows. It
stores display state, analog calibration and threshold fields, bus members,
derived-channel provenance, and physical board mapping (`board_label`,
`fpga_pin`, `header`, `pin_index`, `adc_channel`, `physical_available`).

Default digital IDs are `d0`-`d15`. Analog IDs follow their actual ADC mux
channel (`a1`, `a2`, and so on), so IDs are not guaranteed to be dense.
Derived and bus IDs are allocated by their services.

## Trigger configuration

`TriggerConfig` covers edge/level, pattern/bus, pulse/timeout/sequence,
protocol byte/address/NACK, glitch, decoder-error, and generic FPGA pattern
triggers. It carries channel references, value/mask, baud/clock framing,
qualification windows, occurrence, holdoff/rearm, pre-trigger samples,
position, and the resolved execution class (`hardware`, `post_capture`, or
`unavailable`). See [Triggers](triggers.md).

## Analysis records

| Model | Important fields |
|---|---|
| `DecoderInstance` | Registry `decoder_id`, channel-role map, settings, region, status, event/warning counts, quality score |
| `MeasurementInstance` | Measurement type, channels, scope/region, settings, result/error |
| `Marker` | Sample, label/note, kind, optional channel/color |
| `ExportRecord` | Format, filename, timestamp, request options |

Decoder events are stored in per-instance files rather than embedded in
`session.json`, keeping the session response bounded.

## Device provenance

`DeviceMetadata` records the driver, device/connection/port, firmware and
protocol versions, system/sample clocks, mock flag, and extensible metadata.
Generator-assisted captures additionally store generator provenance on the
session.

## Storage and mutation rules

- `session.json` is the mutable metadata/analysis record.
- `waveform.npz` is the captured raw data and is not changed by decoders,
  filters, measurements, or exports.
- Live chunk appends use uncompressed NumPy persistence to avoid blocking the
  rolling capture cadence.
- `touch()` updates `modified_at` before saving metadata changes.
- Session duplication assigns a new ID while preserving waveform and analysis
  artifacts.

See [Session Stores](session-stores.md) for filesystem layout and lifecycle.
