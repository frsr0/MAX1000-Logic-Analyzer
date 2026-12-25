# SPI bus tool

A Hardware lab app for talking to an SPI device on the external digital pins:
send bytes, read bytes, and see what came back next to what went out.

## Checked on the board (2026-12-24)

With `external_spi_transfer` aimed at the on-board LIS3DH. MISO took the same
unsynchronised pin-pool route as an external pin, and no header pin was driven.

- Mode 3 at 10 kHz, 100 kHz, 500 kHz, 1 MHz and 2 MHz: the ID `0x33` in 20 of
  20 reads at each.
- A 6-register read matched the I2C path at 100 kHz and 2 MHz, and a 63-byte
  transfer was right.
- Sample offsets -2 and -1 read `0x99`, 0 and +1 read `0x33`, +2 read `0x67`.
- Mode 0 also read `0x33` from this sensor.

On 2026-12-25 a mode 3 transfer from the app's page on D0 to D2 with nothing
connected read FF and said that nothing may be driving MISO.

![That transfer: every byte FF, with the warning](../../frontend/test-results/screenshots/spi-bus-tool.png)

**Not checked:** a device on the header pins, the CS route, modes 1 and 2, LSB
first. Those are tested against a simulated device only.

## Wiring

| Signal | Default | Needed |
|---|---|---|
| SCLK | D8 (J2/3) | always, with a pull-up |
| MOSI | D9 (J2/4) | not for read-only devices |
| MISO | D10 (J2/5) | not to only send |
| CS (active low) | D11 (J2/6) | unless the device's CS is fixed |
| Ground | | always |

Signals are 3.3 V, never higher. The defaults stay clear of pins 15 and 16
(the GP8600 and I2C apps), and D0-D14 have the FPGA's weak pull-up, which the
PMOD pins lack.

## Modes

| Mode | SCLK idle | Data sampled on | With MOSI and CS |
|---|---|---|---|
| 0 | low | rising edge | one extra falling edge after CS falls |
| 1 | low | falling edge | **the device sees one bit too many**: refused unless allowed |
| 2 | high | falling edge | clean |
| 3 | high | rising edge | clean |

## One transfer, and what the pins do

A request is one burst: the bytes to send, then as many fill bytes (`FF` or
`00`) as bytes to read. Nothing is driven between bursts, so **CS and SCLK
return to their idle level only through pull-up resistors**.

At the start the generator drives its pins at once, SCLK high (the engine's
idle level). After one symbol time (half a clock period) the first symbol
takes SCLK to the mode's idle level. At the end every pin is released
together.

- **Modes 2 and 3** (SCLK idles high): CS falls while SCLK is high, the first
  edge is the first clock, and releasing SCLK makes no edge. Clean, given
  pull-ups on SCLK and CS.
- **Modes 0 and 1 with MOSI and CS**: CS falls at the same moment SCLK is
  driven high, then SCLK falls before the first bit. A device that takes modes
  0 and 3 alike (most memories and sensors) ignores that edge in mode 0. A
  strict mode 0 device may answer one bit off, and a mode 1 device samples one
  bit too many. The generator cannot idle SCLK low, and CS can only be low for
  the whole burst, so the tool cannot avoid this.
  At the end CS and SCLK are released together: give CS a stronger pull-up
  (1 to 4.7 kohm) than SCLK so that CS rises first.
- **No MOSI**: CS is driven by the generator's data output instead, so it
  falls after SCLK is at its idle level and rises before the pins are
  released. Clean in all four modes. MOSI cannot be had at the same time.
- **No CS pin** (CS tied by you), with SCLK pulled up:
  - Mode 0: the edge at the start is not a sampling edge, and the extra sampling
    edge comes when the pins are released, after the data. The first transfer
    reaches the device intact; **later ones are shifted**, so a later write can
    hit the wrong register.
  - Mode 1: the first edge is a sampling edge, so the device sees one bit too
    many from the first transfer on.
  - Modes 2 and 3: clean.

### Refused: an extra edge the device samples

The device would receive everything one bit off, and a write could hit the
wrong register. Two cases are refused:

- mode 1, with or without a CS pin, except when a CS pin is given without MOSI;
- mode 0 without a CS pin, where the second and later transfers are shifted.

Use another mode if the device supports it, add a CS pin in mode 0, or for a
read-only device leave out MOSI and give CS. To send anyway, set
`allow_extra_edge` (a tick box in the window, shown only in these cases).

The window and the reply say which of these apply.

## Limits

- 63 bytes per transfer, sent and read together. A longer request is refused,
  not shortened.
- Clock 10 kHz to 2 MHz, default 1 MHz. MISO is taken by a single flip-flop
  with no synchroniser, just before the sampling edge leaves the pin, so the
  device has half a clock period (about 0.24 us at 2 MHz) to drive it. 2 MHz is
  also the fastest rate already proven on jumper wires with this board (the
  MAX6675 app).
- The clock pauses for one system clock after every second bit.
- A reply of all `FF` or all `00` is not an error, but the reply says that
  nothing may be driving MISO. D0-D14 read `FF` when undriven.
- Each request reserves the hardware. It is refused with HTTP 409 while a
  capture, the signal generator or another app is using it, and needs the
  control lock.

## API

`POST /api/mil/spi/transfer` takes `sclk_pin`, `mosi_pin`, `miso_pin`,
`cs_pin` (the last three may be `null`), `mode` (0 to 3), `clock_hz`,
`data_hex`, `read_length`, `fill` (0 or 255), `bit_order` (`msb` or `lsb`) and
`allow_extra_edge` (see "Refused: an extra edge the device samples").
The reply has `sent_hex`, `received_hex` (during the sent bytes), `read_hex`,
`hint`, `warnings` and `mock`.

The MCP tool `spi_transfer` takes the same, and
`show_app_page(page="mil", app="spi")` opens the app.

## Mock device

The mock device simulates a part on any pins: command `9F` returns the ID
`5A 49 10`, `0x80 | reg` reads from register `reg` (register N starts as N),
and any other first byte writes the bytes after it from that address. Without
MOSI it shifts out its ID. Results are marked as simulated.

## Sample timing

Why the sample offset is 0. The Bit Engine puts symbol *i* on its
outputs and stores RX sample *i* on the same clock edge
(`Bit_Engine.vhd` lines 213-220 and 267-270), and `pin_drive` registers the
pins one clock later (`OLS_SDRAM_Top.vhd` lines 641-697). So `rx[i]` is MISO as
it stood at the end of symbol *i*-1. An external MISO reaches the engine
through a multiplexer only (lines 520-522 and 1250-1261), without a
synchroniser. A bit is two symbols, the second starting with the sampling edge;
the driver reads the RX sample with that symbol's index, plus
`SPI_RX_OFFSET` (`host/driver/bit_bang.py`, 0). The offset does not depend on
the divider.

The board agrees (see "Checked on the board"): offsets 0 and +1 read the ID,
-2, -1 and +2 read it one bit off. The sensor's own route (`accel_read_spi`),
which has two more synchroniser flip-flops, gave the same values.
