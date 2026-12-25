# MAX1000 Mixed-Signal Analyser — Web Host App (v2)

Next-generation host application for the MAX1000 OLS logic analyser:
a **FastAPI backend** that owns the hardware connection, plus a
**React/TypeScript web frontend** usable from any phone, tablet, or laptop on
the same network. It **reuses the
existing, proven hardware driver** (`host/driver/`) unchanged.

```
browser (React + canvas waveform viewer)
   │  REST + WebSocket + binary waveform protocol
   ▼
backend (FastAPI)  ──  sessions / LOD / decoders / measurements / exports
   │
   ├── hardware/existing_host_adapter.py  →  host/driver/OLSDeviceSPI (UNCHANGED)
   └── hardware/mock_device.py            →  fully synthetic device
```

---

## Install

Requirements: Python ≥ 3.10, Node ≥ 22.22 (or 24.15+; only to build the frontend),
and for real hardware the FTDI D2XX driver + `ftd2xx` Python package.

```bash
# backend
cd backend
pip install -r requirements.txt

# frontend (one-time build; backend then serves it)
cd ../frontend
npm install
npm run build
```

### Windows packaged app

The `desktop/` folder contains a portable Windows packaging path. It bundles
the built React frontend, the FastAPI backend, and an Electron launcher into a
single executable that users can open without separately starting frontend or
backend processes. See [`desktop/README.md`](desktop/README.md) and run
`desktop\build-windows.ps1` on a Windows build machine.

## Run

```bash
cd backend
python run.py                 # default port 8000
# or: python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

On startup the server prints pairing links (each signs a browser in):

```
  Open the app (pairing link: it signs this browser in):
    http://127.0.0.1:8000/pair?token=...
    http://192.168.x.x:8000/pair?token=...
  Phone/tablet QR code (in a paired browser):  http://192.168.x.x:8000/connect
  Scripts and MCP: Authorization: Bearer <token in data/access_token>
```

API docs (Swagger, in a paired browser): `http://127.0.0.1:8000/docs`.

### Access token

The backend listens on the LAN, so it only answers clients that carry its
access token. The token is created on first start in `data/access_token`
(readable by your user only); set `MSA_TOKEN` to choose it yourself.

- **Browsers:** open the pairing link the startup banner prints
  (`http://127.0.0.1:8000/pair?token=...`). It sets an HttpOnly, SameSite=Strict
  cookie and redirects to the app. A browser that is not paired shows a
  **Pair this browser** screen where you can paste the token instead. The
  packaged desktop app pairs its window automatically.
- **Phones and tablets:** scan the QR code on the Diagnostics page (or at
  `/connect`) in a browser that is already paired; the code is the LAN
  pairing link.
- **Scripts, curl and MCP clients:** send `Authorization: Bearer <token>`.
  `scripts/backend_live_soak.py` and the Playwright tests read the token from
  `MSA_TOKEN` or `data/access_token` themselves.

Without the token, `/api`, `/ws`, `/mcp`, `/connect` and the API docs answer
401 (WebSockets close with code 4401). The backend also refuses requests whose
Host header is not one of this machine's names or addresses (421) and writes,
WebSockets or any `/mcp` request whose Origin is another site (403), so a
web page elsewhere cannot drive the board through your browser. CORS is
same-origin; add
origins with `MSA_CORS_ORIGINS` and host names with `MSA_ALLOWED_HOSTS`
(comma-separated) only if you need them. Keep the token private: anyone
with it on your network can use the analyser. Delete `data/access_token` and
restart to issue a new one (every browser then pairs again).

### AI / MCP integration

The backend exposes the analyser through the standard MCP Streamable HTTP
endpoint at `http://localhost:8000/mcp/` (the no-slash `/mcp` URL redirects).
It uses the same live device, capture
manager, saved sessions, decoders, measurements, and waveform store as the
browser UI. Configure an MCP client with that URL and the access token as
a bearer header, for example:

```text
http://127.0.0.1:8000/mcp/
Authorization: Bearer <contents of data/access_token>
```

