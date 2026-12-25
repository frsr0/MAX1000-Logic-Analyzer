# Recent Software Features

This page records the software features added after the original subsystem
wiki pages were written. It complements the [Feature and Coverage Matrix](feature-matrix.md)
with user-facing behavior, API names, and implementation boundaries.

## December 2026

Each of these has its own page; the [CHANGELOG](../../CHANGELOG.md) has the detail.

- **Checks** on decoded events (Capture, Checks tab;
  `POST /api/sessions/{id}/validate`): rules, a verdict of passed, failed or
  not checked, JUnit XML ([guide](frontend/user-guide.md#checks)).
- **Event-sequence trigger form**: ordered steps (event type and value) and a
  window. It is found after the capture, from decoder results, in one-shot
  modes only.
- **Unusual pulse widths** for every shown digital channel on the Dashboard
  (`GET /api/sessions/{id}/timing-suspects?channel=`): rare widths far from the
  ones the line repeats, not proof of a fault.
- **Marker editing** and **session notes** in the window
  ([guide](frontend/user-guide.md#save-and-reopen-captures)).
- **LIS3DH registers and FIFO** in the accelerometer app: fields in words,
  guarded writes with read-back, and restore
  ([guide](accelerometer.md#registers-and-fifo)).
- **MCP4725 power-up value**: read and save the DAC's EEPROM, one confirmed
  write at a time; mock-tested only
  ([guide](mcp4725.md#power-up-value-eeprom)).
- **Link health** on the Hardware page and as `GET /api/device/health`: each
  counter with a plain-English meaning and ok/warning/bad. It never waits for
  the board: while a capture or another run uses it, the board values are the
  last ones read, with their age. A value the image or driver does not give
  reads "not available".
- **Pin map view**: capture channel, board label, header position and FPGA pin.
  The mapping is fixed in the shipped image: channel 15 samples PMOD PIO_01
  (it was labelled as the accelerometer's SDA until now).
- **Persistence display**: passes aligned on a trigger edge, overlaid as a
  density picture, for finished captures and Live
  (`GET /api/sessions/{id}/persistence`,
  [details](backend/waveform-service.md#persistence-display)).
- **Hardware lab launchpad** of eight apps, each kept running while another is
  open ([Pages](frontend/pages.md)).
- **SPI bus tool** app: send and read bytes in modes 0-3; checked on the board
  with the on-board sensor only, not on the header pins
  ([guide](spi-tool.md)).
- **Modbus RTU requests** from forms, with the reply checked against the
  request
  ([guide](rs485-module.md#modbus-requests)).
- **I2C bus tool** app: scan, register read and write, bus clear
  ([guide](i2c-tool.md)).
- **MAX485 RS-485 module** app with any serial format, transcript, bus monitor
  and COM bridge ([guide](rs485-module.md)).
- **GP8600 DAC** app with FPGA-looped patterns that finish their pass
  ([guide](gp8600.md)).
- **MCP** reaches every REST operation (`app_api`, `app_request`) and the
  window's own controls (`app_ui`, `app_ui_act`), and the window shows what an
  agent is doing (WEBAPP.md, "AI / MCP integration").
- **Control from here** hands the control lock to the screen you are on, and
  the phone layout keeps the header and capture buttons usable (the access
  token and phone pairing date from 2026-11-28; WEBAPP.md, "Access token").
- **Triggers** on the board start at the trigger (no pre-trigger history) and
  report "No trigger" after 10 s ([Triggers](backend/triggers.md)).
- **Sessions** can be deleted in bulk by search, after confirming the count.
- **Decoder suggestions**: the backend test-decodes a capture to find its
  protocol (I²C, SPI, UART with baud, RS-485, CAN, 1-Wire, PWM); a one-line
  banner above the waveform and the Decoders tab offer Add and decode; the MCP
  tool `suggest_decoders` returns the same
  ([Decoder UI](frontend/decoder-ui.md), [Decoder Framework](backend/decoder-framework.md)).

## Expanded decoder catalog

The decoder registry is exposed by `GET /api/decoders` and feeds the frontend
Decoder Builder. Every decoder consumes immutable captured channels and emits
timestamped events with fields, labels, and severity. Decoders can be stacked
when one decoder consumes another decoder's events.

| Decoder ID | Purpose | Important behavior |
|---|---|---|
| `manchester` | Manchester and differential Manchester | Bit rate, polarity, bit order, and differential mode |
| `nrz` | Generic NRZ data | Bit rate, bit order, and polarity |
| `i2s` | I²S audio serial bus | BCLK, word-select, data, word width, alignment, and polarity |
| `can` | CAN/CAN-FD-style frames | Bit timing, identifiers, data bytes, CRC and frame fields |
| `lin` | LIN serial frames | Break, sync, protected identifier, data, and checksum |
| `midi` | MIDI 31.25 kbaud messages | Status/data bytes, running status, and channel messages |
| `ps2` | PS/2 keyboard/mouse bus | Clocked scan-code bytes and parity framing |
| `quadrature` | Rotary encoder A/B signals | Direction, position/count, and illegal transitions |
| `hdlc` | HDLC/bit-stuffed frames | Flag detection, bit unstuffing, payload, and CRC-16 |
| `jtag` | JTAG TAP transactions | TMS state transitions, IR/DR scans, and TDO/TDI bits |
| `infrared` | Common remote-control protocols | NEC, RC5, and RC6 pulse/Manchester decoding |
| `smbus` | SMBus transactions | I²C-compatible frames plus PEC validation and SMBus fields |
| `modbus_uart` | Modbus RTU over UART | CRC-16, function codes, exception frames, stacked on UART |

Existing UART, I²C, SPI, parallel, 1-Wire, PWM, RS-485, SWD, and decoder
framework documentation remains in [Decoder Implementations](backend/decoder-implementations.md).

These added decoders are software analysis features. They can decode imported,
mock, or physically captured waveforms; they do not imply that the MAX1000 has
a native CAN, I²S, LIN, MIDI, PS/2, or infrared electrical generator route.

## Bit Banger scripts, presets, and previews

The Generator page supports `bitbang`/`pattern` workflows in addition to the
framed UART, I²C, SPI, RS-485, and SWD generators. A symbol is two bits:

| Symbol bit | Physical output |
|---:|---|
| bit 0 | data/TX/MOSI/SDA |
| bit 1 | clock/SCL/SCLK |

Built-in deterministic presets are:

`idle`, `pulse`, `square`, `alternating`, `counter`, `walking`, and `prbs`.
The preset request uses `extra.preset` and optional `extra.count`.

JSON script steps provide repeatable multi-segment waveforms:

```json
{
  "symbol_rate": 1000000,
  "extra": {
    "script": [
      {"symbols": [3, 1, 0, 2], "gap_symbols": 8, "repeat": 4},
      {"symbols": [0, 3], "delay_s": 0.00001}
    ]
  }
}
```

Each step accepts `symbols` (values 0–3), `repeat`, and either
`gap_symbols` or `delay_s`; the entire expanded sequence is bounded by the
FPGA's 256-byte (1,024 two-bit symbol) generator FIFO. The frontend can preview TX/clock levels and
duration before sending. JSON scripts can be imported and exported from the
Generator page. `GET /api/generator/bitbang/presets` returns the preset list.

The software encoder library also provides reusable templates for UART, NRZ,
Manchester, SPI, I²C, RS-485, and SWD. Protocols that require more than two
physical wires are preview/decode capable unless the board route supplies the
required auxiliary pins.

The `square` preset now emits one symbol per level (`0,3,0,3,...`), so its TX
frequency is half the symbol rate. Previews and status use the hardware timing
model `sys_clk / (divider + 1.25)` and expose `actual_symbol_rate`, periodic
`output_frequency_hz`, `below_floor`, and `divider_width`. The current FPGA
advertises a 24-bit divider through metadata and can represent rates down to
roughly 6 symbols/s; the host still detects and supports older 16-bit images.

## Generator sweeps and self-test

The generator workflow is configure → generate → optionally capture → decode →
compare → pass/fail. The Generator page's
[timing margin sweep](generator-routing.md#timing-margin-sweep) runs each cell
of a one- or two-axis grid several times without retrying and keeps at most one
session per cell. The older one-request
`POST /api/generator/sweep-capture` expands configured variants and records one row
per case, including protocol, status, expected/decoded data, mismatch indices,
and error details. This powers the frontend generator matrix and backend
hardware smoke checks.

The route capability descriptor controls whether optional RS-485 DE and SPI
CS/MISO controls are shown. The backend validates routes before writing FPGA
registers. See [Generator Routing](generator-routing.md).

`POST /api/generator/send` accepts `live: true` for UART, RS-485, and Bit
Banger. This arms the FPGA repeat flag so the bounded FIFO pattern continues
through rolling-capture resets without host-timed re-kicks.
`POST /api/generator/stop` clears the repeating pattern.

## Waveform analysis and derived views

The Analog panel and waveform API now expose:

| Operation | API endpoint | Result |
|---|---|---|
| Spectrum / peaks | `/api/sessions/{id}/spectrum` | Frequency bins and detected peaks |
| Spectrogram | `/api/sessions/{id}/spectrogram` | Time-frequency magnitude slices |
| Cross-correlation | `/api/sessions/{id}/correlation` | Delay estimate and correlation data |
| Event correlation | `/api/sessions/{id}/event-correlation` | Analog/digital edge relationship |
| Envelope | `/api/sessions/{id}/envelope` | Min/max values in configurable bins |
| Threshold sweep | `/api/sessions/{id}/threshold-sweep` | Edge/event counts across voltage levels |

Analog processing also includes rise/fall time, overshoot, undershoot, noise,
crest factor, RMS, peak-to-peak, and thresholded frequency/duty measurements.
Digital processing includes period statistics, pulse statistics/histograms,
glitch count, transition rate, jitter, setup/hold, channel skew, and bus value
at cursor. Protocol measurements include packet/error/NACK counts, UART error
counts, byte rate, bus utilization, inter-packet gap, and response latency.

Derived threshold channels are separate from raw data: the raw waveform is
never modified. A threshold or filter creates a named derived channel that
can be used by decoders, triggers, measurements, and the viewer.

Analog math channels (**Math** in the Channels panel) are A - B or A + B of two
analog channels with a gain and units
([details](backend/waveform-service.md#analog-math-channels)).

## Session import and comparison

Sessions can be imported from JSON, CSV, or VCD. CSV/VCD import preserves
signal names and creates a normal session/waveform representation; imported
data can then use the same decoders, measurements, triggers, exports, and
visual analysis as a hardware capture.

The Sessions page compares two sessions through
`POST /api/sessions/{id}/compare/{other}`. It reports:

- settings differences and sample-count delta;
- optional sample alignment offset;
- whether digital data is identical;
- first divergence in each session;
- per-channel differences and summary counts.

Regression comparisons also report first-edge, mean-period, and median-period
deltas per channel. Existing-capture trigger searches can return the matching
decoder event window so the viewer can auto-scope to the relevant transaction.

## Headless capture jobs and bus health

`POST /api/capture/jobs` accepts normal capture settings and returns a job ID;
`GET /api/capture/jobs/{id}` can be polled until the resulting session is
available. The `queue-capture` CLI command wraps this workflow for unattended
bench and CI runs.

The protocol dashboard reports CAN frame load, arbitration IDs, CRC/ACK errors,
and LIN frame load, identifiers, and checksum errors when those decoders have
completed.

This is intended for regression, generator loopback, and before/after signal
investigation rather than analog calibration certification.

## Accelerometer live transport hardening

The accelerometer live path has one acquisition contract and two presentation
surfaces. The normal worker path decodes every ordered waveform packet. Only
React state commits and canvas paints are coalesced; packet decoding, sequence
tracking, and pose publication are not decimated. A module-worker failure uses
the backend's decoded pose stream as a fallback, so the main thread does not
duplicate the raw I²C decoder at high rates.

The primary endpoint is `/ws/accelerometer/waveform-binary`. The legacy
`/ws/accelerometer/waveform` JSON/base64 endpoint remains supported for older
clients and follows the same policy. Both endpoints maintain a bounded FIFO
per client (two pending chunks), preserve packet order for healthy clients,
remove slow clients, and explicitly close evicted sockets with retryable code
1013. This makes the frontend `onclose` reconnect path reliable and prevents a
shared drop-oldest queue from creating gaps for unrelated clients.

The live status model separates source health from browser transport health:
`source_backlog_samples` and `source_age_samples` describe FPGA/ring data;
packet count, sequence gaps, disconnects, frontend decode latency,
capture-to-publish, decode-to-publish, and WebSocket-to-render timing describe
the software path. These values must be reviewed independently when diagnosing
latency or loss.

Worker tests now exercise binary preference, legacy text fallback, packet order,
sequence-gap reset, reconnect behavior, and the waveform ACK mailbox. The
connected hardware checks are opt-in because they require an exclusive running
backend: `LIVE_HW_TEST=1` enables the frontend binary-packet check and
`MAX1000_LIVE_BACKLOG_TEST=1` enables the backend live backlog watch. See
[On-board LIS3DH Accelerometer](accelerometer.md),
[Frontend Workers](frontend/workers.md), and
[WebSocket & Diagnostics](backend/websocket-diagnostics.md).

## Coverage gate closure

The strict production coverage scope is fully exercised. On 2026-12-15 the
backend gate passes 1,438 tests (one hardware-gated test skipped) with 15,171
statements and 4,538 branches at 100%, the host gate 1,405 tests with 9,087
statements and 2,850 branches at 100%, and the frontend gate 752 tests (one
skipped) covering 6,498 statements, 4,940 branches, 1,805 functions and 5,513
lines at 100%. (The gate first closed on 2026-09-16 with 633 backend and 391
frontend tests.) The frontend TypeScript/Vite production
build also passes. These numbers are software evidence and do not replace the
separate HDL, timing, or physical-board gates.

## Trigger search and navigation

Hardware triggering covers the basic capture-engine edge/value controls and
the `Generic_Pattern_Trigger` serial/data pattern FSM. Software search adds
bus-value, byte, pulse-width, edge, sequence, decoder-error, and protocol-event
matching after capture. Trigger configuration supports threshold, polarity,
baud, value/mask, pulse width, qualification windows, holdoff, and occurrence
number.

The Trigger panel can search the first or nth occurrence and navigate previous
or next matches. The selected sample is sent to the waveform viewer so the
cursor and viewport jump to the match. The search API returns the match sample
or an explicit no-match result.

## Decoder quality and activity dashboard

After decoder execution, the backend stores a host-side quality score in the
range 0–1 on the decoder instance. It is a confidence indicator derived from
event count and warnings/errors; it is not a physical signal-integrity grade.
The Decoder panel displays it as a percentage when available.

The Capture page protocol dashboard aggregates decoder activity over capture
time and shows event density, error activity, and protocol summaries. It is a
navigation/triage aid; the underlying decoder event list remains authoritative.

## Command palette and keyboard controls

The AppShell command palette opens with `Ctrl+K` (or `Cmd+K`) and supports:

- navigation to all seven pages;
- start/stop capture;
- run the first available decoder on the active session;
- search the current trigger;
- export the active session as JSON;
- export an HTML report.

`Escape` closes the palette. The global space shortcut starts/stops capture
when the control lock permits it, and `Ctrl+S`/`Cmd+S` exports the active
session JSON. Text inputs and selectors do not consume these global shortcuts.

## Validation boundary

The software features have backend unit/branch coverage, frontend unit tests,
and Playwright mock coverage. The current physical-board regression validates
the FPGA acquisition/generator contract and protocols with available physical
partners; it does not turn every software decoder into an electrical test.
External fixtures are still needed for meaningful CAN, I²S, LIN, MIDI, PS/2,
infrared, JTAG, or SWD response validation.
