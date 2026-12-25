# OLS Logic Analyzer — User Guide

This page is a visual tour of the React/FastAPI application. The screenshots
were regenerated on 2026-09-16 at 1440×1400. Live images use the attached
MAX1000; workflow-only images use the deterministic Playwright fixture. The
live gallery asserts the exact selected session and a completed waveform load
before capture, preventing an older or still-loading canvas from being
mistaken for current evidence.

## Start here

For Windows users, open the portable executable produced by the packaging
workflow. It starts the frontend and backend together:

- [Windows desktop package](../../../desktop/README.md)
- [Windows packaging script](../../../desktop/build-windows.ps1)

For development, build the frontend once and start the backend from the
repository root:

```powershell
cd frontend
npm run build
cd ../backend
python run.py
```

Open the pairing link the backend prints at startup
(`http://127.0.0.1:8000/pair?token=...`). The backend only answers browsers that
carry its access token; the link signs this browser in with a cookie. If you
open the app without it, a **Pair this browser** screen asks for the token from
`data/access_token`. For a phone or tablet, scan the QR code on the
Diagnostics page from a browser that is already paired. The backend serves the
built frontend and owns the hardware connection, sessions, decoders, exports,
and WebSocket updates.

## First run: connect a device

Open **Device** from the left navigation. The page shows the detected devices,
the board capability summary, the digital pin pool, analogue inputs, and the
capture/trigger matrix.

![Device page showing the connected MAX1000](../../../frontend/test-results/screenshots/live-device-page.png)

Choose **Mock MAX1000 Analyser** when exploring the UI or running a demo. It
generates deterministic synthetic captures and exercises the same frontend and
backend paths as real hardware. Choose **MAX1000 OLS Logic Analyzer** when the
board and FTDI driver are connected.

The top status bar reports the active device, sample clock, capture state, and
current session. The bottom bar reports connection state, session count, and
connected clients.

## Capture and inspect a waveform

Open **Capture**, choose a hardware mode, sample rate, sample count, and
acquisition type. In mock mode, the **Mock scenario** selector provides UART,
I²C, SPI, RS-485, PWM, analogue, Manchester, SWD, and fault scenarios.

![Live mixed capture showing digital and analog lanes](../../../frontend/test-results/screenshots/live-mixed-analog-waveform.png)

Press **Capture** to create a session. The waveform viewer supports:

- fit, zoom, horizontal pan, and live view controls;
- channel visibility and ordering through **Channels**, which also adds filtered
  channels and analog math (**Math**: A - B or A + B with a gain and units; see
  [analog math channels](../backend/waveform-service.md#analog-math-channels));
- hardware/software trigger configuration through **Trigger**;
- decoder configuration and packet annotations through **Decoders**;
- measurements, analogue analysis, eye diagrams (digital or analog; pick an
  analog channel, optionally subtract a second one for a differential pair such
  as RS-485 A/B; the folded **Eye settings** section adjusts window width, bins,
  max traces and, for analog, hysteresis, trigger edge and holdoff), markers,
  exports, and raw
  inspection through the remaining side-panel tabs.

![The Math section: AIN3 - AIN1 added to a four-input capture on the board](../../../frontend/test-results/screenshots/analog-math-channel.png)

**High-speed few channels** takes 1, 2, 4 or 8 lines, once (**Single**, up to
200 MHz and 67,108,864 samples) or **Live**. **Analog — one channel** has an
**Analog input** menu for AIN3, AIN1, AIN4 or AIN6.

![One packed line captured once at 200 MHz while D0 streams UART](../../../frontend/test-results/screenshots/packed-single.png)

![The analog input menu: AIN4 (nothing wired to it) at 992.08 kS/s](../../../frontend/test-results/screenshots/analog-input-picker.png)

### Persistence

The **Persistence** tab works like a scope's persistence: it overlays every
pass of a channel, aligned on a rising or falling edge of the same or another
channel, and colours each point by how many passes went through it. Pick the
channels, press **Show persistence**, and change the fields at any time; the
picture starts again. Leave **Before** and **After trigger** blank for a window
of about two trigger periods. An analog trigger has a level (the channel's
threshold when blank).

While Live, new passes are added. **Fade** sets how fast old ones disappear:
1 s or 5 s (the time in which a pass drops to about a third), **Infinite** for
never, or **Off** to show only the current Live window. **Clear** empties the
picture. The view says when passes were missed, when no edge was found, and
when the Live window is shorter than the window asked for. Raise the capture's
sample count in that case.

![Persistence of a looping UART on D0, Live on the board](../../../frontend/test-results/screenshots/persistence-live.png)

Eye diagrams, spectra, spectrograms, envelopes, XY plots and event correlation
open as tabs above the waveform (the **Main view** strip) so the chart gets the
whole main area. Click **Waveform** to go back, the **×** on a tab to close it,
or **Show … in main view** in the panel to bring a closed one back. The spectrum
tab has a **Max frequency** setting (Auto zooms in on the strongest peaks). Tabs
go away when you open another capture. On a phone the setup panel closes when a
result opens, and the tab strip scrolls sideways.

The large waveform stays in the viewer store rather than React component state,
so the UI can inspect deep captures without copying the full sample buffer
through the component tree.

## Save and reopen captures

Every completed capture is stored as a session. Open **Sessions** to search,
open, duplicate, compare, delete, or import sessions.

![Session comparison workflow using deterministic captures](../../../frontend/test-results/screenshots/session-comparison.png)

Sessions retain device metadata, capture settings, channel metadata, trigger
configuration, decoder results, measurements, markers, diagnostics, and the
immutable waveform. Export formats include CSV, JSON, VCD, NPZ, and HTML
reports.

**Notes** are under each session's name. They are saved when you leave the box
or press Ctrl+Enter; Escape restores. If they were changed somewhere else in
the meantime you are asked which to keep. The search finds text in them.

![Editing a session's notes in place](../../../frontend/test-results/screenshots/session-notes.png)

**Markers** (side panel) have an **Edit** button: label, note, colour, kind
(bookmark, trigger, error, glitch) and position, as a sample number or a time.
Error and glitch markers are drawn red.

![Editing a marker: label, note, kind, colour and position](../../../frontend/test-results/screenshots/marker-edit.png)

## Unusual pulse widths

The **Dashboard** tab checks every shown digital channel and lists widths that
are rare and far from the ones the line repeats. Highs and lows are judged
apart; whole bit times and repeated idle gaps count as normal; the first and
last widths, cut off by the capture, are ignored. Unusual does not mean wrong.
Click a width to jump to it. Press **Refresh** after a Live capture.

![The Dashboard after a UART capture: no unusual widths on 16 channels](../../../frontend/test-results/screenshots/unusual-widths.png)

## Event-sequence trigger

On the **Trigger** tab, **Event sequence** takes ordered steps: an event type
and optionally a value in hex, compared with the event's byte, MOSI/MISO,
address, value or word. It is not a hardware trigger. After a single capture the
trigger marker is put on the first match once a decoder has finished; Live
modes do not apply it. The window limits how long after the first step the
others may start.

![An event sequence of two UART bytes, 0x48 then 0x65](../../../frontend/test-results/screenshots/event-sequence-trigger.png)

## Checks

The **Checks** tab tests the decoded events: the most error events (0 when left
empty, always checked), the fewest events, events that must occur (with field
values such as `byte=0x55`) and how long events may last. Choose one decoder or
all, then **Run checks**. The verdict is:

- **Passed**: every rule held;
- **Failed**: a rule was broken;
- **Not checked**: no decoder, one that has not finished or failed, no events,
  or a duration rule with no event of that type. It is not a pass.

The rules are kept in the browser. **Download JUnit XML** gives one test case
per rule, and **Copy spec as JSON** gives the `spec` for
`POST /api/sessions/{id}/validate` or `cli assert --spec`.

![Checks on a board capture: three rules, all passed](../../../frontend/test-results/screenshots/checks-panel.png)

## Generate protocol traffic

Open **Generator** to exercise a protocol route and optionally capture the
result through the same analyser path. The page is capability-driven: it
shows UART, RS-485, I²C, SPI, SWD, PWM, pattern, counter, PRBS, and Bit Banger
options according to the connected device.

![Signal generator page showing current hardware routes](../../../frontend/test-results/screenshots/generator-page-latest.png)

For a loopback check, select a protocol, enter the data and route pins, then
use **Send + capture** or **Run generator self-test**. The self-test stores the
capture as a normal session and compares decoded bytes or transactions with
the expected result.

![Live UART generator waveform and decoded bytes](../../../frontend/test-results/screenshots/live-generator-session-waveform.png)

For SWD, wire SWDIO, SWCLK and ground to the target with a pull-up (about
2.2 kohm, to the target's supply, never above 3.3 V) on both signals: they are
open drain. Set **SWCLK speed** (100 kHz by default), add requests as rows (or
use a preset) and press **Send and capture**: the result lists what each request
got back, read from the SWDIO pin. A list with a write needs a tick first,
because a failed capture is retried. See
[SWD requests](../generator-routing.md#swd-requests); no real SWD target has
been tested.

## Replay a captured waveform

Open the **Replay** tab beside **Export** to play one captured digital channel,
or two, back out of a pin. Choose the channel, the output pin (D0-D14 or the
PMOD pins) and the range: the current selection, or the whole capture. Press
**Preview** to see the capture and the replay drawn together with the report;
nothing is sent. **Play once** plays the range and then releases the pins,
**Loop until stopped** repeats it without a gap until **Stop**.

Outputs are push-pull. Signals are 3.3 V at most: never connect 5 V, or a line
that something else drives. Replayed bytes reach whatever is wired to the pin
and can change a device.

A replay holds at most 1,024 symbols, so a long range with short pulses is
refused. What is refused and reported is listed under
[Waveform replay](../generator-routing.md#waveform-replay). It has been
checked on the board with nothing connected to the pins, not with a receiving
device.

![Replay of a captured UART line: the capture and the replay drawn together, with the report](../../../frontend/test-results/screenshots/waveform-replay.png)

## Inspect the on-board accelerometer

The diagnostics workflow can create a live LIS3DH `WHO_AM_I` capture using
the on-board sensor pins. The resulting session contains the physical bus
waveform and decoded `0x0f` register / `0x33` response transaction.

![Live LIS3DH waveform and decode](../../../frontend/test-results/screenshots/live-accelerometer-session-waveform.png)

## Test a wired MCP4725 DAC

Open **Hardware lab → MCP4725 DAC**. The wiring measured on 2026-11-16 uses SDA
D3 (J1/12), SCL D4 (J1/13), VOUT AIN4 (J1/6), 3.3 V, and common ground (the
2026-09-28 record lists SDA and SCL the other way round). The card opens with
SDA D5, so select D3. Set
the actual address (verified board: `0x60`) and match the selected I²C and
analogue pins to your wiring. Run **Run three-point test** to check voltages and
physical ACKs; then choose a shape and **Run waveform and save trace**.

![Wired 24-step DAC sine check](../../evidence/mcp4725-fast-2026-09-28/02-twentyfour-steps-0_25hz.png)

**Open scope trace** loads the saved session. On hardware its displayed levels
were measured before the timed run and replayed at the measured write cadence;
the trace is not a simultaneous fast analogue capture. Mock mode labels its
synthetic results **SIMULATED**. See the [wiring and limits guide](../mcp4725.md)
and [physical screenshots](../../evidence/mcp4725-fast-2026-09-28/README.md).

## Other Hardware lab apps

The **Hardware lab** page is a launchpad of eight apps; an app keeps running
while another is open. Besides the accelerometer and the MCP4725:

- **GP8600 DAC**: set, sweep or loop a 0-5/10 V or 0-20 mA output and watch it
  live. Its output reaches 12 V, so it is read through a divider; see the
  [GP8600 guide](../gp8600.md) before wiring it.
- **MAX6675 thermocouple logger**: up to four channels with alarms, notes and
  CSV export; see the [MAX6675 guide](../max6675.md).
- **MAX485 RS-485 module**: send and scope the A/B bus, monitor it, or bridge
  it to a COM port; see the [RS-485 guide](../rs485-module.md).
- **I2C bus tool**: scan for devices, read and write registers, clear a stuck
  bus. The bus needs pull-ups, and a write can change a device; see the
  [guide](../i2c-tool.md).
- **SPI bus tool**: send and read bytes in any of the four modes. CS and SCLK
  need pull-ups, sending can change a device, and some mode 0 and 1 set-ups need a tick; see the
  [guide](../spi-tool.md).
- **Machine-in-loop emulator**: protocol presets, commands, register map and
  TX/RX waveforms.

## Other pages

| Page | Purpose |
|---|---|
| **Hardware lab** | Launchpad of the eight device and protocol-test apps above |
| **Diagnostics** | Inspect backend logs, device state, debug information, and self-tests |
| **Settings** | Manage control lock, virtual serial bridge, layouts, and app preferences |

## Hardware versus mock mode

Mock mode is intended for UI exploration, automated tests, and protocol
workflow development. It does not validate electrical timing or the FTDI/FPGA
transport. Real hardware mode requires:

1. the MAX1000 connected over FTDI;
2. the Windows FTDI D2XX driver installed;
3. the `ftd2xx` Python wrapper included in the packaged build or installed in a
   development environment.

The UI exposes the device capability contract rather than pretending that a
route is available. Hardware-limited features remain labelled as such in the
Device, Capture, and Generator pages.