The MCP tools cover device status and control, captures, sessions, bounded raw
waveform/edge/value queries, protocol decoders, measurements, text exports,
generator routes (UART, RS-485, I²C, SPI, and SWD), COM-port/FTDI inspection,
virtual-port status/pair creation, SWD bridge control, debugger status, and the
Hardware lab's [GP8600 DAC](docs/wiki/gp8600.md), MAX6675 logger,
[RS-485 module](docs/wiki/rs485-module.md) (with `modbus_request` for
[Modbus RTU](docs/wiki/rs485-module.md#modbus-requests)),
[I2C bus tool](docs/wiki/i2c-tool.md) (`i2c_scan`, `i2c_read`, `i2c_write`,
`i2c_bus_clear`) and [SPI bus tool](docs/wiki/spi-tool.md) (`spi_transfer`).
Beyond those:

- `app_api` lists every other REST operation with its parameters, and
  `app_request` calls one, so anything the app can do is reachable.
- `app_ui` lists the controls of the open browser or desktop window (view
  settings, the live view, any button or field) and `app_ui_act` operates one.
  The request goes out on `/ws/status`; one open, paired window claims it and
  answers through `/api/ui/claim` and `/api/ui/reply`, so a second window (a
  phone) never repeats a click. With no window open these tools say so.
- `show_app_page(page, app=None)` brings a page into view in that window;
  `page="mil"` with `app` set to `accelerometer`, `mcp4725`, `gp8600`,
  `max6675`, `rs485`, `i2c`, `spi` or `emulator` opens that Hardware lab app.

Live WebSocket streams are not available over MCP, and the pairing link
(`/api/qr`, `/connect`) is deliberately withheld.
Mutating hardware tools use the analyser control lock. The MCP SDK refuses
request bodies over 4 MiB with 413, a tighter limit than the backend's
128 MiB; tool arguments are small, so only a malformed client gets near it.

The board's two FTDI interfaces are fixed: Channel A is JTAG/programming and
Channel B is the analyser's MPSSE/SPI transport. The app will not rewrite the
EEPROM to turn either one into a COM port, because that would break JTAG or
capture access. If a debugger needs additional host-visible COM ports, that
requires a separate virtual-COM driver plus a protocol bridge. The Settings
page can start a driver-free localhost TCP bridge immediately, or create a
paired Windows `COMx` endpoint through `com0com` when `setupc.exe` is installed.
The backend does not install kernel drivers automatically and does not change
the MAX1000. Bridge traffic is newline-delimited JSON, for example:

```json
{"op":"swd","config":{"baud":1000000,"tx_pin":3,"scl_pin":1,"extra":{"requests":[{"ap":false,"read":true,"addr":0,"data":0}]}}}
```

The response includes pass/fail evidence and the saved analyser session id.
This is an app protocol, not CMSIS-DAP; OpenOCD/pyOCD still require a
compatible CMSIS-DAP or remote-bitbang adapter. The analyser's MCP generator
tools continue to work directly without this extra layer.

Live verification on the attached MAX1000 confirmed the TCP bridge forwarded
an SWD request and returned `PASS - captured and decoded 1 SWD transaction(s)`;
the generated evidence was saved as a normal analyser session. The current
machine has physical `COM6` but no com0com driver, so its tested fallback is
TCP rather than a Windows `COMx` pair.

For a local desktop agent that launches the server over stdio instead of using
the running web app:

```bash
cd backend
python -m app.mcp.server
```

The backend dependency list includes the official Python MCP SDK. If MCP is
not installed, the normal REST/frontend app still starts and reports its MCP
installation requirement in the server logs.

### Frontend development mode

```bash
cd frontend
npm run dev          # Vite dev server on :5173, proxies /api and /ws to :8000
```

### Mock mode (no hardware required)

Open the **Device** page → connect **Mock MAX1000 Analyser** → pick a scenario
on the **Capture** panel (UART / I2C / SPI / PWM / glitchy / analog demo /
stress test) → **Capture**. Everything — decoders, measurements, exports,
generator loopback — works against synthetic data. Or from the CLI:

```bash
TOKEN=$(cat data/access_token)
curl -X POST 127.0.0.1:8000/api/connect -H "Authorization: Bearer $TOKEN" \
     -H 'Content-Type: application/json' -d '{"device_id":"mock"}'
curl -X POST 127.0.0.1:8000/api/diagnostics/mock-capture -H "Authorization: Bearer $TOKEN" \
     -H 'Content-Type: application/json' -d '{"scenario":"uart","num_samples":100000}'
```

### Real hardware mode

1. Install the FTDI D2XX driver and `pip install ftd2xx`.
2. Connect the MAX1000 (FT2232H Channel B is used for SPI).
3. Device page → **MAX1000 OLS Logic Analyzer** → Connect.

**Verify the live hardware in one command** (run on the machine the FPGA is
plugged into):

```bash
cd backend
python hw_smoke_test.py          # add --mock to self-check the script
```

This drives the same adapter path the web app uses: discovery → connect +
sample-clock detect → capabilities → device self-test (Bit Engine PWM loopback
capture) → 4096-sample digital capture + sanity checks → UART generator
loopback (`CMD_GEN_CAPTURE`) decoded and byte-compared. Exit code 0 = good;
the captures it takes are saved as sessions and can be inspected in the web
UI afterwards. If anything fails, run the full connected-board suite
(`cd host && python -m app.hw_validation`, about 430 checks).

The adapter (`backend/app/hardware/existing_host_adapter.py`) mirrors the
exact call sequence proven in the original desktop tool —
register setup, `CMD_ARM_CAPTURE`, status polling, 1024-byte block readback,
stride-4 wire parsing, mixed-frame de-interleaving. The driver itself is not
modified. The full hardware validation suite remains available:
`cd host && python -m app.hw_validation`.

### Opening from another LAN device

The backend binds `0.0.0.0`. On the phone/tablet, open the printed LAN
pairing link or scan the QR code at `http://<host-ip>:8000/connect` from a
browser that is already paired (see **Access token**). Multiple clients can view
simultaneously; only the client holding the **control lock** can issue
hardware commands (Settings page → acquire/force/release, or read-only mode).

---

## Architecture

### Backend (`backend/app/`)

| Package | Purpose |
|---|---|
| `hardware/` | `HardwareDevice` interface, mock device, adapter wrapping `host/driver` |
| `capture/` | Session model/store (JSON + NPZ), capture manager, LOD pyramid, binary waveform encoding |
| `decoders/` | Plugin decoder framework + UART, I2C, SPI, PWM, parallel, 1-Wire, Modbus RTU, RS-485, SWD, Manchester, clocked NRZ, LIN, MIDI, PS/2, quadrature, I²S, CAN, JTAG, HDLC, infrared, and SMBus/PMBus |
| `measurements/` | Digital / analog / protocol measurement types |
| `triggers/` | Trigger model, hardware-vs-post-capture classification, software trigger search |
| `generator/` | Generator control + loopback self-test workflow (configure → capture → decode → compare) |
| `exports/` | CSV, JSON (round-trippable), VCD, NPZ, HTML report |
| `diagnostics/` | Ring-buffer log + WS stream, sanity checks, debug-bundle ZIP |
| `websocket/` | Topic-based broadcast manager + `/ws/*` endpoints |
| `mil/` | Hardware lab apps: LIS3DH accelerometer, MCP4725 and GP8600 DACs, MAX6675 logger, MAX485 RS-485 module (scope, monitor, COM bridge), I2C and SPI bus tools, machine-in-loop emulator |
| `mcp/` | MCP server, the app-wide `app_api`/`app_request` gateway, and the window bridge behind `app_ui`/`app_ui_act` |
| `serial/` | COM-port and FTDI listing, virtual COM pairs and the SWD bridge |
| `waveform/` | Software filters, analogue thresholds and bus grouping that produce derived channels |
| `api/` | FastAPI routers for all of the above; `security.py` holds the access-token check |

**Sessions** are the core unit: every capture produces a session directory
`data/sessions/<id>/` containing `session.json` (metadata, channels, trigger,
decoders, measurements, markers, notes, tags, export history, diagnostics),
`waveform.npz` (raw samples — immutable) and `decoders/*.json` (events).

**Raw data is never modified.** Software filters (majority vote, debounce,
min-pulse, glitch suppression) and analog thresholds create *derived
channels* stored separately.

**Physical pin metadata is explicit.** Real-hardware capabilities expose the
MAX1000 board map for the RTL pin pool (MKR D0-D14, PMOD PIO_01-PIO_08, and
the LIS3DH bus pins) plus the board-guide analogue inputs. Captured sessions
carry header/FPGA-pin metadata on channels, and the Device page shows the full
digital and analogue pin maps, with the pin each capture channel samples. That
mapping is fixed in the shipped FPGA image (channel 15 is PIO_01).

### Waveform performance

- The backend builds a **LOD pyramid** per session (bin sizes 16, 64, 256, …):
  digital = and/or masks + per-channel edge counts (transition density),
  analog = min/max.
- The viewer requests only the **visible window** at the resolution it needs;
  payloads use a compact **binary format** (`MSAW` magic + JSON header +
  4-byte-aligned typed arrays), parsed into zero-copy TypedArray views.
- Big captures never enter React state; rendering is canvas-based with
  transition-density shading when zoomed out.
- Decoders run on worker threads with progress + cancellation over WebSocket.

### API overview

REST (see `/docs` for full schemas):

```
GET  /api/status                         GET  /api/devices
POST /api/connect | /api/disconnect      GET  /api/device/{metadata,capabilities,health,debug}
POST /api/device/self-test               POST /api/control/{acquire,release}
POST /api/capture/{start,stop,arm,disarm}   GET /api/capture/state
POST /api/capture/settings/validate
GET|POST /api/sessions                   GET|PATCH|DELETE /api/sessions/{id}
POST /api/sessions/{id}/duplicate        POST /api/sessions/{id}/compare/{other}
GET  /api/sessions/{id}/{metadata,waveform,raw,overview,edges,value-at,sanity,spectrum}
POST /api/sessions/{id}/derived-channels POST /api/sessions/{id}/buses
GET  /api/decoders                       POST|PATCH|DELETE /api/sessions/{id}/decoders[/{dec}]
POST /api/sessions/{id}/decoders/{dec}/{run,cancel}
GET  /api/sessions/{id}/decoders/{dec}/{annotations,table}
GET  /api/sessions/{id}/decoder-events
GET  /api/measurements/types             POST|PATCH|DELETE /api/sessions/{id}/measurements[/{m}]
GET  /api/sessions/{id}/measurements/results?cursor_a=&cursor_b=
GET|POST|PATCH|DELETE /api/sessions/{id}/markers[/{m}]   # PATCH: null clears label/note/color; bad values are a 422
POST /api/sessions/{id}/trigger-search
POST /api/sessions/{id}/export/{csv,json,vcd,npz,report}
GET  /api/generator/{capabilities,status}  GET /api/generator/bitbang/presets
POST /api/generator/{configure,start,stop,send,self-test,preview}
POST /api/sessions/{id}/validate  GET /api/sessions/{id}/dashboard   # validate: see below
GET  /api/logs | /api/diagnostics        POST /api/diagnostics/{debug-bundle,run-self-test,mock-capture}
GET  /api/qr | /connect | /pair?token=   GET /api/control
GET  /api/serial/ports | /api/serial/ftdi | /api/serial/layout
GET  /api/serial/virtual | /api/serial/virtual/log
POST /api/serial/virtual/{com-pair,start,stop}
POST /api/capture/jobs                   GET  /api/capture/jobs/{job}   GET /api/capture/scenarios
POST /api/sessions/delete-matching
GET  /api/sessions/{id}/{spectrogram,envelope,threshold-sweep,eye,correlation,event-correlation,timing-suspects}
POST /api/sessions/{id}/export/{pulseview,pdf}
POST /api/generator/{sweep-preview,sweep-capture}
POST /api/generator/sweep  GET /api/generator/sweep  POST /api/generator/sweep/stop   # timing-margin grid
POST /api/diagnostics/live-accel-session

validate takes {"spec": {...}, "decoder_instance"?, "junit"?}. spec keys (no
others): expected_events [{type, fields}], min_events, max_errors (0 if left
out), duration_bounds [{type, min_s, max_s}]. The answer has verdict
(passed | failed | not_checked), passed (true only for "passed"), rules with a
status, reason and sample each, problems and warnings.
PATCH /api/sessions/{id} takes notes, and notes_base to refuse (409) a write
over notes changed since they were read.
timing-suspects?channel=d0 lists unusual pulse widths (count, suspects).

Hardware lab (/api/mil):
GET  /api/mil/{status,presets}           POST /api/mil/{load,start,stop,safe-stop,transaction}
GET|PUT /api/mil/accelerometer/config    GET /api/mil/accelerometer/status
POST /api/mil/accelerometer/{start,stop,reconnect}
POST /api/mil/mcp4725/{test,waveform}    POST /api/mil/mcp4725/{eeprom,eeprom/read}
GET  /api/mil/accelerometer/registers    GET|POST /api/mil/accelerometer/registers/{address}
POST /api/mil/accelerometer/registers/restore  POST /api/mil/accelerometer/fifo/read
GET  /api/mil/gp8600/status              POST /api/mil/gp8600/{run,scope,pattern,pattern/stop}
GET  /api/mil/max6675/{status,data,notes,export.csv}
PUT  /api/mil/max6675/config             POST /api/mil/max6675/{read,start,stop,clear,notes}
POST /api/mil/rs485/{run,decode}         GET /api/mil/rs485/{last,trace,monitor,bridge}
POST /api/mil/rs485/monitor/{start,stop,send,clear}
POST /api/mil/rs485/bridge/{start,stop}
POST /api/mil/i2c/{scan,read,write,clear}
POST /api/mil/spi/transfer

Window bridge for MCP app_ui: POST /api/ui/{claim,reply}/{request}
```

WebSockets: `/ws/status`, `/ws/capture`, `/ws/logs`, `/ws/session/{id}`,
`/ws/decoder/{id}`, and for the accelerometer app `/ws/accelerometer`,
`/ws/accelerometer/pose`, `/ws/accelerometer/waveform` and
`/ws/accelerometer/waveform-binary` — typed JSON messages (`device_connected`,
`capture_progress`, `capture_complete`, `session_created`, `waveform_ready`,
`decoder_progress`, `decoder_complete`, `measurement_updated`, `warning`,
`log`, …).

---

## Decoder usage

1. Capture (e.g. mock UART scenario).
2. Side panel → **Decoders** → *Add decoder* → pick type, assign channels
   (any digital or derived channel), adjust settings → **Add & run**.
3. Annotations appear above the waveform; the packet table opens at the
   bottom — search, severity filter, click a row to jump the waveform.
4. *Run on selection* decodes only the shift-drag-selected region.
5. Stacked decoders: run **UART** first, then add **Modbus RTU** — it consumes
   the UART byte events.
6. Export decoded packets: side panel → **Export** → *Decoded CSV*.

Decoders implemented: UART (auto-baud, parity/framing errors), I2C (START/
repeated-START/STOP, address+R/W, ACK/NACK; 7-bit with a 10-bit extension
point), SPI (CPOL/CPHA/bit-order/word-size/CS), PWM/frequency, parallel bus,
1-Wire, Modbus RTU, RS-485, SWD, Manchester, clocked NRZ, LIN, MIDI, PS/2,
quadrature, I²S, classical CAN, JTAG, HDLC/PPP, infrared NEC/RC5/RC6,
and SMBus/PMBus. New decoders
register in `backend/app/decoders/registry.py`.

## Export usage

Side panel → **Export**: raw CSV (whole capture or selection), JSON session
(round-trippable — import on the Sessions page), VCD (digital + derived),
NumPy NPZ, HTML report (metadata, settings, SVG waveform overview,
measurements, decoder summaries, markers, diagnostics), PNG screenshot of the
viewer, and per-decoder CSV. Diagnostics page → **Debug bundle** downloads a
ZIP with status, logs, device debug info and recent session metadata.

## Tests

```bash
cd backend && python -m pytest app/tests        # 1,438 tests: API, decoders, LOD, exports, MIL apps, MCP
cd host && python -m pytest tests driver/tests  # 1,405 host/driver tests
cd frontend && npm run typecheck && npm run build
cd frontend && npm run test:unit                # 752 Vitest unit tests
```

Counts are from 2026-12-15. All three suites enforce 100% coverage; the
README lists the exact CI commands.

Manual E2E flow (mock): connect mock → capture UART demo → add UART decoder →
packet table shows "Hello MAX1000!" → click packet jumps waveform → place
cursors A/B (double-click / keys a,b) and read Δt + frequency → add
"between cursors" measurement → export report → run I2C/SPI/analog demos →
save (ctrl+S) and re-import the JSON on the Sessions page.

---

## Known limitations / TODO (hardware-blocked or planned)

**Current FPGA/hardware boundaries:**
- **Block-boundary readback corruption — FIXED.** The old "handful of corrupted
  words around every 256-word read block" (first read of each block came back
  stale `0xFFFF` because the bus idled across the inter-block gap) is resolved by
  a layered fix: FPGA-side prime reads, CL2→CL3 at the 167 MHz SDRAM clock, and a
  host-side offset-0 discard in `read_capture_range`. Two-alignment XOR = 0
  across trials.
- **Deep-capture write path — FIXED.** Deep SDRAM capture previously had a
  throughput ceiling (~5.5 MHz, close-page ACT-per-sample) and could hang above
  ~12–18 MHz (completion waited on an exact write-count the producer never quite
  reached). Open-page policy + producer-done completion fix both: single-shot
  deep capture now completes and reads back clean at every rate up to the full
  200 MHz sample clock (covered by the hardware regression: 449/449 on the
  2026-11-26 seed-6 image with 0 isolated dropped samples, 18–200 MHz, full
  4,194,304-word depth; 429/429 on the current generation-13 image).
- `CMD_GEN_CAPTURE` UART, RS-485, and SPI loopback routes are covered by the
  smoke/API tests; I²C is additionally validated against the on-board LIS3DH
  accelerometer in the full host validation suite. The UART loopback path is decoded through
  the same backend decoder path used by user captures.
- Hardware triggers cover rising/falling edge, level triggers (high/low/
  pattern/bus_value — REG_TRIGGER_MASK level matcher), and the UART-byte
  protocol trigger. All other trigger types are clearly labelled
  *post-capture* and run as software searches.
- No analogue front-end beyond the MAX10 ADC (992.08 kS/s
  single-channel on FPGA image generation 7, 99.4 kS/s on older images; lower
  rates are the full rate / K by frame decimation; 248.02 kS/s per lane
  for the four-input physical scan, whose Live view streams without gaps on image
  generation 6 and later; 496.04 kS/s per channel for the two-channel analog
  source on generation 8, Live too; 3.3 V internal reference). Mixed mode
  carries 16 digital bits plus the reduced two-result ADC frame (`a1`/`a2`, AIN3/AIN1) at
  496.04 kframes/s on generation 7 (49.7 kframes/s before), with Live up to
  248.02 kHz. High-speed analog uses one
  selected ADC mux channel; maximum analog uses the validated packed physical
  profile ADC1,2,3,4 -> AIN3, AIN1, AIN4, AIN6; "Analog - two channels" converts
  any two different inputs of those four. In any multi-channel sweep AIN4 reads
  about 10 codes lower while AIN6 is high (analog coupling between inputs). AC coupling,
  probe relays, per-channel gain
  are **marked unavailable** — never faked. Mock analog exists only in mock mode.
- The capture modes are full digital, mixed, high-speed single-analog,
  two-channel analog (generation 8) and maximum physical-analog; see `docs/ANALOG_MODE_PLAN.md` for the RTL
  profile bits and validation status.
- The extra 200 MHz narrow option ("High-speed few channels", Single or Live) is
  digital-only: it packs 1, 2, 4 or 8 adjacent channels (an aligned group chosen
  with the "Packed channels" select) into 16-bit words, 16 / L samples per word,
  so the FPGA can sample at 200 MHz with much lower
  memory/readback pressure than 16-channel full-width digital. Single takes up to
  4,194,304 x 16 / L samples at up to 200 MHz. Live is gap-free
  up to 24, 12, 6 or 3 MHz for 1, 2, 4 or 8 channels (16 channels: 1.5 MHz, or up to 5 MHz
  with the opt-in Fast Live, which slows to 1.25 to 1.5 MHz when signals are too busy).
  More than one channel needs FPGA image generation 5.
- Generator protocols on hardware: UART, RS-485, I2C, SPI (send + capture
  only — loops MOSI/SCLK into the capture stream with optional GPIO CS/MISO), SWD transaction
  capture (send + capture through the existing SWCLK/SWDIO Bit Banger route),
  and raw two-output Bit Banger playback. The generator capabilities response
  includes per-route outputs and features for optional CS/MISO and separate DE
  routes. PWM (debug
  CH0), pattern, counter, and PRBS remain mock-only. Raw Bit Banger playback is
  bounded by the 256-byte (1,024 two-bit symbol) generator FIFO. On image
  generation 11 a repeating pattern can be told to stop at the end of its
  current pass (`REG_GEN_DATA` flag bit 5) rather than part way through; the
  GP8600 app relies on this so an I²C write is never cut off.
- Segmented/burst capture modes and hardware sequence triggers are not in the
  current core; the capture-mode model has fields reserved for them.
- Rolling capture on real hardware is bounded by SDRAM write bandwidth, FIFO
  burst cushion, retained ring depth, and SPI readback (the link runs at 30 MHz
  SCK, about 3.75 MB/s raw on the wire; on the current image rle readback is
  about 5.06-5.33 MS/s and raw readback about 1.18 MS/s). At high
  rates, especially 200 MHz digital capture, the contract is newest-retained
  samples plus explicit overrun reporting, not arbitrary-length lossless
  storage.
- Current continuous mode exposes the FPGA ring-buffer contract with producer
  index, retained oldest/newest indexes, overrun count and host ACK, while
  keeping the API bounded.
- Capture DONE is latched until ACK/abort/next arm and each capture carries a
  monotonic sequence ID. Host validation asserts fresh readback by sequence
  when firmware metadata is available.
- Mixed/analog/digital recovery is validated by back-to-back hardware tests;
  each capture setup writes the complete mode state.
- Continuous `Rate_Div=1` startup is covered by HDL and hardware validation.
- FPGA utilization on the current image (generation 14, fitter seed 13,
  2026-12-22) is 7,565/8,064 LEs (94%). Worst slow 1200 mV 85 C setup slack
  is +0.118 ns on fast_clk (sdram_core_clk +0.506 ns, sys_clk +0.632 ns). Planned: trim duplicate
  debug/test mux logic guided by synthesis reports; do not block feature fixes
  on logic cleanup unless compile fails.

**Current and planned (software):**
- Current analysis includes spectrum, spectrogram, XY/correlation, envelopes,
  threshold sweeps, eye diagrams, analog/digital event correlation, and timing
  suspect annotations over immutable saved waveforms.
- Current workflow includes drag-and-drop channel ordering, visibility groups,
  saved layouts, transaction timelines, and a Ctrl/Cmd+K command palette.
- FFT/spectrum, spectrogram, XY, correlation, envelope, and threshold-sweep
  views are available through the API and current frontend analysis panels.
- Physical generator routes and register-explorer workflows remain bounded by
  firmware and board routing; software exercisers are
  bounded by the routes listed in `docs/wiki/generator-routing.md`.
- Web Workers: server-side LOD keeps client-side parsing cheap (zero-copy
  TypedArray views). Workers parse waveform payloads, the accelerometer live
  stream, and decode its I²C live; see `docs/wiki/frontend/workers.md`.
- PulseView-compatible VCD, richer HTML reports, and a dependency-free text PDF
  report are current. HTML remains the plot-rich report path.
- Generator parameter sweeps can be preview-only for CI or explicitly
  capture-backed for a connected route; capture-backed rows retain their saved
  session IDs and pass/fail comparison details.
- Session storage uses NPZ per session; a chunked store for >10M-sample
  captures is architected (`chunk_store.py`) but not yet needed at current
  full-width hardware depths (4,194,304 samples).
