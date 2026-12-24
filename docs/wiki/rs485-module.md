# MAX485 RS-485 module

The **Hardware lab → MAX485 RS-485 module** app works with the common MAX485
breakout (DI, DE, RE, RO logic pins; A and B bus terminals). It sends bytes or
listens, captures A and B on two analog inputs, and decodes them as async
serial, with optional Modbus RTU frames. The mock device runs the same flow
with a synthetic bus.

![The app's settings, with the pins and analog inputs of a wired board](../images/rs485/settings.png)

A send that waits for a reply on a real board (none came: nothing else is on the
bus), with A and B on AIN4 and AIN3 decoded under the trace:

![A hardware send: A and B, A − B with the decoded bytes, and the transcript](../images/rs485/send-hardware.png)

On the board (image generation 10), with RO, RE, DE and DI on PMOD/1–4:

- A send was read back byte for byte on RO at 9600 and 115200 baud.
- With A on AIN4 (J1/6) and B on AIN3 (J1/5), ratio 2, both lines swung 1.6–4.8 V
  in opposite directions. Sends at 9600, 38400 and 115200 baud decoded from A/B
  and from RO together, and RO lined up with the bus within one sample (2 µs).
- With the same wiring, waiting for a signal caught sends at 2400, 9600 and
  38400 baud; at 115200 about half the runs decoded.
- The mixed capture with both A/B inputs wired (AIN3 + AIN1) has not been run on
  a board.

An unconnected analog input mirrors whichever input was converted before it, so
a signal there does not prove a wire. The app fails a run whose A and B move
in the same direction.

With RO connected, a fixed window on inputs other than AIN3 + AIN1 is about 21 ms
at most, so use AIN3 + AIN1 (or leave RO unconnected) for slow baud rates or long
messages.

## Voltages first

The MAX485 is a 5 V part. The MAX1000 pins and analog inputs take 3.3 V at
most.

- RO swings to the module's supply. With the module on 5 V, divide it: 1 kΩ
  from RO to the FPGA pin, 2 kΩ from the pin to GND.
- Feed A and B to the analog inputs only through equal dividers. Two 10 kΩ
  resistors per line give ratio 2, the app's default (up to 6.6 V on the bus).
  Voltages below ground are clipped at 0 V.
- DI, DE and RE can be driven by the FPGA's 3.3 V outputs directly.
- Add 10 kΩ from DE to GND. The FPGA releases the pins between runs.

## Wiring

| Module | Default in the app |
|---|---|
| RO | PIO_01 (PMOD/1) |
| RE | PIO_02 (PMOD/2) |
| DE | PIO_03 (PMOD/3) |
| DI | PIO_04 (PMOD/4) |
| A | AIN3 (J1/5), through a divider |
| B | AIN1 (J1/3), through a divider |

All are selectable. RO can be any of D0–D14 or PIO_01 (the pins a capture
samples). A and B can be any two analog inputs; a pair other than AIN3 + AIN1
needs image generation 8, and with RO connected a fixed window is about 21 ms at
most. If RE is wired to DE
or to GND on the board, set RE to not connected.

## The screen

The action, baud rate, bytes to send and the buttons are always shown. The rest
is in three folds, each with a summary line: **Wiring** (open on first use),
**Serial format** and **Capture and decoding**.

A run is not saved until you press **Save as session**. Changing the baud
rate, serial format or threshold decodes the same capture again, without a new
run; only the latest capture is held.

With DI and DE wired, the monitor has a line to send from. The message is logged
as sent and its echo on RO is left out. It must fit in one burst.

## Serial format

Every part of a character is set in the app, and over MCP. The same format is
used to send, to decode A/B and RO, by the bus monitor and by the bridge.

| Setting | Range | Default |
|---|---|---|
| Baud rate | 50–500000 | 9600 |
| Start bits | 1–16 | 1 |
| Data bits | 1–32 | 8 |
| Parity | none, even, odd, mark, space | none |
| Stop bits | 0.5–16, in halves | 1 |
| Bit order | least or most significant first | least |
| Logic levels | idle high, or idle low with every bit flipped | idle high |
| Gap between words (bits) | 0–200 | 0 |
| Driver idle before and after (bits) | 0–400 | automatic |

Over 8 data bits, type each word as its own hex group, such as `101 03 A5`.
The A/B scope needs at least four ADC samples a bit, so a rate its capture
cannot sample is refused (see the wiring and run notes for the limits). A send
is limited by the generator's 1024-symbol FIFO and to 64 words. A COM port
carries 8 data bits at most; the MCP bus has no such limit. Modbus RTU checks
apply to 8-bit data.

On the board, with the module sending to itself, 1, 3, 12, 16 and 32 data bits,
0.5 and 3.5 stop bits, 2 and 4 start bits, gaps and driver idle times, and 50,
300 and 500000 baud were all read back exactly on RO.

## How a run works

- **Send:** the generator repeats the message on DI with RE low, and DE high
  while it runs. With RE not connected, DE is the second generator output and
  RO is silent while sending (the module disables its receiver). A run passes
  when the bytes sent are decoded from A/B.
- **Send and wait for a reply:** the message goes out once and DE drops one idle
  bit after it (or after **Driver idle after**, if you set that), so a prompt
  device is not talked over. The capture carries on. It stops after the bus has been quiet for
  **Wait for a reply** (1–1500 ms, default 200), so that setting is both how long
  to wait for an answer and how long a gap ends it. This always uses the live
  capture. The result lists the reply separately, with the delay to its first
  good byte.
- **Listen:** DE and RE are held low for the window you choose. DI is not
  driven.
- **Wait for a signal (live)** is the app's default capture. DE and RE are held
  low and the analog inputs are streamed. The capture starts 2 ms before
  |A − B| first exceeds the trigger level (volts at the bus) and ends once it
  has stayed under it for the quiet time, up to the longest capture (2 s). With
  nothing over the level before the give-up time, the idle bus is shown. A send
  is put on the bus once, after the capture has armed, so the decode can hold a
  partial repeat and noise from pins that float while it is switched (seen to
  garble sends at 115200; a fixed window does not). RO is captured only with A and B on AIN3 and AIN1 and at 62000
  baud or less; other inputs stream the two analog channels alone.
- A message that takes longer to send than the longest capture is refused.
- A run holds the hardware. While one is waiting, **Stop** appears beside the
  send button; the Capture page's Stop, Space and disconnecting end it too.
- **Fixed window** captures a set time instead, with RO on any inputs.
- A and B are sampled at up to 496 kS/s each, so the scope reads up to 124000
  baud (four samples a bit). Slow rates are limited by how long a capture can
  be. Images before generation 7 sample ten times slower and refuse the faster
  rates.
- "Repeat" runs again every 250 ms without saving. A single run saves a
  session you can open in the Capture view.

Polarity follows the MAX485: A above B is a 1 (idle). "Auto" also tries the
swapped order.

RO is not needed for the scope: the message and the reply are both decoded from
A and B. Its lane appears under the trace only when the capture holds it. The
bus monitor and the bridge listen on RO and do need it.

## Modbus requests

**Board status (2026-12-24):** the frames were checked on the board from the signal
generator. Sending through this app and reading a real device's reply have not
been: replies are tested against published example frames and the mock device.

Open **Modbus request** to build a frame from fields instead of typing hex:
unit id (0–247; 0 broadcasts and is allowed for writes only), function, start
address, and a count or the values. Numbers are decimal or `0x` hex. Addresses
are the protocol's zero-based ones: holding register 40001 is address 0. The
exact bytes, CRC included, are shown before anything uses them.

| Function | Takes | Most at once |
|---|---|---|
| 01 Read coils, 02 Read discrete inputs | how many | 2000 |
| 03 Read holding, 04 Read input registers | how many | 125 |
| 05 Write single coil | on or off (`FF00` / `0000`) | 1 |
| 06 Write single register | 0–65535 | 1 |
| 0F Write multiple coils | 0/1 values, packed lowest bit first | 1968 |
| 10 Write multiple registers | values | 123 |

A frame is never sent in part. Longer ones than the send path holds are refused,
which limits writes in 8N1, 8E1 and 8N2 alike:

| Send path | Longest frame | 10 (registers) | 0F (coils) |
|---|---|---|---|
| RS-485 app run (send and wait) | 64 bytes | 27 | 440 |
| Bus monitor, open bus over MCP | 80 bytes | 35 | 568 |
| Signal Generator (8N1 only) | 101 bytes | 46 | 736 |

Long gap, lead or trail settings lower the first two. A reply to a large read is
not held to these limits, but it must arrive within the longest capture.

- **Fill send box** puts the frame in the send box. In the app, "Listen only"
  becomes "Send and wait for a reply". The monitor has the same form; its reply
  appears in the log.
- **Send and wait for reply** sends the frame once as an exchange and reads the
  reply against the request. Values are shown only if the CRC, unit, function,
  byte count or echo all match. Otherwise the reason is given: no reply, the
  exception by name, wrong CRC, unit, function or byte count, a short reply,
  framing errors, or extra bytes after the reply. If the request itself is not
  read back on A/B, no reply can be told apart and the app says so.
- Modbus RTU needs 8 data bits; another format is refused.
- Functions 05, 06, 0F and 10 change the device. The form sends each press once.
  When the send box holds a write, **Repeat** and a fixed-window send (which
  loops the message) are off until you tick "Allow this write to be sent more
  than once". Editing the box clears the tick.
- On the mock device the exchange answers with a made-up, correctly framed
  reply, marked SIMULATED.

## Transcript and display formats

Each run adds lines under the waveforms: what was sent (TX) and what was heard
(RX), with their times. An exchange says how long the reply took, or "no
reply"; a send says if it was not decoded back. The transcript keeps the last
500 lines until you clear it or reload the page.

**Show decoded data as** picks any of hex, binary, decimal and ASCII. Each adds
a column to the transcript and the monitor's log, and the first ticked one,
in the order shown, labels the words on the waveform. The choice is remembered. The monitor's CSV
export is not affected.

![A send and its reply in hex, binary and ASCII, from the simulated device](../images/rs485/exchange-simulated.png)

That picture is from the mock device, which answers 5 ms after the message. On
the board, with nothing else on the bus, an exchange reports no reply; replies
were checked by having the module send the answer itself. With no answer, an
occasional single bad byte has been seen where the driver lets go (at 1200 and
38400 baud); it is marked as an error and left out of the reply.

## Bus monitor

"Start monitoring" listens on RO without sending, with DE and RE held low, and
logs every frame as it happens: its time, bytes and text, and with "Check
frames as Modbus RTU" the address, function and CRC. Nothing is missed between
frames. Only RO is needed; A and B are not recorded.

A frame ends after a quiet gap of 3.5 characters (adjustable); above 19200 baud
the gap is at least 1.75 ms, as Modbus RTU defines it, so frames closer than
that are joined. The app keeps the last 5000 frames until it restarts, shows the
newest 1000 and exports all 5000 as CSV. The monitor owns the hardware while it
runs.

![The bus monitor's frame log, from the simulated device](../images/rs485/monitor-simulated.png)

Over MCP: `rs485_monitor_start`, `rs485_monitor_log` (pass `next_since` back for
newer frames) and `rs485_monitor_stop`.

On the board, with the module sending the test frames itself, frames at 9600,
38400 and 115200 baud were logged exactly and split correctly. It has not
watched a second device.

## Who holds the pins

While the monitor, the bridge or a run is using the module, the Signal
Generator page and the generator's MCP tools are refused, since DE and RE are
held by the generator. The monitor and bridge in turn will not start while a
generator pattern is running. Disconnecting the device stops them. One started
over MCP shows in the app within a few seconds, and the Hardware lab tile says
"monitoring" or "bridging".

## COM port bridge

Another program can send and receive on the bus through a virtual COM pair.
Windows has none of its own: install [com0com](https://com0com.sourceforge.net/)
(a signed build), create a pair under Settings or in its SetupG tool (for
example COM20 and COM21), start the bridge on one end and open the other in your
program.

- Bytes from the port are sent on DI with DE high, up to 80 at a time (fewer for
  long formats). Bytes on RO are decoded and written to the port. DI and RO must
  be wired.
- The bus runs at the app's serial format, with 8 data bits at most. A virtual
  pair ignores the settings your program chooses.
- Each direction can take about 50 ms longer than a real adapter, and a message
  over 80 bytes goes out in pieces with a gap between them, which a Modbus RTU
  device reads as two frames.
- Your own bytes are heard back on RO (RE stays low) and are removed unless
  "Echo my own bytes back" is on.
- Put 10 kΩ from DE and from RE to GND: the pins float for a moment around each
  send.
- While it runs, the bridge owns the hardware: captures and the other apps wait.

On the board, with a stand-in for the port and echo on, 8, 40 and 200 byte
messages came back exactly at 2400, 9600 and 115200 baud. It has not been run
through a com0com pair or against a second RS-485 device.

## Over MCP

An MCP client needs no COM port or driver. Connect it to the running app at
`/mcp/` with the access token, then `connect_analyser`.

| Tool | What it does |
|---|---|
| `rs485_open` | Take the bus with a serial format and pins; `echo` returns your own bytes |
| `rs485_send` | Send up to 80 words (hex or text; fewer for long formats) and return the reply |
| `rs485_receive` | Wait for the next bytes heard |
| `rs485_status` | Open or not, byte and error counts |
| `rs485_close` | Release the hardware |
| `rs485_scope` | One A/B voltage capture with decode, saved as a session; `action` `exchange` also returns `reply` and `reply_after_ms` |

| `rs485_monitor_send` | Send while the monitor runs (start it with `di_pin`) |
| `modbus_request` | Build a Modbus RTU request, send it once and return the parsed reply; `send` false only builds it |

`modbus_request` uses the open bus if `rs485_open` was called, in that format.
Otherwise it runs one exchange with `config` (the `rs485_scope` keys) and saves
a session.

### What the app shows while an agent works

Every MCP tool is announced to open app windows over `agent_activity` (all but
`show_app_page`, which only moves the window). A banner under the top bar, "AI
agent (MCP)", shows what it is doing, what it was asked, what came back and how
it ended. It stays until dismissed, and **History** lists the last 100 actions
since the window opened. The app moves to the page being worked on: the Hardware
lab's RS-485 screen for `rs485_*`, the Capture page for captures. A tool that
makes or reads a capture opens its session.

- `rs485_scope` draws its A, B and A − B waveform with the decoded bytes in the
  RS-485 screen, and adds its transmit and reply to the transcript.
- While the bus is open (`rs485_open` or the monitor) the screen draws the
  latest burst on **RO**, with each byte labelled and the ones the app sent
  marked. The open bus streams RO only, so A and B are not drawn; run a scope for
  those. The same view shows for the app's own monitor and COM bridge.
- Everything sent and heard on the open bus is added to the transcript under the
  waveform, whether an agent or this window opened it.

This works over the app's HTTP `/mcp/`; an MCP client over stdio is a separate
process with no window to tell.

It is the COM bridge with a buffer in place of the port, so the same limits
apply. CRCs are not added to what you send. `rs485_scope` needs the bus closed and the monitor stopped.

On the board, through an MCP client over stdio with echo on, text and a Modbus
request came back exactly, and `rs485_scope` passed a triggered send.

## Web API

The app's screen uses these. All need the access token, and the ones that touch
the hardware need the control lock.

| Route | What it does |
|---|---|
| `POST /api/mil/rs485/run` | One capture: `action` is `listen`, `send` or `exchange` |
| `POST /api/mil/modbus/build` | `request` (and optionally `path`, `format`) to frame bytes and fields; no control lock |
| `POST /api/mil/modbus/parse` | `request` and `reply_hex` to a checked reply; no control lock |
| `POST /api/mil/modbus/transact` | `request` and run `config`: build, one exchange, parse |
| `GET /api/mil/rs485/bridge` | Bridge status |
| `POST /api/mil/rs485/bridge/start`, `.../stop` | Open or close the bridge on a COM port |
| `GET /api/mil/rs485/monitor?since=&limit=` | Logged frames after `since`, and status |
| `POST /api/mil/rs485/monitor/start`, `.../stop`, `.../clear` | Run or empty the monitor |
| `POST /api/mil/rs485/monitor/send` | Send `data_hex` while it runs |
| `POST /api/mil/rs485/decode` | The held capture decoded with another format; `config.save` keeps it as a session |
| `GET /api/mil/rs485/last` | The latest run or decode, for a window that did not ask for it |
| `GET /api/mil/rs485/trace` | The latest burst on RO while the bus is open |

The request fields are the app's settings; `backend/app/mil/rs485.py`,
`rs485_bridge.py` and `rs485_monitor.py` define them.
