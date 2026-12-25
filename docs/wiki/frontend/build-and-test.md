# Frontend Build and Test

**Files:** `frontend/package.json`, `vite.config.ts`, `vitest.config.ts`,
`playwright.config.ts`

## Toolchain

| Tool | Current range | Purpose |
|---|---:|---|
| React / React DOM | ^18.3.1 | UI |
| Zustand | ^4.5.4 | Application state |
| TypeScript | ^5.5.3 | Type checking |
| Vite | ^8.1.5 | Development and production build |
| Vitest / V8 coverage | ^4.1.11 | Unit and coverage tests |
| Playwright | ^1.61.1 | Browser E2E and hardware matrix |

## Commands

```powershell
cd frontend
npm ci
npm run dev
npm run typecheck
npm run build
npm run test:unit
$env:PLAYWRIGHT_USE_MOCK='1'
npm run test:e2e -- hardware.spec.ts
```

`npm run build` runs `tsc && vite build`. The Vite development server proxies
`/api` and `/ws` to the backend on port 8000; the production backend serves
the built SPA.

## Unit tests

The Vitest suite covers rendered UI interactions, exported store/API methods,
worker messages, canvas output, and browser/network boundaries. Representative
transport tests include:

| Test | Contract |
|---|---|
| `src/api/binary.test.ts` | MSAW framing, typed arrays, malformed/truncated payloads |
| `src/api/websocket.test.ts` | URL construction, subscriptions, reconnect/close behavior |
| `src/workers/waveformClient.test.ts` | Request IDs, concurrent responses, cancellation/termination behavior |
| `src/workers/accelerometerStream.worker.test.ts` | Binary/text live-stream selection, packet order, sequence-gap reset, reconnect, and UI ACK mailbox behavior |
| `src/workers/liveI2cDecoder.test.ts` | Incremental LIS3DH I²C frame decoding plus opt-in connected binary-packet validation |

Coverage uses V8 and now inventories **all** production `src/**/*.ts` and
`src/**/*.tsx` files, excluding only tests and test fixtures. The 100%
statement/branch/function/line thresholds are unchanged.

The initial full-source audit on 2026-09-04 found only 110/3,362 statements
(3.27%) and 43/2,512 branches (1.71%); the former 100% report measured only
three transport modules. The strict suite first closed on 2026-09-16 with
391 passing tests. On 2026-12-15 it has **752 passing tests** in 61 files plus
one explicitly skipped hardware test and literal 100% coverage:
6,498/6,498 statements, 4,940/4,940 branches, 1,805/1,805 functions, and
5,513/5,513 lines (`npm run test:unit`). Playwright and real-board passes remain complementary
evidence, not unmeasured coverage credit.

The accelerometer split is intentional. The worker decodes every ordered
waveform packet and preserves packet order; only the React state commit and
canvas paint are coalesced to the display cadence. The main-thread fallback
does not duplicate raw waveform decoding: it consumes the backend pose stream
when a module worker cannot start. A sequence gap resets the incremental I²C
decoder so a partial transaction cannot be completed with unrelated samples.

This tranche found and fixed stale asynchronous results crossing session or
page changes in waveform overviews, viewport payloads, decoder annotations,
markers, raw-window inspection, app session selection, background session
refresh, and eye-diagram analysis. Tests control response ordering at the
browser/network/worker boundaries; they do not mock the modules under test.

## Playwright modes

The suite always uses one worker because a physical MAX1000/FTDI connection is
exclusive.

| Environment | Behavior |
|---|---|
| `PLAYWRIGHT_USE_MOCK=1` | Starts Vite only; `mockApp.ts` intercepts API and WebSocket behavior |
| `PLAYWRIGHT_USE_MOCK=0` | Starts/reuses Vite and the real backend, then runs against hardware |
| unset | Specs may probe the backend and choose their supported path |
| `PLAYWRIGHT_HARDWARE_MATRIX=1` | Enables the strict 48-case physical matrix |
| `PLAYWRIGHT_FEATURE_TOUR=1` | Enables `feature-tour.spec.ts`: documentation screenshots of every theme, the Hardware lab apps, an MCP agent and the phone layout. It drives a GP8600 on PIO_01/PIO_02 (0–10 V range only, shunt out) and ends with the output at zero |
| `UPDATE_SCREENSHOTS=1` | Writes screenshots to the tracked `test-results/screenshots/` instead of `test-results/playwright/screenshots/` |
| `PLAYWRIGHT_AIN3_VOLTS` | The level held on AIN3 in volts (e.g. `2.57` with the GP8600 at 10 V through its divider). Set, every analog matrix case must read it on `a1`, mean within 0.15 V, so a trace from another input fails; unset, the input is not checked |
| `PLAYWRIGHT_JUMPER_TX_PIN` | Generator pool pin driving the matrix jumper (default `22`, also when empty; `none` on a bench with no jumper skips only the jumper observation). The Hardware Matrix workflow takes it from its `jumper_tx_pin` manual input, else the `PLAYWRIGHT_JUMPER_TX_PIN` repository variable (`jumper_rx_channel` / `PLAYWRIGHT_JUMPER_RX_CHANNEL` likewise) |
| `PLAYWRIGHT_JUMPER_RX_CHANNEL` | Capture channel 0-15 that must see that jumper (default `13`) |

```powershell
# Real board
$env:PLAYWRIGHT_USE_MOCK='0'
npm run test:e2e -- hardware.spec.ts

# Strict advertised-mode matrix
$env:PLAYWRIGHT_HARDWARE_MATRIX='1'
npm run test:e2e -- hardware-features.spec.ts

# Documentation screenshots (GP8600 wired as in docs/wiki/gp8600.md)
$env:PLAYWRIGHT_FEATURE_TOUR='1'
npm run test:e2e -- feature-tour.spec.ts
```

