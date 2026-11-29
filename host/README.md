# Host - OLS Logic Analyzer Python Software

This directory contains the Python application, device driver, hardware
validation, and debug tooling for the MAX1000 logic analyzer.

## Entry Points

- `python -m app.OLS_Console` - classic tkinter GUI
- `python -m app.OLS_Console --help` - CLI mode
- `python -m app.hw_validation` - hardware validation suite

Run them from `host/`.

## Application Layer

### `app/OLS_Console.py`

Main user-facing app.

- GUI mode provides waveform viewing, trigger control, protocol decode,
  generator control, Bit Engine waveform tests, and analog display.
- CLI mode exposes headless capture and control flows for scripting.

### `app/hw_validation.py`

Hardware validation suite for the current FPGA image.

It exercises:

- SPI handshake and register access
- Capture arm, abort, and sticky DONE flow
- Single-shot, continuous, and ring capture
- Narrow packed digital capture
- Mixed-signal and analog capture modes
- Generator control and loopback paths
- Compression codecs and capture readback
- Reset and recovery scenarios

The suite is designed to be strict. It should fail if a mode is skipped or if a
codec or capture path stops matching the expected hardware behavior.

## Driver Layer

### `driver/ols_spi.py`

Low-level FTDI MPSSE SPI transport.

### `driver/spi_protocol.py`

Packet-protocol client and register definitions.

- SYNC framing and CRC handling
- Capture metadata parsing
- Sticky DONE acknowledgement
- Readback compression register constants

### `driver/ols_spi_device.py`

High-level device API.

Common operations include:

- `capture()`
- `capture_continuous()`
- `continuous_ring_capture()`
- `capture_with_gen()`
- `send_raw_symbols(..., repeat=True)` / `set_bitbang_pwm(..., repeat=True)`
  for gapless hardware-looped Bit Engine patterns
- `send_rs485()` / `capture_with_gen(proto="RS485")` with optional DE routing
- `capture_with_gen(proto="SPI")` with optional GPIO CS/MISO and direct capture channels
- `read_capture_range()`
- `ack_capture_done()`
- `set_readback_compression()`
- analog frame decode helpers
- narrow digital pack/unpack helpers
- programmable pin map support
- auxiliary generator route registers (`0x35`) and direct SPI capture routes (`0x45`)

The hardware generator protocols are UART, RS-485, I²C, SPI, SWD, and raw
two-output Bit Banger. Protocol frames are encoded into bounded 2-bit symbols
by `driver/bit_bang.py`; the FPGA generator FIFO is 256 bytes (1,024 two-bit symbols).

The supported readback codecs are:

- `raw`
- `delta_rle`

The host applies the selected codec on the supported readback paths and keeps
the mixed-signal frame codec separate from the raw SPI wire codecs.

The legacy `ols_spi_mpsse.py` and `ols_spi_pyftdi.py` transports were removed
(they served an earlier SUMP-style protocol, nothing imported them, and the
MPSSE one clocked data with a write-only command, then waited forever for read
bytes). `driver/ols_spi.py` is the only SPI transport.

## Tests

The repo includes unit and integration coverage in `tests/` and
`driver/tests/`.

Current baseline (2026-11-25): **1,551 host unit tests pass** with the 100%
branch-coverage gate. On the attached MAX1000 running the 2026-11-26 seed-6 image
with the D1-D2 jumper fitted, the connected-board suite (`python -m app.hw_validation`,
run from `host/` with `HW_VALIDATION_JUMPER_PRESENT=1`) passes **449/449** with 0
skipped. Without that variable the suite does not look for the jumper, and a
fitted jumper makes Test 15b (crosstalk) fail; on a bench with no jumper the
jumper checks skip. The codec suite
(`python -m app.hw_validation codec`) passes **46/46**.

Historical: the 2026-09-09 seed-10 reference run passed **1,010/1,010** host
tests and the strict **436/436** full hardware checks with zero failures or
skips.

Run:

```powershell
cd host
python -m pytest tests/ driver/tests/ -v
```

The validation suite and tests cover the same areas from different angles:
packet protocol, capture metadata, narrow capture, compression codecs, mixed
and analog decoding, generator paths, and ring capture behavior.

## Debug Scripts

`host/debug/` contains targeted hardware probes for:

- FTDI enumeration and reset
- Capture and readback smoke tests
- Generator bring-up
- Compression and throughput characterization
- Timing and transport diagnostics

## Requirements

- Python 3.10+
- `pyftdi>=0.55.0`
- FTDI D2XX drivers for the hardware path
