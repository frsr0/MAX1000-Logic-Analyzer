# Host - OLS Logic Analyzer Python Software

This directory contains the device driver and the hardware validation
suite for the MAX1000 logic analyzer. The user interface is the web app in
`frontend/`.

## Entry Points

- `python -m app.hw_validation` - hardware validation suite
  (`python -m app.hw_validation codec` runs only the codec checks)
- `python debug/live_rle_cut_short_probe.py --mode both` - checks that a read
  after a cut-short held-CS stream starts at its own address
  ([ADR 003](../docs/adr/003-cut-short-stream-contract.md));
  `hdl/proj/flash_and_verify.ps1` runs it first
- `python app/program_eeprom.py` - reprograms the FT2232H EEPROM for MPSSE on
  Channel B, only for recovering a board whose FTDI EEPROM was lost

Run them from `host/`.

## Application Layer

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

### `driver/decoders.py`

Pure decode functions (UART, I²C, SPI, SWD, Modbus) that the driver and the
hardware suite use; the backend's UART, I²C and SWD decoders are ports of
them. They lived in the retired tkinter GUI
as `gui_decoders.py` until 2026-12-12.

### `driver/ols_spi_device.py`

High-level device API.

Common operations include:

- `capture()`
- `capture_continuous()`
- `continuous_ring_capture()`
- `capture_with_gen()`
- `send_raw_symbols(..., repeat=True)` / `set_bitbang_pwm(..., repeat=True)`
  for gapless hardware-looped Bit Engine patterns
- `finish_live_gen()` stops a repeating pattern at the end of its pass instead
  of part way through (image generation 11), and `finish_orphan_loop()` lets a
  loop left running by an earlier connection end its pass before the board is
  reset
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
- `rle` (direct run-length; the fastest for logic signals)
- `delta_rle` (packed deltas plus RLE; the driver falls back to `rle` when a
  quarter of a batch will not pack)

The host applies the selected codec on the supported readback paths and keeps
the mixed-signal frame codec separate from the raw SPI wire codecs.

The legacy `ols_spi_mpsse.py` and `ols_spi_pyftdi.py` transports were removed
(they served an earlier SUMP-style protocol, nothing imported them, and the
MPSSE one clocked data with a write-only command, then waited forever for read
bytes). `driver/ols_spi.py` is the only SPI transport.

## Tests

The repo includes unit and integration coverage in `tests/` and
`driver/tests/`.

Current baseline (2026-12-16): **1,412 host unit tests pass** with the 100%
branch-coverage gate (the count fell when the tkinter GUI and its tests were
removed on 2026-12-12). On the attached MAX1000 running the generation-12 image
(2026-12-16), the connected-board suite (`python -m app.hw_validation`, run
from `host/`) passed **429/429** with 13 checks skipped for bench fixtures that
were not fitted, and the codec suite passed three times in a row.

The suite finds a digital jumper between two MKR pins by probing. Set
`HW_VALIDATION_JUMPER_PRESENT=1` (or `0`) for an unattended run; interactive
runs ask first. Without the variable the suite does not look for the jumper,
and a fitted jumper makes Test 15b (crosstalk) fail; on a bench with no jumper
the jumper checks skip, and `--allow-skips` makes such a run exit 0.

Historical: the 2026-09-09 seed-10 reference run passed **1,010/1,010** host
tests and the strict **436/436** full hardware checks with zero failures or
skips.

Run:

```powershell
cd host
python -m pytest tests/ driver/tests/ --cov=app --cov=driver --cov-branch --cov-config=../pyproject.toml
```

The validation suite and tests cover the same areas from different angles:
packet protocol, capture metadata, narrow capture, compression codecs, mixed
and analog decoding, generator paths, and ring capture behavior.

## Old probe scripts

One-off probes named in older notes (`host/debug/`, `backend/probes/`) were
removed on 2026-12-12 and are in git history:
`git show 8213838:host/debug/<name>.py` or
`git show 8213838:backend/probes/<name>.py`. Only
`debug/live_rle_cut_short_probe.py` was restored, because the release gate runs
it.

## Requirements

- Python 3.10+
- `pyserial`, `pyftdi>=0.55.0` and `numpy` (`pip install -r requirements.txt`)
- For the board: the FTDI D2XX driver and the `ftd2xx` package
