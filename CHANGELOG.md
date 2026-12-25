# Changelog

## 2026-12-25 - Board check of the new features

- Fixed: I2C **Send + capture** and I2C sweeps on the board. They relied on the
  capture pin map, which current FPGA images ignore, so they recorded no reply
  from the sensor whatever channels were chosen. They now record the sensor's
  real bus and show it on the chosen SDA and SCL channels (0-15).
- Fixed: a generated capture is labelled with the rate it ran at, not the one
  asked for. The divider is a whole number, so 3 MHz runs at 3.036 MHz and
  30 MHz at 33.4 MHz; times and decoded bauds were out by that much.
- Fixed: the accelerometer register browser retries when the sensor misses one
  address check, as tracking does, instead of reporting it missing.
- Changed: a full sensor FIFO is no longer a link-health warning: it is normal
  when nothing was reading it. Check results give durations in ns, µs or ms.
- Checked on the board in the app's own pages: every screen added in December
  except the MCP4725's power-up value, with only D0, D1 and the GP8600's bus
  driven. The wiki has a picture of each.
- Fixed: two pin menus side by side on the Generator page overlapped the next
  field. The **Data text** box no longer keeps old text after the hex or a
  Modbus frame changes the data.
- Fixed: `GET /api/sessions/{id}/raw` over more than 8,192 samples answers 400
  with the limit instead of 500. The mock device takes rates up to its 200 MHz
  sample clock, so **High-speed few channels** works there as offered.

## 2026-12-25 - Notes, markers, unusual widths, sequence steps and checks

- New: **session notes** on the Sessions page, shown under each name and edited
  in place (saved on leaving the box, Escape restores). The search also looks
  in notes, and so does bulk delete, which says so. A save over notes changed
  elsewhere is refused and asks which to keep.
- New: **Edit** on a marker: label, note, colour, kind and position (sample or
  time). Changed: `PATCH .../markers/{id}` takes `kind`, clears a field given
  as null, and refuses (422) a bad colour, sample or kind without storing
  anything; adding a marker is checked the same way.
- Changed: **unusual pulse widths** (Dashboard) cover every shown digital
  channel. Highs and lows are judged apart and repeated widths, whole bit times
  and idle gaps are normal, so ordinary UART, SPI and PWM are no longer flagged
  by the hundred. The cut-off first and last widths are not judged.
- New: **event-sequence trigger form**: steps as rows plus a JSON view that
  says why text is not applied. Fixed: two equal steps no longer both match the
  same event.
