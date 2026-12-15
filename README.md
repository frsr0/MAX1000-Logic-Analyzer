# OLS Logic Analyzer for MAX1000

OLS is a mixed-signal logic analyzer, capture backend, and signal-generator
stack for the Arrow MAX1000 board built around the Intel MAX 10 10M08. The
current repository includes:

- FPGA RTL for 200 MHz digital capture with SDRAM-backed deep storage
- The Python host driver and hardware validation in [`host/`](host/)
- A FastAPI backend plus React frontend for browser-based capture and analysis
- Hardware validation, smoke tests, and regression tests for host, backend, and UI
- A wired MCP4725 DAC test and bounded analogue signal generator in the Hardware lab
- A MAX485 RS-485 module app in the Hardware lab: drives the module and scopes
  and decodes its A/B bus ([guide](docs/wiki/rs485-module.md))
- A MAX6675 thermocouple datalogger for up to four channels in the Hardware lab
- A GP8600 voltage and current DAC app in the Hardware lab: 0-5/10 V or
  0-20 mA over I²C, read back through a divider, with FPGA-timed looping
  patterns and a live waveform ([guide](docs/wiki/gp8600.md))
- An MCP server that reaches everything the app can do, including the
  buttons and fields that exist only in the window (see [WEBAPP.md](WEBAPP.md#ai--mcp-integration))

The board runs the generation-11 image (seed 4, flashed 2026-12-14); every
image's build and board results are in [docs/fpga-images.md](docs/fpga-images.md).
See [Rebuilding The FPGA Image](#rebuilding-the-fpga-image).

## Current Status

This repository is currently verified for:

- 16-channel digital capture to the full SDRAM depth at up to 100.2 MS/s
- 16-channel capture at the full 200.4 MHz sample clock keeps a contiguous
  prefix of about `15,000` samples and reports the overflow (the SDRAM write
  pump runs at 167 MHz and cannot sustain 200.4 M words/s)
- Deep SDRAM single-shot capture up to `4,194,304` 16-bit words
- Packed narrow digital capture at 200 MHz for 1, 2, 4 or 8 adjacent channels
- Continuous (live) capture that keeps storing every sample while the host
  reads, up to 100.2 MS/s on 16 channels and 200 MHz on 1, 2, 4 or 8 packed channels, with a
  dropped-sample counter the host can read. The USB link delivers about
  1.4 M 16-bit words/s to the host, so faster live streams are sampled, with
  the skipped stretches flagged. The web Live view is capped at 1.25 MHz
  (16 channels) and, for 1, 2, 4 or 8 packed channels, 20, 10, 5 or 2.5 MHz so
  it stays gap-free
- Mixed capture with 16 digital bits plus the reduced two-result ADC frame
- Analog-fast capture of 1 ADC lane at up to 992.08 kS/s (generation 7; 99.4 kS/s
  on older images); Live runs at the full rate
- Mixed analog capture at 496.04 kframes/s (Live up to 248.02 kHz)
- Maximum-analog capture of 4 physical analog inputs, at 248.02 kS/s per lane;
  four-channel Live streams the ring without gaps on image generation 6 and
  later (older images repeat short captures)
- Two-channel analog capture of any two of the four inputs at 496.04 kS/s per
  channel (generation 8), single or Live
- UART, RS-485, I2C, SPI, SWD transaction capture, and raw two-output Bit Banger generation
- Browser UI, backend API, MCP server, and the host driver with its hardware suite
- MCP4725 voltage checks and 0.25–2 Hz stepped waveforms with selectable I²C pins and analogue input
- GP8600 output set, swept and looped as a six-value pattern (0.1-396 Hz) that
  always finishes its pass before it stops (generation 11)

Generation 11 (2026-12-14) changed only the generator: a repeating pattern can
end at the end of its pass. On it the full hardware suite passed 429/429 (13
checks skipped for bench fixtures that were not fitted) and the codec suite
passed three times; the browser suites were not rerun. The fuller board
baseline below was recorded on generation 10.

Software gates (2026-12-15, commit `31c858e`):

- `backend/app/tests`: `1,438` passed, 1 opt-in hardware test skipped, at 100% statement/branch coverage
- Host unit tests: `1,405` passed with the 100% branch-coverage gate (fewer than before because the tkinter GUI and its tests were removed)
- `frontend`: `752` unit tests passed (1 skipped) at 100% statement/branch/function/line coverage
- Native GHDL regression: **84/84** `tb_*.vhd` benches, with zero XFAIL/XPASS/exclusions

Board baseline (2026-11-28, generation 10 image, seed 3; every image's results are in [docs/fpga-images.md](docs/fpga-images.md)):

- Connected-fixture hardware regression (`python -m app.hw_validation`, run from `host/`): **450/450 passed, 0 failed, 4 skipped** (the 4 skips are Test 12c's mixed-lane identity check on AIN3 and AIN1, which nothing drives on this bench; D1-D2 jumper fitted, run with `HW_VALIDATION_JUMPER_PRESENT=1`; without the variable a fitted jumper makes Test 15b fail, and on a bench without the jumper the jumper-dependent checks skip, where `--allow-skips` makes the run exit 0)
- Codec suite (`python -m app.hw_validation codec`): **46/46**, three consecutive runs
- Release gate: `hdl\proj\flash_and_verify.ps1` flashes the POF, checks the programmer checksum, then runs the cut-short probe, the codec suite three times and the full suite
- Native GHDL regression: **83/83 passed** (generation 11 later added `tb_bit_engine_finish`)
- Real-browser hardware validation: `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1`, `PLAYWRIGHT_JUMPER_TX_PIN=2` and `PLAYWRIGHT_JUMPER_RX_CHANNEL=1` 5/5 (matrix 48/48 cases); `hardware.spec.ts` 35/35 live

## What The Current Bitstream Actually Does

### Digital

- 16 digital inputs from a programmable pin pool
- 200.4 MHz sample clock in the validated FAST build
- 1024-word BRAM fast path for small captures
- 64 Mbit SDRAM deep capture path for large single-shot and bounded live workflows
- Narrow packed mode stores 16/L samples of L = 1, 2, 4 or 8 adjacent channels (an aligned group) in each 16-bit word; packed depth is 4,194,304 words x 16 / L samples

### Analog and Mixed

The current hardware exposes two analog capture profiles plus the mixed scan.

- `analog_fast`: 1 ADC lane, currently `ADC1 -> AIN3`
- `analog_all` / "Maximum analog": `ADC1,2,3,4 -> AIN3, AIN1, AIN4, AIN6`
- `analog_pair` / "Analog - two channels" (generation 8): any two different inputs of those four, at 496.04 kS/s each
- `mixed`: 16 digital bits plus physical ADC1/ADC2 results (`a1`/`a2`, AIN3/AIN1) in one time-correlated frame

On the generation-7 image the ADC converts back to back at 992,080
conversions/s. One-channel analog runs at 992.08 kS/s (the UI offers 99.208,
248.02, 496.04 and 992.08 kHz), mixed at 496.04 kframes/s (the full scan or a
lower rate) and four-channel analog at 248.02 kS/s per lane. Older images keep
99.4 kS/s, 49.7 kframes/s and 24.85 kS/s per lane. A lower rate keeps one ADC
frame in every K (`REG_FLAGS` bits 31:24), so it is exactly the full rate / K.
Live one-channel analog fits the USB link at the full rate; Live mixed is
limited to 248.02 kHz.

On the generation-8 image `REG_FLAGS` bit 7 (Packed_Pair) makes the packed sweep
convert two inputs, A, B, A, B, instead of four: each is converted every other
ADC slot at half the ADC rate, 496,040 S/s per channel, and the host merges the
packed lanes into the two channels. Bits 9:8 name input A and bits 11:10 input B
(lane i is ADC mux channel i+1: AIN3, AIN1, AIN4, AIN6). The same image fixed a
packed-path bug: the four-channel delta coding saturated at 11 bits, so a step of
more than 1023 codes between two samples of one lane decoded wrong for up to three
samples; deltas now wrap modulo 4096 and every step decodes exactly. Accuracy
checks (2026-11-28): a one-channel input reads the same at 992 and 99.2 kS/s, and a
full-scale edge settles within one sample. In any multi-channel sweep AIN4 reads
about 10 codes (about 0.25% of full scale) lower while AIN6 is high (analog
coupling between inputs); input bandwidth beyond these steps is not characterised.

On MAX1000, the current mixed wire format is the reduced two-result path. The
maximum-analog profile is the separate four-input physical scan over `AIN3`,
`AIN1`, `AIN4`, and `AIN6`.

### Readback Compression

Digital readback supports:

- `raw`
- `delta_rle` packed-delta-plus-RLE and direct `rle` in the host/UI surface

Reading back a 4,194,304-sample digital capture on the attached board
(2026-11-17, all results bit-exact against raw):

| Signal | `raw` | `rle` | `delta_rle` |
| --- | --- | --- | --- |
| Idle, 10 kHz or 100 kHz PWM at 100 MS/s | 3.6 s | 0.74-0.77 s | 2.0 s |
| 1 MHz square wave at 10 MS/s | 3.7 s | 1.9 s | 3.5 s |

Use `rle` for logic signals. `delta_rle` stores each 16-sample group as an
anchor plus 5-bit deltas, so it never gets below about 256 bytes per
512-sample block, and a change wider than ±15 between samples (any toggle on
CH4 or above) makes the block fall back; when a quarter of a batch falls back
the driver switches that session to `rle`. It only beats `rle` on numeric
buses that change in small steps, such as counters. The host sizes each
batched block's response slot from the responses it has seen (48 to 1100
bytes), which is what makes compressed readback faster than raw on both quiet
and busy signals.

Live `rle` streaming sends each window as one held-CS stream request of up to
16,384 samples on images that report a generation (older 10-byte-metadata
images keep 1,023). On the attached board a 10 kHz square wave keeps pace
with the source up to about 4.5 MS/s with 16,384-sample windows and about
2 MS/s with 4,096-sample windows, against 1 MS/s for raw; the accelerometer's
live trace keeps 1,023-sample windows. Below that ceiling the delivered rate
is the source rate and the decoded data is identical run to run. Above it the
reader runs at whatever pace USB timing on Windows allows (at 5.01 MS/s it
delivers 4.6-4.9 MS/s, varying run to run) and slowly falls behind: the
4M-sample ring hides that for tens of seconds before it overruns. Each window
costs about 0.7-0.9 ms of host and USB overhead (one round trip opens the
stream and returns its first 1 KB) plus the time the FPGA takes to read the
samples from SDRAM during continuous capture, which is what sets the ceiling.

Analog and mixed captures use raw readback.

## Clock and Memory Summary

The validated FAST build uses one PLL with these main domains:

| Output | Frequency | Purpose |
| --- | --- | --- |
| `c0 -> sys_clk` | 100.2 MHz | SPI packet protocol, generator, UI-facing control logic |
| `c1 -> fast_clk` | 200.4 MHz | Digital sample capture and packing |
| `c2 -> sdram_core_clk` | 167 MHz | SDRAM controller, write pump, readout |
| `c4 -> sdram_chip_clk` | 167 MHz, phase-shifted | Forwarded SDRAM device clock |

Main storage paths:

- `1,024`-word BRAM capture path
- `4,096`-word async FIFO between capture and SDRAM
- `4,194,304` 16-bit SDRAM words for deep capture / bounded ring workflows

## UI Screenshots

The capture screenshots below were regenerated on 2026-11-28 from the attached
MAX1000 running the generation-9 image (seed 5); they were not regenerated for
generation 10, whose changes do not alter the UI. They come from the hardware matrix
(`hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1`, 48/48 cases)
and the live `hardware.spec.ts` suite (35/35). The MCP4725 screenshot was
recorded separately on 2026-09-28. The browser tests require the named session
to be active and its waveform payload to finish loading before writing each
PNG. Every matrix case has its own screenshot in the
[hardware screenshot matrix](docs/wiki/hardware-screenshot-matrix.md). On this
bench only AIN4 (the MCP4725 DAC) and AIN6 (a jumper from D0) are wired; AIN3
and AIN1 float, so their traces are flat or drift.

### Device Overview

![Device page](frontend/test-results/screenshots/live-device-page.png)

### Mixed-Signal Capture

![Mixed-signal capture](frontend/test-results/screenshots/live-mixed-analog-waveform.png)

This capture is deliberately signal-dense so the digital transitions and ADC
waveform remain legible when the README image is shown at its normal size.

### Live Generator Loopback

![UART generator loopback and decode](frontend/test-results/screenshots/live-generator-session-waveform.png)

### On-board LIS3DH Capture

![LIS3DH I2C waveform and decoded WHO_AM_I response](frontend/test-results/screenshots/live-accelerometer-session-waveform.png)

### Generator Controls

![Generator controls](frontend/test-results/screenshots/generator-page-latest.png)

### Analog Fast Hardware Waveform (1 ADC lane)

![Analog fast hardware waveform](frontend/test-results/screenshots/live-analog-fast-waveform.png)

*One-channel analog on AIN3 (J1/5) at the full 992.08 kS/s ADC rate. AIN3 is
not wired on this bench, so the trace is the floating input (1.21-1.29 V), read
from the board, not synthetic data.*

### Maximum Analog Hardware Waveform (4 ADC lanes)

![Maximum analog hardware waveform](frontend/test-results/screenshots/live-maximum-analog-waveform.png)

*AIN3, AIN1, AIN4 and AIN6 captured together at 248.02 kS/s per lane. AIN4
carries the MCP4725 DAC output (about 1.6 V) and AIN6 follows the D0 jumper;
AIN3 and AIN1 float.*

### Two-Channel Analog (generation 8 and later)

![Two-channel analog hardware waveform](frontend/test-results/screenshots/live-analog-pair-waveform.png)

*Two inputs, each at 496.04 kS/s (half the ADC rate), here the default pair AIN3
and AIN1. Neither is wired on this bench, so both traces sit flat near 1.28 V;
pick AIN4 or AIN6 under Analog inputs to see a driven signal.*

### MAX485 RS-485 module in the Hardware lab

![A hardware RS-485 send: A and B, A − B with decoded bytes, and the transcript](docs/images/rs485/send-hardware.png)

*A 9600-baud send on the board, scoped on A and B (AIN4 and AIN3) and decoded.
The [RS-485 guide](docs/wiki/rs485-module.md) has the wiring and more
screenshots.*

### MCP4725 DAC in the MIL tab

![Wired MCP4725 24-step sine test](docs/evidence/mcp4725-fast-timing-clean/02-twentyfour-steps-0_25hz.png)

*On the verified, timing-clean seed-7 image, the wired DAC passed voltage, I²C
ACK, and host-timed rate checks at 24 steps per cycle and 0.25 Hz. The displayed
trace replays analogue levels measured before the timed run; it is not a
simultaneous fast analogue capture.*

The [MCP4725 wiki guide](docs/wiki/mcp4725.md) covers wiring, selectable
routes, test controls, and limits. The [timing-clean physical test record](docs/evidence/mcp4725-fast-timing-clean/README.md)
contains seven screenshots and raw browser results.


## Running It

### Browser App

Requirements: Python 3.10+, Node.js 22.22+ (or 24.15+), and, for real hardware, the FTDI
D2XX driver plus the Python `ftd2xx` package. From a fresh checkout:

```powershell
cd C:\path\to\MAX1000-Logic-Analyzer
python -m pip install -r backend\requirements.txt
cd frontend
npm install
npm run build
cd ..\backend
python run.py
```

Open the pairing link the backend prints at startup
(`http://127.0.0.1:8000/pair?token=...`): the backend answers only browsers and
scripts that carry its access token, created in `data/access_token` (see
"Access token" in [WEBAPP.md](WEBAPP.md); scripts send
`Authorization: Bearer <token>`). For frontend development with hot reload, leave
the backend running and use a second shell:

```powershell
cd frontend
npm run dev
```

The Vite server runs at `http://localhost:5173` and proxies API/WebSocket
traffic to the backend. For a no-hardware check, open **Device**, connect
**Mock MAX1000 Analyser**, then choose a demo on **Capture**.

The **Hardware lab** page is a launchpad of six apps (LIS3DH accelerometer,
MCP4725 DAC, GP8600 DAC, MAX6675 thermocouple logger, MAX485 RS-485 module,
machine-in-loop emulator). Click a
tile to open an app and **Apps** to return; clicking **Hardware lab** in the
sidebar while on the page also returns to the launchpad. Closed apps keep
running (a logger keeps logging) and the page reopens on the app you left.

To test an MCP4725, open **Hardware lab** > **MCP4725 DAC** after connecting the board. The wiring
measured on 2026-11-16 is SDA to FPGA pin H4 (D3, J1/12), SCL to FPGA pin J1
(D4, J1/13), VOUT to AIN4 (J1/6), plus 3.3 V and common ground. The card opens
with SDA D5 and SCL D4, an earlier reported route that never received an ACK,
so select SDA D3 along with the actual address and analogue input. The I²C
lines need pull-ups to 3.3 V. Run **Run three-point test** before **Run
waveform and save trace**. The [MCP4725 guide](docs/wiki/mcp4725.md) lists the
measured header layout. Mock mode exercises the controls and saves a
synthetic scope session; it does not verify external wiring.

The Hardware lab also has a MAX6675 thermocouple datalogger app. It reads up to four
converters at a set interval, shows live values, graphs them and exports CSV.
It saves the log to disk, resumes after a backend restart, reconnects the board
after a disconnect, and has per-channel offsets, high/low/fault alarms, notes
and a run length. The tested wiring is two sensors: SO, CS and SCK on PMOD 1-3,
and on D4, D3 and D2. A read takes 0.03 s (fast) or 0.32 s (slow); four sensors sweep in 0.42 s. The SPI clock is
selectable from 50 kHz to 2 MHz. See the [MAX6675 guide](docs/wiki/max6675.md).

The **GP8600 DAC** app drives a DFRobot GP8600 module on PMOD 1-2 (SDA PIO_01,
SCL PIO_02, address `0x58`) and reads its output on AIN3 **through a resistor
divider**: the output reaches 12 V, so never wire it straight to an analogue
input. It checks the module, sets or sweeps the output with read-back, loops a
six-value pattern from the FPGA's own buffer, and plots the output live. A
loop needs image generation 11, which lets the I²C write in progress finish
before the generator stops; a write cut off part way can leave the module
stuck at zero until it is power cycled. See the [GP8600 guide](docs/wiki/gp8600.md).

For the attached MAX1000, install the FTDI D2XX driver, connect the board, and
select **MAX1000 OLS Logic Analyzer** → **Connect**. Verify the complete device
path with:

```powershell
python backend\hw_smoke_test.py
```

### Windows packaged app

To build the portable Windows executable, use a Windows PowerShell prompt from
the repository root:

```powershell
python -m pip install -r desktop\requirements-build.txt
.\desktop\build-windows.ps1
```

The output is placed under `desktop\dist\`. Opening the `.exe` starts both the
backend and the frontend; users do not need to run two terminals. Real hardware
still requires the FTDI D2XX driver. See [WEBAPP.md](WEBAPP.md) and
[desktop/README.md](desktop/README.md) for build options and troubleshooting.

### Host driver and hardware suite

[`host/`](host/) holds the Python SPI driver the backend uses and the
connected-board validation suite. The old tkinter desktop GUI was retired on
2026-12-12; the web app replaces it. See [host/README.md](host/README.md).

## Validation Commands

### Backend and Host Tests

The full suites with the 100% coverage gate, as CI runs them:

```powershell
cd backend
python -m pytest app/tests --cov=app --cov-branch --cov-config=../pyproject.toml
cd ..\host
python -m pytest tests/ driver/tests/ --cov=app --cov=driver --cov-branch --cov-config=../pyproject.toml
cd ..
```

Focused runs:

```powershell
$env:PYTHONPATH='backend'
python -m pytest backend/app/tests/test_existing_host_adapter.py
python -m pytest backend/app/tests/test_mcp4725.py

$env:PYTHONPATH='host'
python -m pytest host/driver/tests/test_ols_spi_device.py host/driver/tests/test_ols_spi.py
```

### Frontend Checks

```powershell
npm --prefix frontend run typecheck
npm --prefix frontend run build
npm --prefix frontend run test:unit     # all unit tests with the 100% coverage gate
$env:PLAYWRIGHT_USE_MOCK='1'
npm --prefix frontend run test:e2e -- hardware.spec.ts

cd frontend
npx vitest run src/components/MilMcp4725Card.test.tsx src/api/client.test.ts
cd ..
```

### Hardware Smoke Test

```powershell
python backend/hw_smoke_test.py
```

### Full Hardware Validation

```powershell
cd host
python -m app.hw_validation
```

## Rebuilding The FPGA Image

The current image is seed `4`, generation 11, built and flashed on 2026-12-14: a repeating generator pattern can finish its pass before stopping (`REG_GEN_DATA` flag bit 5). Its `CMD_GET_METADATA` byte 11 is `0x0B`. Slow 85 °C post-fit setup slack is `sdram_core_clk` +0.193 ns, `fast_clk` +0.277 ns, `sys_clk` +0.546 ns; it uses 7,690 of 8,064 logic elements (95%). Its POF SHA-256 is `B503A6974B27DE5B62E3D66D1311815551EC3FA1462A8C6CFBFE4DA1AEEEDC5F` (Programmer checksum `0x01D76A6F`). Of 9 seeds swept, 4 closed timing (4, 11, 6 and 8). See [docs/fpga-images.md](docs/fpga-images.md). Before it, seed `3`, generation 10, built and flashed on 2026-11-28, carried fixes from a code review: the `Bit_Engine` FIFO counts stay exact when the host reads or writes during a burst, `spi_packet_rx` checks LEN before storing it, `capture_compressor` never accepts a sample it would drop, and `spi_packet_tx` keeps a build request that arrives as a send ends. Its `CMD_GET_METADATA` bytes 10/11 were `BF 0A`. Slow 85 °C post-fit setup slack is `sys_clk` +0.308 ns, `fast_clk` +0.143 ns, `sdram_core_clk` +0.344 ns. It uses 7,736 of 8,064 logic elements (96%). Its POF SHA-256 is `73D7D1A1D4BDFE3418BEFC7865CF5515F759B2E4BDECF34ED1B0A4C26E9CD7B5` (Programmer checksum `0x01D501DB`). Of 7 seeds swept, 2 closed timing (3 and 8); `compile.ps1` then defaulted to seed 3 (before that, 5); it now defaults to seed 4. Generation 9 made the level trigger compare one real sample (`level_match_cdc`); generation 8 added two-channel analog.

```powershell
cd hdl\proj
.\compile.ps1          # default seed 4
.\flash_and_verify.ps1 -ExpectedChecksum 0x01D76A6F
```

`flash_and_verify.ps1` first runs `host\debug\live_rle_cut_short_probe.py`; it
was missing when generation 11 was flashed and has since been restored.

With a digital jumper fitted between two MKR pins (the suite finds which), set `HW_VALIDATION_JUMPER_PRESENT=1` before an unattended run; otherwise the suite does not look for the jumper and Test 15b (crosstalk) fails.

Every image, with its timing, hashes, seed sweep and validation results, is in [docs/fpga-images.md](docs/fpga-images.md).

For more detail, see:

- [hdl/README.md](hdl/README.md)
- [TIMING_REPORT_SUMMARY.md](TIMING_REPORT_SUMMARY.md)
- [WEBAPP.md](WEBAPP.md)

## Repository Layout

- `backend/` - FastAPI backend, hardware adapter, session store, API tests
- `frontend/` - React UI, waveform viewer, Playwright E2E tests
- `hdl/` - RTL, Quartus project, constraints, simulation
- `host/` - Python SPI driver, protocol decode helpers, hardware validation
- `desktop/` - Electron and PyInstaller packaging for the portable Windows app
- `scripts/` - repository checks (source hygiene) and helper scripts
- `docs/` - the [project wiki](docs/wiki/index.md), FPGA image history, ADRs and evidence

## License

MIT
