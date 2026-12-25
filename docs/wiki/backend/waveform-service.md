# Waveform Service

**Files:** `capture/sample_format.py`, `lod.py`, `downsample.py`,
`waveform_store.py`, and `chunk_store.py`

The waveform layer keeps captured data in a canonical immutable representation
and serves resolution-adaptive binary windows to the canvas renderer.

## Canonical arrays

```python
@dataclass
class WaveformData:
    sample_rate: float
    digital: np.ndarray | None          # uint16; bit n is digital channel n
    analog: dict[str, np.ndarray]       # float32 volts
    derived_digital: dict[str, np.ndarray]  # uint8 0/1, separate from raw data
```

`adc_to_volts` maps 12-bit codes with `code * 3.3 / 4095`. Digital wire words
are collapsed to their low 16-bit payload before entering `WaveformData`.

## MSAW binary format

```text
bytes 0..3      "MSAW"
bytes 4..7      little-endian uint32 padded-header length
bytes 8..       UTF-8 JSON header, padded to four bytes
remaining       four-byte-aligned typed arrays in header order
```

The header includes session/window metadata and array descriptors such as:

```json
{
  "mode": "raw",
  "samples_per_bin": 1,
  "arrays": [
    {"name": "digital", "dtype": "u2", "count": 4096},
    {"name": "analog:a1", "dtype": "f4", "count": 4096}
  ]
}
```

Supported dtypes are `u1`, `u2`, `u4`, and `f4`. The frontend creates
zero-copy TypedArray views over the transferred response buffer.

## Resolution selection

`window_payload` clamps the request and then:

1. returns raw packed digital, analog, and derived arrays when the requested
   window fits the point budget;
2. otherwise selects an aligned precomputed LOD level when available;
3. falls back to NumPy downsampling while a new LOD pyramid is unavailable.

Digital LOD stores per-bin AND/OR masks and per-channel edge counts. Analog LOD
stores min/max envelopes. Derived digital channels have their own AND/OR masks.
`overview_payload` creates whole-session minimap masks and combined activity
density.

## Analog math channels

`POST /api/sessions/{id}/derived-channels` with
`{"source": A, "derive": {"kind": "subtract" | "add", "source2": B, "gain": 1,
"units": "V"}, "name": optional}` stores `(A - B) * gain` or `(A + B) * gain`
as a new analog channel (computed in float64, stored as float32). The panel's
**Math** form does the same.

![AIN3 - AIN1 on a four-input board capture](../../../frontend/test-results/screenshots/analog-math-channel.png)

- A and B are two different analog channels of the same length; either may be
  derived itself. `gain` is finite and not zero; `units` is 1 to 8 characters
  without brackets. Anything else is a 400 and changes nothing.
- The inputs' stored volts are used: a channel's `cal_gain`, `cal_offset` and
  `probe_attenuation` are not applied first.
- The channel's threshold is 0 for a difference and `(tA + tB) * gain` for a
  sum; edges, decoders and triggers read it as bits at that level. Its default
  scale fits its data.
