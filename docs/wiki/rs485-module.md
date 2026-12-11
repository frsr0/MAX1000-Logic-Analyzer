# MAX485 RS-485 module

The **Hardware lab → MAX485 RS-485 module** app works with the common MAX485
breakout (DI, DE, RE, RO logic pins; A and B bus terminals). It sends bytes or
listens, captures A and B on two analog inputs, and decodes them as async
serial, with optional Modbus RTU frames. The mock device runs the same flow
with a synthetic bus.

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

Inputs other than AIN3 + AIN1 capture about 21 ms at most, so use AIN3 + AIN1
for slow baud rates or long messages.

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
needs image generation 8 and captures about 21 ms at most. If RE is wired to DE
or to GND on the board, set RE to not connected.

## How a run works

- **Send:** the generator repeats the message on DI with RE low, and DE high
  while it runs. With RE not connected, DE is the second generator output and
  RO is silent while sending (the module disables its receiver). A run passes
  when the bytes sent are decoded from A/B.
- **Listen:** DE and RE are held low for the window you choose. DI is not
  driven.
- **Wait for a signal (live)** is the app's default capture. DE and RE are held
  low and the analog inputs are streamed. The capture starts 2 ms before
  |A − B| first exceeds the trigger level (volts at the bus) and ends once it
  has stayed under it for the quiet time, up to the longest capture (2 s). With
  nothing over the level before the give-up time, the idle bus is shown. A send
  is put on the bus once, after the capture has armed, so the decode can hold a
  partial repeat and noise from pins that float while it is switched (seen to
  garble sends at 115200; a fixed window does not). RO is captured only with A and B on AIN3 and AIN1 and at 38400
  baud or less; other inputs stream the two analog channels alone.
- **Fixed window** captures a set time instead, with RO on any inputs.
- A and B are sampled at up to 496 kS/s each, so 2400 to 115200 baud. Images
  before generation 7 sample ten times slower and refuse the faster rates.
- "Repeat" runs again every 250 ms without saving. A single run saves a
  session you can open in the Capture view.

Polarity follows the MAX485: A above B is a 1 (idle). "Auto" also tries the
swapped order.

## Bus monitor

"Start monitoring" listens on RO without sending, with DE and RE held low, and
logs every frame as it happens: its time, bytes and text, and with "Check
frames as Modbus RTU" the address, function and CRC. Nothing is missed between
frames. Only RO is needed; A and B are not recorded.

A frame ends after a quiet gap of 3.5 characters (adjustable); above 19200 baud
the gap is at least 1.75 ms, as Modbus RTU defines it, so frames closer than
that are joined. The app keeps the last 5000 frames until it restarts, shows
1000 and exports them as CSV. The monitor owns the hardware while it runs.

Over MCP: `rs485_monitor_start`, `rs485_monitor_log` (pass `next_since` back for
newer frames) and `rs485_monitor_stop`.

On the board, with the module sending the test frames itself, frames at 9600,
38400 and 115200 baud were logged exactly and split correctly. It has not
watched a second device.

## COM port bridge

Another program can send and receive on the bus through a virtual COM pair.
Windows has none of its own: install [com0com](https://com0com.sourceforge.net/)
(a signed build), create a pair under Settings or in its SetupG tool (for
example COM20 and COM21), start the bridge on one end and open the other in your
program.

- Bytes from the port are sent on DI with DE high, up to 80 at a time. Bytes on
  RO are decoded and written to the port. DI and RO must be wired.
- The bus runs at the app's baud rate, parity and stop bits. A virtual pair
  ignores the settings your program chooses.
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
| `rs485_open` | Take the bus at a baud rate and pins; `echo` returns your own bytes |
| `rs485_send` | Send up to 80 bytes (hex or text) and return the reply |
| `rs485_receive` | Wait for the next bytes heard |
| `rs485_status` | Open or not, byte and error counts |
| `rs485_close` | Release the hardware |
| `rs485_scope` | One A/B voltage capture with decode, saved as a session |

It is the COM bridge with a buffer in place of the port, so the same limits
apply. CRCs are not added to what you send. `rs485_scope` needs the bus closed.

On the board, through an MCP client over stdio with echo on, text and a Modbus
request came back exactly, and `rs485_scope` passed a triggered send.
