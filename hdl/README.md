# HDL - OLS Logic Analyzer FPGA Design

This directory contains the FPGA implementation for the MAX1000 build.
The maintained configuration is the speed build with `FAST_SPEED => true`.

## Top-Level Architecture

The current clock plan is:

| Output | Frequency | Use |
|--------|-----------|-----|
| `c0` -> `sys_clk` | 100.2 MHz | SPI packet protocol, generator, LED control |
| `c1` -> `fast_clk` | 200.4 MHz | Sample capture and input packing |
| `c2` -> `sdram_core_clk` | 167 MHz | SDRAM controller, write pump, readout |
| `c4` -> `sdram_chip_clk` | 167 MHz, -1.5 ns | Forwarded SDRAM device clock |
| `c3` -> `adc_conv_clk` | 9.92 MHz | MAX10 ADC hard IP input (divide-by-10: 992.08 kHz core clock) |

The core design split is:

- `OLS_SDRAM_Top` integrates the board I/O, pin pool, clock generation, and
  capture muxing.
- `OLS_Logic_Analyzer` contains command/control, capture control, generator
  control, and the SPI-facing interface.
- `Fast_Logic_Analyzer_SDRAM` handles capture, pre-trigger buffering,
  narrow packed digital mode, and SDRAM writeout.
- `SDRAM_Controller` implements the open-page SDRAM write pump and readout.

The maintained speed build uses a 200 MHz sample domain, a 167 MHz SDRAM
domain, and a 100 MHz system domain. The async FIFO bridges capture to SDRAM,
and the producer-done completion path is used for single-shot deep capture.

## Major Modules

### `rtl/Fast_Logic_Analyzer_SDRAM.vhd`

Capture engine and SDRAM write path.

- Registered input sampling in `FAST_CLK`
- Sample divider and trigger gating
- Circular BRAM pre-trigger capture
- Narrow packed digital capture for 1, 2, 4 or 8 adjacent channels
- Async FIFO push into the SDRAM domain
- Continuous ring metadata and producer-done handling

### `rtl/OLS_SDRAM_Top.vhd`

System integration and board-facing muxing.

- Fast and normal capture input paths
- Programmable 26-entry pin pool
- Accelerometer pin mirroring when attached
- ADC profile selection and packed mixed-signal mode wiring

### `rtl/OLS_Logic_Analyzer_SDRAM_Core.vhd`

Core control wrapper.

- SPI command interface
- Capture arm/abort logic
- Ring metadata exposure
- Generator control
- Packed mixed-signal path hookup

### `rtl/OLS_Interface.vhd`

Packet decoder and register interface.

- Register reads/writes
- Capture sequencing
- Sticky DONE handling
- Status and metadata readback

### `rtl/SDRAM_Controller_Custom.vhd`

Custom SDRAM controller.

- Open-page streaming writes
- Read/write/burst handling
- Capture stream handshake
- Single-shot completion support

### `rtl/ADC_Controller.vhd`

MAX10 ADC controller for mixed and analog-only modes.

- One-slot high-speed analog
- Multi-slot mixed and maximum analog scanning
- ADC mux selection for the board-specific channel map

## Project Files

- `proj/compile.ps1` generates the wrapper, updates the QSF, and runs Quartus
- `proj/OLS_Logic_Analyzer.sdc` holds the clock and interface constraints
- `proj/seed_sweep.ps1` sweeps Quartus seeds and records the timing summary
- `../TIMING_REPORT_SUMMARY.md` captures the latest signoff-oriented timing

## Testbenches

The HDL simulation suite covers:

- SPI packet protocol
- Capture arm/abort and sticky DONE
- Fast capture and ring capture
- SDRAM controller behavior
- Narrow packed digital capture
- Mixed-signal and analog paths
- Generator and protocol trigger logic

Use GHDL from `hdl/` or run the focused regression scripts in `hdl/tb/`.

