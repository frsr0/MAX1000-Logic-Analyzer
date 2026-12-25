# Generator Routing and Bit Banger Contract

The generator is a host-encoded symbol engine. The host converts protocol
frames into 2-bit symbols, the FPGA's `Bit_Engine` shifts them at the selected
divider, and the top-level pin mux routes the two symbol bits to physical pool
entries.

## Signal path

```text
frontend GeneratorConfig
        ↓ REST
backend capability validation/controller
        ↓ host driver
bit_bang.py → 256-byte (1,024 two-bit symbol) generator FIFO → Bit_Engine
                                      ├─ Out_0: data/MOSI/SDA
                                      └─ Out_1: clock/SCLK/SCL
                                          ↓ OLS_SDRAM_Top pin mux
                                      26-entry physical pin pool
```

The second output is only driven onto its pin when the pair, I²C or SPI flag
is set in `REG_GEN_DATA`; otherwise the pin floats. The backend sets the SPI
flag for raw Bit Banger sends that have a second pin of their own.

The base two outputs are selected by `REG_GEN_PINS`:

| Register | Bits | Meaning |
|---|---:|---|
| `0x32` | 4:0 | TX/data/MOSI/SDA pool pin |
| `0x32` | 12:8 | SCL/clock/SCLK pool pin |

`REG_GEN_BAUD` (`0x31`) is 24 bits in the current image. Metadata response
byte 9 bit 0 advertises that width; the host falls back to 16 bits for older
images. The on-wire symbol rate is `sys_clk / (divider + 1.25)` because of the
Bit Engine's divider and byte-boundary pipeline timing.

## Auxiliary routes

`REG_GEN_AUX_PINS` (`0x35`) adds optional routes without changing the two
legacy generator outputs:

| Bits | Field | Meaning |
|---:|---|---|
| 4:0 | DE pin | RS-485 direction-control pool pin |
| 5 | DE enable | Drive DE high while the generator is busy |
| 12:8 | CS pin | SPI chip-select pool pin |
| 13 | CS enable | Drive CS low while an SPI burst is active |
| 20:16 | MISO pin | SPI input pool pin |
| 21 | MISO enable | Sample this pool pin as SPI MISO |

The host writes zero to the unused fields. SPI configuration rewrites the
whole register on every capture so a previous CS route cannot leak into a
later operation.

`REG_GEN_CAPTURE_AUX` (`0x45`) selects direct fast-path capture channels:

| Bits | Field | Meaning |
|---:|---|---|
| 3:0 | CS capture channel | Logical capture channel for CS |
| 4 | CS capture enable | Enable direct CS insertion |
| 11:8 | MISO capture channel | Logical capture channel for MISO |
| 12 | MISO capture enable | Enable direct MISO insertion |

This separate register is important in the FAST build: the runtime general
pin-map write path is intentionally frozen for timing/safety, so SPI auxiliary
signals must enter the capture mux directly. The route is synchronized into
the fast clock domain before sampling.

## Physical pool

| Pool indices | Board connection |
|---:|---|
| `0..14` | MKR_D0..MKR_D14 |
| `15..22` | PMOD[0]..PMOD[7] |
| `23` | LIS3DH `SEN_SDO` |
| `24` | LIS3DH `SEN_SDI` |
| `25` | LIS3DH `SEN_SPC` |

Pins are validated by the backend as `0..25`. Auxiliary pins must not overlap
the protocol's two primary outputs. CS and MISO capture channels must be
distinct logical channels `0..15`.

## Route behavior by protocol

### UART

One output is generated on `tx_pin`. Capture loopback is available when the
physical output is connected to a capture input.

### RS-485

`tx_pin` and `scl_pin` represent the A/B generator outputs. `extra.de_pin` is
optional. When enabled, the FPGA drives DE high for the active Bit_Engine
burst and releases it after completion. The route descriptor advertises
`internal_de_timing` and `de_pin`.

### SPI

`tx_pin` is MOSI and `scl_pin` is SCLK. `extra.cs_pin` optionally selects a
GPIO CS output. If omitted, the board-specific sensor CS behavior remains
available. `extra.miso_pin` selects a GPIO input; the board's sensor SDO is
pool pin `23` and is the default hardware input route.

`extra.cs_capture_channel` and `extra.miso_capture_channel` select where the
auxiliary signals appear in the captured 16-bit sample word. The backend
rejects duplicate capture channels or pins that overlap MOSI/SCLK.

