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
- An I2C bus tool in the Hardware lab: scan, register read and write, bus clear
  ([guide](docs/wiki/i2c-tool.md))
- An SPI bus tool in the Hardware lab: send bytes and read the reply, modes 0-3
  ([guide](docs/wiki/spi-tool.md))
- A GP8600 voltage and current DAC app in the Hardware lab: 0-5/10 V or
  0-20 mA over I²C, read back through a divider, with FPGA-timed looping
  patterns and a live waveform ([guide](docs/wiki/gp8600.md))
- An MCP server that reaches everything the app can do, including the
  buttons and fields that exist only in the window (see [WEBAPP.md](WEBAPP.md#ai--mcp-integration))

The board runs the generation-13 image (seed 3, flashed 2026-12-22); every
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
  1.6 M 16-bit words/s to the host, so faster live streams are sampled, with
  the skipped stretches flagged. The web Live view is capped at 1.5 MHz
  (16 channels) and, for 1, 2, 4 or 8 packed channels, 24, 12, 6 or 3 MHz so
  it stays gap-free. The opt-in Fast Live compresses the 16-channel stream for
  up to 5 MHz and slows to 1.25 to 1.5 MHz, without a gap, when signals are too busy for that
- Mixed capture with 16 digital bits plus the reduced two-result ADC frame
- Analog-fast capture of 1 ADC lane at up to 992.08 kS/s (generation 7; 99.4 kS/s
  on older images); Live runs at the full rate
- Mixed analog capture at 496.04 kframes/s, Live too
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

Generation 14 (2026-12-22): A `REG_DIVIDER` write now changes the sample rate of a running capture without a restart or a lost sample; Fast Live uses it to slow down when signals turn too busy. On it the full hardware suite passed 429/429 (13 checks skipped for bench fixtures that were not fitted) and the codec suite passed three times.

Generation 13 (2026-12-22) saves logic and gains timing margin. The plain configuration registers now read back from a block-RAM copy of what was written instead of through the read multiplexer; an out-of-range value reads back as written, not as clamped. No host change was needed. On it the full
hardware suite passed 429/429 (13 checks skipped for bench fixtures that were
not fitted) and the codec suite passed three times. In the browser, `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1` and `PLAYWRIGHT_JUMPER_TX_PIN=none` passed 5/5 and `hardware.spec.ts` passed 53/53 (its live tests plus those that use mock fixtures). The launchpad test that failed on generation 12 has since been changed to accept a "No sensor" reading when no MAX6675 is wired.

Generation 12 (2026-12-16) changed only the generator: a finishing pass no
longer lets a TX FIFO write on its last clock leave a stale count, and
`REG_GEN_DATA` reads back the Finish flag (bit 5). On it the full hardware
suite passed 429/429 (13 checks skipped for bench fixtures that were not
fitted) and the codec suite passed three times. The bench had the GP8600 on
PMOD 1-2, no jumper and no MAX6675 wired. The browser suites ran on 2026-12-16:
`hardware-features.spec.ts` with the matrix 5/5, `hardware.spec.ts` live 35/36.
The one failure starts the MAX6675 logger and expects channel 1 plotted; with
no MAX6675 wired every reading is `bad_frame`, so nothing plots. That is a bench
limitation, not an image fault. Generation 11 (2026-12-14) added the
end-of-pass finish; its browser suites (2026-12-15) were matrix 48/48,
`hardware.spec.ts` 36/36 live, feature tour 7/7.
The fuller board baseline below was recorded on generation 10.

Software gates (2026-12-16):

- `backend/app/tests`: `1,482` passed at 100% statement/branch coverage
- Host unit tests: `1,412` passed with the 100% branch-coverage gate (fewer than before because the tkinter GUI and its tests were removed)
- `frontend`: `771` unit tests passed at 100% statement/branch/function/line coverage
- Native GHDL regression: **86/86** `tb_*.vhd` benches, with zero XFAIL/XPASS/exclusions

Board baseline (2026-11-28, generation 10 image, seed 3; every image's results are in [docs/fpga-images.md](docs/fpga-images.md)):

- Connected-fixture hardware regression (`python -m app.hw_validation`, run from `host/`): **450/450 passed, 0 failed, 4 skipped** (the 4 skips are Test 12c's mixed-lane identity check on AIN3 and AIN1, which nothing drives on this bench; D1-D2 jumper fitted, run with `HW_VALIDATION_JUMPER_PRESENT=1`; without the variable a fitted jumper makes Test 15b fail, and on a bench without the jumper the jumper-dependent checks skip, where `--allow-skips` makes the run exit 0)
- Codec suite (`python -m app.hw_validation codec`): **46/46**, three consecutive runs
- Release gate: `hdl\proj\flash_and_verify.ps1` flashes the POF, checks the programmer checksum, then runs the cut-short probe, the codec suite three times and the full suite
- Native GHDL regression: **83/83 passed** (generation 11 later added `tb_bit_engine_finish`, generation 12 `tb_bit_engine_finish_edge`)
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

- `analog_fast`: 1 ADC lane, `AIN3` (default), `AIN1`, `AIN4` or `AIN6`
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

Regenerated on 2026-12-15 from the attached MAX1000 running the generation-11
image (seed 4, Programmer checksum `0x01D76A6F`). They come from three
Playwright suites run on the board: the hardware matrix
(`hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1`, 48/48), the
live `hardware.spec.ts` suite (36/36) and the feature tour
(`feature-tour.spec.ts` with `PLAYWRIGHT_FEATURE_TOUR=1`, 7/7), all with
`UPDATE_SCREENSHOTS=1`. Every matrix case has its own picture in the
[hardware screenshot matrix](docs/wiki/hardware-screenshot-matrix.md).

On this bench only a GP8600 DAC is wired: SDA on PIO_01, SCL on PIO_02, and its
output to AIN3 (J1/5) through the 6.8 kΩ / 2.32 kΩ divider. No jumper links the
digital pins, so the digital lanes of these captures are flat, and AIN1, AIN4
and AIN6 float. The MCP4725 and MAX6675 apps have no device here: their
pictures come from the mock device and say SIMULATED.

### Device overview

![Device page](frontend/test-results/screenshots/live-device-page.png)

### On-board LIS3DH capture

![LIS3DH I2C waveform and decoded WHO_AM_I response](frontend/test-results/screenshots/live-accelerometer-session-waveform.png)

*Real I²C traffic to the board's own accelerometer, captured on the sensor pins
and decoded into the packet table.*

### Generator loopback

![UART generator loopback and decode](frontend/test-results/screenshots/live-generator-session-waveform.png)

*The generator sends "Hello!" at 115200 baud on D3 and the capture decodes it.*

![Generator controls](frontend/test-results/screenshots/generator-page-latest.png)

### Analog capture

![Four analog inputs captured together](frontend/test-results/screenshots/live-maximum-analog-waveform.png)

*AIN3, AIN1, AIN4 and AIN6 together at 248.02 kS/s per lane. AIN3 carries the
GP8600 at 10 V, about 2.57 V after the divider. The three floating inputs read
close to it.*

![One analog input at the full ADC rate](frontend/test-results/screenshots/live-analog-fast-waveform.png)

*One channel, AIN3, at 992.08 kS/s: 2.53–2.61 V in this run.* Before
2026-12-15, one- and two-channel captures could read a floating input after
another capture mode; that is fixed (see
[current status](docs/wiki/current-status.md#known-boundaries)).

![Two analog inputs at half the ADC rate each](frontend/test-results/screenshots/hardware-validated-matrix-analog-two-channels-single-496040.png)

*Two channels, AIN3 and AIN1, at 496.04 kS/s each: AIN3 2.53–2.62 V. The
matrix now fails any analog case whose `a1` trace doesn't read the level held
on AIN3 (`PLAYWRIGHT_AIN3_VOLTS`).*

### Hardware lab

![Hardware lab launchpad with the GP8600 tile badged as looping](frontend/test-results/screenshots/mil-launchpad.png)

*The launchpad badges an app that keeps working while it is closed: here the
GP8600's pattern loop.*

![GP8600 looping a six-step sine, seen in the live view](frontend/test-results/screenshots/gp8600-loop.png)

*The board loops a six-value sine on the GP8600 (0–10 V at 1 Hz) while the live
view samples AIN3. Above it, the result of "Sweep and check": all five steps
passed.*

![LIS3DH accelerometer app tracking the board](frontend/test-results/screenshots/accelerometer-live.png)

![Machine-in-loop emulator answering a Modbus RTU read](frontend/test-results/screenshots/mil-transaction.png)

![MCP4725 app on the mock device](frontend/test-results/screenshots/mcp4725-simulated.png)

*Simulated.* The [MCP4725 wiki guide](docs/wiki/mcp4725.md) covers wiring and
limits, and the [timing-clean test record](docs/evidence/mcp4725-fast-timing-clean/README.md)
has pictures of a wired DAC from 2026-09-28.

![MAX6675 thermocouple logger on the mock device](frontend/test-results/screenshots/mil-max6675.png)

![A hardware RS-485 send: A and B, A − B with decoded bytes, and the transcript](docs/images/rs485/send-hardware.png)

*A 9600-baud RS-485 send recorded on the board on 2026-12-11, when a MAX485
module was wired (A and B on AIN4 and AIN3). The
[RS-485 guide](docs/wiki/rs485-module.md) has the wiring and more pictures.*

### An AI agent at work (MCP)

![An MCP agent's capture, shown in the agent banner](frontend/test-results/screenshots/mcp-agent-capture.png)

*An MCP client asked for a capture: the banner shows the agent's calls and the
window opens the session it saved.*

### Sessions and settings

![Sessions page searching saved captures](frontend/test-results/screenshots/sessions-page.png)

![Settings page](frontend/test-results/screenshots/settings-page.png)

### Themes

The nine themes on the same LIS3DH session:

| | | |
|---|---|---|
| ![Original dark](frontend/test-results/screenshots/theme-dark.png) Original dark | ![Original light](frontend/test-results/screenshots/theme-light.png) Original light | ![Amber terminal](frontend/test-results/screenshots/theme-amber.png) Amber terminal |
| ![Phosphor green](frontend/test-results/screenshots/theme-phosphor.png) Phosphor green | ![Dusk](frontend/test-results/screenshots/theme-dusk.png) Dusk | ![Arctic](frontend/test-results/screenshots/theme-arctic.png) Arctic |
| ![Graphite](frontend/test-results/screenshots/theme-graphite.png) Graphite | ![Sand](frontend/test-results/screenshots/theme-sand.png) Sand | ![High contrast](frontend/test-results/screenshots/theme-contrast.png) High contrast |

### Phone layout

<p>
<img src="frontend/test-results/screenshots/phone-capture.png" alt="Capture page on a phone" width="300">
<img src="frontend/test-results/screenshots/phone-hardware-lab.png" alt="Hardware lab on a phone" width="300">
</p>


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

The **Hardware lab** page is a launchpad of eight apps (LIS3DH accelerometer,
MCP4725 DAC, GP8600 DAC, MAX6675 thermocouple logger, MAX485 RS-485 module,
I2C bus tool, SPI bus tool, machine-in-loop emulator). Click a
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

The current image is seed `13`, generation 14, built and flashed on 2026-12-22. A `REG_DIVIDER` write now changes the sample rate of a running capture without a restart or a lost sample; Fast Live uses it to slow down when signals turn too busy. Its `CMD_GET_METADATA` byte 11 is `0x0E`. Slow 85 °C post-fit setup slack is `fast_clk` +0.118 ns, `sdram_core_clk` +0.506 ns, `sys_clk` +0.632 ns; it uses 7,565 of 8,064 logic elements (94%). Its POF SHA-256 is `AD7113429B7DBBBAD1C7B94013C94AB55699106A84BC2C4497DB0B408BC53018` (Programmer checksum `0x01D2C159`). Of 15 seeds swept, 5 closed timing (13, 11, 4, 9 and 2). Before it, seed `3`, generation 13, built and flashed the same day. The plain configuration registers now read back from a block-RAM copy of what was written instead of through the read multiplexer; an out-of-range value reads back as written, not as clamped. No host change was needed. Its `CMD_GET_METADATA` byte 11 is `0x0D`. Slow 85 °C post-fit setup slack is `sdram_core_clk` +0.257 ns, `fast_clk` +0.350 ns, `sys_clk` +0.605 ns; it uses 7,566 of 8,064 logic elements (94%). Its POF SHA-256 is `80AA0B8BBD6E1B440C56BDD501866B9FBB56543AD1B57619B3D57BDDC8FE6C9D` (Programmer checksum `0x01D38C38`). Of 12 seeds swept, 6 closed timing (3, 4, 12, 8, 2 and 11). See [docs/fpga-images.md](docs/fpga-images.md). Before it, seed `2`, generation 12, built and flashed on 2026-12-16: in `Bit_Engine`, the finish-at-end-of-pass FIFO clear now goes through the single net count update, so a TX FIFO write landing on that exact clock is dropped (as in a Clear) instead of leaving a stale count, and `REG_GEN_DATA` readback returns bit 5 (Finish). Its `CMD_GET_METADATA` byte 11 is `0x0C`. Slow 85 °C post-fit setup slack is `sdram_core_clk` +0.068 ns, `fast_clk` +0.085 ns, `sys_clk` +0.353 ns; it uses 7,692 of 8,064 logic elements (95%). Its POF SHA-256 is `2F9292372A17602027D4117F6E123BB951656BEA66D64DB24C9BAF4894D8AD14` (Programmer checksum `0x01D86F32`). Of 9 seeds swept, 3 closed timing (2, 8 and 7). See [docs/fpga-images.md](docs/fpga-images.md). Before it, seed `4`, generation 11, built and flashed on 2026-12-14, let a repeating generator pattern finish its pass before stopping (`REG_GEN_DATA` flag bit 5; `CMD_GET_METADATA` byte 11 `0x0B`). Its slow 85 °C post-fit setup slack was `sdram_core_clk` +0.193 ns, `fast_clk` +0.277 ns, `sys_clk` +0.546 ns; it used 7,690 of 8,064 logic elements (95%). Its POF SHA-256 was `B503A6974B27DE5B62E3D66D1311815551EC3FA1462A8C6CFBFE4DA1AEEEDC5F` (Programmer checksum `0x01D76A6F`). Of 9 seeds swept, 4 closed timing (4, 11, 6 and 8). Before that, seed `3`, generation 10, built and flashed on 2026-11-28, carried fixes from a code review: the `Bit_Engine` FIFO counts stay exact when the host reads or writes during a burst, `spi_packet_rx` checks LEN before storing it, `capture_compressor` never accepts a sample it would drop, and `spi_packet_tx` keeps a build request that arrives as a send ends. Its `CMD_GET_METADATA` bytes 10/11 were `BF 0A`. Slow 85 °C post-fit setup slack is `sys_clk` +0.308 ns, `fast_clk` +0.143 ns, `sdram_core_clk` +0.344 ns. It uses 7,736 of 8,064 logic elements (96%). Its POF SHA-256 is `73D7D1A1D4BDFE3418BEFC7865CF5515F759B2E4BDECF34ED1B0A4C26E9CD7B5` (Programmer checksum `0x01D501DB`). Of 7 seeds swept, 2 closed timing (3 and 8); `compile.ps1` then defaulted to seed 3 (before that, 5); it then defaulted to seed 4 (generation 11) then seed 2 (generation 12) and seed 3 (generation 13), and now defaults to seed 13. Generation 9 made the level trigger compare one real sample (`level_match_cdc`); generation 8 added two-channel analog.

```powershell
cd hdl\proj
.\compile.ps1          # default seed 3
.\flash_and_verify.ps1
```

To flash the seed sweep's own seed-3 image, the one verified above, use
`-Pof seed_sweep_best.pof -ExpectedChecksum 0x01D38C38`.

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
