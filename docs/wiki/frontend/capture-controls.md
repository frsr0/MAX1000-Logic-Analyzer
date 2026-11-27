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
| Digital (16ch) | single, live | 200 MHz / 1.25 MHz live | Full 16-channel; Live is a gap-free ring stream |
| Mixed (16+analog) | single, live | 49.7 kframes/s | 16 digital + two physical ADC lanes (`a1`/`a2`: AIN3/AIN1); ADC-paced; Live is a gap-free ring stream |
| Digital Narrow | live only | 200.4 MHz / 20 MHz live | One line, up to 16× SDRAM logical depth; Live is a gap-free ring stream |
| Analog Fast | single, live | 99.4 kS/s | `AIN3`, one ADC lane; ADC-paced; Live is a gap-free ring stream |
| Maximum Analog | single, live | 24 kS/s/lane | Four physical lanes: `AIN3`, `AIN1`, `AIN4`, `AIN6`; Live repeats finite captures and is labelled as gapped |

## Rate Options

| Mode | Available Rates |
|---|---|
| Digital | 10k–200 MHz (14 steps) |
| Live Rolling | 10k–1.25 MHz (filtered; the backend rejects a Live start above it) |
| Live Narrow | up to 20 MHz (the backend rejects a Live start above it) |
| Mixed | 49.7 kHz only |
| Analog Fast | 99.4 kHz only |
| Maximum Analog | 24 kHz only |

## Depth Options

| Mode | Depths |
|---|---|
| Digital | 1024, 10K, 50K, 100K, 250K, 500K, 1M, 2M, 4,194,304 |
| Analog Fast/Mixed | 1024, 10K, 50K, 100K, 250K |
| Maximum Analog | 1024, 10K, 50K, 100K |

## Live Rolling Window

100 µs, 500 µs, 1 ms, 5 ms, 10 ms, 50 ms, 100 ms, 500 ms, 1 s,
and 5 s, filtered when the resulting sample count exceeds the selected mode's
logical depth.

## Compression

Digital modes: raw, direct `rle`, or packed-delta-plus-RLE `delta_rle`.
`delta` remains a spelling for `delta_rle`. Mixed/analog: raw only. Live
readback is always uncompressed, whatever is selected, because RLE throughput
depends on the signal.

## State

Connected to `useApp().captureSettings` with `setCaptureSettings()` partial updates.

## Playwright captures

![Capture modes and compression](../../../frontend/test-results/screenshots/capture-controls.png)

![Live ring capture](../../../frontend/test-results/screenshots/capture-live-1-25mhz-lossless.png)

![Analog-fast mode](../../../frontend/test-results/screenshots/capture-analog-fast.png)

![Trigger builder](../../../frontend/test-results/screenshots/trigger-builder.png)

![Channel layout](../../../frontend/test-results/screenshots/channel-layout.png)

![Raw sample inspector](../../../frontend/test-results/screenshots/raw-inspector.png)