To refresh the README screenshots, run all three on the board with
`UPDATE_SCREENSHOTS=1`, in that order: matrix, live `hardware.spec.ts`, tour.

The matrix (48 cases on 2026-12-15) requires `status=passed`, a completed
waveform, and an effective-rate error below 2% for every advertised
combination. Its manifest is
`frontend/test-results/screenshots/hardware-validated-matrix.json`; after a run,
`python scripts/render_screenshot_matrix.py --image "<image description>"`
rewrites [Hardware Screenshot Matrix](../hardware-screenshot-matrix.md) from it.
Run the matrix before the live `hardware.spec.ts` gallery: the live waveform
screenshots open sessions the matrix created. The tour's theme pictures open
the LIS3DH session the live suite records.

## CI gates

`.github/workflows/test.yml` runs:

- host tests with 100% statement and branch coverage;
- backend tests with 100% statement and branch coverage;
- frontend typecheck/build and 100% statement, branch, function, and line
  coverage for all production TypeScript/TSX;
- Playwright mock E2E on Chromium;
- all 75 GHDL testbenches with no expected failures or exclusions.

`.github/workflows/hardware-matrix.yml` runs the two live Playwright suites on
a self-hosted runner labeled `max1000`. The workflow attempts a real connect
and fails when the board or native D2XX stack is unavailable. It runs only when
started by hand (Actions > Hardware Matrix > Run workflow): GitHub's own runners
have no board, and with no `max1000` runner registered the pull-request and
weekly triggers it used to have only queued until GitHub cancelled them. The CI
workflow (`test.yml`) runs on pushes to `master` and on pull requests, with no
schedule.

The focused live hardware checks are opt-in because they require an already
running backend and exclusive board ownership:

```powershell
$env:LIVE_HW_TEST='1'
.\node_modules\.bin\vitest.cmd run src/workers/liveI2cDecoder.test.ts --testTimeout=20000

$env:MAX1000_LIVE_BACKLOG_TEST='1'
cd ..
.\.venv\Scripts\python.exe -m pytest backend/app/tests/test_live_backlog_hardware.py -q -rs
```

The backend hardware watch distinguishes the FPGA source backlog from browser
transport health. It checks the direct transport mode, waveform sample count,
host/effective rates, source age, and zero/near-zero source backlog. The
frontend live test validates that a binary packet reaches the worker and
decodes to at least one LIS3DH point.

## Screenshot evidence

Durable screenshots live in `frontend/test-results/screenshots/`. Key files:

| Screenshot | Scope |
|---|---|
| `capture-controls.png` | Source/acquisition/rate/depth/compression controls |
| `capture-live-1-25mhz-lossless.png` | Live (gap-free) capture settings at the 1.5 MHz ceiling |
| `capture-start-failure-toast.png` / `capture-ws-error-toast.png` | Error handling |
| `generator-page-latest.png` | Capability-driven generator routes |
| `live-generator-session-waveform.png` | Attached-board UART waveform and decode |
| `live-accelerometer-session-waveform.png` | Attached LIS3DH waveform and decoded response |
| `live-analog-fast-waveform.png` | One-lane attached-board analog-fast capture |
| `live-maximum-analog-waveform.png` | Four-lane attached-board analog capture |
| `live-analog-pair-waveform.png` | Two-channel attached-board analog capture |
| `live-mixed-analog-waveform.png` | Attached-board digital and analog mixed frame |
| `bit-banger-preview-sweep.png` | Preset/script preview and sweep |
| `settings-control-denial.png` | Control-lock denial |
| `decoder-builder.png` | Decoder creation/run |
| `exports.png` | HTML, PDF, and PulseView-VCD downloads |
| `packed-single.png`, `analog-input-picker.png`, `analog-math-channel.png` | Single packed capture, one-channel input menu and math channel, on the board |
| `persistence-live.png`, `checks-panel.png`, `unusual-widths.png`, `event-sequence-trigger.png`, `waveform-replay.png`, `marker-edit.png`, `session-notes.png` | Capture tabs, marker editor and session notes, on the board |
| `timing-margin-sweep.png`, `modbus-request.png`, `swd-request-form.png`, `i2c-send-capture.png` | Generator page, on the board (SWD with no target) |
| `i2c-bus-tool.png`, `spi-bus-tool.png`, `accelerometer-registers.png` | Hardware lab apps, on the board (SPI with nothing connected) |
| `link-health.png`, `capture-pin-table.png` | Hardware page, on the board |
| `mcp4725-eeprom-simulated.png` | The DAC's power-up value, simulated device |
| `hardware-validated-matrix-*.png` | Real-board capture matrix |
| `hardware-matrix-*.png` | Setup panel at every advertised source, timing and rate |

The current matrix index is [Hardware Screenshot Matrix](../hardware-screenshot-matrix.md).
Decoder interaction details remain on [Decoder UI](decoder-ui.md).

Documentation screenshots use a 1440×1400 viewport; those of the December 2026
screens are 1440×1000 at twice the resolution, taken by hand on 2026-12-25 with
only D0 and D1 driven, so no spec refreshes them. The live gallery locates
the requested session by name, verifies the canvas accessibility label names
that session, and waits for `aria-busy="false"`. The matrix additionally
checks completion, channel shape, sample count, and effective-rate error for
every case. These assertions prevent a visible canvas from passing when it
still contains the preceding session.
