# OLS Logic Analyzer for MAX1000

OLS is a mixed-signal logic analyzer, capture backend, and signal-generator
stack for the Arrow MAX1000 board built around the Intel MAX 10 10M08. The
current repository includes:

- FPGA RTL for 200 MHz digital capture with SDRAM-backed deep storage
- The original Python host driver and tkinter tooling in [`host/`](host/)
- A FastAPI backend plus React frontend for browser-based capture and analysis
- Hardware validation, smoke tests, and regression tests for host, backend, and UI
- A wired MCP4725 DAC test and bounded analogue signal generator in the MIL tab
- A MAX6675 thermocouple datalogger for up to four channels in the MIL tab

The full-device reference image and host stack have the validation recorded
below. The seed-7 image also passed timing, was verified in flash, and
passed focused MCP4725 and capture-path board checks on 2026-09-28.
The SDRAM read path was fixed on 2026-11-13 and continuous capture was made
lossless under host reads on 2026-11-15 (seed-1 image, generation 3); see
[Rebuilding The FPGA Image](#rebuilding-the-fpga-image).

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
- Browser UI, backend API, and classic host-driver workflow
- MCP4725 voltage checks and 0.25–2 Hz stepped waveforms with selectable I²C pins and analogue input

The full-device baseline below was recorded on the 2026-09-09 image. The
MCP4725 work has separate, focused physical evidence from 2026-09-28; the
earlier full-device counts do not establish a full regression on that later
pin-map change.

Latest full-device validation baseline (fitter seed 6 image, built 2026-11-26, unless marked; the software counts and the GHDL count are from 2026-11-27, and the seed-4 generation-8 board checks are in [docs/fpga-images.md](docs/fpga-images.md)):

- `backend/app/tests`: `977` passed at 100% statement/branch coverage
- Host unit tests: `1,639` passed with the 100% branch-coverage gate
- `frontend`: `542` unit tests passed at 100% statement/branch/function/line coverage; production build passed
- Connected-fixture hardware regression (`python -m app.hw_validation`, run from `host/`): **449/449 passed, 0 failed, 0 skipped** (2026-11-28 on the seed-4 generation-8 image, as on generation 7; D1-D2 jumper fitted, run with `HW_VALIDATION_JUMPER_PRESENT=1`; without the variable a fitted jumper makes Test 15b fail, and on a bench without the jumper the jumper-dependent checks skip, where `--allow-skips` makes the run exit 0)
- Codec suite (`python -m app.hw_validation codec`): **46/46**, three consecutive runs
- Release gate: `hdl\proj\flash_and_verify.ps1` flashes the POF, checks the programmer checksum, then runs the cut-short probe, the codec suite three times and the full suite
- Native GHDL regression: **79/79 passed**, with zero XFAIL/XPASS/exclusions
- Real-browser hardware validation (2026-11-28, seed-4 generation-8 image, D1-D2 jumper): **5/5 feature tests** (all 42 advertised mode/rate combinations, including packed 2, 4 and 8 channel groups) and **35/35 hardware-aligned UI tests**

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

The general capture screenshots below were regenerated on 2026-09-16 from the
attached MAX1000 and the then-persistent seed-10 image. The MCP4725 screenshot
was recorded separately on 2026-09-28. The browser tests require the named
session to be active and its waveform payload to finish loading before writing
each PNG.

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

*Current one-lane analog-fast acquisition on AIN3 (J1/5) at a measured
1.002 MS/s. The trace is the actual attached-board input, not synthetic data.*

### Maximum Analog Hardware Waveform (4 ADC lanes)

![Maximum analog hardware waveform](frontend/test-results/screenshots/live-maximum-analog-waveform.png)

*AIN3, AIN1, AIN4, and AIN6 captured together (24 kS/s per lane when the
screenshot was taken; the lane rate is now 248.02 kS/s on generation 7 and later). The four
distinct traces include the attached fixture response and floating-input
activity present during the validation run.*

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

Requirements: Python 3.10+, Node.js 18+, and, for real hardware, the FTDI
D2XX driver plus the Python `ftd2xx` package. From a fresh checkout:

```powershell
cd C:\path\to\OLS_Logic_Analyzer_Clean
python -m pip install -r backend\requirements.txt
cd frontend
npm install
npm run build
cd ..\backend
python run.py
```

Open `http://localhost:8000`. For frontend development with hot reload, leave
the backend running and use a second shell:

```powershell
cd frontend
npm run dev
```

The Vite server runs at `http://localhost:5173` and proxies API/WebSocket
traffic to the backend. For a no-hardware check, open **Device**, connect
**Mock MAX1000 Analyser**, then choose a demo on **Capture**.

To test an MCP4725, open **MIL** after connecting the board. The wiring
measured on 2026-11-16 is SDA to FPGA pin H4 (D3, J1/12), SCL to FPGA pin J1
(D4, J1/13), VOUT to AIN4 (J1/6), plus 3.3 V and common ground. The card opens
with SDA D5 and SCL D4, an earlier reported route that never received an ACK,
so select SDA D3 along with the actual address and analogue input. The I²C
lines need pull-ups to 3.3 V. Run **Run three-point test** before **Run
waveform and save trace**. The [MCP4725 guide](docs/wiki/mcp4725.md) lists the
measured header layout. Mock mode exercises the controls and saves a
synthetic scope session; it does not verify external wiring.

The MIL tab also has a MAX6675 thermocouple datalogger. It reads up to four
converters at a set interval, shows live values, graphs them and exports CSV.
It saves the log to disk, resumes after a backend restart, reconnects the board
after a disconnect, and has per-channel offsets, high/low/fault alarms, notes
and a run length. The tested wiring is two sensors: SO, CS and SCK on PMOD 1-3,
and on D4, D3 and D2. A read takes about 0.4 s per channel. See the
[MAX6675 guide](docs/wiki/max6675.md).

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

### Classic Host App

The original host tools remain under [`host/`](host/). See
[host/README.md](host/README.md).

## Validation Commands

### Backend and Host Tests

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

The current image is seed `4`, generation 8, built and flashed on 2026-11-28. Its RTL adds two-channel analog (`REG_FLAGS` bit 7, Packed_Pair; bits 9:8 and 11:10 name the two lanes) and fixes the packed analog path: deltas were saturated to signed 11 bits (-1024..+1023), so a step over 1023 codes between two samples of one lane decoded wrong until the next block's anchor; they are now (sample - prev) mod 4096 read as signed 12 bits and the block width can be 0..12, so every step decodes exactly. `CMD_GET_METADATA` bytes 10/11 are now `BF 08`. The GHDL suite is 79 passed (new `tb_analog_wrap`). Slow 85 °C post-fit setup slack is `sys_clk` +0.600 ns, `fast_clk` +0.174 ns and `sdram_core_clk` +0.360 ns. It uses 7,769 of 8,064 logic elements (96%). Its POF SHA-256 is `8860B553AACFF6D56F842687E7FAB13F67ED2FD44F8B33748390214F78FAB996` (Programmer checksum `0x01DA86D2`). Of 3 seeds tried (8, 9, 4), only seed 4 closed timing (8 and 9 missed on `fast_clk` at -0.165 and -0.561 ns); `compile.ps1` now defaults to seed 4 (it was 8). The seed-8 image (2026-11-27, generation 7) is superseded: its RTL ran the ADC at 992,080 conversions/s, ten times the earlier 99,400. PLL c3 is now 9.92 MHz (12 MHz x 167 / 202) with the modular ADC IP's divide-by-10 setting, giving a 992.08 kHz ADC core clock just under the 1 MS/s rating; before it was 11.93 MHz with the divide-by-40 setting (a 298 kHz core clock). `ADC_Controller` keeps a command waiting while a conversion runs and matches results to channels through an in-order queue, where it used to wait for each result and so converted one period in three. `REG_FLAGS` bits 31:24 are a new analog frame decimation (keep one frame in value + 1). `CMD_GET_METADATA` bytes 10/11 were `BF 07`. The GHDL suite is 78 passed. Slow 85 °C post-fit setup slack is `sys_clk` +0.418 ns, `fast_clk` +0.350 ns and `sdram_core_clk` +0.148 ns. It uses 7,699 of 8,064 logic elements (95%). Its POF SHA-256 is `DF798F3B98BD0E5CDC96111042C97D4EDF982F5CB21C1B515484E1C4CCBAB1F1` (Programmer checksum `0x01D7AB13`). Of 3 seeds tried, 2 closed timing (8 and 9; seed 4 missed at -0.185 ns); `compile.ps1` then defaulted to seed 8. The seed-4 image (2026-11-27, generation 6) is superseded: its RTL added `REG_FLAGS` bit 23, "packed analog only": `mso_capture` accepts and discards the digital RLE packets (the encoder keeps running, so it cannot back up), and the packed stream carries analog blocks only, about 61 k words/s for four lanes (60,925 words/s measured) instead of about 1.6 M words/s on idle pins (1,626,627 measured; 96% of the packed ring was digital packets). That lets four-channel analog Live stream the ring without gaps. `CMD_GET_METADATA` bytes 10/11 are now `BF 06`; the feature byte is full, so the host checks generation >= 6. `tb_mso_capture_probe` checks that no digital word leaves while the bit is set, that analog keeps flowing and that digital resumes; the GHDL suite is 78 passed. Slow 85 °C post-fit setup slack is `sys_clk` +0.159 ns, `fast_clk` +0.098 ns and `sdram_core_clk` +0.307 ns. It uses 7,629 of 8,064 logic elements (95%). Its POF SHA-256 is `9386EEC263A706EEF538A6619067898452781B3456409D52A81C1F2770267111` (Programmer checksum `0x01D469FE`). Of 4 seeds tried, 2 closed timing (4 and 9); `compile.ps1` now defaults to seed 4. The seed-8 image (2026-11-27, generation 5) is superseded. Its RTL added multi-channel narrow mode: `REG_FLAGS` bits 22:21 select 1, 2, 4 or 8 lanes, `CMD_GET_METADATA` bytes 10/11 are `BF 05` (feature bit 7), and a new testbench `hdl/tb/tb_narrow_width.vhd` brings the GHDL suite to 78 passed. Slow 85 °C post-fit setup slack is `sys_clk` +0.152 ns, `fast_clk` +0.189 ns and `sdram_core_clk` +0.312 ns. It uses 7,640 of 8,064 logic elements (95%), 4,593 registers and 111,455 of 387,072 memory bits. Its POF SHA-256 is `0EF63792F7CA75B3DB178830F0E0955726ABC6F87573502E4264C9F81119168D` (Programmer checksum `0x01D3A01A`). Of 14 seeds swept, 3 closed timing (8, 9, 4) and every seed fit. The seed-6 image (2026-11-26) is superseded: its RTL was the block-RAM pass over the second area pass (d83086e, 7e9416c, 3389102; no host-visible change): `delta_calc` `prev[]` and the analog anchors and `capture_compressor`'s packed deltas moved into M9K block RAM, with one extra register after both 200 MHz RAM outputs; synthesis estimate 9,168 -> 8,873 LEs. Slow 85 °C post-fit setup slack is `sys_clk` +0.631 ns, `fast_clk` +0.395 ns and `sdram_core_clk` +0.464 ns, with all 66 timing checks passing. It uses 7,676 of 8,064 logic elements (95%). Its POF SHA-256 is `017AA139D79569A69A5800B17EC636241A8C9DB380168973648BC732F1884333` (Programmer checksum `0x01D61500`). On this RTL a sweep of seeds 1-40 closed timing at 21 seeds (best seed 6, then 29 and 27) and no seed fails to fit. The seed-24 image (2026-11-26, RTL f09e67d) is superseded: 7,772 of 8,064 logic elements, setup slack `sys_clk` +0.300 ns, `fast_clk` +0.307 ns and `sdram_core_clk` +0.313 ns, POF SHA-256 `86FD498AD5901AA8D7E99CA169BDFD0C3849ADA95695139376E2B8F54AA08E43` (Programmer checksum `0x01D933E1`); on its RTL 19 of 55 seeds closed timing. The seed-55 image (2026-11-26, RTL 6eb736c) is superseded: 7,933 of 8,064 logic elements, 504 of 504 LABs, setup slack `sys_clk` +0.549 ns, `fast_clk` +0.335 ns and `sdram_core_clk` +0.428 ns, POF SHA-256 `AFF621F5EECEE5CC13583BDD57D15EEB460A7B5A1EEC07211211F3A4307ECBAF2` (Programmer checksum `0x01DC7F73`); on its RTL 21 of 55 seeds closed timing. The seed-7 image (2026-11-25) is superseded; its RTL added four bug fixes (ee664b8) to the 2026-11-23/24 design: the FLA's `Index_Hold` is now wired (status reads no longer tear the ring indices across clock domains), `live_fifo_overflow` is read through its synchroniser, the `mso_capture` reset follows the FLA's fast_clk Run (a hardware trigger no longer stalls the analog packer or leaves stale first frames), and `REG_FLAGS` reads back bit 20 (packed mode). It keeps the earlier changes: the accelerometer bus is driven only for accelerometer bursts, a raw or rle stream that the host cuts short leaves nothing behind for the next read, SPI MOSI is sampled one `fast_clk` stage earlier, and the live FIFO's write-side pointer synchroniser has a third register. Seed 7 had setup slack `sys_clk` +0.526 ns, `fast_clk` +0.204 ns and `sdram_core_clk` +0.114 ns, 8,013 of 8,064 logic elements, POF SHA-256 `8D8A23ADD2A373A87FCBAAEC93479EB34B331C089C59985E3E4C69D21E89FF05` (Programmer checksum `0x01DDE292`); on its RTL a sweep of seeds 1-55 closed timing only at seeds 7, 11 and 1 and 22 seeds did not fit. The seed-52 image (2026-11-24, old RTL) is also superseded.

```powershell
cd hdl\proj
.\compile.ps1          # default seed 4
.\flash_and_verify.ps1 -ExpectedChecksum 0x01DA86D2
```

With the digital D1-D2 jumper fitted, set `HW_VALIDATION_JUMPER_PRESENT=1` before an unattended run; otherwise the suite does not look for the jumper and Test 15b (crosstalk) fails.

Earlier images, oldest first, with their timing, hashes and validation results, are in [docs/fpga-images.md](docs/fpga-images.md).

For more detail, see:

- [hdl/README.md](hdl/README.md)
- [TIMING_REPORT_SUMMARY.md](TIMING_REPORT_SUMMARY.md)
- [WEBAPP.md](WEBAPP.md)

## Repository Layout

- `backend/` - FastAPI backend, hardware adapter, session store, API tests
- `frontend/` - React UI, waveform viewer, Playwright E2E tests
- `hdl/` - RTL, Quartus project, constraints, simulation
- `host/` - Python SPI driver, tkinter app, classic validation tooling
- `docs/` - design notes and mode-planning documents

## License

MIT