The current GHDL 6.0 gate runs all **79/79** `tb_*.vhd` benches as required
tests. There are no excluded benches, XFAILs, or XPASSes, and every passing
bench must terminate explicitly rather than timing out at `--stop-time`.

## Notes

- The generated wrapper in `proj/` is overwritten by `compile.ps1`.
- The current image (2026-11-28, generation 8) uses Quartus fitter seed 4,
  7,769/8,064 logic elements (96%), slow 85 C setup slack `sys_clk` +0.600 ns,
  `fast_clk` +0.174 ns and `sdram_core_clk` +0.360 ns, POF checksum `0x01DA86D2`
  and SHA-256 `8860B553AACFF6D56F842687E7FAB13F67ED2FD44F8B33748390214F78FAB996`.
  `compile.ps1` defaults to seed 4 (of seeds 8, 9 and 4 only seed 4 closed
  timing). It adds two-channel analog (`REG_FLAGS` bit 7, Packed_Pair: lanes A, B,
  A, B, named by bits 9:8 and 11:10, each at 496,040 S/s) and fixes the packed
  analog deltas (they wrap modulo 4096 as signed 12-bit and block width is 0..12;
  they were saturated to signed 11 bits, so a step over 1023 codes decoded wrong
  for up to three samples); new testbench `tb_analog_wrap`; metadata `BF 08`. The
  seed-8 generation-7 image is superseded: it ran the ADC at 992,080 conversions/s
  (PLL c3 9.92 MHz, ADC IP divide-by-10, pipelined command issue in
  `ADC_Controller`), adds the analog frame decimation in `REG_FLAGS` bits 31:24
  and reported metadata `BF 07` (POF checksum `0x01D7AB13`). The seed-4 generation-6 image is superseded: its
  `REG_FLAGS` bit 23 ("packed analog only")
  makes the packed MSO stream carry analog blocks only (metadata `BF 06`), so
  four-channel analog Live can stream without gaps. The seed-8 generation-5
  image (narrow mode packs 1, 2, 4 or 8 channels: `REG_FLAGS` bits 22:21,
  metadata `BF 05`, feature bit 7) and the seed-6 image
  (2026-11-26) described next is superseded; its notes follow.
- The 2026-11-26 image used Quartus fitter seed 6 and the three-times
  area-reduced RTL (first pass c85153a, e60b1de, ea5eb4d, 6eb736c: synthesis
  estimate 9,836 -> 9,371 LEs; second pass 2c7daa4, 96c2f30, f09e67d: 9,371 ->
  9,168; block-RAM pass d83086e, 7e9416c, 3389102: 9,168 -> 8,873; no
  host-visible protocol change) on top of the ee664b8 fixes (`Index_Hold` wired,
  `live_fifo_overflow` synchronised, `mso_capture` reset from the FLA's fast_clk
  Run, `REG_FLAGS` bit 20). Utilisation is 7,676/8,064 logic elements (95%).
  All 66 setup/hold/recovery/removal/pulse checks pass; slow
  1200 mV 85 C worst setup slack is **+0.395 ns** on `fast_clk`, **+0.464 ns** on
  `sdram_core_clk`, and **+0.631 ns** on `sys_clk`. The POF checksum is `0x01D61500` and its SHA-256 is
  `017AA139D79569A69A5800B17EC636241A8C9DB380168973648BC732F1884333`. `compile.ps1` and the QSF default to seed 6 and `compile.ps1` always builds from a clean
  Quartus database. The seed-24 image (2026-11-26, 7,772 LEs, checksum
  `0x01D933E1`), the seed-55 image (2026-11-26, 7,933 LEs, checksum
  `0x01DC7F73`), the seed-7 image (2026-11-25) and the seed-52 image
  (2026-11-24, old RTL) are superseded.
- Historical: the 2026-09-09 reference image used seed 10 (SOF checksum
  `0x0050492F`, 7,713 LEs). It is kept for the record only.
- No feature removals are implied by the timing work; the current build keeps
  the full digital, mixed-signal, generator, and pattern trigger paths.