- With channel carry-over on, the next single capture computes it, like every
  derived channel, again from the new data if its inputs exist there; otherwise
  it is left out ([carry-over](../frontend/capture-controls.md#channel-setup-carries-over)).
  Live windows get none. One added while Live is running is not updated by
  later windows.
- CSV keeps its name and units, not that it was derived; JSON export keeps
  both. VCD has no analog channels.

**The inputs are not sampled at the same instant.** The MAX10 has one ADC and
converts the requested inputs one after another
([ADC controller](../hdl/adc-controller.md)), but samples of one sweep are
stored at the same time. At 992,080 conversions per second (image generation 7
and later) one conversion is about 1.008 µs, so B is read that long after A in
mixed and two-channel captures, and in four-channel capture AIN1, AIN4 and AIN6
are read about 1, 2 and 3 µs after AIN3. A difference of fast-moving signals
includes what they changed in that time.

## Endpoints

| Endpoint | Result |
|---|---|
| `/api/sessions/{id}/waveform` | Adaptive MSAW viewport |
| `/api/sessions/{id}/overview` | MSAW minimap overview |
| `/api/sessions/{id}/raw` | Small JSON/raw inspector window |
| `/api/sessions/{id}/edges` | Bounded transition indices |
| `/api/sessions/{id}/value-at` | Values at one sample |

Spectrum, spectrogram, correlation, envelope, threshold sweep, event
correlation, eye diagram, timing suspects, and sanity checks are adjacent
analysis endpoints described in [API Layer](api-layer.md).

### Eye diagram

`GET /api/sessions/{id}/eye?channel=&baud=` folds one channel into unit
intervals. Optional parameters (all clamped, echoed back in the response):

| Param | Default | Range | Applies to |
| --- | --- | --- | --- |
| `ui_width` | 2 | 1..4 | both |
| `bins_x` / `bins_y` | 160 / 64 | 16..512 / 8..128 | both |
| `max_traces` | 10000 | 1..50000 | both |
| `edge` | `both` | `both`, `rising`, `falling` (400 otherwise) | both |
| `subtract`, `threshold` | none, auto | analog channel, volts | analog |
| `hysteresis_pct` | 10 | 0..45 | analog |
| `holdoff_ui` | 0.5 | 0..`ui_width` | analog |

NaN or infinite numbers fall back to the default. Every trace window is
aligned so the bit centre (0.5 UI after the triggering edge) is the window's
centre column for any `ui_width`: the window starts `ui_width/2 - 0.5` UI
before the edge. The x axis therefore runs from `-ui_width/2` to
`+ui_width/2` UI around the bit centre.

- Digital or derived channel: bits are folded on a fixed grid from the first
  rising edge (`kind: "digital"`, edge timing only). `edge=falling` anchors the
  grid on the first falling edge instead (`both` behaves as `rising`);
  `hysteresis_pct` and `holdoff_ui` are ignored. Response adds `ui_width`,
  `bins_x`, `bins_y`, `max_traces`.
- Analog channel (`kind: "analog"`): the voltage is folded. `subtract` names a
  second analog channel subtracted sample by sample (differential, e.g.
  RS-485 A-B; 404 if unknown, 400 if not analog or the same channel).
  `threshold` is the crossing level, by default the midpoint of the 1st to 99th
  percentile range. One trace is triggered by every crossing in the `edge`
  direction(s), skipping crossings closer than `holdoff_ui` to the last used,
  so async serial re-synchronises on each start bit. Crossings use hysteresis
  of `hysteresis_pct` percent of that range each side of the threshold, so a
  line that idles on the threshold (RS-485 A-B with the driver off rests at
  0 V) does not trigger on noise; 0 gives plain crossings (a sample exactly on
  the level counts as neither side). Up to `max_traces` traces are linearly
  interpolated onto the grid, each point joined to the previous one by a
  vertical run so fast edges are drawn; the y axis spans `v_min` to `v_max`.
- Analog responses add `subtract`, `v_min`, `v_max`, `threshold`,
  `hysteresis_pct`, `edge`, `holdoff_ui`, `eye_height_v` (empty rows around the
  threshold in the centre column) and `eye_width_ui` (hit-free columns around
  the centre along the threshold rows). Both metrics are `null` when the eye
  is closed.

### Persistence display

`GET /api/sessions/{id}/persistence?channel=` overlays every pass of a channel,
each aligned on an edge of a trigger channel, and returns how many passes cross
each cell of a `bins_y` x `bins_x` grid (row 0 is the top).

| Param | Default | Meaning |
| --- | --- | --- |
| `trigger`, `edge` | `channel`, `rising` | what aligns the passes (`rising` or `falling`) |
| `before`, `after` | 0.25 and 1.75 trigger periods | window in seconds around the edge; both or neither |
| `bins_x`, `bins_y` | 400, 128 | 16..1024, 8..256 (a digital channel always has 32 rows) |
| `level`, `hysteresis` | channel threshold, 5% of range | analog trigger, in the channel's units |
| `holdoff` | 0 | seconds after a used edge in which further edges are ignored |
| `v_min`, `v_max` | the data plus 5% | fixed analog scale; both or neither |
| `start`, `end` | whole capture | sample range, end exclusive |
| `since` | none | `next` of the previous answer, when following Live |
| `max_passes` | 2000 | 1..10000; the newest are kept, the rest counted in `skipped` |

Bad values are a 400, an unknown channel a 404. The window is at least one
sample and at most 8 Mi samples.

**Alignment.** An analog trigger arms `hysteresis` below the level, fires
`hysteresis` above it (the reverse for falling) and places time 0 on the
interpolated crossing of the level. A digital edge is at the first sample with
the new value.

**Drawing.** A column covers the signal from one column edge to the next: the
linearly interpolated values at both edges (held values for a digital channel)
and every sample in between. A pass marks all rows from the lowest to the
highest of these, so edges are solid lines and a one-sample glitch shows, with
many samples per column or less than one.

**Following Live.** Only whole windows are counted. `next` is an absolute
stream position (window `origin` + sample); passed back as `since`, with the
answer's `armed` and the same `before`, `after`, `v_min`, `v_max` and
`hysteresis`, each pass is counted exactly once although rolling windows
overlap, and an unfinished one is counted later.

An analog edge is only confirmed once the signal is `hysteresis` past the
level, which on a slow signal can be long after the crossing. `next` therefore
stays at a crossing that is not confirmed yet, and `armed` says that the trigger
was waiting for an edge there, so it is still found after the samples that armed
it have left the window. If the crossing itself leaves the window first, that is
a `gap` (also when the signal then never confirms it).

`gap` means the window moved past positions that were never looked at,
`restarted` that `since` is beyond the stream, `tracked: false` (with
`next: null`) that the capture has no stream position (read back from disk), so
an answer replaces the previous one. `too_short` means the window does not fit
in the capture or the Live window.

**Lost samples.** The waveform does not record where a stream lost samples
(only the capture health counts them), so a pass across such a splice is drawn
as if it were continuous. `stream_gaps` gives that count for the session the
last capture made, else null.

Also returned: `kind`, `units`, `period_s`, `triggers` (edges found),
`passes`, `clipped_low` / `clipped_high` (pass columns outside the scale) and
`data_min` / `data_max`.

## Live behavior

Every live chunk invalidates LOD state and publishes `waveform_ready`. The
frontend allows one viewport fetch in flight, coalesces later chunk requests,
and throttles overview updates. This prevents repeated invalidation from
cancelling every response before it reaches the canvas.

See [Session Storage](session-stores.md),
[Frontend Workers](../frontend/workers.md), and
[Waveform Viewer](../frontend/waveform-viewer.md).