- New: **Checks** tab: rules on decoded events, pass/fail per rule with a jump
  to the event, JUnit XML, and the spec as JSON
  ([guide](docs/wiki/frontend/user-guide.md#checks)).
- Changed: `POST /api/sessions/{id}/validate` and `cli assert` no longer pass
  when nothing could be checked (no decoder, one that has not finished, no
  events, or a duration rule with no such event): `verdict` is `not_checked`
  and `passed` is false. Unknown keys in a spec are an error (422, exit code
  2). The JUnit file has one test case per rule.

## 2026-12-25 - Accelerometer registers and the DAC's power-up value

- New: **Registers and FIFO** in the accelerometer app: every LIS3DH register
  in hex with its fields in words, changes highlighted, one FIFO read in g, and
  register writes behind an **Allow writes** switch that is off at every page
  load. Reserved addresses, read-only registers and reserved bits are refused,
  every write is read back, and **Restore the app's settings** undoes them
  ([guide](docs/wiki/accelerometer.md#registers-and-fifo)). It is refused while
  tracking runs.
- Changed: a tracking start now writes every writable LIS3DH register, not only
  CTRL_REG1 and CTRL_REG4, so a filter or sleep-to-wake left in the sensor
  cannot change the readings.
- New: **Power-up value (EEPROM)** in the MCP4725 app: read the stored value and
  save a new one after typing a confirmation. One action sends one write, never
  repeated ([guide](docs/wiki/mcp4725.md#power-up-value-eeprom)). Tested
  against the mock only: no DAC is fitted on the bench.
- API and MCP: `GET /api/mil/accelerometer/registers`,
  `GET|POST /api/mil/accelerometer/registers/{address}`,
  `POST /api/mil/accelerometer/registers/restore`,
  `POST /api/mil/accelerometer/fifo/read`,
  `POST /api/mil/mcp4725/eeprom/read`, `POST /api/mil/mcp4725/eeprom`.

## 2026-12-25 - Link health and an honest pin map

- New: **Link health** card on the Hardware page in place of raw JSON as the
  first thing to read: link, capture memory, last capture, generator and sensor
  counters, each with its meaning, a refresh button and **Copy as text**. The
  raw debug data is still there, folded.
- API and MCP: `GET /api/device/health`. It never waits for the board, so it
  does not delay a capture or Live.
- Fixed: **channel 15 is PMOD PIO_01** on the shipped FPGA image, not the
  accelerometer's SDA as the pin metadata said. New captures name it
  `CH15 PIO_01`; saved sessions keep their old name.
- The pin map table now shows the channel each pin is captured on and says that
  the mapping is fixed in this image.

## 2026-12-25 - Timing margin sweep

- New: **Timing margin sweep** on the Generator page. Choose one or two axes
  (sender baud or clock, UART/RS-485 receiver baud error, capture rate, payload)
  and get a pass/fail grid: every cell runs up to 20 times, is never retried and
  shows passes of runs, with progress, Stop, cell details, capture and CSV
  ([guide](docs/wiki/generator-routing.md#timing-margin-sweep)). It replaces the
  page's fixed baud sweep and its preview.
- A cell saves at most one session, tagged "sweep" (by default only failures).
- API and MCP: `POST /api/generator/sweep`, `GET /api/generator/sweep`,
  `POST /api/generator/sweep/stop`.
- `POST /api/generator/sweep-capture` answers as before, but is now refused with
  409 while the RS-485 app, a looping DAC pattern or a sweep holds the generator.

## 2026-12-25 - Persistence display

- New: the **Persistence** tab overlays every pass of a channel, aligned on a
  rising or falling edge of a channel you pick, as a density picture. It works
  on a finished capture and keeps adding passes while Live, fading old ones
  over 1 s or 5 s, or not at all; **Clear** starts again.
- API and MCP: `GET /api/sessions/{id}/persistence`; a Live client passes each
  answer's `next` as `since` and counts every pass once
  ([guide](docs/wiki/backend/waveform-service.md#persistence-display)).
- Fixed: the x axis title of the spectrum, spectrogram, envelope, XY and event
  correlation charts was cut off at the bottom.
- Samples lost inside a Live stream are not marked in the waveform, so a pass
  across such a break is drawn as it is; the view shows the capture's gap count.

## 2026-12-25 - Analog math channels

- New: **Math** in the Channels panel adds A - B or A + B of two analog
  channels, times a gain, in units of your choice (for shunts, current probes
  and differential pairs). API and MCP: the derived kinds `subtract` and `add`
  ([guide](docs/wiki/backend/waveform-service.md#analog-math-channels)).
- A single capture that carries channels over computes every derived channel
  again (math, analog and digital filters, analog thresholds).
- Fixed: carried digital filters and analog thresholds were listed without any
  data, and carried analog filters were dropped. A Live window now lists no
  derived channel, nor a bus that uses one.
- Read as bits (edges, decoders, triggers), a derived analog channel uses its
  own threshold: 0 for a difference.
- Fixed: the value at a sample of a filtered analog channel was read as a bit.
- CSV export writes `(analog: <units>)` for an analog column not in volts, and
  numbers a repeated analog name, so that import keeps units and every channel.

## 2026-12-24 - Send and capture after an analog capture

- Fixed: after a single two- or four-input analog capture, Send + capture
  returned a few junk samples until the next ordinary capture. The analog
  packing flags are now cleared first.

## 2026-12-24 - Stop at the end of a capture's quiet wait

- Fixed: the driver looked at Stop only while the wait for a capture was still
  running. If the time was already up at the first look, a stopped generated
  capture was read out and returned anyway.
- The driver tests run on a simulated clock, so a pause of the computer can no
  longer make one fail.

## 2026-12-24 - SWD decoding after WAIT and FAULT

- Fixed: both SWD decoders expected a data phase after every ACK, so a capture
  of a debugger without overrun detection, which skips it after WAIT or FAULT,
  lost or invented transfers.
- New SWD decoder setting **Data phase after WAIT/FAULT**: `auto` (default),
  `always` or `never`. A transfer without a data phase has no data and no parity
  result. See the
  [guide](docs/wiki/generator-routing.md#passive-captures-with-wait-or-fault) for
  what `auto` cannot tell apart.
- The SWD route's send-and-capture sets `always`.
- A transfer cut off in its data phase no longer has other transfers read out of
  what is left of it.

## 2026-12-24 - Bit Banger SWD template waveform

- Fixed: the template had its own encoder with a wrong waveform (no turnaround
  before a write's data, no second line reset or idle cycles after
  JTAG-to-SWD, idle cycles driven high). It is now built from the SWD route's
  packets, with the target's answers played from each request.
- SWCLK is now **half** the symbol rate (was a third).
- `line_reset_cycles` defaults to 56 and is at least 50; `idle_cycles` is now
  the low time after every packet. A WAIT or FAULT keeps the full data phase.
- 7 requests fit with JTAG-to-SWD and 8 without (were 5 and 6).
- The template drives SWDIO push-pull for both sides: **do not connect it to a
  real target**. See the
  [guide](docs/wiki/generator-routing.md#bit-banger-swd-template).

## 2026-12-24 - Waveform replay

- New **Replay** tab beside Export: play one captured digital channel, or two,
  over the selection or the whole capture out of a pin, once or looping. A
  preview draws the replay against the capture and says how far edges move.
  See the [guide](docs/wiki/generator-routing.md#waveform-replay).
- A pattern is at most 1,024 symbols. A range that would lose a pulse, has no
  edges or too many, or is too long is refused with the reason.
- New `POST /api/generator/replay/preview` and `/play`, and MCP tools
  `replay_preview` and `replay_play`.
- The Bit Banger takes an exact `extra.divider` for one-shot and live sends.
- The mock device shows a looped replay in its captures.
- Fixed: a one-shot generator send now ends a loop that is still armed. The next
  capture used to start the old loop again.
- Checked on the board on D0 and D1 with nothing connected: looped UART, PWM,
  two-channel SPI and random patterns match to within a capture sample, and
  one-shots have the right levels. Not checked with a receiving device.

## 2026-12-24 - SWD requests as a form

- The Signal Generator's SWD route and Bit Banger SWD template have rows in
  place of the JSON box: DP or AP, read or write, the register by name and
  address, data for writes, the request byte, and presets. **Edit as JSON**
  still takes pasted lists. See the
  [guide](docs/wiki/generator-routing.md#swd-requests).
- **Send and capture** on the SWD route shows one answer per request: OK, WAIT,
  FAULT or "no target answered", the read value with its parity, and the fields
  of a DPIDR.
- Fixed: on hardware that route could never see a target. It recorded what the
  host drove instead of the SWDIO pin, and drove SWDIO high while the target
  should answer. SWDIO and SWCLK are now **open drain**, so **both need a
  pull-up** to the target's supply (about 2.2 kohm, never above 3.3 V); the
  capture records the SWDIO pin. A line held low is reported as such.
- Fixed: both SWD decoders now read SWDIO just before each rising SWCLK edge.
  Reading in the middle of SWCLK high would have taken a real target's next bit.
- SWCLK defaults to 100 kHz (was 1 MHz) and has its own field. Below 763 Hz,
  and captures with fewer than 10 samples per SWCLK period, are refused; the
  capture is lengthened to hold the whole burst.
- Requests are now checked strictly. Before, an address such as 5 or 16 was
  turned into another register, data outside 32 bits was cut off, `"false"`
  counted as true, and on hardware requests past the FIFO limit were dropped
  without a word. All are refused now, as is an empty list.
- When the list holds a write, the controls that would send it more than once
  need an explicit tick.
- The mock device now renders the waveform the hardware driver sends and answers
  it with a simulated target.
- Checked on the board with nothing connected to D0 and D1: the SWDIO channel
  follows the pin (it rises 100 ns after the generator and falls after 20 ns),
  lists of 1, 7 and 8 requests report "no target answered" for every request at
  10 kHz to 1 MHz, and a UART send afterwards is normal.
- Not tested against a real SWD target.

## 2026-12-24 - SPI bus tool

- New Hardware lab app **SPI bus tool**: send up to 63 bytes to a device on the
  external pins and see what comes back, in modes 0 to 3, MSB or LSB first, at
  10 kHz to 2 MHz. Longer requests are refused. Pins default to D8-D11. See the
  [guide](docs/wiki/spi-tool.md), which lists what each mode does to CS and
  SCLK: modes 0 and 1 with both MOSI and CS have an extra edge. Mode 1 (unless
  CS is given without MOSI) and mode 0 without a CS pin are refused, because the
  device samples an extra edge there, unless `allow_extra_edge` is set.
- New route `POST /api/mil/spi/transfer` and MCP tool `spi_transfer`.
- The mock device simulates a small memory with an ID.
- Checked on the board through the on-board LIS3DH, with MISO on the same
  unsynchronised route as an external pin and no header pin driven: mode 3 read
  the ID `0x33` in 20 of 20 reads at each of 10 kHz, 100 kHz, 500 kHz, 1 MHz
  and 2 MHz; a 6-register read matched the I2C path at 100 kHz and 2 MHz; a
  63-byte transfer was right; the sample offset is as derived; mode 0 also read
  the ID. Not checked: the header pins, the CS route, modes 1 and 2, LSB first
  and an external device.

## 2026-12-24 - Modbus RTU requests from fields

- The RS-485 app, its bus monitor and the Signal Generator's UART and RS-485
  routes have a **Modbus request** form for functions 01-06, 0F and 10. It shows
  the frame with its CRC before sending. The RS-485 app can send it once and
  show the checked reply: values, the exception by name, or "no reply". See the
  [guide](docs/wiki/rs485-module.md#modbus-requests).
- New routes `POST /api/mil/modbus/{build,parse,transact}` and MCP tool
  `modbus_request`.
- A frame that a send path cannot hold whole is refused (64 bytes for an RS-485
  run, 80 for the monitor and open bus, 101 for the generator).
- Fixed: on hardware the generator silently sent only the first 101 bytes of a
  longer UART or RS-485 payload. It now refuses it.
- When a send box holds a Modbus write, the controls that would send it more
  than once need an explicit tick.
- The mock device answers a Modbus exchange with a simulated reply.
- Checked on the board: frames of 8 to 101 bytes decode with a good CRC over UART
  and RS-485, and the real D0 and D1 pins carry them as an inverse pair. No
  Modbus device was attached, so reading a real reply is not checked.

## 2026-12-24 - I2C bus tool

- New Hardware lab app **I2C bus tool**: scan the bus, read and write registers
  and clear a stuck bus on any two external digital pins, at 10 to 400 kHz. One
  read is up to 27 bytes and one write up to 27, fewer with a register; longer
  requests are refused. See the [guide](docs/wiki/i2c-tool.md).
- New routes `POST /api/mil/i2c/{scan,read,write,clear}` and MCP tools
  `i2c_scan`, `i2c_read`, `i2c_write` and `i2c_bus_clear`.
- The mock device simulates a bus with devices at `0x50` and `0x68`.
- Checked on the board: a GP8600 is the only address found in 13 scans at 10 to
  400 kHz (about 1.5 s each), a 0 V register write is acknowledged, and register
  reads return the on-board sensor's known ID at 100 and 400 kHz. Reading a
  register from a device on the external pins is not checked yet.

## 2026-12-24 - Single captures of 1, 2, 4 or 8 channels

- "High-speed few channels" now offers Single as well as Live. The single mode is
  `digital_narrow_single` (Capture setup, the settings and the MCP `capture`
  tool); `digital_narrow` stays the Live mode, so saved sessions and requests
  behave as before.
- Single takes the 16-channel single rates up to 200 MHz and up to
  4,194,304 x 16 / lanes samples (67,108,864 on one channel), with the register,
  edge, level and pattern triggers. There is no pre-trigger on this image.
- A narrow Live session is now listed as "High-speed few channels (continuous)",
  a single one without the suffix.
- Without a hardware trigger the driver now stays silent for the whole of a
  finite narrow capture before it polls. It took the word count for the sample
  count and started polling after a sixteenth to a half of the capture.
- A full one-channel capture is 128 MiB on disk. Measured without the board:
  zoom data in under 3 s, about 1.4 GB peak memory in the worst case (noise with
  a software pulse trigger, which takes about 36 s).
- Checked on the board (generation 14) with a 50 kHz square wave on D13: full depth
  at 200.4 MHz on 1, 2, 4 and 8 lines with no missing edges, and rising and falling
  triggers within 3 samples of the 16-channel capture.

## 2026-12-24 - Pick the input of one-channel analog

- One-channel analog, single and Live, can capture any of AIN3, AIN1, AIN4 or
  AIN6, not AIN3 only: "Analog input" in Capture setup, `analog_channel` 1-4 in
  the settings and in the MCP `capture` tool. The default is 1 (AIN3), so saved
  sessions and requests without it behave as before.
- The data and channel are named after the input (`a1`..`a4`, its pins), in the
  mock device too, which now returns that one channel.
- GP8600 live view: on an image with frame decimation (generation 7), AIN4 and
  AIN6 use this capture, so their windows reach 1 s like AIN3 and AIN1. Older
  images keep the four-input capture, at most about 20 ms.
- Checked on the board (generation 14): AIN3 follows a GP8600 stepped 0, 2.5 and 5 V
  through its divider and the other three, unconnected, do not. That shows the
  selection, not the accuracy of AIN1, AIN4 and AIN6.

## 2026-12-24 - Long single analog captures come back whole

- A four- or two-channel analog single capture ends after 4,194,304 sample clocks,
  about 21 ms (about 5,200 or 10,300 samples per input on generation 8), and used
  to come back short without saying so.
- Untriggered, longer captures are now read from the gap-free ring stream Live
  uses, to exactly the samples asked for. The result is still one single capture.
  It takes as long as the record lasts, and other device calls wait for it.
- Where that is not possible (a trigger, the digital pins with two channels, or an
  image that cannot stream), the capture stays short and a warning gives the
  samples returned and requested; Capture setup says so before the run. A short
  one-channel analog capture is reported too.
- A gap in the ring, dropped samples or an early end of the stream is a warning in
  the result. A stream silent for 3 s is given up.
- Four-channel captures offer 250,000 samples like the other analog sources.
- Checked on the board (generation 14): 100,000 samples on four channels and 250,000
  on two came back whole without gaps, and Stop ended a longer one at once.

## 2026-12-23 - Uncompressed Live is 20% faster

- 16-channel Live keeps every sample up to 1.5 MHz (was 1.25); 1, 2, 4 or 8 packed
  channels up to 24, 12, 6 or 3 MHz (was 20, 10, 5 or 2.5).
- Live digital + analog runs at the full 496.04 kHz scan rate (was 248.02).
- Fast Live slows to 1.34 MHz from 4 MHz and to 1.5 from 3 (both 1.25 or not offered
  before), and starts at 1.5 MHz when signals are too busy from the outset.
- How: the driver queues uncompressed reads back to back, 1.66 instead of 1.46 M
  samples/s, and the backend reads the next window while it stores this one. No FPGA
  change.

## 2026-12-22 - Fast Live never drops samples when signals turn busy

- FPGA generation 14 (seed 13): a sample-rate write takes effect in a running
  capture, without a restart or a lost sample. 7,565 LEs, worst setup slack
  +0.118 ns. Flashed and verified (checksum `0x01D2C159`, full hardware suite
  429/429); see [docs/fpga-images.md](docs/fpga-images.md).
- Fast Live uses it: when signals turn too busy to compress, or the computer
  pauses, sampling slows to about 1.25 MHz and everything already captured is
  still read. It used to restart with one flagged gap, and still does on older
  images. The window keeps its time base.
- Fixed: compressed Live reads of 0.5 to 2.4 MHz signals could garble about 30
  samples in 16,384 without flagging it.

## 2026-12-22 - Fast Live: 16 channels up to 5 MHz

- An opt-in tick box in Capture setup (`fast_live` in the capture settings) reads
  Live back run-length compressed at 2, 2.5, 4 or 5 MHz, without gaps.
- Signals too busy to compress make Live go on at 1.25 MHz uncompressed, which
  keeps every sample. That is decided before the first samples are shown; signals
  that turn busy later cost one flagged gap.
- The driver queues the requests of a long compressed read back to back: 7.5 MS/s
  instead of 5.2.
- The default Live is unchanged: uncompressed, up to 1.25 MHz. No FPGA change.

## 2026-12-22 - Efficiency pass: backend, Live view, loading and FPGA generation 13

No feature was removed.

- Correlation, setup/hold and skew, the minimap, and the debounce, glitch,
  threshold and low-pass filters no longer loop over samples in Python. Results
  match the old code (low-pass to float32 rounding). numpy 2.0 or later is now
  required.
- A Live capture writes its window to disk about once a second instead of on
  every chunk, and extends its zoom data instead of rebuilding it. The full
  window is written when the capture ends and at shutdown; a crash can lose
  about the last second.
- `/assets` is served gzipped and cached for good (the names carry a content
  hash). The six Hardware lab apps load just after the first screen, from files
  of their own.
- FPGA generation 13 (seed 3): configuration registers read back from block
  RAM, 7,692 to 7,566 LEs, worst setup slack +0.068 to +0.257 ns. Flashed and
  verified (checksum `0x01D38C38`, full hardware suite 429/429); see [docs/fpga-images.md](docs/fpga-images.md).

## 2026-12-17 - Protocol detection and decoder suggestions

- The backend finds which protocol a capture holds (I²C, SPI with chip select
  and mode, UART with a standard baud, RS-485 on two analog channels, CAN,
  1-Wire, PWM) and verifies each candidate by test-decoding it:
  `GET /api/sessions/{id}/decoder-suggestions` and the MCP tool
  `suggest_decoders`.
- A one-line banner above the waveform ("Looks like UART at 9600 Bd on d3") and
  the Decoders tab offer Add and decode; the old frontend heuristic is gone.
- Space and the command palette keep the open session's decoders for the next
  capture, like the Capture button.

## 2026-12-16 - FPGA generation 12: a finishing pass and a FIFO write never collide

In `Bit_Engine`, the finish-at-end-of-pass FIFO clear now goes through the
single net count update, so a TX FIFO write landing on that exact clock is
dropped (as in a Clear) instead of leaving a stale count with both pointers at
0. `REG_GEN_DATA` readback now returns bit 5 (Finish). No host or backend
change was needed. Seed 2; 85 GHDL testbenches (new:
`tb_bit_engine_finish_edge`, whose clear-cycle write failed on the generation-11
RTL). Flashed and verified (checksum `0x01D86F32`); the full hardware suite
passed 429/429 with 13 fixture checks skipped. See
[docs/fpga-images.md](docs/fpga-images.md).

## 2026-12-16 - Review fixes: a lost status reply is not "finished"

- Stopping a GP8600 loop could report the pass finished, then cut it, when a
  status reply was lost: a missing or short reply read as "generator idle".
  The host now waits for a real idle reply, and reports the stop as cut off
  when none arrives in time.
- A ring capture (live view) no longer aborts the capture or restarts the
  generator while a pattern is held, matching every other capture path.
- The desktop app can always quit: the stop-outputs request it sends first
  now gives up after 6 s however the backend stalls.
- RS-485 monitor: Send sends once per press, at most 16 messages wait to go
  out, and CSV export stops a spreadsheet reading bus text as a formula. The
  MCP bus bridge refuses bytes beyond its 64 KiB send buffer and a `/dev` port
  path with `..`, and opens a POSIX port exclusively.
- GP8600 live view: an empty trace is a clean hardware error, not a 500.

The `Bit_Engine` VHDL items from the same review (a one-cycle `tx_count`
window, no readback of flag bit 5) are fixed in FPGA generation 12; see
[the entry above](#2026-12-16---fpga-generation-12-a-finishing-pass-and-a-fifo-write-never-collide).

## 2026-12-14 - MCP reaches every operation and the window's controls

`app_api` lists every REST operation with its parameters and `app_request`
calls one, so features with no tool of their own (accelerometer, MCP4725,
emulator, markers, analysis views, capture arm) work from MCP. `app_ui` lists
the buttons, fields and rows of the open window and `app_ui_act` operates one;
one window claims each request, so a phone never repeats a click. The pairing
link stays withheld. See [WEBAPP.md](WEBAPP.md#ai--mcp-integration).

## 2026-12-14 - FPGA generation 11: a looping pattern finishes its pass

`REG_GEN_DATA` flag bit 5 stops a repeating `Bit_Engine` pattern at the end of
its current pass, holding the last symbol its full time, instead of cutting
whatever it was sending. Seed 4; 84 GHDL testbenches (new:
`tb_bit_engine_finish`). Flashed and verified (checksum `0x01D76A6F`); the full
hardware suite passed 429/429 with 13 fixture checks skipped. See
[docs/fpga-images.md](docs/fpga-images.md).

`flash_and_verify.ps1` failed at its first step because the cut-short probe it
runs had been removed with the one-off probes; the probe is back in
`host/debug/`.

## 2026-12-14 - Hardware lab: GP8600 voltage and current DAC

A new app drives a DFRobot GP8600 (0-5/10 V or 0-20 mA over I²C, PMOD 1-2,
address `0x58`) and reads its output on AIN3 through a 6.8k/2.32k divider. It
checks the module, sets or sweeps the output with read-back, loops a six-value
pattern (0.1-396 Hz) from the FPGA's own buffer, and plots the output live,
also during a set or sweep. Stopping a loop lets the I²C write in progress
finish (generation 11), because a write cut off part way can leave the module
stuck at zero until it is power cycled; closing the desktop app stops a loop
first, and connecting finishes one left running by a backend that died. All of
it is on MCP (`gp8600_*`). See the [GP8600 guide](docs/wiki/gp8600.md).

## 2026-12-13 - Triggers say what the board keeps

The flashed image keeps no samples from before a trigger, so the
trigger-position slider is hidden on the board, a hardware trigger is marked at
sample 0, and a stored pre-trigger setting gets a warning. A trigger that never
comes now ends after one 10 s arm with "No trigger" instead of "FPGA not
responding". A rising or falling trigger with no channel ticked is refused.

The single-pin live stream no longer reads analog packing left by an earlier
two- or four-channel capture (an RS-485 A/B run, for example) as pin levels.

## 2026-12-12 - Phones, one-press connect, and cleanup

- **Control from here** in the top bar hands the control lock to the screen you
  are on; the phone layout keeps the header and capture buttons usable.
- The top bar and the empty capture screen connect the board in place.
- Stopping a live ring stream updates every open screen.
- Sessions: delete everything a search matches, after confirming the count.
- MCP: every tool an agent calls is announced in the window, with what it asked
  and got back, and kept in a history.
- Triggered packed analog captures find the lane the packer started on.
- One table now defines the capture modes for the backend and the UI.
- The tkinter desktop GUI (`host/app/OLS_Console.py`) is retired; its decode
  functions moved to `host/driver/decoders.py`. One-off probes, old reports and
  the generated graph were removed (they are in git history at `8213838`).
- Settings and themes: keyboard, contrast and minimap fixes from two reviews.

## 2026-12-11 - RS-485: send while monitoring, decode again, save on request

- The bus monitor can send while it runs (`rs485_monitor_send` over MCP).
- Changing the baud rate, serial format or threshold decodes the capture you
  already have.
- A run is saved as a session only when you press **Save as session**.
- A UART decode that mostly fails offers **Try Auto-baud**.
- Generator pins are picked by their board names.
- When an MCP agent acts, the app says so in a banner, moves to the page it is
  working on and draws what it did: the `rs485_scope` waveform, and the latest
  burst on RO while the bus is open. Finished captures open as sessions.
- Everything an agent does is shown, reads included: the banner stays, shows what
  was asked and answered, and keeps a history.
- The RS-485 transcript lists what the open bus sends and hears, and no longer
  waits for a scope run.

## 2026-12-11 - Usability: stop runs, and buttons in view

A waiting RS-485 run can be stopped from its own screen, the Capture page or
with Space. Space no longer starts a capture while a button has focus. The
protocol suggestion picks the real I²C pair on a zoomed-out capture.

The Capture, Generator and RS-485 buttons stay on screen, an RS-485 result is
scrolled into view, and rarely used settings and long explanations are folded
away (RS-485, accelerometer, thermocouple, generator). The side panel's tabs
are no longer see-through.

## 2026-12-11 - RS-485: fixes from a review

On the bus: the driver is no longer switched on while the previous pattern is
still playing, an exchange releases it one bit after the message, and the signal
generator cannot take the pins from a run, the monitor or the bridge.

In the app: listening no longer fails over bytes left in the send box,
validation errors read as sentences, a bad saved setting no longer blanks the
app, a message too long to capture is refused up front, MCP `rs485_send` waits
long enough for slow messages, Stop and disconnect end a waiting run, a monitor
or bridge started over MCP shows up, CSV export has every kept frame, and the
bridge's echo removal copes with 7 data bits and damaged echoes.

## 2026-12-11 - RS-485: long captures are quicker

A run request no longer spends most of its time converting the waveform to
JSON (233 ms to 57 ms for a 1.4 MB reply on the mock device), the RS-485
decoder thresholds A - B with array operations (110 ms to 8 ms for a 2 s
capture), and scrolling the scope no longer recalculates the whole capture or
redraws the transcript and monitor log.

## 2026-12-11 - RS-485: any serial format, send and receive, transcript

Every serial setting of the RS-485 app is now free (baud, start, data, parity
and stop bits, bit order, inverted levels, gaps and driver idle times), in the
app, over MCP and in the UART and RS-485 decoders. "Send and wait for a reply"
sends once and captures the answer. A transcript under the waveforms lists what
was sent and heard, in any of hex, binary, decimal and ASCII. See the
[RS-485 guide](docs/wiki/rs485-module.md).

## 2026-12-11 - Windows build upgraded

Electron 45 and updated packaging dependencies, clearing the deprecation
warnings and advisories from the desktop build.

## 2026-12-11 - Live analog capture no longer spikes at edges

Streaming two or four analog inputs could show spikes past both signal levels
at fast edges, and garbled fast serial data, while a single-shot capture of the
same signal was clean. The FPGA's packer was starting part-way through the ADC
sweep, so each change was applied to the wrong input. The host now restarts the
two together when it starts a live stream. No FPGA change. On the board, live
RS-485 sends at 115200 baud went from 3 of 10 decoded to 10 of 10.

A single-shot capture that waits for a trigger starts the packer at any point
of the sweep too. There the host works out where it started from the data
itself (not yet checked on the board).

## 2026-12-11 - Hardware lab: MAX485 RS-485 module app

A new app drives a MAX485 module and scopes its A/B bus on two ADC inputs,
with the bytes decoded under the trace. DI, DE, RE and RO are each selectable.
No FPGA change: the pins are driven by the repeating generator and the DE
route. A and B can be any two analog inputs, with RO captured beside them: the
two-channel analog capture can now return the digital pins too. On the board a
9600-baud send was decoded from A/B and from RO.

The app waits for a signal by default: it streams live, starts when A − B
exceeds a level and stops after the bus has been quiet, so a slow or long
message fits where the 21 ms window could not hold it.

Closing the Windows app no longer leaves its backend running.

A bus monitor in the same app listens without sending and logs each frame with
its time, checked as Modbus RTU, in the app or over MCP.

A COM port bridge in the same app sends what another program writes to a
virtual COM port and returns what the bus says. The same is available over MCP
(`rs485_open`, `rs485_send`, `rs485_receive`, `rs485_close`), and
`rs485_scope` runs a capture.

Two fixes found on the way:

- The raw Bit Banger's second (clock) output was never driven onto its pin; it
  floated. The backend now sets the flag the pin mux needs.
- Two- and four-input analog captures returned only part of the window asked for
  (as little as a fifth). They now return all of it, up to about 21 ms.

See the
[RS-485 module guide](docs/wiki/rs485-module.md).

## 2026-12-11 - Hardware lab launchpad

The Hardware lab page stacked every section on one long page. It is now a
launchpad: a grid of app tiles (LIS3DH accelerometer, MCP4725 DAC, MAX6675
thermocouple logger, machine-in-loop emulator). A tile opens the app full width
under an "Apps" back button and title; clicking the Hardware lab sidebar entry
while on the page returns to the launchpad.

- Every app stays mounted and the closed ones are hidden, so the accelerometer
  waveform worker, a running MAX6675 logger and the emulator poll survive
  opening and closing apps and switching pages. Nothing in the cards needed a
  change for being hidden (they read no layout size).
- The open app is `milApp` in the store and is remembered in `localStorage`
  (`msa_mil_app`); an unknown id shows the launchpad.
- Tiles show a status badge while an app works in the background: `streaming`
  (accelerometer), `logging` (MAX6675), `listening` (emulator). The MCP4725 app
  has none. Badges use data the apps already poll.
- The emulator moved out of `MachineInLoopPage` into `src/mil/MilEmulatorApp.tsx`;
  its listening/stopped and protocol badges are at the top of that app.
- MCP: `show_app_page(page, app=None)`; with `page="mil"`, `app` is one of
  `accelerometer`, `mcp4725`, `max6675`, `emulator` and opens that app. Without
  `app` the Hardware lab opens as the user left it. `app` with another page, or
  an unknown app, is an error. The frontend ignores unknown ids.
- Adding an app: write its component and add one entry to `MIL_APPS` in
  `frontend/src/mil/apps.tsx` (`id`, `title`, `description`, `icon`,
  `Component`), add its id to `MIL_APPS` in `backend/app/mcp/server.py`, and
  call `useMilAppBadge(id, label)` if it should show a badge.
- Tests: launchpad, registry, hidden-but-mounted, persistence, sidebar and
  `ui_show_page` with `app`, plus a mock E2E for open/close with a logger
  running. Mock E2E specs and the MCP4725 evidence scripts open the app from the
  launchpad first.

## 2026-12-10 - Remaining fixed waits and capture windows trimmed

Follow-up to 3e7cf1c (settle sleeps removed from `capture()`); the places it
missed. Each was measured on the board before and after (n = 20; sweeps 25).

- Host driver: `capture_with_gen` slept 20 ms after `reset()`, which already
  waits for the FPGA to report idle. It now uses `CAPTURE_SETTLE_S`, as
  `capture()` does (0 normally). The generator setup sleeps are gone:
  `send_uart` and `send_rs485` slept 5 ms twice, the repeating UART 5 ms before
  each start, `i2c_read_setup` 10 ms twice, and the I2C path of
  `capture_with_generator` 5 ms after remapping the pins. They sat after
  completed flushes and register writes and waited on no physical event (the
  FPGA handles SPI commands in order). New `GEN_SETTLE_S` and
  `I2C_SETUP_SETTLE_S` are 0; `OLS_CAPTURE_WAITS=legacy` restores 5 ms and
  10 ms. Kept: the sleeps in abort-and-retry paths, the one after the
  continuous-mode low edge, and every poll that waits for a generator or
  capture event.
- Measured, median (min / max) in ms, before to after:
  `capture_with_generator` UART 52.1 (50.2 / 54.1) to 32.5 (30.2 / 35.2);
  SPI 50.5 (46.6 / 53.8) to 30.6 (25.5 / 32.6); `send_uart` 18.4 (16.8 / 19.1)
  to 8.1 (5.9 / 9.9). A 40-byte burst at 9600 baud still lasts 0.042 s on
  `send_uart` and `send_rs485`.
- MAX6675: the slow read captures 2850 samples at 10 kHz (was 3000; the pattern
  is 0.279 s, 2750 samples cut the frame) and the precharge 260 samples at
  1 kHz (0.26 s, was 0.3 s; one conversion is 0.22 s max and the slow read's
  preamble holds CS 0.26 s). Slow read 0.332 to 0.317 s (0.314 / 0.321), precharge
  0.328 to 0.291 s (0.285 / 0.294), four-sensor sweep 0.446 to 0.415 s median
  (25 sweeps, 0 bad). The capture rate does not change the time. The constants
  are now `SLOW_READ_MS` 320 and `PRECHARGE_MS` 295 (backend and frontend);
  the shortest interval for four sensors on PMOD 1, PMOD 2, D3, D4 stays 0.6 s,
  one sensor 0.5 s, two PMOD-CS sensors read fast 0.5 s (was 0.6 s), four
  PMOD-CS sensors 1.7 s (was 1.8 s).
- Frontend: while logging, the MAX6675 card polls at the logging interval,
  kept between 0.25 s and 1 s (it was a fixed 1 s, so a 0.6 s interval showed
  in 1 s steps). A poll that is still running is not overlapped, and notes are
  fetched at most once a second.
- Hardware tested: UART, SPI and RS-485 generator loopbacks (hw smoke test and
  `test_gen_uart`, `test_gen_spi_loopback`, `test_i2c_gen_output`,
  `test_rolling_gen_uart`) pass; I2C loopback with no slave fails identically
  before and after; 40 to 60 ms UART captures show no stale or missing samples;
  300 slow D-pin and 100 slow PMOD reads, 600 D-pin and 600 precharged PMOD
  reads at 1 MHz and a 95 s soak at 0.6 s: 0 bad.

## 2026-12-09 - MAX6675: selectable SCK, faster generator captures

- Host driver: `capture_with_gen` waited the nominal capture time plus a fixed
  50 ms before its first status poll, in both the generator-first and the
  atomic path. Commit 3e7cf1c cut that margin to 1 ms for `capture()` and
  missed this function. It now uses `CAPTURE_QUIET_MARGIN_S` (1 ms;
  `OLS_CAPTURE_WAITS=legacy` restores 50 ms). The quiet window itself (no SPI
  during the SDRAM write) is unchanged. The 20 ms sleep after the reset at the
  start of `capture_with_gen` was left alone. Every generator capture is
  about 50 ms shorter (measured: 50 ms UART capture 0.19 s to 0.14 s).
- Backend: the MAX6675 SPI clock is a setting. `Max6675Config.sck_hz` takes
  50 kHz, 100 kHz, 250 kHz, 500 kHz, 1 MHz (default) or 2 MHz; a stored config
  without it loads with 1 MHz, and status and the MCP `max6675_set_config`
  carry it. `max6675_read(..., sck_hz=)` derives the divider, capture rate and
  capture length from it (`hardware/max6675_clock.py`): a symbol lasts
  `(div - 1 + 1.25) / 100.2 MHz` and a clock period is two symbols, so 1 MHz is
  divider 50 (real 997 kHz), the capture samples at 10.02 MHz (5 samples a
  symbol) and takes 754 samples (2x the 55-symbol pattern plus 20 us). The slow
  read and the precharge keep divider 50,000. The earlier fast reads clocked at
  about 50 kHz.
- 4 MHz is not offered: at divider 12 (real 4.09 MHz) every read of both kinds
  returned a wrong frame (20 of 20). Every offered clock gave 0 bad frames in
  200 D-pin and 200 precharged PMOD reads, and 1 MHz in 600 of each.
- Timing and interval rule: measured medians (min / max) of 20 reads, before
  to after: D-pin fast read 0.081 (0.078 / 0.084) to 0.031 (0.028 / 0.034) s;
  precharged PMOD read 0.080 (0.077 / 0.084) to 0.030 (0.027 / 0.033) s; slow
  read 0.380 (0.377 / 0.382) to 0.332 (0.327 / 0.333) s; precharge 0.378
  (0.375 / 0.381) to 0.330 (0.328 / 0.333) s. The four-sensor sweep (25 sweeps)
  went from 0.684 / 0.698 / 0.707 s to 0.442 / 0.451 / 0.460 s. The constants
  are now 31 ms (fast read), 335 ms (slow read) and 330 ms (precharge); a fast
  read adds its clocking time at the chosen SCK (55 symbols at most: 0.55 ms at
  50 kHz). The shortest interval for four sensors on PMOD 1, PMOD 2, D3 and D4
  is 0.6 s (was 1 s); one sensor 0.5 s, four D-pin sensors 0.25 s.
- Frontend: an **SCK** list next to the interval (locked while logging) and a
  line with the highest rate the enabled sensors allow at that clock, e.g.
  "Max rate with 4 sensors: 1.67 readings/s per sensor (shortest interval 0.6 s)".
  The estimate mirrors the backend.
- Hardware tested: fast and slow means within 0.12 °C per sensor (interleaved,
  24 rounds); 95 s back to back at the 0.6 s minimum, 159 rows all `ok`; the
  board's UART, RS-485, SPI and SWD generator loopbacks, the host UART, SPI and
  rolling generator tests, and 40 to 60 ms UART captures at 1, 2 and 10 MHz
  decoded correctly with no stale or missing samples. See
  `docs/wiki/max6675.md`.

## 2026-12-09 - MAX6675: fast reads for every CS pin

- Backend: a MAX6675 read on the shared bus is much faster. The preamble-free
  read of a D-pin sensor now clocks SCK at about 50 kHz (divider 1,000, capture
  at 500 kHz, 600 samples) instead of 1 kHz, so it takes 0.08 s instead of
  0.18 s. A sensor with a PMOD CS is read the same fast way after a precharge:
  the new `max6675_precharge(sck_pin, cs_pins)` holds up to two CS lines high for
  0.27 s through the generator (data output and DE, SCK low), once per sweep,
  and the adapter tracks which pins were precharged. A precharged PMOD read
  drives CS from the generator data output with a 16-symbol preamble; the
  auxiliary CS route was not used for a PMOD CS because a floating CS shifted the
  frame by one bit in about 1 read in 50. A PMOD read without a valid precharge
  (none since its last read, or older than 2 s) is a slow read, so a stale frame
  is never returned. Reads of D-pin sensors still wait 0.25 s after the same
  pin's last read. The logger precharges before each sweep when two PMOD-CS
  sensors share an SO line, and falls back to the slow read for a single sensor,
  a lone PMOD CS, a D-pin sensor with fewer than two others to hold, and more
  than two PMOD CS lines on one SO line. The four-sensor sweep takes 0.70 s
  instead of 1.11 s.
- Interval rule: the minimum is now the expected sweep time (0.08 s per fast
  read, 0.38 s per slow read, 0.38 s per precharge) plus 30%, rounded up to
  0.1 s, never below 0.25 s, instead of 0.5 s per channel; the field accepts
  0.25 s and up. The backend and the card use the same rule and message ("a
  sweep takes about 0.7 s"). Four sensors on PMOD 1, PMOD 2, D3 and D4 need 1 s
  (was 2 s).
- Frontend: the MAX6675 card text and pull-up warning describe the new reads.
- Hardware tested: 25 sweeps 0.695 to 0.715 s against 1.107 to 1.120 s before;
  every reading `ok`; fast and slow means within 0.27 °C; 75 s back to back at
  the 1 s minimum, all `ok`. See `docs/wiki/max6675.md`.

## 2026-12-09 - MCP: MAX6675 logger tools and show_app_page

- Backend: the MCP server gains `max6675_status`, `max6675_set_config`,
  `max6675_read_once`, `max6675_start`, `max6675_stop`, `max6675_clear`,
  `max6675_add_note`, `max6675_notes` and `max6675_data`, so an agent can run
  the thermocouple logger. Hardware-changing tools claim the control lock like
  the other tools; a busy logger (`Max6675Busy`) reaches the agent as a tool
  error with its message.
- `show_app_page(page)` asks every open window to switch to capture, sessions,
  device, generator, mil or diagnostics. It publishes `ui_show_page` with
  `{"page": ...}` on the status socket; the frontend handles that message.
  The result says whether any window was listening.
- Windows app: the backend now starts on port 8765 (or `OLS_PORT`) so MCP
  clients have a fixed URL, `http://127.0.0.1:8765/mcp/`; it falls back to a
  random free port only when that port is taken. The desktop README shows how
  to register it with Claude Code.
- Docs: "MCP tools" section in the MAX6675 wiki page.

## 2026-12-04 - FastAPI telemetry off

- Backend: CI's backend job failed with a TypeError on every API request.
  FastAPI instruments requests with OpenTelemetry by default, and
  opentelemetry-api 1.46.0 (a FastAPI dependency) changed `get_logger()` in a
  way FastAPI 0.165's instrumentation does not handle. The app exports no
  telemetry, so `main.py` now builds the app with tracing, metrics and logs
  off, and requests skip FastAPI's telemetry middleware. `fastapi>=0.142`,
  the first release with the `telemetry` setting. No version pin is needed.
- Verification: backend 1,104 passed, 1 skipped, 100% coverage on FastAPI
  0.165.1 with opentelemetry-api 1.46.0 (locally and in a fresh venv built
  from requirements.txt); API, lifecycle and MAX6675 tests also pass on
  FastAPI 0.142.0; host 1,640 passed, 100%; MAX6675 e2e 1 passed; source
  hygiene 19 passed.

## 2026-12-04 - MAX6675 reads hold two CS lines

- Hardware: `max6675_read` takes `hold_cs_pins` (zero, one or two pins). With
  two, the read sensor's CS must be on D0-D14: the auxiliary CS route drives it
  low, the generator data output (TX, symbol bit 0 always 1) holds one other CS
  high and the DE route holds the second. The two-pin frame is 8 SCK-low guard
  symbols, 16 clocks and 4 low tail symbols (44 symbols, about 22 ms; the tail
  is 4 so the generator's idle padding cannot add a 17th clock) captured over
  1000 samples at 10 kHz. Because TX never falls, the decode is framed by the
  auxiliary CS capture lane; a shared decode helper serves both modes.
- Backend: the logger now holds up to two other enabled CS pins on the same SO
  line (PMOD pins first, then D pins in channel order) when the read sensor's
  CS is on D0-D14, and one as before for a PMOD CS. Reads with no candidate
  keep the three-argument call.
- Card: the shared-SO warning now warns only when a read cannot hold every
  other PMOD CS (two or more other PMODs for a PMOD-CS sensor, three or more
  for a D0-D14-CS sensor); the hint describes both hold limits.
- Docs: `max6675.md` describes both read modes and the new limit, and notes
  that no PMOD 2 pull-up is needed on the four-sensor bench.
- Review fix: with no conversion preamble, a two-pin read that started less
  than a conversion time after the same sensor's last read aborted the
  conversion and returned the previous value (12 of 12 back-to-back reads on
  the bench). The adapter now records when each CS pin's read ended and a
  two-pin read waits until 0.25 s have passed (3 of 12 afterwards, the noise
  level). The logger reads each sensor once per sweep, so it was not hit in
  practice. The docs' "about 22 ms" read time was the generator pattern; the
  whole read takes 0.17 to 0.19 s.
- Board (four sensors, CS PMOD 1, PMOD 2, D3, D4): captured pin levels show
  the read sensor's D pin low only during the run and the other D pin and the
  DE-held PMOD 1 high; both modes read the same values; 10 single reads and
  30 logged rows at 2 s through the API, all `ok` on every channel, no gaps.
- Verification (after the review fix): backend 1,103 passed, 1 skipped, 100%
  coverage; host 1,640 passed, 100%; frontend 578 passed, 1 skipped, coverage
  gate passed; MAX6675 e2e 1 passed; source hygiene 19 passed.

## 2026-12-04 - MAX6675 shared SPI bus

- Hardware (3e2bf0a): `max6675_read` takes `hold_cs_pin`, and the SPI
  generator capture drives it high through the DE route for the whole read, so
  a second sensor sharing SO cannot drive the line while another is clocked.
- Backend: a new `bus` setting (SO and SCK pins) is copied into every channel
  at validation time, saved with the config and reported in status; saved
  configs without `bus` still load with it off. Each read now holds one other
  enabled channel's CS high, preferring a PMOD pin (15-22, no FPGA pull-up)
  over a D pin, and disabled channels are never held. Reads with no other
  enabled channel on the SO line keep the old three-argument call.
- Card: a **Shared SPI bus** switch sets Bus SO and Bus SCK once and leaves
  only the CS pin per channel; turning it off copies the bus pins back so no
  pin jumps. The card validates the bus pins, mirrors the backend rule and
  shows a non-blocking warning when two or more other PMOD chip-selects share
  a channel's SO line. Hint text matches the new hold and pull-up rules.
- Docs: `max6675.md` gains a shared-bus section with two-sensor bench wiring,
  the one-held-CS limit and the 10 kΩ pull-up rule.
- Review fixes: with the bus loaded on, a Bus SO or SCK edit reverted at the
  card's next 5 s idle refresh (the bus now loads once on mount, like the
  channel pins); the bus validator wrote into the caller's channel objects,
  even when validation then failed (it now copies them); the bus row gets
  the same field widths as the options row.
- Board (two sensors, CS PMOD 1 and 2, SCK PMOD 3, SO PMOD 4): without the
  hold, 5 of 20 reads were bad frames and the rest read a wrong 16.0 to
  17.5 °C on both channels; with it,
  10 single reads and 30 logged rows at 1 s through the API, all `ok`, no
  gaps, 51.5 to 53.5 °C and 25.0 to 26.25 °C. Then four sensors (3 and 4
  with CS on D3 and D4): 10 single reads and 30 rows at 2 s, all `ok` on
  every channel, no gaps; sensor 3 or 4 reads leave sensor 2's PMOD CS
  floating, which did not disturb the test, and the guide gives the pull-up
  that closes it.
- Verification: backend 1,085 passed, 1 skipped, 100% coverage; host 1,640
  passed, 100%; frontend 575 passed, 1 skipped, coverage gate passed; MAX6675
  e2e 1 passed; source hygiene 19 passed.

## 2026-12-01 - Third re-review fixes: stream reader, MCP Origin

Fixes from the re-review of merges 5cee73a and 38f8f61.

- Host: `stream_payload` could start a second reader thread while an earlier
  one was still polling the FTDI queue, and the two would split its bytes
  between two replies (present since 2026-10-12). A failed write now waits
  out its reader's deadline before raising, and while a reader is stuck in a
  device read every transfer refuses with an error instead of reading beside
  it: the check is in `_drain`, which each transfer runs first, so the
  classic paths that callers fall back to when a stream fails refuse too
  (before, `_drain` returned quietly and they read on). A stuck
  reader's error, if it stored one, is chained to the timeout error. The
  batched generator RX read now recovers from a lost read like the packet
  paths do (resync, counted, rate-limited warning saying the burst is
  incomplete) instead of only logging.
- Backend: `/mcp` requests from another site's Origin get 403 on every
  method. Turning off the MCP SDK's DNS-rebinding guard (it refused LAN
  Hosts) also turned off its Origin check, and `AccessGuard` checked Origin
  only on writes, so the GET event stream was left to the token alone.
  Removed an unused `_client_count` from the WebSocket manager.
- Desktop: the bundle leaves `host/`'s tests and bytecode caches out of its
  data files too, not only out of the collected modules (46.7 MB to
  42.9 MB).
- Verification: backend 1,066 passed, host 1,640, frontend 565 (unchanged),
  all at 100% coverage. The rebuilt `ols-backend.exe` passes the bundle
  checks on the mock device and on the MAX1000 (MCP enabled, token
  required, 31 tools, LAN Host accepted, unknown Host refused, capture
  done), and the portable app starts and stops it (that build predates the
  `_drain` refusal; the board run below includes it). Board on the
  generation 10 image: 450/450 passed, 4 skipped (the floating AIN3 and
  AIN1, as before), with no link-read warnings logged, before and after the
  `_drain` change.
- Docs: WEBAPP.md notes the Origin rule and the MCP SDK's own 4 MiB request
  limit; the desktop README no longer quotes 2026-09 test counts and records
  the 2026-12-01 smoke check; `hardware-matrix.yml` lists the runner version
  (2.327.1+) with its other prerequisites.
- Corrections to the 2026-11-30 entry:
  - A lost reply is not always poll-only. The classic transaction's request
    is never resent, but a failed fast transaction falls back to the classic
    one (except ARM and GEN_START), and the raw transaction retries with
    `tx_bytes`. Both resend the same sequence number, so a late first reply
    still matches; ARM and GEN_START, which must not run twice, never take
    the fallback.
  - The preflight exemption is narrower than `origin_allowed()`: it does not
    exempt an Origin equal to the request's Host. That only matters for a
    same-origin preflight, which browsers never send.
- Checked and left unchanged: the link-error counters are class defaults
  that each instance shadows on first write, so instances never share them;
  `_xfer_write_bulk` dropping an earlier read error after a later empty
  reply is intended and tested; tools still pass `RuntimeError` messages to
  MCP clients, since the hardware layer uses them for guidance.

## 2026-12-01 - Package updates: React 19, TypeScript 7, mcp 2

- CI: `actions/checkout`, `setup-node`, `setup-python` and
  `upload-artifact` move to v7, which run on Node.js 24 (v4/v5 drew a
  Node.js 20 deprecation warning). The self-hosted matrix runner needs
  runner 2.327.1 or newer.
- Frontend: React 19, zustand 5, TypeScript 7, Vitest 5, jsdom 31,
  jest-dom 8, plus minor updates (Vite 8.4, Playwright 1.65). The app
  source needed no changes; `src/vite-env.d.ts` adds Vite's client types
  because TypeScript 6+ checks the `global.css` side-effect import. React 19
  renders a state update made after an awaited request on a later tick,
  which exposed tests that checked too early. Tests now wait for the result
  they check (the canvas redraw, the reply's text or button, an enabled
  button before clicking) in AnalogPanel, EyePanel, the accelerometer card,
  MachineInLoopPage and SessionsPage. A DashboardPanel test that passed on
  the initial render now waits for the failed timing request first. jsdom 31
  rounds numbers in serialised inline styles, so the board-pose transform
  check parses the angles.
- Backend: mcp 2 (`FastMCP` is now `MCPServer`; the Streamable HTTP options
  move to `streamable_http_app()`). Tool schemas are unchanged. FastAPI
  0.165, Starlette 1.10 and uvicorn 0.55 come in through the existing
  open-ended requirements.
  - mcp 2 shows the agent only a `ToolError`'s message and turns any other
    exception into a bare "Error executing tool <name>", which hid the
    tools' own guidance ("Session not found", "control lock is held by
    another client; call acquire_analyser_control(force=true) only if ...").
    Tools now register through a wrapper that passes `ValueError`,
    `HardwareError`, `RuntimeError`, `OSError` and `HTTPException` messages
    through as `ToolError`; other exceptions are bugs and stay generic, with
    the traceback logged. Tests cover each type through a real client.
  - MCP over the LAN got 421 "Invalid Host header" even with the token: the
    SDK's own DNS-rebinding guard (also in mcp 1.30) allows only loopback
    Host headers. It is off for the mount; `AccessGuard` already checks the
    Host, the Origin and the token on `/mcp`.
  - Sync tools now run in a worker thread (mcp 1.x ran them on the event
    loop), so a long `wait_for_capture` no longer stalls the rest of the
    backend.
  - An environment still on mcp 1.x starts with MCP disabled, so reinstall
    `backend/requirements.txt` after pulling; the "MCP support is
    unavailable" warning now includes the import error.
- Node.js: Vitest 5 and jsdom 31 need Node.js 22.22+ (or 24.15+). README.md
  (which said 18+), WEBAPP.md (18+), `Start-OLS2.ps1` (18+), the desktop
  build notes and script (20+) and the frontend's `engines` field now say
  so.
- Verification: backend 1,063 passed, host 1,615, frontend 562 unit tests,
  all at 100% coverage; mock E2E 33 passed. Live `/mcp/` on the running
  backend lists 31 tools and answers a call; stdio mode checked by hand.
  Board: 450/450 passed, 4 skipped. Browser: `hardware.spec.ts` 35/35, then
  the hardware matrix 5/5, on the same backend. A subagent review (frontend
  app code, mcp 2, CI and packaging, tests, security and supply chain) found
  the LAN 421, the stale Node.js notes and the test gaps above; `npm audit`
  and OSV lookups found no advisories.
- Desktop build: `desktop/build-windows.ps1` builds with PyInstaller 6.22.3
  and Electron 39.8.
  - `backend/ols_backend.spec` fix: it put `host/` ahead of `backend/` on the
    import path. Both have an `app` package, so collecting "app" picked up
    the host's GUI modules (4 "Hidden import not found" errors). Collecting
    "driver" also took its 28 test modules, which bundled pytest. The spec now
    puts `backend/` first and leaves test packages and modules out. The bundle
    drops from 49.7 MB to 46.7 MB, and the build log has no errors.
  - The bundled `ols-backend.exe`, started as the desktop shell starts it,
    starts with MCP enabled. It serves the frontend and requires the token on
    `/api`. It lists 31 MCP tools, answers calls and passes tool errors
    through. It accepts a LAN Host and refuses an unknown one. It runs a
    capture on the mock device and on a real MAX1000 board.
  - The portable app starts the bundled backend, which answers REST and MCP
    with the token the app created. Closing the app stops it.

## 2026-11-30 - Second re-review fixes: FTDI error paths, WS cap, parser

Fixes from the re-review of merge 1777ddd.

- Host: `stream_payload` read the reply on a thread whose exception died
  with it, so a failed FTDI read came back as `b''`, the silent short read
  that `_read_n` now raises to prevent (introduced by the previous fix). The
  reader now hands its error to the caller. That error is now its own type,
  `LinkReadError` (an `IOError`), so it can be told apart from a failed write
  or a vanished device, which still reach the caller unchanged. Packet
  exchanges (the classic and raw transactions) treat it as a lost reply:
  partial buffer dropped, FTDI queue resynced, cached registers forgotten,
  then the existing poll runs; a request whose echo was lost is polled for,
  never resent. The fast transaction and the command batch, which already
  fall back on any link failure, now log and resync a `LinkReadError` first
  instead of swallowing it. A batched block read redoes the batch once, then
  reads block by block, without feeding the loss into its slot-size or
  latency guesses; a single block read whose narrow window was lost to the
  link does not count the wider retry's success as a latency increase.
  The warning is logged at most once a second with a count, so a failing
  link polled every 0.5 ms cannot flood the log. Raw streams still raise,
  since they cannot be retried part-way.
  `_xfer_write_bulk` retries a failed read like an empty one and raises only
  after the last attempt. The accelerometer's batched RX read (`gen_rx_read`)
  logs a `LinkReadError` as a warning: its reads pop the RX FIFO, so that
  burst decodes short (other batch failures stay a quiet fallback). Stopping
  the held-CS live stream waits up to 5 s for its reader; if the reader
  still holds the SPI link, it logs an error and raises instead of sending
  cleanup commands that would block on the lock (logged because the
  accelerometer worker closes the stream inside `except Exception: pass`).
  `ols_spi` still imports as a top-level module for old diagnostics that put
  `host/driver` on `sys.path`, falling back only when the `driver` package
  itself is missing.
- Backend: the WebSocket cap is exact. Handshakes still in `accept()` hold a
  reserved slot, so two racing at the limit can no longer both get in.
  `MSA_CORS_ORIGINS` entries are lowercased, so an origin configured with
  capitals matches the browser's lowercase `Origin` in the guard and in
  CORSMiddleware.
- Frontend: the waveform parser reports bad magic as `Bad waveform payload:
  magic is not MSAW`, and refuses a header not padded to 4 bytes (which
  would mis-slice even a `u1` array), a repeated array name, and a body the
  arrays do not exactly account for. The backend writer pads both header and
  arrays, so real payloads are unaffected.
- Browser tests: `hardware.spec.ts` now fails a test that leaves the MIL
  emulator running, instead of swallowing a failed stop.
- Docs: README and the wiki status page quote the current test counts; the
  README says its screenshots are from the generation 9 image.
- Verification: backend 1,056, host 1,630, frontend 565 unit tests, all at
  100% coverage. Board on the generation 10 image: 450/450 passed, 4 skipped
  (the floating AIN3 and AIN1, as before), with no link-read warnings logged.
  Browser on one backend: `hardware.spec.ts` 35/35, then the hardware matrix
  5/5.
- Checked and left unchanged:
  - The preflight exemption is not narrower than `origin_allowed()`. Both
    accept only `MSA_CORS_ORIGINS` or an Origin equal to the request's Host,
    so a page on `localhost` calling `127.0.0.1` fails both. Browsers never
    preflight a same-origin request, and the CORS middleware exists only for
    the listed origins.
  - The deferred HDL items (config CDC, SDRAM `Reset` in the real build, the
    simulation-only delta-RLE tripwire, `capture_compressor`'s FLUSH
    contract, the `Num_Syms` off-by-one) stay deferred. One more assumption
    is now recorded: the continuous-mode budget reload outside the
    `cfg_valid_edge` window relies on the host never rewriting `Samples`
    during a run (the review's point; not re-checked here).

## 2026-11-29 - Re-review fixes: CORS preflight, live-stream lock, payload parser

Fixes from the re-review of the first four post-review commits (it covered
`9e2f883..1b25e3b`, so its HDL and docs items were already fixed by the
generation 10 commits).

- Backend: a CORS preflight from an `MSA_CORS_ORIGINS` origin got 401 from
  the access guard, which runs outside CORS, so an opted-in cross-origin
  client never worked. Preflights from an allowed origin now reach CORS; the
  real request still needs the token. The 128 MiB body cap is also counted as
  the body arrives, so a chunked request without `Content-Length` gets 413. An
  unknown `Host` re-reads the machine's names (at most every 30 s) before a
  421, so a changed LAN address works without a restart. The LAN probe socket
  is closed when its connect fails. Broadcasts send to all clients at once,
  and at most 64 WebSockets are open at a time (more get close code 1013).
- Host: stopping the held-CS live stream closed it from the consumer thread,
  but its SPI link lock was taken on the reader thread. The close raised and
  left the lock held, which would block every later SPI transaction from
  another thread. The reader now closes the stream itself. A failed FTDI read
  raises instead of returning a short (possibly misaligned) result.
  `narrow_digital_flags` refuses a channel outside 0..15 instead of clamping.
- Frontend: the waveform payload parser checks every length, count, dtype
  and alignment, and a bad payload gets "Bad waveform payload: <reason>"
  instead of a raw `RangeError`.
- Checked and left unchanged:
  - The delta stream tail is whole 16-bit words that come after the last
    whole block. It is appended at the end, so it cannot shift earlier
    samples. The FPGA only flushes on a block boundary, so normally there is
    no tail at all.
  - The packed-MSO decoder dropping a partial tail block, and an empty digital
    slice, are documented limits of a decoder used only for analog-only packed
    captures.
  - `apply_glitch_filter` clamps to 0..7 because it mirrors the FPGA's 3-bit
    field; this is now said in its docstring.
  - The pairing token in a cookie and a URL, the 128 MiB request size, and the
    loose API bounds (the device adapters apply the exact limits) stay as they
    are.
- Verification: backend 1,055 passed, host 1,615, frontend 562 unit tests, all
  at 100% coverage. Board on the generation 10 image: 450/450 passed, 4 skipped
  (the floating AIN3 and AIN1, as before). Browser: `hardware.spec.ts` 35/35
  live; `hardware-features.spec.ts` matrix 5/5 on a freshly started backend.
- Browser tests: when the matrix ran right after `hardware.spec.ts` on the
  same backend, narrow-channel Live at 10 kHz and 100 kHz recorded 307.2 kHz.
  `hardware.spec.ts` started the MIL emulator (Modbus demo, 19,200 baud) and
  never stopped it. A listening emulator serves every digital Live request
  as a synthetic session at 16x its baud (by design, and the Capture page
  says so), so those matrix cases, and the rolling ones that happened to
  pass, never reached the board. `hardware.spec.ts` now stops the emulator
  after each test. The matrix stops a leftover emulator or LIS3DH worker
  before it starts, and fails if either is still running. Same order, one
  backend: `hardware.spec.ts` 35/35, then the matrix 5/5.

## 2026-11-28 - Code-review fixes: access token, input limits, host and FPGA (generation 10)

Fixes from the review of 9e2f883.

- Security: every `/api`, `/ws`, `/mcp`, `/connect` and docs request needs the
  per-install access token (`MSA_TOKEN`, or `data/access_token` created on first
  start). A browser pairs once through `/pair?token=...` (the banner link or the
  Diagnostics QR code), which sets an HttpOnly, SameSite=Strict cookie. The
  backend still listens on the LAN by default; requests with an unknown `Host`
  get 421, cross-origin writes and WebSockets 403, and bodies over 128 MiB 413.
  CORS is same-origin (was `*`). `MSA_CORS_ORIGINS` and `MSA_ALLOWED_HOSTS` opt
  in to more. See WEBAPP.md, "Access token".
- Backend: the control lock now also guards COM pairing, the debug bundle and
  session import and delete; MIL presets are confined to their folder; session
  and decoder ids are checked before they reach a path; imports have size, row,
  dtype and timestamp limits; capture and generator settings are bounded.
  Session files are written atomically; a stalled WebSocket client is dropped
  after 0.5 s instead of holding up every broadcast; finished capture jobs are
  capped at 200; channel edits are validated before any is applied.
- Decoders: the UART stop bit is sampled by majority like the data bits (a
  one-sample glitch no longer hides a framing error); an explicit I2C glitch
  filter is used as given (0 stays auto); I2C 10-bit address prefixes
  (0x78-0x7B) are flagged instead of shown as 7-bit addresses.
- Host: a reply that never arrives is reported after its timeout instead of
  after a fixed 8 polls; live streams are serialised with other transactions;
  `stream_payload` refuses to start while an old reader is alive; narrow
  unpacking no longer pads missing samples; a failed generator load stops the
  generator and raises. The unused MPSSE and pyftdi transports are removed.
- FPGA, generation 10 (`IMAGE_GENERATION` x"0A", metadata `BF 0A`):
  - `Bit_Engine`: a host TX write during a burst load, or an RX read during a
    push, assigned the FIFO count twice in one cycle and lost one update. Each
    count now gets one net update per cycle. New bench `tb_bit_engine_fifo_counts`.
  - `spi_packet_rx`: LEN is checked before it is stored, so an oversize packet
    is a clean error, not an out-of-range assignment. New bench `tb_spi_rx_oversize`.
  - `capture_compressor`: not ready while a block's 16th sample waits, so a
    back-to-back feeder can no longer lose a sample (the OLS drains never fed
    that fast). New bench `tb_delta_rle_backpressure`.
  - `spi_packet_tx`: a build request that arrives as SEND_DONE ends is kept.
  - `OLS_SDRAM_Top`: duplicate and overridden ADC select assignments removed.
  - GHDL suite 83 passed.
- Checked and left unchanged (not reachable, or already correct): the FLA
  config crossing (a held-data toggle handshake), SDRAM reset tied low, the
  delta RLE FIFO (peak use 3 words), the delta_calc collision, the analog
  packer two-frame lag, `Num_Syms` off-by-one, the delta stream tail (a
  verbatim anchor), UART truncated break, the I2C plateau scan (linear, now a
  binary search anyway), the SPI chip-select lookup (indices are clamped), and
  block-read truncation (the backend reports it).
- Tooling: `compile.ps1` and the QPF say Quartus 25.1 (they said 18.1); the
  hygiene check also scans new untracked files and `.qpf`/`.csv`; generated
  coverage HTML and Quartus workspace files are no longer tracked.
- Image: generation 10, seed 3, 7,736 LEs (96%), worst setup slack +0.143 ns (`fast_clk`),
  POF SHA-256 `73D7D1A1D4BDFE3418BEFC7865CF5515F759B2E4BDECF34ED1B0A4C26E9CD7B5`, Programmer checksum `0x01D501DB`; 2 of 7 seeds closed timing.
- Board: codec 46/46 three times; full suite 450/450 passed, 4 skipped (Test 12c mixed-lane identity on the floating AIN3 and AIN1, as on generation 9); metadata `BF 0A`; browser `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1`, `PLAYWRIGHT_JUMPER_TX_PIN=2` and `PLAYWRIGHT_JUMPER_RX_CHANNEL=1` 5/5 (matrix 48/48 cases); `hardware.spec.ts` 35/35 live.
- Software gates: backend 1,048 passed (100% coverage), host 1,613 (100%),
  frontend 552 unit tests, GHDL 83.

## 2026-11-28 - Level trigger compares one real sample (generation 9)

- Bug fixed: the level trigger (`REG_TRIGGER_MASK` mode 00, the backend's
  `high`, `low`, `pattern` and `bus_value` triggers) compared the pins in
  sys_clk on `internal_data_r`, whose 16 bits each crossed from the 200 MHz
  capture clock through their own two-flop synchroniser. Bits that changed
  together could land in different sys_clk cycles, so the compare could see
  half the old word and half the new one and start a capture on a state that
  never existed on the pins (for example two channels swapping 01 -> 10 seen as
  11). The architecture review had listed it as a design limitation.
- Fix: new `hdl/rtl/level_match_cdc.vhd` does the masked compare in fast_clk on
  the coherent capture word (`capture_data_fast`, each word one real sample)
  and sends only the one-bit result across, held for three fast_clk cycles
  (15 ns, longer than one 9.98 ns sys_clk period) so a match that lasts a
  single 5 ns sample is still seen. `OLS_Interface` takes the word through a
  new `Inputs_Fast` port and uses it when the new `FAST_LEVEL_MATCH` generic is
  set (the core passes `FAST_SPEED`; other builds keep the sys_clk compare).
  Edge triggers and the serial pattern trigger are unchanged: they look at
  each channel on its own, which per-bit synchronisation keeps exact. A level
  trigger now also catches a state that lasts one 5 ns sample (the old 100 MHz
  compare could miss it).
- New GHDL bench `tb_level_match_cdc`: two channels swap 01 <-> 10 400 times
  while the other 14 change at random; a model of the old path (one bit 6 ns
  late, as uneven routing can make it) fires on 11, `level_match_cdc` never
  does, with sys_clk on the fast_clk edges and 3 ns off them; a one-sample 11
  is caught from either fast edge phase. GHDL suite 80 passed.
- New board test 14b2 (`test_level_trigger`): with a 1 kHz square on CH0, CH0
  high and CH0 low triggers start every capture in that state, a two-channel
  pattern that exists fires, and one that cannot stays idle. The first stored
  sample comes about 5 sample periods after the trigger fires on every image,
  so the square is slow enough that the level cannot change in between (with a
  100 kHz square at 1 MS/s about one capture in four started in the other
  state, on generation 8 as well). Unit tests cover the new test (host 1,646
  tests, 100% coverage).
- Board (2026-11-28): codec 46/46 three times; full suite first 453/454, then 450/450 with 4 skips after the Test 12c change below; the failure is Test 12c's AIN3 lane-agreement check on a floating input, which failed 3 of 5 reruns on the generation 8 image too (in the mixed sweep the two undriven inputs read the same value). Browser `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1`, `PLAYWRIGHT_JUMPER_TX_PIN=2` and `PLAYWRIGHT_JUMPER_RX_CHANNEL=1` 5/5 (matrix 48/48 cases, now including two-channel analog single and Live); `hardware.spec.ts` 35/35 live, 33 passed + 2 skipped mock.
- Test 12c (da7a40a) judges each mixed lane against its one-channel capture only when a discovered analog jumper drives the input. A floating input holds the charge of the conversion before it, so in the mixed sweep AIN3 and AIN1 read the same value (1826/1826) while alone they read 1343 and 1479, which looks just like a duplicated lane; undriven lanes are now reported as skips with both medians. Full suite 450/450, 4 skipped.
- Image: generation 9 (`IMAGE_GENERATION` x"09"), seed 5, 7,668 LEs (95%), worst setup slack +0.108 ns (`sys_clk`), POF SHA-256 `D9E8F53AE7ED09FDCB9ABD5B216F02CE9982B6FCC31E09DDFA3D5B2A0F68A54D`, Programmer checksum `0x01D476F2`; 2 of 15 seeds closed timing.
- Hardware matrix gains "Analog — two channels" (single and Live at
  496,040 S/s) and the live screenshots gain `live-analog-pair-waveform.png`.
  `scripts/render_screenshot_matrix.py` regenerates
  `docs/wiki/hardware-screenshot-matrix.md` from the matrix manifest.
- Backend (789fa2b): the Hardware page's capabilities note said four-channel
  analog runs at ~24 kS/s per lane and mixed at ~49.7 kframes/s (generation-6
  figures); it now takes the rates from `adc_rates` for the connected image
  (248,020 S/s and 496,040 frames/s on generation 7 and later).
- Screenshots regenerated on generation 9 and placed in the wiki and README
  (capture controls, pages, decoder UI, machine-in-loop, waveform viewer); 36
  screenshots of modes and rates the app no longer offers were removed (they
  stay in git history), and two links to a screenshot deleted in 57c19c3 now
  point to its history. The README's current-image paragraph carries only the
  current image; the history is in `docs/fpga-images.md`.

## 2026-11-28 - Two-channel analog and exact packed steps (generation 8)

- Bug fixed (image c6b79ac): the packed four-channel analog path (`mso_capture`:
  `delta_calc` -> `analog_packer`) stored each sample as a delta from the previous
  sample of the same lane, saturated to signed 11 bits (-1024..+1023). Any step
  over 1023 codes between two samples of one lane decoded wrong until the next
  block's anchor, up to three samples later (a block is 4 anchors + 12 deltas = 4
  samples per lane). A new bench probe found it: a full-scale D0 square wave into
  AIN6 during a four-channel capture read 3071 (4095 - 1024) for up to three
  samples after each falling edge, and edges showed only at block boundaries
  (half periods 80, 80, 80, 80, 80, 76 samples instead of an even 79/80). The bug
  predates generation 7, but generation 7's ten-times-faster sampling made it much
  easier to hit (lane samples 4 us apart instead of 40 us).
- Fix: deltas are now (sample - prev) mod 4096 read as a signed 12-bit value, and
  the block width W can be 0..12 (was 0..11; the 4-bit header field holds it), so
  every step decodes exactly with the host's 12-bit masked running sum. A
  full-scale step 4095 -> 3 is now the tiny delta +4. Worst case a block is 1
  header + 4 anchors + 10 payload words = 15 words per 16 samples. The host
  decoders (`host/driver/mso_packed.py`, `backend/app/hardware/packed_decoder.py`)
  accept W=12 headers (aa8fd00, 3ee13ec); they already summed modulo 4096. On the
  board the four-channel a4 square wave high level is 4094.9 (sd 0.64), where it
  was 4065 (sd 321); edges settle within one sample and half periods are 79..80
  samples (mean 79.36 = 320.0 us, matching 248,020 S/s).
- Two-channel analog mode (image c6b79ac, driver aa8fd00, backend 3ee13ec,
  frontend b129dfd): `REG_FLAGS` bit 7 (Packed_Pair) makes the packed sweep
  convert lanes A, B, A, B instead of the four inputs. In that mode bits 9:8 name
  lane A and bits 11:10 lane B (the otherwise unused analog-channel field); lane i
  is ADC mux channel i+1 (lane 0 = AIN3 `a1`, 1 = AIN1 `a2`, 2 = AIN4 `a3`,
  3 = AIN6 `a4`). Each of the two inputs is converted every other ADC slot, evenly
  spaced, at half the ADC rate: 496,040 S/s per channel (992,080 / 2). The packer
  is unchanged; the host merges packed lanes 0+2 into A and 1+3 into B (driver
  `merge_pair_lanes`, `packed_pair_flags`; `OLSDeviceSPI.packed_pair` is true for
  generation >= 8).
- Backend: modes `analog_pair` (single capture) and `analog_pair_continuous`
  (Live; streams the packed ring with the digital packets dropped through
  `REG_FLAGS` bit 23, like four-channel Live). New `CaptureSettings` field
  `analog_pair: [int, int]` (two different analog channel numbers 1..4, default
  [1, 2]); new strategy `backend/app/hardware/strategies/analog_pair.py` (a
  subclass of the four-channel strategy). `adc_rates` gains
  `PACKED_PAIR_MIN_GENERATION = 8`, `packed_pair(dev)` and `pair_rate_hz(dev)`;
  capabilities `image_features` gain `packed_pair`, and `analog_rate_note`
  mentions the two-channel rate on generation 8. Images older than 8 get the
  validation error "Two-channel analog needs FPGA image generation 8 or later".
- Frontend: new capture source tile "Analog — two channels" (only on images
  reporting `packed_pair`, or when already selected), one rate of 496.04 kHz, two
  selects "First analog input" and "Second analog input" (picking the other slot's
  input swaps them), and a Live coverage note "per channel". The Device page lists
  "Two-channel analog". On the board an AIN6 square wave in pair mode at
  496.04 kS/s has half periods of 158..159 samples (mean 158.75 = 320.0 us) and
  clean edges within one 2 us sample.
- Image: `CMD_GET_METADATA` bytes 10/11 are `BF 08`. Quartus Prime Lite 25.1, full
  mixed-signal profile. Of seeds 8, 9 and 4, only seed 4 closed timing: slow 85 C
  setup slack `sys_clk` +0.600 ns, `fast_clk` +0.174 ns, `sdram_core_clk`
  +0.360 ns (seeds 8 at -0.165 ns and 9 at -0.561 ns missed on `fast_clk`).
  7,769 of 8,064 logic elements (96%). POF SHA-256
  `8860B553AACFF6D56F842687E7FAB13F67ED2FD44F8B33748390214F78FAB996`, Programmer
  checksum `0x01DA86D2`. `compile.ps1` now defaults to seed 4 (was 8). Built and
  flashed 2026-11-28; flash with `.\flash_and_verify.ps1 -ExpectedChecksum
  0x01DA86D2`.
- Analog accuracy check (519f03f, new `backend/probes/probe_adc_fast_quality.py`;
  bench: MCP4725 DAC on SDA D3 / SCL D4 driving AIN4, D0 -> AIN6 jumper):
  one-channel AIN4 reads the same at 992 kS/s and at 99.2 kS/s (means within 1.2
  codes at DAC codes 200..3900); a DAC 0.16 -> 3.14 V step rises 10-90% in 5.0 us,
  which is the MCP4725's own slew; a D0 edge into AIN6 settles within one sample
  (1 us) at 992 kS/s, high 4094.2 / low 3.6 codes. Limitation: in any
  multi-channel sweep (four-channel or pair) AIN4 reads about 10 codes (8 mV,
  about 0.25% of full scale) lower while AIN6 is high. That is analog coupling
  between inputs, not a data error; the four-channel AIN4 reading is 1..11 codes
  below the one-channel reading. Analog input bandwidth beyond these steps is not
  characterised.
- Driver fix (01791ac): a `delta_rle` read whose sample count is not whole blocks
  ends with a block that runs past the range, and its tail is stale SDRAM from an
  earlier capture. When that stale data was busy (packed analog left by a Live
  soak) it overflowed delta and, in a short read whose final batch had two blocks,
  counted as 50% busy and switched the whole session to `rle` (the hardware
  compression-sweep e2e then found no `delta_rle` timing at 1 MHz). That partial
  last block is now left out of the busy count (it is still re-read raw if bad).
- Soak script (519f03f): `scripts/backend_live_soak.py` gains mode
  `analog_pair_continuous` (AIN4 + AIN6 at 496,040 Hz), lossless-checked and run
  only on an image reporting `packed_pair` (`MODE_FEATURES`, `runnable_modes`); on
  other images it prints "skipping analog_pair_continuous: not on this image".
- Board evidence (2026-11-28): `flash_and_verify` cut-short probe pass, codec suite
  46/46 three times; backend soak over HTTP, 300 s each, `analog_pair_continuous`
  at 496,040 Hz per channel and `analog_all_continuous` at 248,020 Hz per lane,
  PASS, 0 gaps, 0 dropped, observed 1.000; a 30 s soak of all nine Live modes all
  PASS, observed 1.000, 0 gaps. Browser: `hardware.spec.ts` 35/35;
  `hardware-features.spec.ts` (`PLAYWRIGHT_HARDWARE_MATRIX=1`,
  `PLAYWRIGHT_JUMPER_TX_PIN=2`, `PLAYWRIGHT_JUMPER_RX_CHANNEL=1`) 5/5. Full board
  suite: 449/449 passed, 0 skipped.
- Live with the app open (b7e5a8b): with the web app open on a Live session,
  Live lost samples (digital rolling 84-95% observed, several gaps), not for
  lack of CPU (1.3 of 16 cores busy): the page refetched the status, the whole session list and the session JSON for every Live chunk (about 50 requests a second), and that work delayed the host-paced USB reader enough for the SDRAM ring to overrun. Fixed in b7e5a8b: those refreshes are throttled to once a second (leading + trailing) and `/api/status` counts sessions without sorting them; with the page open all nine Live modes kept 100% (30 s each; rolling, digital_narrow and analog_pair_continuous 180 s each).
- Software gates: GHDL 79 passed (new `tb_analog_wrap`: 256 samples with a
  full-scale square, a wrapping +1500 ramp and random codes round-trip exactly at
  widths 3..12; `tb_analog_packer` is now 12-bit; `tb_spi_rsp_bytes` expects
  `BF 08`), backend 977 passed (100% coverage), host 1,639 passed (100%), frontend
  542 unit tests, soak script tests 50.

## 2026-11-27 - Analog sampling at 992 kS/s (generation 7)

- Why it was slow (1713559): the ADC was clocked at 11.93 MHz with the modular
  ADC IP's divide-by-40 setting (clkdiv 4, meant for a 40 MHz input), a 298 kHz
  core clock; and `ADC_Controller` issued one command and waited for its result
  before the next. The IP takes the next command while a conversion runs and
  acknowledges it (`cmd_ready`) as the conversion ends, returning each result one
  conversion late; with no command waiting it flushes the result and waits two
  more conversion periods (WAIT_PEND, then PRE_CONV), so only one period in three
  converted (99,400 conversions/s).
- FPGA (1713559): PLL c3 is 9.92 MHz (12 MHz x 167 / 202; counter 101 of the
  1002 MHz VCO) with the IP's divide-by-10 (clkdiv 2): a 992.08 kHz core clock,
  just under the 1 MS/s rating (992,080 conversions/s). The controller keeps
  `cmd_valid` high, puts the next channel on the bus the cycle after each
  acceptance and matches results to channels through an in-order queue. SDC
  `adc_clk` updated. New `REG_FLAGS` bits 31:24: analog frame decimation, keep
  one ADC frame in every (value + 1), counted in real ADC frames, so a lower rate
  is exactly the full rate / K; it applies to the frame path (one-channel and
  mixed), not packed four-channel. Image generation 7 (`CMD_GET_METADATA` bytes
  10/11 `BF 07`).
- Simulation: the modular-ADC model (`altera_modular_adc_control_model.vhd`) now
  follows the IP handshake; `sim_pkg` has `adc_model_tagged` for channel-tagged
  data. `tb_adc_controller` Test 4 checks 400 conversions in 400 slots with every
  result on its channel and none lost (the old controller lost one against this
  model). GHDL suite 78 passed.
- Bitstream: Quartus seed 8 (`compile.ps1` default, was 4): 3 seeds tried, 2
  closed (8 and 9; seed 4 missed at -0.185 ns). Slow 85 C setup slack `sys_clk`
  +0.418 ns, `fast_clk` +0.350 ns, `sdram_core_clk` +0.148 ns; 7,699 of 8,064
  logic elements (95%). POF SHA-256
  `DF798F3B98BD0E5CDC96111042C97D4EDF982F5CB21C1B515484E1C4CCBAB1F1`,
  Programmer checksum `0x01D7AB13`. Built and flashed 2026-11-27.
- Backend (15e8e29): new `backend/app/hardware/adc_rates.py` holds the connected
  image's ADC rate (992,080 Hz on generation 7, 99,400 before); mixed is half
  (496,040 frames/s), packed four-channel a quarter per lane (248,020).
  One-channel and mixed captures map the requested rate to a decimation K and
  stamp full / K. Live one-channel analog fits the link at the full rate (992 k
  words/s); Live mixed is three words per frame, limited to 1.25 M words/s / 3 =
  416.7 kHz, so the full 496 kHz scan needs K >= 2 (Live mixed maximum 248.02
  kHz). Live ceilings compare the rate a request actually runs at. Single-shot
  analog and mixed use the vectorised decoders. Capabilities report
  `image_features.fast_adc` and an `analog_rate_note` with the image's rates.
- Frontend, soak, e2e (a350345, f24d615): with `fast_adc`, one-channel analog
  offers 99.208, 248.02, 496.04 and 992.08 kHz; mixed 49.604, 124.01, 248.02 and
  496.04 kHz (Live up to 248.02 kHz); four-channel analog 248.02 kHz per lane; the
  fastest is the default. Older images keep 99.4 / 49.7 / 24.85 kHz.
  `scripts/backend_live_soak.py` runs `analog_continuous` at 992,080,
  `mixed_continuous` at 248,020 and `analog_all_continuous` at 248,020. The
  e2e matrix and capture-controls specs use these rates; the screenshot matrix
  now clicks One capture for single-shot cases (a source tile keeps the previous
  acquisition).
- Board evidence (D1-D2 jumper bench): ring-producer probe, 5 s each, one channel
  992,183 frames/s (the 5 s status-read timing has about +-200 ppm jitter, so the
  clock-derived 992,080 is used), keep 1/2 496,038, keep 1/10 99,207; mixed
  496,030 frames/s (1,488,090 words/s), keep 1/2 248,015; packed four-channel
  631 k words/s, lanes balanced; ADC codes steady, about 1 LSB standard deviation
  on a still input. Backend soak over HTTP, 300 s each: `analog_continuous` at
  992,080 Hz, `mixed_continuous` at 248,020 Hz, `analog_all_continuous` at
  248,020 Hz per lane, PASS, 0 gaps, 0 dropped, observed 1.000; 60 s of all
  eight Live modes PASS, observed 1.000; a soak session was recorded at
  sample_rate 992080. Full board suite
  (`HW_VALIDATION_JUMPER_PRESENT=1 python -m app.hw_validation --allow-skips`)
  449/449, 0 skipped; codec 46/46 three times. Browser
  `hardware-features.spec.ts` (`PLAYWRIGHT_HARDWARE_MATRIX=1`,
  `PLAYWRIGHT_JUMPER_TX_PIN=2`, `PLAYWRIGHT_JUMPER_RX_CHANNEL=1`) 5/5;
  `hardware.spec.ts` 35/35.
- Software gates: backend 964 passed (100% coverage), host 1,630 passed (100%,
  unchanged), frontend 539 unit tests (100%), soak script tests 49, source
  hygiene 0 problems, GHDL 78 passed.

## 2026-11-27 - Four-channel analog Live is gap-free (generation 6)

- Why it could not stream (12bcf89): the packed MSO capture interleaves analog
  blocks with digital RLE packets, and every digital slice emits a packet at
  least every 512 fast clocks. Idle pins alone produced 1,626,627 words/s
  (96% of the packed ring), more than the FTDI link carries (about 1.41 M
  words/s), so four-channel analog Live repeated short captures and recorded
  about 1.4% of real time.
- FPGA (12bcf89): `REG_FLAGS` bit 23 "packed analog only" makes `mso_capture`
  accept and discard the digital RLE packets (the encoder keeps running); the
  stream carries analog blocks only, 60,925 words/s measured for four lanes.
  New port `mso_capture.digital_enable` (2-FF synchronised), plumbed
  `OLS_Interface` (`Packed_Analog_Only`) -> core -> top. Image generation 6
  (`CMD_GET_METADATA` bytes 10/11 `BF 06`; the feature byte is full, so the
  host checks generation >= 6). `tb_mso_capture_probe` covers disabled,
  analog-still-flowing and resumed; GHDL 78 passed. Quartus seed 4
  (`compile.ps1` default, was 8): 4 seeds tried, 2 closed (4 and 9); slow 85 C
  setup slack `sys_clk` +0.159 ns, `fast_clk` +0.098 ns, `sdram_core_clk`
  +0.307 ns; 7,629 of 8,064 logic elements. POF SHA-256
  `9386EEC263A706EEF538A6619067898452781B3456409D52A81C1F2770267111`,
  Programmer checksum `0x01D469FE`.
- Driver (5537528): `PackedAnalogStream` in `driver/mso_packed.py` decodes the
  packed analog sub-stream incrementally, carries a block split across chunks,
  resynchronises at start and after a gap on a v2 header plus four valid anchor
  words, and ignores digital packets; about 1.76 M samples/s. New constants
  `REG_FLAGS_PACKED_ANALOG_ONLY_MASK` and `PACKED_ANALOG_ONLY_MIN_GENERATION`,
  and the `OLSDeviceSPI.packed_analog_only` property.
- Backend (afe4342): `analog_all_continuous` streams the ring on a generation-6
  image (decoded into lanes a1-a4); older images keep repeated captures.
  Coverage is decoded time plus skipped words at the observed seconds per word.
  Capabilities `image_features` gains `packed_analog_stream`. The packed lane
  rate is now the one-channel ADC rate / 4 = 24,850 Hz (it was 24,000 Hz, so
  four-channel analog time axes, single captures too, were 3.5% off); measured
  24,852 samples/s per lane with all four lanes in step.
- Frontend and scripts (2460413): four-channel analog offers 24.85 kHz. With
  `packed_analog_stream` the capture panel says Live keeps every ADC frame at
  the measured frame rate and the summary says it streams all four lanes
  without gaps; older images keep the gap warning. The device page lists
  "Four-channel analog Live". `scripts/backend_live_soak.py` reads
  `/api/device/capabilities` and checks `analog_all_continuous` gap-free when
  the image reports `packed_analog_stream`; its sample rate is 24,850.
- Board (generation 6, D1-D2 jumper): packed stream probe 20 s, 60,925 words/s,
  0 gaps, 0 overruns, dropped 0, no resyncs, 24,852 samples/s per lane.
  Backend soak `analog_all_continuous` 300 s: 0 dropped, 0 gaps, observed 1.000.
  60 s soak of all eight streamed modes: observed 1.000, 0 gaps, 0 dropped.
  Full suite 449/449 with 0 skipped; codec 46/46 three times; browser
  `hardware-features.spec.ts` 5/5 (42 captures) and `hardware.spec.ts` 35/35.
  Software: backend 956 passed, host 1,630 passed, frontend 537 unit tests
  (all at 100% coverage), soak script tests 49, GHDL 78.

## 2026-11-27 - Live coverage reads 100%; hardware e2e race fixed

- Live health (defb1d5, ff5fcf7): streamed Live chunks report the real time
  they cover from the ring cursor, and `observed_fraction` is samples kept
  divided by samples spanned, so a gap-free stream reads exactly 1.000 (it
  read 0.992-0.999 because device setup and read latency counted as missing
  time). Repeated finite captures measure wall-clock time from their first
  sample. Measured against the producer index, the sample clock is within
  5 ppm of 200.4 MHz. The backend soak's lossless threshold is now 0.999.
  Board, 60 s each through the backend: every streamed mode 1.000 with 0
  gaps and 0 dropped; analog_all_continuous 0.014 (gapped by design).
- Control lock (defb1d5): `connect()` replacing an already connected device
  no longer releases the control lock (an explicit disconnect still does).
  A second connect racing the web app's startup auto-connect dropped the
  caller's control, which failed the hardware e2e "device page" test.
- Single-shot rate (ea09476): single-shot digital and narrow captures stamped
  the requested rate although the FPGA samples at 200.4 MHz / (divider + 1),
  so their time axis was about 0.2% off at most rates and 2.2% at 14 MHz.
  They now report the divider rate, as Live already did. The 14 MHz option is
  removed (no divider reaches it within 2%).
- Hardware e2e (7553dc4): the compression sweep waits for the new capture's
  own session instead of a `done` state left by the previous capture; the
  live-session screenshots find the hardware-matrix sessions by name under the
  measured analog rates; the matrix adds packed 2, 4 and 8 channel cases (42
  captures). On the board with the D1-D2 jumper: `hardware.spec.ts` 35/35 and
  `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1
  PLAYWRIGHT_JUMPER_TX_PIN=2 PLAYWRIGHT_JUMPER_RX_CHANNEL=1` 5/5.

## 2026-11-27 - Multi-channel narrow mode, seed 8 image (generation 5)

- FPGA (32ddf7f, tests in hdl/tb/tb_narrow_width.vhd): narrow mode packs
  16 / L samples of L = 1, 2, 4 or 8 adjacent channels per 16-bit word.
  `REG_FLAGS` bits 22:21 are log2 of the lane count. The group is aligned to L
  and taken from the narrow channel field (bits 17:14), so an unaligned channel
  selects the group that contains it (channel 5 with 4 lanes is D4-D7). Sample
  `k` occupies bits `k*L` to `k*L+L-1`, lane `j` at bit `k*L+j`; one lane is
  unchanged. `CMD_GET_METADATA` bytes 10/11 are now `BF 05`: feature bit 7
  (0x80) is multi-channel narrow, image generation 5. Bit 6 (0x40) stays
  reserved for the host's chained-delta readback flag and is clear. The lane
  selector is shallow (lane `j` reads one of `16>>j` inputs). New testbench
  covers 1/2/4/8 lanes, aligned and unaligned groups, up to 200 MS/s with every
  tick packed once, in order, no drops. GHDL suite: 78 passed.
- Bitstream: Quartus seed 8 (`compile.ps1` default was 6). 14 seeds swept, 3
  closed (8, 9, 4), all fit. Seed 8 slow-85C setup slack: `sys_clk` +0.152 ns,
  `fast_clk` +0.189 ns, `sdram_core_clk` +0.312 ns; 7,640 of 8,064 logic
  elements (95%), 4,593 registers, 111,455 of 387,072 memory bits. POF SHA-256
  `0EF63792...19168D`, Programmer checksum `0x01D3A01A`. Flashed; verify-only
  matched. Details in `docs/fpga-images.md`.
- Host driver (8b4968a, `host/driver/wire_format.py`):
  `narrow_digital_flags(channel, lanes=1)`, `narrow_group(channels)` (smallest
  aligned group; `ValueError` beyond 8 channels or across D0-D7 and D8-D15),
  `unpack_narrow_digital_words(..., lanes=1)`, `narrow_lanes_from_flags`,
  `narrow_samples_per_word`, `NARROW_FLAGS_MASK`. `OLSDeviceSPI.narrow_lanes`
  (feature bit 7) and `ring_words_per_second(rate)` (rate x lanes / 16 in
  narrow mode).
- Backend (2210372): `digital_narrow` captures the smallest aligned group that
  holds `settings.enabled_digital` and masks channels that are not enabled.
  Gap-free Live ceiling is 20 MHz / lanes: 20, 10, 5 and 2.5 MHz for 1, 2, 4 and
  8 channels (16-channel Live stays 1.25 MHz). Packed depth is 4,194,304 words
  x 16 / lanes samples. Validation errors: channels spanning both halves, and
  more than one lane on an image without `narrow_lanes` ("needs FPGA image
  generation 5"). Capabilities `image_features` gains `narrow_lanes`; the mode
  note reads e.g. "Packed 4-channel narrow digital mode on d8-d11". Fixed a
  stale capabilities note: mixed mode is about 49.7 kframes/s (it said about
  125).
- Front end (ea13e7e): the source tile "High-speed single channel" is now
  "High-speed few channels". A "Packed channels" select lists every aligned
  group (16 single channels, 8 pairs, 4 quads, 2 octets) with labels such as
  "4 channels, live up to 5 MHz". Rate options are only the gap-free ones for
  the chosen group; switching groups keeps the rate when it still fits, else
  takes the group maximum; a selection that fits no group falls back to D0.
  2.5 MHz added to the digital rate list. The Live notice now reads "Live keeps
  every sample: 16 channels up to 1.25 MHz; 8, 4, 2 or 1 packed channels up to
  2.5, 5, 10 or 20 MHz." The device page shows the "Narrow 2/4/8 channels" image
  feature. New screenshot `capture-packed-4-channels.png`.
- `scripts/backend_live_soak.py` (973324e): new modes `narrow_2`, `narrow_4`
  and `narrow_8` (D0 upwards at 10, 5 and 2.5 MHz), checked gap-free like the
  other ring modes.
- `hdl/proj/flash_and_verify.ps1` (159568d) judges steps by exit code. With
  output redirected, PowerShell 5.1 turned the cut-short probe's deliberate
  overflow stderr line into an error that failed a passing step.
- Board evidence (this image): packed lane probe through the host driver (raw
  block reads, 20 s each, CH0 100 kHz square wave) ran 1 lane at 20.04 MS/s, 2
  at 10.02, 4 at 5.01 and 8 at 2.505 MS/s, each 1.25 M words/s with 0 gaps, 0
  overruns, dropped counter 0 and about 4.0 million CH0 half-periods with 0
  outside tolerance. Backend soak: `narrow_2`, `narrow_4` and `narrow_8` 300 s
  each PASS, 0 dropped, 0 gaps, observed 0.993, 0.993, 0.992. 60 s of all
  modes: rolling 0.992, digital_narrow 0.995, narrow_2 0.993, narrow_4 0.995,
  narrow_8 0.996, analog_continuous 0.998, mixed_continuous 0.998 (all 0 gaps, 0
  dropped); analog_all_continuous 0.013 (gapped by design).
  `live_rle_cut_short_probe` 12 iterations, 0 differ; `hw_validation codec`
  46/46 three times, full suite 449/449 with 0 skipped (D1-D2 jumper,
  `HW_VALIDATION_JUMPER_PRESENT=1`).
- Software gates: backend 944 passed (100% coverage), host 1,615 passed (100%),
  frontend 536 unit tests (100%), typecheck and build clean, scripts 48, source
  hygiene 0 problems. Mock e2e `hardware.spec.ts`: 33 of 35; the two failures
  ("hardware-aligned device page" and "compression sweep shows raw and
  delta_rle throughput differences", live hardware only) also fail on the commit
  before this work.

## 2026-11-27 - Gap-free Live streaming (backend and front end)

- Live (auto-rearm) capture streams the SDRAM ring through
  `ExistingHostAdapter.stream_capture` (raw readback, numpy decode) for
  16-channel digital, one-channel narrow, one-channel analog and mixed
  (6085e36, c73b2ca, 21ddc5e, 6731941). Before, all but narrow were repeated
  finite captures that missed the time spent reading each chunk back.
  Four-channel analog Live still repeats finite captures and is labelled as
  gapped.
- (Superseded the same day for narrow mode by the multi-channel entry above:
  the narrow ceiling is now 20 MHz / lanes.) Live ceilings:
  `LIVE_DIGITAL_MAX_RATE_HZ` 1.25 MHz and
  `LIVE_NARROW_MAX_RATE_HZ` 20 MHz, from the measured USB readback limit
  (about 1.41 M words/s raw). The UI offers only rates up to these and the
  backend rejects a Live start above them. Live always reads back uncompressed.
- Analog time base: frames are ADC-paced, so `ADC_FAST_FRAME_RATE_HZ` is 99,400
  and `ADC_SCAN_FRAME_RATE_HZ` is 49,700 (were the requested rate and 125,000).
  The UI offers only 99.4 kHz (one-channel analog) and 49.7 kHz (mixed).
- Backend fixes found by the soak: the narrow unpack is vectorised (8ed161c,
  about 5.5 MS/s before) and the narrow mode note is attached to the first chunk
  only (4210d63); the Live window cap is 65,536 samples (7fab65c).
- `scripts/backend_live_soak.py` checks gaps and observed_fraction >= 0.95 by
  default for the four ring-streamed modes (c5fd17a). Seed-6 evidence: 600 s at
  16-channel 1.25 MHz and narrow 20 MHz, 0 gaps and 0 dropped; 60 s of all five
  modes gap-free except four-channel analog. See
  `docs/wiki/hardware-validation.md`.

## 2026-11-26 - Seed 6 image: block-RAM pass

- FPGA (d83086e, 7e9416c, 3389102): third area pass, moving small register
  arrays into block RAM; no host-visible protocol change and no host or backend
  code changed. `delta_calc` keeps `prev[]` in a 4 x 12 M9K (the write is delayed
  one cycle and the same entry is never read and written together), and the
  anchors are no longer registers in `delta_calc` plus a copy in `analog_packer`:
  `delta_calc` writes each anchor into a two-bank 8 x 12 M9K in the packer, the
  bank toggling per frame (d83086e). `capture_compressor` keeps its packed
  deltas in a 5 x 15 M9K; two deltas wait in a 10-bit partial register and the
  flush reads 2 cycles per word (7e9416c). One more register follows both 200 MHz
  RAM outputs (`delta_calc` stage S1b, packer `anc_q2`) (3389102); without it a
  30-seed sweep closed none (fast_clk -0.87 ns or worse at every seed).
- Tried and reverted: "rsp_buf built at feed time" (a60838f, reverted by
  2200df7). It passed GHDL 77/77, but synthesis showed -122 registers and +83
  LUTs, a net +60 LEs, so the review's estimate did not hold.
- Synthesis (quartus_map) estimate 9,168 -> 8,873 LEs (295 fewer) before the
  timing fix. GHDL suite 77/77.
- Long live-mode soaks (6e896b2, 8f4b9c2): `HW_VALIDATION_SOAK_S`, a rollover
  soak (`HW_VALIDATION_ROLLOVER_RATE`) and `scripts/backend_live_soak.py`. They
  found a 50 MS/s rle lapping bug: the host reader reads windows 3.68-3.90 M
  samples behind the producer, the writer laps them during the roughly 7 ms
  read, and about 0.1% of runs are affected (raw transport is clean). Not fixed
  yet; it is a known failure in `docs/wiki/hardware-validation.md`.
- Build: the seed sweep results folder is keyed on the `compile.ps1` settings
  too (7748a85).
- Seed sweep: seeds 1-40 on the new RTL. 21 of 40 close timing, 0 fail to fit.
  Best is seed 6 at +0.395 ns worst setup, then seed 29 (+0.348) and seed 27
  (+0.345). (Seed-24 RTL f09e67d: 19 of 55 closed, best +0.300 ns.)
- Tier 0 experiments on this RTL: physical-synthesis combinational logic OFF
  closed 5 of 20 seeds (best +0.095 ns) for about 45 LEs, so it stays ON;
  `OPTIMIZATION_TECHNIQUE AREA` instead of `SPEED` on `Fast_Logic_Analyzer_SDRAM`
  gave fits identical to SPEED on every seed (no effect).
- The current image is seed 6, built 2026-11-26 with Quartus Prime Lite 25.1,
  full mixed-signal profile, from RTL commit 3389102 (image commit 661df24). POF
  SHA-256 `017AA139...884333`, programmer checksum `0x01D61500`, assembler
  checksum `0x00508F67`. A clean local build reproduces the sweep POF byte for
  byte; `compile.ps1` and the QSF now default to seed 6. 7,676/8,064 logic
  elements (95%), 4,573 registers, 111,455/387,072 memory bits (29%).
- Timing: slow 1200 mV 85 °C setup slack sys_clk +0.631 ns, fast_clk +0.395 ns,
  sdram_core_clk +0.464 ns (worst +0.395 ns, fast_clk); fast 1200 mV 0 °C worst
  hold sys_clk +0.091 ns (fast_clk +0.104 ns, sdram_core_clk +0.151 ns); all 66
  checks pass. Design worst-case MTBF about 1,180 s (seed 24 was about 2,810 s).
- Board (D1-D2 digital jumper and MCP4725 DAC on SDA D3 / SCL D4 / VOUT AIN4
  fitted): `flash_and_verify.ps1 -ExpectedChecksum 0x01D61500` with
  `HW_VALIDATION_JUMPER_PRESENT=1` passed every step: cut-short probe, codec
  46/46 three times, full suite 449/449 with 0 skipped. New 126/126, analog 3/3,
  accel 6/6, soak mode 15/16: the 60 s 3.34 MS/s live rle soak and every
  rollover 2**32 wrap check pass; the known 50 MS/s rle lapping CH0 check fails
  (2,289 bad of 1,042,965 runs; also present on seeds 24 and 55). Backend live
  soak (`scripts/backend_live_soak.py`, 30 s per mode): all five Live modes
  streaming, no stall, no dropped samples. MCP4725 six-point tests all
  acknowledged within 3.6 mV; 1 Hz sine at 1.0003 Hz, max error 8 mV.

## 2026-11-26 - Seed 24 image: second area pass (superseded 2026-11-26)

- FPGA (2c7daa4, 96c2f30, f09e67d): second area recovery pass, no host-visible
  change and no host or backend code changed. `OLS_Interface` `block_buf` is now
  512 x 16 (was 256 x 32) addressed by the byte counter; the pack register, the
  odd-count pad step and the word and byte counters are gone, and the wire format
  is unchanged (2c7daa4, -108 LEs at synthesis). The SDRAM controller's own
  20,000-cycle power-up wait counter is removed: `SDRAM_Interface`'s 5 ms reset
  hold already covers the SDRAM 100 us power-up wait (96c2f30, -33). The stream
  remaining-count registers are sized by a new `Max_Blk_Count` generic (the core
  passes 16384; 23 -> 15 bits), the response FIFO takes the SDRAM read-data
  register directly (the `rdfifo_wdata` copy is gone), and the 200 MHz sample
  divider reloads from one pclk register `cfg_rate_reload` (`fast_rate_reload_r`
  removed) (f09e67d, -58 combined). The ring-end compare was already compiled out
  earlier.
- Not done: removing the pclk single-shot budget. The review assumed the
  FAST_CLK budget already caps the producers, but in raw single-shot the 200 MHz
  producer keeps writing after its budget is spent; the pclk budget is what
  truncates to the exact sample count, and removing it would need new gating on
  the fast_clk path.
- Synthesis (quartus_map) estimate 9,371 -> 9,168 LEs (203 fewer). GHDL suite
  77/77.
- Seed sweep: seeds 1-55 on the new RTL (f09e67d). 19 seeds close timing, 0 fail
  to fit. Best is seed 24 at +0.300 ns worst setup, then seed 3 (+0.278) and seed
  10 (+0.221). (Previous RTL 6eb736c: 21 of 55 closed, best seed 55 at +0.335.)
- The image (superseded by seed 6 on 2026-11-26) was seed 24, built 2026-11-26 with Quartus Prime Lite 25.1,
  full mixed-signal profile, from RTL commit f09e67d (image commit 3d0c75c). POF
  SHA-256 `86FD498A...A08E43`, programmer checksum `0x01D933E1`, assembler
  checksum `0x0052A087`. A clean local build (`compile.ps1 -Seed 24`) reproduces
  the sweep POF byte for byte; `compile.ps1` and the QSF now default to seed 24.
  7,772/8,064 logic elements (96%), 4,758 registers (4,738 dedicated logic
  registers), 111,236/387,072 memory bits (29%).
- Timing: slow 1200 mV 85 °C setup slack sys_clk +0.300 ns, fast_clk +0.307 ns,
  sdram_core_clk +0.313 ns, SDRAM_CHIP_CLK_OUT +1.098 ns, SPI_SCK_EXT +11.645 ns;
  worst slow-corner hold fast_clk +0.285 ns; fast 1200 mV 0 °C worst hold
  fast_clk +0.103 ns; all 66 checks positive. Design worst-case MTBF about
  2,810 s (seed 55 was about 4,000 s, seed 7 1,210 s).
- Board (2026-11-26, D1-D2 digital jumper and MCP4725 DAC on SDA D3 / SCL D4 /
  VOUT AIN4 fitted): `flash_and_verify.ps1 -ExpectedChecksum 0x01D933E1` with
  `HW_VALIDATION_JUMPER_PRESENT=1` passed every step: cut-short probe, codec
  46/46 three times, full suite 449/449 with 0 skipped. New 126/126, analog 3/3,
  accel 6/6, soak 4/4. MCP4725 six-point tests all acknowledged and within
  6.8 mV; 1 Hz sine at 1.0003 Hz, max error 3.1 mV.

## 2026-11-26 - Seed 55 image: area recovery (superseded 2026-11-26)

- FPGA (c85153a, e60b1de, ea5eb4d, 6eb736c): area recovery, no host-visible
  change. `ADC_Controller` holds `cmd_channel` bit 4 at 0 (only channels 0-8 are
  used; temperature sensor 17 and recalibrate 31 are unreachable), so synthesis
  drops the Altera ADC FSM's averaging and recalibration logic. `Bit_Engine`
  sets `no_rw_check` on the generator TX RAM (no read-during-write bypass).
  `spi_packet_rx` uses one CRC update cone (received CRC low byte folded into the
  running CRC; no `crc_rx` register). `rle_compressor` loses `pend_val` (always
  equal to `prev`). `Generic_Pattern_Trigger`: the previous clock/start bits are
  one-cycle delays of the selected bits (one 16:1 mux per lane instead of two),
  and the bit timer counts down to 1 with reload (no Baud_Div-1 / Baud_Div/2-1
  adders or 16-bit compares), timing unchanged. New testbench
  `hdl/tb/tb_pattern_trigger_equiv.vhd` runs the previous implementation beside
  the new one over 400 random configurations: 6,512 triggers, 0 mismatches.
  `Fast_Logic_Analyzer_SDRAM` loses the dead `FAST_SPEED` pre-trigger BRAM
  branch; power-of-two rings wrap the stream address by masking; row-aligned
  rings drop the pump's `Max_Samples - waddr` subtractor; only the live producer
  count and a filled flag are kept, and Oldest/Newest/Overrun are derived from the
  held snapshot (oldest = producer - ring once filled, newest = producer - 1).
  `tb_pump_integrity` gained a 1,024-word ring case and a newest check.
  `OLS_Interface` compares the `ACK_CAPTURE_DONE` sequence straight from the
  received header (no 32-bit `disp_ack_seq` copy) and reads the raw-stream base
  as `block_rd_issue_addr / 2` (no separate 22-bit copy); `tb_ols_capture_contract`
  now checks stale and current-sequence ACKs.
- Synthesis (quartus_map) estimate 9,836 -> 9,371 LEs (465 fewer). GHDL suite
  77/77.
- Seed sweep: seeds 1-55 on the new RTL (6eb736c). 21 seeds close timing, 34 have
  negative slack, 0 fail to fit (the seed-7 RTL: 3 closed, 22 did not fit). Best
  is seed 55 at +0.335 ns worst setup, then seed 48 (+0.300) and seed 43 (+0.274).
- The image (superseded by seed 24, then seed 6 on 2026-11-26) was seed 55, built 2026-11-26 with Quartus Prime Lite 25.1,
  full mixed-signal profile. POF SHA-256 `AFF621F5...ECBAF2`, programmer
  checksum `0x01DC7F73`, assembler checksum `0x0053E503`. A clean local build
  (`compile.ps1 -Seed 55`) reproduces the sweep POF byte for byte; `compile.ps1`
  and the QSF now default to seed 55. 7,933/8,064 logic elements (98%), 4,887
  registers, 504/504 LABs (average 15.74 LEs per LAB, was 15.88), 111,236/387,072
  memory bits (29%), 78/130 pins.
- Timing: slow 1200 mV 85 °C setup slack sys_clk +0.549 ns, fast_clk +0.335 ns,
  sdram_core_clk +0.428 ns, SDRAM_CHIP_CLK_OUT +1.098 ns, SPI_SCK_EXT +11.600 ns;
  all 66 checks positive. Design worst-case MTBF about 4,000 s (seed 7 was
  1,210 s); typical silicon about 10^9 years.
- Board (2026-11-26, D1-D2 digital jumper and MCP4725 DAC fitted):
  `flash_and_verify.ps1 -ExpectedChecksum 0x01DC7F73` with
  `HW_VALIDATION_JUMPER_PRESENT=1` passed every step: codec 46/46 three times,
  full suite 449/449 with 0 skipped (jumper 2 -> 1). New 126/126, analog 3/3,
  accel 6/6, soak 4/4. MCP4725 through the backend API: codes 0/2048/4095 and
  400/3600/2048 all acknowledged, AIN4 within 9 mV (2048 -> 1.6512 V, 3600 ->
  2.9011 V); 1 Hz 16-step sine passed (actual 1.0003 Hz, 0.2007-3.1078 V, max
  error 7.6 mV).

## 2026-11-25 - Seed 7 image: Index_Hold, clock-crossing and packed-mode fixes (superseded 2026-11-26)

- FPGA (ee664b8): four bugs fixed. (1) The core never connected the FLA's
  `Index_Hold` input, so the ring-index snapshot hold added in 1dfb694 never
  applied and status reads could tear the 32-bit producer/oldest/newest indices
  across clock domains; it is now wired. (2) `live_fifo_overflow` (fast_clk) was
  read without its synchroniser in two sys_clk dispatcher branches; it now uses
  the synchronised copy. (3) The `mso_capture` reset was `not armed_i`, a sys_clk
  level used unsynchronised as a fast_clk reset and released at arm. With a
  hardware trigger the FLA held `Packed_Ready` low until Run, so the analog
  packer stalled on its first block and dropped deltas, and the first frames
  after the trigger carried data from arm time. It now follows the FLA's
  fast_clk Run (new `Packed_Run_F` port). (4) `READ_REG REG_FLAGS` now returns
  bit 20 (packed mode). New testbench `hdl/tb/tb_top_wiring.vhd` checks these
  through the real top level and fails on the old RTL; GHDL suite 76/76.
- Host (cbd2e4c): uncached `REG_FLAGS` read-modify-writes restore bit 20 from
  the host's `MODE_PACKED_MSO` shadow, so older images that do not read bit 20
  back no longer get packed mode switched off. The host suite is now 1,551 tests.
- Seed sweep: seeds 1-55 on the new RTL. Seeds 7, 11 and 1 close timing (+0.114,
  +0.089, +0.075 ns worst setup); 22 seeds need 505 of the 504 LABs (no fit); the
  rest have negative slack. The old RTL fitted on all 55 and closed on 2 (1 and
  52).
- The image (superseded by seed 55, seed 24, then seed 6 on 2026-11-26) was seed 7, built 2026-11-25 with Quartus Prime Lite 25.1,
  full mixed-signal profile. POF SHA-256 `8D8A23AD...89FF05`, programmer
  checksum `0x01DDE292`, assembler checksum `0x005888C6`. A clean local build
  (`compile.ps1 -Seed 7`) reproduces the sweep POF byte for byte; `compile.ps1`
  and the QSF now default to seed 7. 8,013/8,064 logic elements (99%), 5,188
  registers, 504/504 LABs.
- Timing: slow 1200 mV 85 °C setup slack sys_clk +0.526 ns, fast_clk +0.204 ns,
  sdram_core_clk +0.114 ns; all 66 checks positive. Design worst-case MTBF
  1,210 s (seed 52 was 608 s); typical silicon about 10^9 years.
- Board (2026-11-25/26, D1-D2 digital jumper and MCP4725 DAC fitted):
  `flash_and_verify.ps1 -ExpectedChecksum 0x01DDE292` with
  `HW_VALIDATION_JUMPER_PRESENT=1` passed every step: codec 46/46 three times,
  full suite 449/449 with 0 skipped. New 126/126, analog 3/3, accel 6/6, soak
  4/4. MCP4725 through the backend API: every tested code acknowledged and AIN4
  within 6 mV of expected; 1 Hz 16-step sine passed (max error 6.8 mV).
- Hardware validation: an unattended run without `HW_VALIDATION_JUMPER_PRESENT`
  does not look for the jumper, so a fitted adjacent D1-D2 jumper makes Test 15b
  (crosstalk) report CH2->CH1 at 100% and fail (430/431 observed). Set
  `HW_VALIDATION_JUMPER_PRESENT=1` when the jumper is fitted.

## 2026-11-25 - CI hygiene and hardware-matrix wiring

- CI: a new `source-hygiene` job runs `scripts/check_source_hygiene.py` (control
  bytes in any tracked text file; joined backslash continuations in Python) and
  compiles every tracked Python file on Python 3.10, the oldest supported. It
  flags all 15 damaged lines that 5cea93d repaired.
- Fixed two scripts that never compiled: `host/debug/debug_i2c_direct.py` (an
  unmatched parenthesis) and `backend/hw_api_sweep.py` (nested same-quote
  f-strings, valid only from Python 3.12).
- CI: the Hardware Matrix workflow takes `jumper_tx_pin` / `jumper_rx_channel`
  manual inputs, else the `PLAYWRIGHT_JUMPER_TX_PIN` / `_RX_CHANNEL` repository
  variables, so a bench without the jumper can pass `none`. An empty value now
  means the default (pin 22, CH13); before, it silently selected pool pin 0.
- Backend: requires mcp 1.30, which clears the FastMCP settings warning.

## 2026-11-24 - Seed 52 image, faster raw readback

- FPGA: the image (superseded by seed 7 on 2026-11-25, then seed 55, seed 24 and seed 6 on 2026-11-26) was seed 52, same RTL as the 2026-11-23 seed-1 image
  (e853e9d), built from a clean Quartus database. Slow 85 °C setup slack
  sys_clk +0.232 ns, fast_clk +0.094 ns, sdram_core_clk +0.098 ns (worst
  +0.094 ns, seed 1 was +0.047 ns); 8,003 of 8,064 logic elements. POF SHA-256
  `87771D0A...02967C`, programmer checksum `0x01DE87CA`. A sweep of seeds 1-55
  closed timing only at seeds 1 and 52.
- FPGA: metastability (report_metastability, worst-case silicon, slow 85 °C):
  design MTBF 608 s on seed 52 (seed 1 1,930 s, seed 42 313 s); typical
  silicon about 10^9 years on all. Seed 52 was chosen for timing margin: a
  setup miss corrupts data, while the worst MTBF chains are Gray-coded dcfifo
  pointers, where a late resolution only delays a full/empty flag by a cycle.
- Host: raw capture readback uses held-CS raw streams (755240a), about 1.15 ->
  1.5 MS/s (+29%). The FT2232H MPSSE link carries 3.3 MB/s at 30 MHz SCK;
  throughput is set by the number of USB round trips (about 1-2 ms each), not
  the wire.
- Host: the live rle stream chunk scales with the request (half the samples,
  1,024-8,192 B); live rle on a busy source is 2.4x faster.
- Host: batched compressed reads learned their reply slot relative to the
  request gap, so a stale block latency made the first rle readback after a raw
  stream redo a batch. The slot now keeps its window when the gap changes
  (first rle readback after a raw stream 4.0-4.25 -> 4.75-4.9 MS/s).
- Build: compile.ps1 always starts from a clean Quartus database (a stale
  database made a local seed-1 build close at +0.026 ns instead of the sweep's
  +0.047 ns); a local build now reproduces the sweep POF byte for byte
  (verified for seeds 10 and 52). Its default seed is 52.
- Build: seed_sweep_parallel.ps1 no longer hangs after a seed reaches the
  target slack.
- Tests: hardware Test 39 requires rle >= 2.5x raw (raw got faster; the ratio
  is about 3.2x on the first read, about 4x after) and times two rle reads,
  keeping the faster; Test 40 forces its small chunk through
  rle_stream_chunk_bytes. The opt-in `uart` mode lists real serial ports
  (it used glob('COM*'), which finds none on Windows) and finds the FT2232H VCP
  (COM4). When no port answers, it asks the same channel for metadata over
  SPI and, if the image answers, skips: this image has no UART (that channel
  is driven as SPI).
- Tests: the 37-capture Playwright hardware matrix accepts
  PLAYWRIGHT_JUMPER_TX_PIN=none on a bench with no jumper; only the
  single-shot jumper observation is skipped (it was failing all 14 single-shot
  cases there and hiding the mixed-mode analog checks).
- Host: repaired source mangled by shell heredocs (lost backslash line
  continuations, raw 0x11 bytes in string literals); no behaviour change.
- Tests: the GHDL runner (hdl/tb/run_all_tbs.sh) analyses a snapshot of the
  sources, so editing RTL mid-run no longer breaks it; 75/75 testbenches pass.
- Validated on the board (flash_and_verify.ps1, all steps passed): cut-short
  probe, codec suite 46/46 three times, full suite 431/431 (8 skips for the
  missing jumper fixture). Other modes: new 126/126, analog 3/3, accel 6/6,
  soak 4/4 (60 s live rle at 3.34 MS/s, lossless); jumper skipped (no jumper
  fitted). Live rle sustained 3.335-3.368 MS/s. Live browser hardware e2e
  (Playwright against the board): 39 passed, 1 skipped, including all 5
  hardware feature tests; the opt-in 37-capture matrix passes 37/37 with
  PLAYWRIGHT_JUMPER_TX_PIN=none. The opt-in live checks also pass: backend
  ring backlog watch (MAX1000_LIVE_BACKLOG_TEST=1) and the frontend live
  LIS3DH binary decoder (LIVE_HW_TEST=1, 11/11).
- Measured: a frozen ring reports producer - oldest = N, occasionally N+1
  (more often while capture runs); not a data bug, readers start at
  max(oldest, producer - n).
- Rejected: capture FIFO afifo rdsync/wrsync_delaypipe 4/4 -> 5/5. Of seeds
  1-15, 12 did not fit (505-506 of 504 LABs); seed 10 closed at +0.070 ns with
  8,046/8,064 LEs (100%), but the worst-case MTBF was only 3,930 s because the
  worst chain moved to rdfifo.
- Repo: five stale worktree-agent branches deleted.

## 2026-11-23 - LIS3DH isolation, cut-short stream cleanup, live-stream fixes

- FPGA: the onboard LIS3DH bus is driven only for accelerometer bursts
  (REG_GEN_DATA bit 4), so other generator tests no longer leave it holding
  SDA low and the intermittent first-read NACK is gone. Test 8's Bit_Engine RX
  echo check is informational on this board.
- FPGA: a CS rise that ends a raw or rle stream early cancels the SDRAM
  readout, and the residual drain runs until the next command. The next read
  used to start 247 (rle) or 297 (raw) samples late; it now matches a block
  read exactly.
- FPGA: SPI MOSI is sampled one fast_clk stage earlier (late margin about
  1.5-2.5 ns -> about 7 ns at 30 MHz), and live_fifo's write-side pointer
  synchroniser has a third register (its worst-case MTBF 0.0 -> 227 years;
  design 313 s -> 1,930 s, typical silicon over 10^9 years).
- FPGA: the image was seed 1 (slow 85 °C setup slack fast_clk
  +0.026 ns, sys_clk +0.043 ns, sdram_core_clk +0.044 ns; 8,035 of 8,064
  logic elements), after seed 2 and seed 42 earlier the same day;
  superseded by seed 52 on 2026-11-24.
- Host: the live-stream capability is probed per capture instead of being
  latched off for the whole process after one failure.
- Host: accelerometer I2C reads and writes retry once after a bus clear.
- Host: live rle reads several windows per request again (4,096-sample
  windows 2.1 -> 4.0-4.4 MS/s; 4 MS/s is now lossless).
- Host: fixed a live-stream livelock at 16 MS/s. A full ring reads
  producer - oldest = count + 1, which the resync treated as a bad status and
  answered by restarting on the cell about to be overwritten (7 of 120 cases
  stalled for 6 s before, 0 after).
- Tests: hardware Test 40 checks the cut-short contract on the board;
  `--allow-skips` lets a run with only missing-fixture skips exit 0;
  `hdl/proj/flash_and_verify.ps1` is the release gate.
- Tests: tb_core_stream cuts two raw streams short and checks the next block
  reads start at their own address.
- Repo: the stale Quartus project at the repo root is gone and compile.ps1
  always runs from hdl/proj; docs now describe the current image; ADR 003
  records the cut-short stream contract.

## 2026-11-18 - FPGA timing and readback throughput

- FPGA: three narrow compares are taken out of the worst timing paths (the
  read loop's "one sample left" check, the analog packer's DRAIN step and the
  compressed-stream sample count), and the dispatcher timeouts run off one
  shared tick. Closed at seed 7, then seed 16.
- FPGA: MISO is launched on the SCK rising edge, the edge the FT2232H samples
  on, and the SDC constrains the SPI link at its real 30 MHz instead of 15 MHz.
  MISO setup goes from -3.2 ns to +13.4 ns at slow 85 °C.
- FPGA: the continuous-read cool-down after each 16-read burst is cut from 80
  to 16 cycles. The live `rle` ceiling rises from about 3.7 to about 4.5 MS/s,
  with 0 dropped samples at 100 MS/s.
- FPGA: the current image is seed 16 (slow 85 °C setup slack sys_clk +0.043 ns,
  fast_clk +0.047 ns, sdram_core_clk +0.311 ns; 8,014 of 8,064 logic
  elements). Earlier images are listed in `docs/fpga-images.md`.
- Host: the batched compressed readback slot is sized from observed responses.
  rle readback takes 0.74 s per 4M samples (was 1.6 s); busy signals take 1.9 s
  (was 3.35 s).
- Host: `delta_rle` falls back to `rle` on overflow.
- Host: live `rle` requests up to 16384 samples on images with a generation
  (0.25 -> 1+ MS/s at 4096-sample windows). Live read chunks are 1 KB, and the
  request and first chunk share one USB round trip.
- Host: the chained-delta decoder is in place, gated on feature bit 6, which
  the current image does not set.
- Tests: hardware tests 36-39 cover dropped samples, live bit-exact capture,
  sustained rate and readback speed.
- Rejected: a response-kind rsp_buf rework (larger than the gain), chained
  delta anchors in RTL (did not fit), and seed-16 cone fixes (0 of 12 seeds
  closed timing).

## Unreleased

- Hardware validation Test 12g no longer hardcodes jumper wiring: the
  physical analog jumper pairs are auto-discovered (drive UART out of every
  pool pin, watch every ADC channel in analog-fast mode for full-scale
  activity — mirroring the digital pair discovery), and the test skips
  cleanly when a bench has none. Full hardware suite: 383/383 passed.
- Host `decode_spi` no longer reads the last bit from the geometric middle of
  an unbounded SCLK plateau: after the burst SCLK stays high through idle
  while the data line drops when the generator releases its output, which
  intermittently flipped the final bit (0xff -> 0xfe). Anomalously long
  plateaus are now sampled at a normal bit's offset.

- Bit Banger `square` preset now emits one symbol per level, so the output
  frequency is symbol_rate/2 (previously 2 symbols per level gave /4 — the
  requested symbol rate was never what the wire produced).
- Bit Banger previews and generator status now report the exact on-wire rate
  (the Bit_Engine divider model `sys_clk / (Bit_Div + 1.25)`), the TX output
  frequency for periodic presets, and a warning when the requested rate falls
  below the 16-bit `REG_GEN_BAUD` floor (~1.5 kHz) where the FPGA truncates
  the divider and silently runs faster. The one-shot send paths log the same
  warning instead of silently emitting the wrong rate.
- The Bit_Engine generator divider (`REG_GEN_BAUD`) is widened from 16 to 24
  bits in the RTL, so symbol rates down to ~6 Hz at 100 MHz are representable
  (1200 baud no longer wraps to ~5.6 kHz). `CMD_GET_METADATA` gains a feature
  byte (bit0 = 24-bit divider); the host driver auto-switches its divider mask
  from the flashed bitstream's width, and the generator status reports
  `divider_width`.
- **Flashed to the MAX1000 (2026-08-27, seed 10, Quartus 25.1).** The timing
  gate passed: the swept 24-bit build closes every clock domain with margin.
  The worst cone was the SDRAM controller init FSM's live 15-bit
  `init_cnt < 19999` compare decoding into `state`; registered it
  (`init_cnt_done`, matching the existing `timer_ge_ref` pattern) so the
  transition is a 1-FF path. Final margins: fast_clk +0.083, sdram_core
  +0.111, sys_clk +0.410 (best state this design has shipped with; the
  16-bit baseline's best under the same toolchain was -0.043). On-wire
  validation: 1200–115200 baud within +0.79%
  (`host/debug/rate_sweep_probe.py`), smoke test 10/10, deep 1M-sample
  @200 MHz capture, live generator streaming, 37-capture matrix.
  Programming the board uses the Arrow USB-Blaster plugin: Quartus 25.1 no
  longer ships the FTDI VID_0403 match the MAX1000's on-board JTAG needs, so
  `jtag_hw_arrow_usb_blaster.dll` (Arrow USB Programmer2 2.5) is installed in
  the Quartus bin64 dirs plus the `JTAGServer\Hardware_Arrow_USB_Blaster`
  registry key.
- `compile.ps1` now locates Quartus via `$env:QUARTUS_DIR` (default
  `C:\altera_lite\25.1std\quartus\bin64`) and flashes the persistent `.pof`
  (CFM) image; `hdl/proj/WIDE_DIVIDER_REBUILD.md` documents the rebuild,
  timing gate and seed sweep.

- Fixed live (rolling) capture showing no signals: the waveform worker
  resolved concurrent window/overview requests FIFO instead of by request id,
  so the live window fetch received the overview payload (or nothing) and the
  canvas stayed empty. The worker protocol now echoes a request id.
- Live window fetches are no longer aborted on every appended chunk; in-flight
  fetches are coalesced and re-run once they land, so a slow LOD rebuild no
  longer starves the viewport payload.
- Live chunk appends no longer rewrite the waveform npz compressed
  (`savez_compressed` cost ~150 ms per chunk at a 2.5M-sample window —
  slower than the chunk cadence, stalling rolling capture and LOD rebuilds);
  sessions now persist with plain `savez`.
- Live overview (minimap) refreshes are throttled and fire-and-forget instead
  of queueing a blocking overview fetch per chunk.
- The FTDI SPI driver now bounds all FT_Read/FT_Write calls (500 ms timeouts)
  and drains via queue polling; a partial FPGA response after a wedged or
  aborted transfer previously blocked forever, hanging the app mid-live-capture
  ("hang" reports). It now fails fast and recovers on the next reset.
- The generator can now stream into rolling/live captures: `POST
  /api/generator/send` accepts `live: true` (UART, RS-485, bit-banger), which
  arms the pattern as a hardware-repeating Bit_Engine loop. The capture path
  re-kicks the pattern after every chunk's reset (same mechanism as the
  debug-CH0 PWM), so a live capture continuously shows the generator output on
  its pin instead of the one-shot burst always playing in the inter-chunk gap
  and never being sampled. `generator_stop` clears it. The frontend Generator
  page exposes this as a "Send live" button; the adapter reports the armed
  pattern as running even before the first capture re-kick.

## 3.0.0 - 2026-07-22

## 3.0.0 - 2026-07-22

- Added MAX1000 physical pin metadata for the full RTL pin pool: MKR D0-D14,
  PMOD PIO_01-PIO_08, and LIS3DH `SEN_*` pins.
- Added board-guide analogue input mapping and exposed it through device
  capabilities/session channel metadata. The docs now distinguish board
  analogue pins from the mixed ADC0-ADC7 stream and the maximum-analog
  physical profile. MKR `AIN0` (ADC8) and dedicated `AIN` (ADC16) are captured
  by maximum analog mode.
- Updated READMEs to stop advertising a simple `AIN0..AIN7` user-facing analog
  channel set and to document the non-linear MAX1000 ADC mux mapping.
- Added `docs/ANALOG_MODE_PLAN.md` to define the intended four capture modes
  and the RTL work needed for high-speed single-analog and maximum
  physical-analog capture.
- Implemented RTL ADC profiles for high-speed single-channel analog and maximum
  physical-analog capture. `REG_FLAGS` now carries analog profile/channel bits,
  the ADC mux range covers ADC8 and ADC16, and host decoding handles 2-byte,
  12-byte, and 14-byte analog frame layouts.
- Raised the MAX10 ADC hard-IP path to a 12 MHz conversion clock with
  `clkdiv=1`; hardware timing now supports the 1 MSPS high-speed analog profile
  and a 125 kframes/s mixed/maximum analog scan profile.
- Added 200 MHz narrow packed digital mode: one selected digital channel is
  sampled at full rate and packed as 16 time samples per 16-bit word for
  high-speed rolling capture with much lower storage pressure than full-width
  digital.
- Validated the current hardware image with smoke, API sweep, and full host
  hardware validation. Latest full host validation on the programmed image is
  564/564, including narrow packed digital finite/continuous checks.
- Fixed several RTL bugs found in a full audit: the generator status signals
  (`Start_Ack`/`Start_Reject`/`Done_Pulse`) are now forwarded through the core
  so `CMD_GEN_STATUS` reports correctly; the SPI packet receiver resets on a
  mid-packet CS deassert so a truncated frame can no longer strand the FSM and
  corrupt the next packet; `Protocol_Trigger` is guarded against `Baud_Div < 2`
  (which previously stranded its state machine so the trigger never fired); and
  the LED7 generator-activity indicator now clears when the generator goes idle
  instead of latching on permanently after the first use.
- Moved the digital glitch / hysteresis filter ("Schmitt") from the FPGA to
  host software. On the FPGA it ran only in the `sys_clk` domain and silently
  did nothing in fast-capture mode; it now runs on the captured sample stream in
  the host, so it works in every capture mode, is non-destructive, and is
  re-tunable without re-capturing. Registers `0x41`/`0x42` are retired;
  `dev.set_schmitt()` keeps the same API.
- Removed dead/vestigial RTL: the unreachable `cont_readout` continuous-readout
  branch, the vestigial top-level `Buffer_Full`/`Buffer_Ack` core ports, and the
  unused `spi_command_dispatch` module.
- Fixed and triaged the GHDL testbenches: rewrote `tb_fast_analyzer`'s
  continuous test against the current SDRAM-ring model, dropped a stale generic
  in `tb_spi_slave`, fixed invalid VHDL in `tb_crc`, and retired the obsolete
  `tb_core` (superseded by `tb_gen_loopback`). The full maintained GHDL suite
  and 333 host tests pass.
- Refreshed the READMEs for the software glitch filter and corrected stale
  module line counts and the RTL source-file count (now 16 files).
- Rebuilt the FPGA image (SEED 3) with the above changes; logic usage dropped
  to 7,537 LE (93%). Timing still closes at 200 MHz (clk[1] setup +0.20 ns), and
  a seed sweep confirmed Restricted Fmax is pinned at 204 MHz by the device
  minimum-pulse-width (`tmin`) limit — seed- and logic-invariant, i.e. the
  200 MHz capture clock is at the part's ceiling.

## 2.0.0 - 2026-06-16

### Release Summary

Version 2.0.0 is the browser-host, capture-contract, and hardware-validation
release. Compared with 1.0, it turns the project from a primarily local
tkinter/SPI tool into a full web-hosted logic-analyzer stack with a FastAPI
backend, React waveform UI, session storage, richer decoders,
measurement/export flows, mock-device mode, and a substantially stronger
FPGA/host capture contract.

The original host driver and tkinter console remain available.

These results were measured against the MAX1000 FPGA bitstream shipped with
2.0.0 (later images report different counts as the validation suite grows):

- Full hardware validation: 580 / 580 passed.
- Targeted new hardware validation: 25 / 25 passed.
- Host Python tests: 319 / 319 passed.
- Focused driver tests: 85 / 85 passed.
- HDL regressions: `tb_ols_capture_contract` passed; `tb_continuous_rate1`
  passed to stop-time.

### Capture Contract And FPGA Firmware

- Added true continuous SDRAM ring metadata:
  - `producer_index`
  - `oldest_index`
  - `newest_index`
  - `overrun_count`
- Added monotonic `capture_seq`, incremented on every arm, so the host can
  prove readback freshness.
- Replaced advisory DONE behavior with a sticky completion contract:
  - DONE latches on completion.
  - DONE clears on explicit ACK, abort, or next arm.
  - Added `CMD_ACK_CAPTURE_DONE`.
  - Added `REG_DONE_LATCHED`.
- Added capture metadata registers:
  - `REG_CAPTURE_SEQ`
  - `REG_PRODUCER_INDEX`
  - `REG_OLDEST_INDEX`
  - `REG_NEWEST_INDEX`
  - `REG_OVERRUN_COUNT`
  - `REG_DONE_LATCHED`
- Continuous capture now writes into a bounded SDRAM ring and reports overwrite
  loss through `overrun_count` instead of relying only on polling/readback
  timing.
- Added indexed continuous readback by absolute sample index.
- Arm now rewrites the full mode state:
  - digital/mixed mode
  - fast mode
  - continuous mode
  - sample count
  - divider
  - trigger mask/value
  - delay/start offset
- Fixed abort behavior so stale `Full` cannot immediately re-latch DONE.
- Fixed mixed/analog mode reset by validating mixed -> digital -> mixed
  back-to-back capture and frame phase.
- Fixed continuous capture at fastest divider by gating start until config ACK
  and divider reload are complete.
- Added max-rate continuous overrun validation at `div=0`.
- Increased atomic generator-capture guard so UART captures include an
  idle-high lead-in before the start bit.

### Host Driver / API

- Added extended status parsing for:
  - `capture_seq`
  - `producer_index`
  - `oldest_index`
  - `newest_index`
  - `overrun_count`
  - `done_latched`
- Added `SPIDevice.ack_capture_done()`.
- Added `OLSDeviceSPI.ack_capture_done()`.
- Added `read_capture_range(start_sample, sample_count)` for indexed SDRAM/ring
  reads.
- Added `continuous_ring_capture(...)` as the true 2.0 FPGA ring API:
  - arms continuous mode once
  - follows producer/oldest/newest metadata
  - reads by absolute sample index
  - skips to `oldest_index` after overrun
  - exposes the latest ring status including `overrun_count`
- Preserved existing `rolling_capture()` compatibility behavior.
- Updated single-shot capture paths to use the new sequence/DONE contract
  internally where firmware metadata is available.
- Preserved compatibility with legacy short `CMD_GET_STATUS` responses.

### Web Application

- Added a FastAPI backend for device control, capture orchestration, sessions,
  waveform data, decoders, measurements, exports, diagnostics, generator
  control, and status WebSockets.
- Added a React/Vite frontend with:
  - canvas waveform viewer
  - minimap
  - capture controls
  - channel panel
  - trigger panel
  - decoder panel
  - measurement panel
  - marker panel
  - export panel
  - raw inspector
  - sessions/devices/generator/diagnostics/settings pages
- Added browser/LAN workflow so captures can be viewed from a phone, tablet, or
  laptop while the MAX1000 remains attached to the host machine.
- Added mock-device mode for UI/demo/testing without hardware.
- Added session persistence, waveform storage, import/export, and
  report-oriented metadata.
- Added `WEBAPP.md`.

### Decoders, Measurements, And Exports

- Added backend decoder registry and APIs for:
  - UART
  - I2C
  - SPI
  - PWM
  - Modbus
  - OneWire
  - parallel bus
- Added structured decoder event storage, annotations, and packet table APIs.
- Added measurement infrastructure for digital, analog, and bus measurements.
- Added waveform/export support:
  - CSV
  - JSON session export
  - NPZ
  - VCD
  - HTML report generation
- Added analog waveform utilities and derived digital threshold views.

### Generator And Protocol Work

- Added/validated atomic generator capture (`CMD_GEN_CAPTURE`) for loopback
  workflows.
- Validated UART generator capture and pin routing.
- Validated I2C generator/read flows and accelerometer-oriented paths.
- Added protocol-trigger UART validation fixes:
  - capture at 2 MHz for 115200 baud, giving 17.36 samples/bit
  - correct 2-byte digital sample stride
  - validation-only UART sampling-margin guard
- Added `host/uart_probe.py` for hardware UART trigger/capture timing probes.

### Build / Timing

- `compile.ps1` now regenerates the Quartus wrapper with `FAST_SPEED => true`
  for the 100 MHz system / 200 MHz sample-clock build.
- Restored speed-mode fitter settings for the 200 MHz build.
- Current flashed build reports:
  - `sys_clk = 100 MHz`
  - `sample_clk = 200 MHz`
- Updated docs to note that editing the generated wrapper directly is
  overwritten by the next `compile.ps1` run.

### HDL Tests / Simulation

- Added `tb_ols_capture_contract.vhd` for:
  - sticky DONE
  - ACK clear
  - abort clear/stale-Full suppression
  - `capture_seq` increment
  - mixed -> digital -> mixed mode reset
- Extended `tb_continuous_rate1.vhd` for continuous max-rate `Rate_Div=1`.
- Added/updated regression coverage for:
  - continuous wedge recovery
  - analog/mixed frame preamble and alignment
  - generator loopback
  - capture path
  - flush path
  - fast analyzer
  - interface packet protocol
- Added simulation support models:
  - `dcfifo_sim.vhd`
  - `sdram_pin_model.vhd`
  - simulated PLL support

### Hardware Validation

- Expanded hardware validation coverage to 580 checks.
- Added max-rate continuous ring overrun test at `div=0`.
- Added indexed ring tail readback after overrun.
- Added mixed -> digital -> mixed back-to-back hardware test.
- Added or strengthened coverage for:
  - sticky DONE / abort behavior
  - pre-trigger capture
  - full-depth SDRAM boundary capture
  - back-to-back captures without reset
  - capture/readout stress
  - long rolling stress
  - protocol trigger
  - noise floor
  - Schmitt trigger
  - UART/I2C/SPI generator paths
  - 200 MHz max-speed capture

### Versioning

- Bumped package metadata to 2.0.0 in `pyproject.toml`.
- Bumped tkinter/CLI console `__version__` to 2.0.0.
- Backend and frontend version metadata are aligned at 2.0.0.

### Compatibility Notes

- Existing `rolling_capture()` remains available for compatibility.
- New true FPGA ring behavior is exposed as `continuous_ring_capture()`.
- Existing single-shot `capture()` behavior is preserved.
- Legacy short `CMD_GET_STATUS` payloads remain parseable by the host driver.

### Known Limitations

- Continuous capture is still bounded by physical SDRAM capacity; "forever"
  rolling means overwrite-with-overrun-reporting, not infinite retention.
- Lossless live readback is limited by SPI throughput. Above readback
  throughput, the FPGA ring continues running and `overrun_count` reports
  overwritten samples.
- FPGA utilization is high, so future feature work should continue watching
  synthesis/timing reports and trim debug/test mux logic if margin tightens.