### I²C, SWD, and Bit Banger

I²C and SWD use the two base outputs and their protocol-specific host symbol
encoders, both open drain (see [SWD requests](#swd-requests) for the pull-ups).
Bit Banger exposes the raw bounded symbol list and drives push-pull: it cannot
hear a target on the line it drives.

## SWD requests

**No real SWD target has been tested.** The form, the checks, the pin routing
and the answer display are tested with the mock device and fakes. On the board,
with nothing connected to D0 and D1 (2026-12-24), the SWDIO channel followed the
open-drain pin and every request at 10 kHz to 1 MHz read "no target answered".

![The SWD request form on the board with no target connected](../../frontend/test-results/screenshots/swd-request-form.png)

### Wiring

Connect SWDIO, SWCLK and ground to the target. On the SWD route both signals are
**open drain**: the board only pulls them low, so **both need a pull-up to the
target's supply, never above 3.3 V**. D0-D14 have only the FPGA's weak pull-ups,
and many targets have a pull-down on SWCLK that a weak pull-up cannot beat, so
fit about 2.2 kohm from each line to the target's supply. No series resistor is
needed.

### Speed and capture

SWCLK is the generator's `baud` field (**SWCLK speed** on the page), 100 kHz by
default and at least 763 Hz, the slowest the 16-bit divider does. Faster clocks
need faster edges than a pull-up may give. The capture needs at least 10 samples
per SWCLK period, so a coarser one is refused; its length is raised to hold the
whole burst. An FPGA image without the unlimited generator capture also refuses
a burst longer than 50 ms.

### What the capture records

The SWDIO capture lane is the **pin** itself, so it shows the target as well as
the host. SWCLK's lane, and one spare lane (the lowest free one) holding what the
host drove on SWDIO, are copies of the generator's outputs, not of the pins: a
SWCLK that never rises on the wire looks normal there. Pins 0-22 can be used; a
pin above 15 is recorded on a free lane. The decoder reads SWDIO just before each
rising SWCLK edge, because a target changes it on that edge. The routes are
released after every capture, failed or stopped ones too.

A line that stays low is reported as "SWDIO stays low: pull-up missing or line
held".

### Requests

`extra.requests` is a list of `{"ap", "read", "addr", "data"}`; `addr` is 0, 4,
8 or 12 and `data` is an unsigned 32-bit number. The page edits the list as
rows or, under **Edit as JSON**, as text. The API, MCP `send_generator` and both
encoders refuse anything else, and an empty list.

| Address | DP read | DP write | AP (MEM-AP bank 0) |
|---|---|---|---|
| `0x0` | DPIDR | ABORT | CSW |
| `0x4` | CTRL/STAT | CTRL/STAT | TAR |
| `0x8` | RESEND | SELECT | (none) |
| `0xC` | RDBUFF | TARGETSEL | DRW |

The DP names and the MEM-AP offsets were compared with OpenOCD's
`arm_adi_v5.h`, not with the Arm ADIv5 specification itself.

Every send starts with a line reset (after the JTAG-to-SWD sequence, if that is
ticked), and a target expects a DPIDR read first, so the presets that do more
start with one. AP reads are posted: the value arrives with the next AP read or
with a read of RDBUFF.

One burst holds 7 requests with JTAG-to-SWD and 8 without on the SWD route, and
the same in the [Bit Banger template](#bit-banger-swd-template) at its default
cycle counts (IDCODE discovery uses one). A longer list is refused and nothing
is sent.

**Send and capture** retries a run that does not pass (no transfer decoded, or a
bad answer when `extra.expect_target_response` is set), and the retry sends every
request again, writes included. The page therefore wants a tick before a list
with a write can be captured, swept, streamed or left looping. The REST and MCP
calls do not ask.

The result has one row per request, matched to the decoded transfers in order.
A read has a value only when the ACK was OK; a released line is reported as "no
target answered", not as `0xFFFFFFFF`. The mock device's answers are simulated:
it returns DPIDR `0x2BA01477`, echoes power-up requests as acknowledged in
CTRL/STAT, and gives 0 for other reads unless the request's `data` says otherwise.

### Bit Banger SWD template

The template is an exerciser for decoders, not a way to talk to a target. It
plays **both sides**: it drives each request's `ack` (default OK) and, for an
acknowledged read, its `data` (0 unless given, set under **Edit as JSON**; no
simulated DPIDR or CTRL/STAT values are filled in). It drives SWDIO push-pull
throughout, so **do not connect it to a real target**: both would drive the
line. Use the SWD route for a target.

It is built from the same packets as the SWD route, at 2 symbols per SWCLK
cycle, so **SWCLK is half the symbol rate**. As on the route the data phase is
clocked whatever the ACK, with SWDIO high for a read nobody acknowledged.

| Option | Default | Meaning |
|---|---|---|
| `jtag_to_swd` | on | line reset, `0xE79E`, then the line reset |
| `line_reset_cycles` | 56 | SWDIO high per reset; anything below 50 is sent as 50. Each reset is followed by 4 idle cycles |
| `idle_cycles` | 8 | SWDIO low after every packet; 0 runs packets back to back |
| `turnaround_cycles` | 1 | both turnarounds of each packet; the decoders here assume 1 |
| `idcode_discovery` | off | a DPIDR read in front |
| `repeat` | 1 | the whole pattern again |

With the defaults 7 requests fit with JTAG-to-SWD and 8 without.

### Passive captures with WAIT or FAULT

After OK a transfer always has its data phase. After WAIT or FAULT it has one
only if the debugger turned overrun detection on; without it the turnaround is
followed by idle clocks or the next request. This generator always clocks the
data phase.

The SWD decoder's **Data phase after WAIT/FAULT** setting
(`wait_fault_data_phase`; `data_phase` on the host's `decode_swd`) says which:

- `always` - overrun detection is on. The send-and-capture route sets this.
- `never` - it is off.
- `auto` (default, also for decoders saved without the setting) - judged for each
  transfer, so one capture may mix the two.

A transfer without a data phase has no data and no parity result: an empty cell
in the table and the CSV, `null` in JSON.

`auto` reads on from both places and takes the reading that makes sense for
longer, looking up to 1024 clocks ahead. A reading stops making sense where,
after idle lows, something starts that is neither a line reset nor a valid
request with an ACK of OK, WAIT, FAULT or none, or where an OK transfer has wrong
data parity. Wrong parity on a waited write counts against it having data. A tie
means no data phase, so that no value is reported without evidence. A capture
that ends inside the data phase is taken to have one, unless a whole request
starts inside it. One exception to the tie: a read followed by 83 or more ones
after the turnaround (released data, then a line reset) keeps its data, and the
line reset is found either way. No ACK and invalid ACKs are always read with a
data phase.

What `auto` cannot tell apart:

- a waited or faulted write of data 0 and no data phase followed by idle clocks
  (reported as no data);
- write data that happens to look like a request (it may be reported as no data,
  and a transfer that was not there read out of it);
- a read without a data phase followed at once by 83 or more ones (reported as a
  released read with a parity error).

In random synthetic traffic, with `auto`:

- **No data phase:** no errors in 216,000 transfers, with 0 to 40 idle clocks.
- **With a data phase:** about 6 % of waited or faulted transfers lost their data,
  almost all writes of 0, which the test sends one time in nine. Under 1 % of
  them were wrong in another way, and under 0.5 % of all transfers were lost or
  invented.

If you know whether overrun detection is on, set it. A capture that starts in the
middle of a transfer can lose the first few transfers with any setting. These
figures come from synthetic bit streams; no capture of a real debugger has been
tried.

## Payload length and Modbus

A UART or RS-485 payload over 101 bytes does not fit the FIFO. The hardware
backend refuses it for one-shot, live and capture sends; it used to load the
first 101 bytes and drop the rest without saying so.

The UART and RS-485 routes have a **Modbus request** form that fills the payload
(see [Modbus requests](rs485-module.md#modbus-requests)). It only sends: the
reply is read in the RS-485 app. When the payload is a Modbus write, the buttons
that can send it more than once (stream, sweep, send and capture, which retries,
and a looping RS-485 send) are off until you allow it. The REST and MCP
generator calls do not check this.

**Checked on the board (2026-12-24)**: frames for functions 01, 03, 05, 06, 0F and
10, from 8 to 101 bytes, decode with a good CRC. During send and capture, the
FPGA records the generator's own signals and not the pins: capture channel 1
stays high for RS-485, whatever the second pin does. To see both pins, stream
the pattern and take an ordinary capture.

![A Modbus request built from fields, sent on D0 and decoded back](../../frontend/test-results/screenshots/modbus-request.png)

## Timing margin sweep

The **Timing margin sweep** card of the Generator page runs a background job
that fills a pass/fail grid. It uses the protocol, pins and payload set above
it, over one or two axes:

| Axis (`field`) | Protocols | What changes |
|---|---|---|
| `baud` | UART, RS-485, SPI, I2C, SWD | the sender's baud or clock |
| `rx_error_pct` | UART, RS-485 | the receiver only: decoded at baud x (1 + e/100) |
| `capture_rate` | all five | the sample rate |
| `data_len`, `data_hex` | UART, RS-485, SPI, I2C (mock only) | the payload |

Bit Banger, PWM, pattern, counter and PRBS have no decoder to judge them, so
there is no grid. The SPI, I2C and SWD decoders follow the clock line, so they
have no receiver error.

- Each cell runs 1 to 20 times and is never retried (send and capture retries
  once): 4/5 means one run in five failed. At most 256 cells and 2000 runs.
- Cells that differ only in receiver error are decoded from the **same
  captures**: a row is one signal seen by different receivers.
- A run passes when the decoded bytes match, and for UART and RS-485 when none
  of the matched bytes has a framing or parity error.
- The automatic capture rate is 50 samples per UART bit (10 per clock for the
  others), at least 2 MHz. With few samples per bit the measured tolerance
  moves by about one sample in 9.5 bit times.
- The grid shows the rates asked for and the ones really used (the generator's
  and the capture's dividers). A rate that cannot be made is **n/a**, not a
  failure.
- A cell saves at most one session: its first failing run, else its last
  passing one. **Keep captures** chooses failures only (default), one per cell
  or none. A run whose capture itself fails saves nothing.
- While it runs, captures, other generator calls and the hardware apps are
  refused. **Stop sweep**, the app's Stop, a disconnect or losing control ends
  it, and what was measured stays.
- A sweep sends its payload many times. The page keeps Start off for a Modbus or
  SWD write until you allow it; **REST and MCP do not check this**.
- On hardware an I2C sweep reads the on-board sensor, so it needs the expected
  byte (WHO_AM_I, register 0x0F, reads `33`).

In theory an ideal 8N1 receiver that samples mid-bit works within about
+-5.3 % (half a bit at the tenth bit). On the simulated signal the decoder
measures -5.4 % to +5.5 % at 87 samples per bit. The limit depends on the data:
a byte with its top bit set allows a somewhat faster receiver.

API: `POST /api/generator/sweep` with `base`, `axes` (`[{"field", "values"}]`),
`repeats`, `keep`, `capture_rate` and `expected_hex`;
`GET /api/generator/sweep`; `POST /api/generator/sweep/stop`. Progress is
published on `/ws/status` as `sweep_progress`.

![UART margins on the board: four bauds against the receiver's baud error](../../frontend/test-results/screenshots/timing-margin-sweep.png)

## Live generator mode

`POST /api/generator/send` accepts `live: true` for UART, RS-485, and Bit
Banger. The bounded FIFO pattern repeats in FPGA hardware. Rolling captures
may reset capture-facing state, but the FPGA repeat flag keeps generator output
continuous without a host-timed restart. `POST /api/generator/stop` clears the
repeat.

Previews report exact symbol rate, periodic output frequency, divider width,
and whether a request is below the representable floor of the connected image.
The `square` preset toggles once per symbol and therefore produces
`actual_symbol_rate / 2` on the data output.

## Waveform replay

One captured digital (or derived) channel, or two, over a range of a session is
turned into a Bit Banger pattern and played out of pins 0-22. The engine's timing
below was read from `Bit_Engine.vhd`, tested against a model of it and checked on
D0 and D1 with nothing connected; no receiving device has been tested.

![The Replay tab with its preview and report](../../frontend/test-results/screenshots/waveform-replay.png)

`POST /api/generator/replay/preview` plans without touching the device (no
control needed). `POST /api/generator/replay/play` needs control and a free
generator, plans again from the capture (it never takes symbols from a
preview), stops whatever the generator was doing and starts. Stop is
`POST /api/generator/stop`. The MCP tools are `replay_preview` and
`replay_play`.

| Field | Meaning |
|---|---|
| `session_id`, `channel`, `channel2` | The capture and one or two channel ids (`d0`, ...) |
| `start`, `end` | Sample numbers, `end` not included; the whole capture if left out |
| `loop` | Repeat until stopped |
| `pin`, `pin2` | Output pins (play only) |

### How the pattern is timed

- A pattern holds **1,024 two-bit symbols** (256 bytes). Its length is a
  multiple of 4: a part-filled byte would be padded with idle-high symbols.
- Symbol `k` starts `k * (div + 1) + k // 4` generator clocks after symbol 0:
  `sys_clk / (div + 1.25)` on average, with the fourth symbol of each byte one
  clock longer. The divider is written exactly (`extra.divider` on the Bit
  Banger config), not through a whole number of hertz.
- A **one-shot** releases the pins about one clock after its last symbol
  starts, so the pattern keeps one symbol after the range: 1,023 symbols of
  range. The last level is held until then, up to 4 symbols longer than the
  range.
- A **loop** repeats without a gap. Its period is the whole pattern, the
  multiple of 4 symbols nearest the range.
- The engine drives its pins high for about one symbol before symbol 0.

Each edge is placed by its own time, after one common shift of the whole
pattern (the range's first sample is an arbitrary instant). The divider is the
one with the smallest worst edge error; errors within one capture sample (at
most 5% of the shortest pulse) count as equal, and then the fewest symbols win,
which gives a UART its bit rate. A loop also prefers a period equal to the
range.

The report gives the symbol count and rate, the duration asked and played,
edges in and out, the worst and rms edge error (ns, and the worst as a share of
the shortest pulse), the shortest pulse, the shift, and for a loop the period
difference and whether the wrap joins equal levels.

### Refused (nothing is sent)

- An empty or reversed range, or one outside the capture.
- A missing or analog channel, or the same channel twice.
- No edges (constant lines).
- More than 1,023 edges on a channel.
- A range longer than 1,024 symbols at the slowest rate (about 0.67 s with a
  16-bit divider, about 171 s with the 24-bit one, at 100 MHz).
- A pulse that would disappear or merge: the message gives the shortest pulse
  and a range that should fit.

### Warnings

Worst edge error over **10%** of the shortest pulse (a UART or SPI receiver
samples half a bit from the edges, so this leaves most of the margin to it);
a shortest pulse under 4 samples in the capture; a channel that starts low (it
sees the engine's leading high); a level before the first edge that comes out
noticeably different; and for a loop, a wrap between different levels or a
period that differs from the range by more than 10% of the shortest pulse.

With no device connected the preview assumes a 100 MHz clock and the 24-bit
divider, and says so. The mock device marks replies as simulated and shows a
looped replay in its captures.

**Checked on the board (2026-12-24)**, on D0 and D1 with nothing connected.
Looped UART, 1 kHz and 20 Hz PWM, two-channel 1 MHz SPI and a random pattern of
940 symbols came out with every interval within a sample of the pattern, and the
UART and SPI data decoded from the pins, also when the source was itself a
capture of a replay. A one-shot read back at the pin had the right level at every
symbol checked; its first and last symbols' lengths were not measured. No
receiving device was connected.

## API example

```json
{
  "protocol": "spi",
  "data_hex": "9F",
  "baud": 1000000,
  "tx_pin": 3,
  "scl_pin": 1,
  "extra": {
    "cs_pin": 7,
    "miso_pin": 23,
    "cs_capture_channel": 14,
    "miso_capture_channel": 15
  }
}
```

The frontend exposes these fields only when the connected device advertises
the corresponding route features. The backend remains authoritative and
validates the request before any register writes occur.

## Debugging checklist

1. Call `GET /api/generator/capabilities` and confirm the route features.
2. Check pool-pin conflicts and capture-channel conflicts.
3. Confirm the FPGA image contains the auxiliary registers `0x35` and `0x45`.
4. Capture enough samples to include the complete generator burst.
5. Decode with SCLK, MOSI, MISO, and CS mapped to the configured channels.
6. If SPI produces no decoder events, inspect CS polarity and verify the CS
   capture channel goes active during the burst.
7. Run `backend/hw_smoke_test.py` after any RTL reprogramming.

## Playwright captures

![Generator route capabilities](../../frontend/test-results/screenshots/generator-page-latest.png)

![Bit Banger preview and sweep](../../frontend/test-results/screenshots/bit-banger-preview-sweep.png)

![SWD generator capture](../../frontend/test-results/screenshots/swd-generator-capture.png)

![UART/SPI-style generator loopback](../../frontend/test-results/screenshots/generator-loopback-capture.png)

![Machine-in-loop transaction](../../frontend/test-results/screenshots/mil-transaction.png)

![I2C send and capture on the board: the sensor's WHO_AM_I, 0x33](../../frontend/test-results/screenshots/i2c-send-capture.png)
