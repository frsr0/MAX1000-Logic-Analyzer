# Capture Controls

**File:** `frontend/src/panels/CaptureControls.tsx`

## Purpose

Primary capture configuration panel: source, acquisition mode, sample rate, depth, compression.

## Mode Architecture

```typescript
type CaptureSource = 'digital' | 'mixed' | 'digital_narrow' | 'analog_fast' | 'analog_all';
type Acquisition = 'single' | 'live';
```

## Source Options

| Source | Modes | Max Rate | Notes |
|---|---|---|---|
| Digital (16ch) | single, live | 200 MHz / 1.5 MHz live | Full 16-channel; Live is a gap-free ring stream |
| Mixed (16+analog) | single, live | 496.04 kframes/s (49.7 before generation 7), Live too | 16 digital + two physical ADC lanes (`a1`/`a2`: AIN3/AIN1); ADC-paced; Live is a gap-free ring stream |
| Digital Narrow (tile "High-speed few channels", detail "1, 2, 4 or 8 adjacent lines packed for faster gap-free live capture and longer single captures") | single, live | 200 MHz / 24, 12, 6, 3 MHz live for 1, 2, 4, 8 channels | 1, 2, 4 or 8 adjacent channels, up to 16× / lanes the SDRAM logical depth; Live is a gap-free ring stream |
| Analog Fast | single, live | 992.08 kS/s (99.4 before generation 7) | One ADC lane, on the input picked in "Analog input" (`a1`..`a4`: `AIN3`, `AIN1`, `AIN4`, `AIN6`; default `AIN3`); ADC-paced; Live is a gap-free ring stream |
| Analog - two channels | single, live | 496.04 kS/s per channel (generation 8) | Tile shown only on images reporting `packed_pair` (or when already selected); two selects, "First analog input" and "Second analog input" (picking the other slot's input swaps them); Live coverage note says "per channel" |
| Maximum Analog | single, live | 248.02 kS/s/lane (24.85 before generation 7) | Four physical lanes: `AIN3`, `AIN1`, `AIN4`, `AIN6`; on a generation-6 image (`packed_analog_stream`) the panel says "Live keeps every ADC frame at the measured frame rate (the lane rate: 248.02 kHz on generation 7, 24.85 kHz before)" and the summary "Live view streams all four lanes without gaps."; older images repeat finite captures and keep the "Live view has gaps" warning |

## Rate Options

| Mode | Available Rates |
|---|---|
| Digital | 10k–200 MHz (14 steps) |
| Live Rolling | 10k–1.5 MHz (filtered; the backend rejects a Live start above it) |
| Fast Live (ticked) | adds 2, 2.5, 3, 4 and 5 MHz to Live Rolling; 4 MHz is offered only here |
| Single Narrow | the same as Digital |
| Live Narrow | only the gap-free rates for the chosen group: up to 24 MHz (1 channel), 12 MHz (2), 6 MHz (4) or 3 MHz (8); 1.5, 3, 6, 12 and 24 MHz are offered only in Live; the backend rejects a Live start above it |
| Mixed | `fast_adc` image (generation 7): 49.604, 124.01, 248.02, 496.04 kHz; older images 49.7 kHz only |
| Analog Fast | `fast_adc` image: 99.208, 248.02, 496.04, 992.08 kHz (fastest is the default); older images 99.4 kHz only |
| Analog - two channels | `packed_pair` image (generation 8): 496.04 kHz per channel only |
| Maximum Analog | `fast_adc` image: 248.02 kHz per lane only; older images 24.85 kHz only (24 kHz before 2026-11-27) |

The lower analog rates are exactly the full rate / K, made by the FPGA's frame decimation (`REG_FLAGS` bits 31:24); the backend stamps the capture with that rate.

## Packed channels

For the narrow source, a "Packed channels" select lists every aligned group:
16 single channels, 8 pairs, 4 quads and 2 octets, with optgroup labels such as
"4 channels, live up to 6 MHz" (Single: "4 channels, up to 16,777,216 samples").
Live rate options are only the gap-free ones for
the chosen group. Switching groups keeps the rate (and a Single depth) when it
still fits, else takes the group maximum. Switching between Single and Live keeps
the group; a rate the new side does not offer becomes its maximum, and a Live
window becomes the next listed depth. "Use packed rolling transfer" is disabled
for a Single narrow capture. A selection that fits no group falls back to D0. The Live notice reads "Live keeps every
sample: 16 channels up to 1.5 MHz; 8, 4, 2 or 1 packed channels up to 3, 6, 12
or 24 MHz." The device page shows the "Narrow 2/4/8 channels" image feature when
the image reports it.

## Depth Options

| Mode | Depths |
|---|---|
| Digital | 1024, 10K, 50K, 100K, 250K, 500K, 1M, 2M, 4,194,304 |
| Single Narrow | Digital's, then 8,388,608 / 16,777,216 / 33,554,432 / 67,108,864 as far as 4,194,304 x 16 / lanes allows |
| Analog Fast/Mixed | 1024, 10K, 50K, 100K, 250K |
| Two-channel and Maximum Analog | 1024, 10K, 50K, 100K, 250K |

One packed analog capture ends after about 21 ms. The backend completes a longer
untriggered one from the ring stream; when it cannot (a trigger, digital pins with
two channels, an older image), a warning finding under the settings gives the
limit.

## Live Rolling Window

100 µs, 500 µs, 1 ms, 5 ms, 10 ms, 50 ms, 100 ms, 500 ms, 1 s,
and 5 s, filtered when the resulting sample count exceeds the selected mode's
logical depth.

## Compression

Digital modes: raw, direct `rle`, or packed-delta-plus-RLE `delta_rle`.
`delta` remains a spelling for `delta_rle`. Mixed/analog: raw only. Live
readback is uncompressed, whatever is selected, because RLE throughput
depends on the signal.

"Fast Live (up to 5 MHz)" (`fast_live`, 16-channel Live only, off by default)
reads back RLE above 1.5 MHz. Ticking it starts at 5 MHz. When the signals
are too busy to compress, sampling slows to 1.25 to 1.5 MHz without a gap, and a
warning says so. Unticking it,
choosing a source or acquisition, or turning on packed transfer goes back to the
Live that keeps every sample.

The live browser suite's compression sweep captures the same waveform raw and
with `delta_rle` at 1 MHz and 10 MHz and records each stage's timing in
[compression-sweep-results.md](../../../frontend/test-results/screenshots/compression-sweep-results.md)
(2026-11-28, generation 9: `delta_rle` read back in about 25 ms where raw took
about 35 ms). The sessions it made are shown here:

| Rate | Raw | Delta + RLE |
|---|---|---|
| 1 MHz | [PNG](../../../frontend/test-results/screenshots/compression-sweep-1000000-raw.png) | [PNG](../../../frontend/test-results/screenshots/compression-sweep-1000000-delta_rle.png) |
| 10 MHz | [PNG](../../../frontend/test-results/screenshots/compression-sweep-10000000-raw.png) | [PNG](../../../frontend/test-results/screenshots/compression-sweep-10000000-delta_rle.png) |

## Decoders carry over

**Keep decoders for the next capture** (More options, on by default, remembered in `msa_keep_decoders`) sends `copy_decoders_from` with the open session's id when it has decoders. The backend re-creates them on the new session (new ids, no region, counts reset) and runs them; a decoder is skipped, with a warning in the session diagnostics, when a channel it maps is missing, and a stacked decoder only follows its upstream decoder. Single captures only, including repeats and background runs; Live keeps its own decoders. Space and the command palette's "Start or stop capture" follow the same setting as the Capture button (`state/carryOver.ts`). The MCP `capture` tool takes the same `copy_decoders_from`.


## Channel setup carries over

**Keep channel names and colours for the next capture** (More options, on by default, remembered in `msa_keep_channels`) sends `copy_channels_from` with the open session's id. Unlike decoders it applies to every mode, Live included (the rolling session is set up when it is first created). For each channel id in both sessions the backend copies the name, colour, hidden state (a line the source hid stays hidden; a line the new capture does not take stays off) and, for analog, units, volts/div, offset, probe attenuation, calibration and threshold. A single capture computes every derived channel (digital and analog filters, analog thresholds, math) again from its own data, with the same id, name, colour, hidden state and analog display settings. One whose inputs are not recorded is left out, and one that fails to compute is left out with a warning in the session diagnostics. Live windows list no derived channel. Bus channels are then re-created when all their members exist in the new session. Channel order is the order of `session.channels`; a reordered source is followed within the slots the carried channels occupy, and a default order is left alone. This runs before decoders are carried over, so they see the copied names. The footer adds "· keeps channel names" only when the open session has a renamed, recoloured or hidden channel or a bus. Space and the command palette use the same decision (`state/carryOver.ts`); the MCP `capture` tool takes `copy_channels_from`.

### Saved channel layouts

The Inputs tab's "Saved layouts" section stores the open session's channel names, colours, visibility and buses in `localStorage` (`msa_channel_layouts`) under the typed name (default "default"); saving over an existing name just toasts "Layout '<name>' updated". Once any layout exists an "Apply layout" select lists them by name and applies the chosen one at once; "Delete layout <name>" removes the selected one. Applying skips channels the open session lacks and re-creates a saved bus only when all its members exist and an identical bus is not already there. Filtered (derived) channels and channel order are not part of a layout. Layouts saved before buses were included still load.

## State

Connected to `useApp().captureSettings` with `setCaptureSettings()` partial updates.

## Playwright captures

![Capture modes and compression](../../../frontend/test-results/screenshots/capture-controls.png)

![Live ring capture](../../../frontend/test-results/screenshots/capture-live-1-25mhz-lossless.png)

![Analog-fast mode](../../../frontend/test-results/screenshots/capture-analog-fast.png)

![Trigger builder](../../../frontend/test-results/screenshots/trigger-builder.png)

![Channel layout](../../../frontend/test-results/screenshots/channel-layout.png)

![Raw sample inspector](../../../frontend/test-results/screenshots/raw-inspector.png)

![Capture controls on the live board: source tiles, timing, rate and depth](../../../frontend/test-results/screenshots/live-capture-controls.png)

![Two-channel analog session (AIN3 and AIN1 at 496.04 kS/s each; both float on the bench)](../../../frontend/test-results/screenshots/live-analog-pair-waveform.png)

![High-speed few channels with a packed group of four (D0-D3)](../../../frontend/test-results/screenshots/capture-packed-4-channels.png)

![Readback compression set to Delta + RLE under Advanced transfer options](../../../frontend/test-results/screenshots/capture-compression-delta-rle.png)

![Pre-trigger at 25%: the hint shows the pre- and post-trigger sample split](../../../frontend/test-results/screenshots/hardware-pretrigger-controls.png)

*Since 2026-12-13 the trigger-position slider is hidden on the board: the
flashed `FAST_SPEED` image keeps no samples from before the trigger, so a
hardware trigger is marked at sample 0 and a stored pre-trigger setting gets a
warning. The screenshot above predates that change; the slider still shows on
the mock device.*

![A capture queued with Run in background, finished as a real MAX1000 session](../../../frontend/test-results/screenshots/hardware-capture-job.png)

![Capture queue: a submitted job polled to its resulting session](../../../frontend/test-results/screenshots/capture-job-queue.png)

![High-speed few channels, Single: one line at 200 MHz](../../../frontend/test-results/screenshots/packed-single.png)

![Analog — one channel with the input menu on AIN4](../../../frontend/test-results/screenshots/analog-input-picker.png)
