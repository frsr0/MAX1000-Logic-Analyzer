# I2C bus tool

A Hardware lab app for talking to an I2C device on any two of the 23 external
digital pins: scan the bus, read registers, write registers and clear a stuck
bus.

**Checked on the board (2026-12-24)** with a GP8600 on PMOD 1-2: it was the only
address found in every scan at 10, 50, 100, 200 and 400 kHz (about 1.5 s a scan),
and a register write, an absent address and a bus clear gave the right result.
The register read returned the known ID of the on-board sensor at 100 and 400 kHz
through the same driver code. Not checked on the board: reading a register from
a device on the external pins, and a stuck or unpulled line.

![A scan on the board: the GP8600 at 0x58 on PMOD 1-2](../../frontend/test-results/screenshots/i2c-bus-tool.png)

## Wiring

Connect SDA, SCL and ground. The bus needs pull-up resistors to 3.3 V on both
lines. MKR D0-D14 have the FPGA's weak internal pull-up, so a bus with no
external resistors can pass the line check there and still not work; the PMOD
pins have no pull-up at all. The default pins are those of the GP8600 app:
SDA PIO_01 (pool 15) and SCL PIO_02 (pool 16).

## What each operation sends

| Operation | On the bus |
|---|---|
| Scan | A line check, then START, address+W, STOP for each address from 0x08 to 0x77, then a second line check. No data byte is sent. |
| Read | START, address+W, register, repeated START, address+R, data (the last byte NACKed), STOP. Without a register: START, address+R, data, STOP. |
| Write | START, address+W, register, data, STOP |
| Bus clear | Nine clocks and a STOP |

The line check drives a START, one clock and a STOP and reads SDA and SCL back.
A line that does not go high stops the operation with "I2C bus unusable"
instead of reporting no devices. So does a scan of the whole normal range in
which every address answers.

A write can change the device. The window shows the exact bytes next to the
**Write** button.

## Limits

| Register | Most bytes per read | Most data bytes per write |
|---|---|---|
| none | 27 | 27 |
| 1 byte | 25 | 26 |
| 2 bytes | 24 | 25 |

One message has to fit the generator's 1,024-symbol buffer. A longer request is
refused, not shortened.

- Clock speed 10 to 400 kHz, default 100 kHz.
- A whole message is sent in one burst, so the bytes after a NACK still go out.
  The reply says which byte was not acknowledged and returns no data.
- Clock stretching is not followed. SCL is only sampled by the line check.
- SDA stuck low during the data part of a read only would read as `00`; the
  lines are checked before each operation.
- Reserved addresses (below 0x08 and above 0x77) need `allow_reserved` (a tick
  box in the window).
- Each request reserves the hardware. It is refused with HTTP 409 while a
  capture, the signal generator, a GP8600 loop or another app is using it, and
  needs the control lock.

## API

`POST /api/mil/i2c/{scan,read,write,clear}`. All take `sda_pin`, `scl_pin` and
`speed_hz`. `read` adds `address`, `register_address`, `register_bytes` (1 or
2, sent most significant byte first), `allow_reserved` and `length`; `write`
takes `data_hex` instead of `length`; `scan` takes `first_address`,
`last_address` and `allow_reserved`.

The MCP tools `i2c_scan`, `i2c_read`, `i2c_write` and `i2c_bus_clear` do the
same, and `show_app_page(page="mil", app="i2c")` opens the app.

## Mock device

The mock device simulates a bus, on any pair of pins, with 256 bytes of
read/write memory at `0x50` (byte N starts as N) and a device at `0x68` whose
register `0x75` reads `0x68`. Results are marked as simulated.
