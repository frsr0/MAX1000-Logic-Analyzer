# Software roadmap release notes

## 2026-11-26 - Seed 6 image: block-RAM pass

The FPGA image is now seed 6, built from RTL that moves small register arrays into block RAM (d83086e, 7e9416c, 3389102) with no host-visible protocol change and no host or backend code change.

- FPGA: `delta_calc` `prev[]` is in a 4 x 12 M9K and the analog anchors live in a two-bank 8 x 12 M9K in `analog_packer` (bank toggling per frame) instead of registers in both modules; `capture_compressor` packed deltas are in a 5 x 15 M9K; one more register follows both 200 MHz RAM outputs (without it a 30-seed sweep closed none). Synthesis estimate 9,168 -> 8,873 LEs (295 fewer); GHDL 77/77.
- Tried and reverted: "rsp_buf built at feed time" (a60838f, reverted by 2200df7): -122 registers but +83 LUTs, net +60 LEs.
- Image: seed 6 (sys_clk +0.631 ns, fast_clk +0.395 ns, sdram_core_clk +0.464 ns; 7,676/8,064 LEs); POF SHA-256 `017AA139...884333`, programmer checksum `0x01D61500`. Seeds 1-40 swept on the new RTL: 21 close, none fail to fit (best 6, then 29 and 27). Design worst-case MTBF about 1,180 s. `compile.ps1` defaults to seed 6.
- Tier 0: physical-synthesis combinational logic OFF closed 5 of 20 seeds (best +0.095 ns) for about 45 LEs, so it stays ON; `OPTIMIZATION_TECHNIQUE AREA` on `Fast_Logic_Analyzer_SDRAM` had no effect.
- Validation tooling: long live-mode soaks (`HW_VALIDATION_SOAK_S`, rollover soak, `HW_VALIDATION_ROLLOVER_RATE`, `scripts/backend_live_soak.py`) found a known 50 MS/s rle lapping failure (about 0.1% of runs; the host reader reads windows 3.68-3.90 M samples behind the producer and the writer laps them during the roughly 7 ms read). Not fixed yet.
- Validated on the board (D1-D2 jumper and MCP4725 DAC fitted): flash_and_verify.ps1 with `HW_VALIDATION_JUMPER_PRESENT=1` all steps passed (cut-short probe, codec 46/46 x3, full suite 449/449, 0 skipped); new 126/126, analog 3/3, accel 6/6, soak mode 15/16 (only the known 50 MS/s rle lapping check fails); backend live soak: all five Live modes streaming, no stall, no dropped samples; MCP4725 within 3.6 mV on AIN4, 1 Hz sine max error 8 mV.

## 2026-11-26 - Seed 24 image: second area pass (superseded 2026-11-26)

The FPGA image was seed 24, built from further area-reduced RTL (2c7daa4, 96c2f30, f09e67d) with no host-visible change and no host or backend code change.

- FPGA: `OLS_Interface` `block_buf` is 512 x 16 addressed by the byte counter (pack register, odd-count pad step and word/byte counters removed, wire format unchanged); the SDRAM controller's own power-up wait counter is removed (`SDRAM_Interface`'s 5 ms reset hold already covers the 100 us wait); stream remaining-count registers are sized by a new `Max_Blk_Count` generic, the response FIFO takes the SDRAM read-data register directly, and the 200 MHz sample divider reloads from one pclk register `cfg_rate_reload`. Synthesis estimate 9,371 -> 9,168 LEs (203 fewer); GHDL 77/77.
- Not done: removing the pclk single-shot budget. In raw single-shot the 200 MHz producer keeps writing after its FAST_CLK budget is spent; the pclk budget truncates to the exact sample count, and removing it would need new gating on the fast_clk path.
- Image: seed 24 (sys_clk +0.300 ns, fast_clk +0.307 ns, sdram_core_clk +0.313 ns; 7,772/8,064 LEs); POF SHA-256 `86FD498A...A08E43`, programmer checksum `0x01D933E1`. Seeds 1-55 swept on the new RTL: 19 close, none fail to fit (best 24, then 3 and 10). Design worst-case MTBF about 2,810 s (seed 55: about 4,000 s). `compile.ps1` defaulted to seed 24.
- Validated on the board (D1-D2 jumper and MCP4725 DAC fitted): flash_and_verify.ps1 with `HW_VALIDATION_JUMPER_PRESENT=1` all steps passed (cut-short probe, codec 46/46 x3, full suite 449/449, 0 skipped); new 126/126, analog 3/3, accel 6/6, soak 4/4; MCP4725 within 6.8 mV on AIN4, 1 Hz sine max error 3.1 mV.

## 2026-11-26 - Seed 55 image: area recovery (superseded 2026-11-26)

The FPGA image was seed 55, built from area-reduced RTL (c85153a, e60b1de, ea5eb4d, 6eb736c) with no host-visible change.

- FPGA: removed unreachable or duplicate logic in `ADC_Controller` (ADC averaging and recalibration), `Bit_Engine` (TX RAM read-during-write bypass), `spi_packet_rx` (one CRC cone), `rle_compressor` (`pend_val`), `Generic_Pattern_Trigger` (one mux per lane, count-down bit timer), `Fast_Logic_Analyzer_SDRAM` (dead pre-trigger branch, simpler ring addressing and snapshot-derived Oldest/Newest/Overrun) and `OLS_Interface` (two register copies). Synthesis estimate 9,836 -> 9,371 LEs. New `tb_pattern_trigger_equiv` (400 random configurations, 6,512 triggers, 0 mismatches); GHDL 77/77.
- Image: seed 55 (sys_clk +0.549 ns, fast_clk +0.335 ns, sdram_core_clk +0.428 ns; 7,933/8,064 LEs, 504/504 LABs); POF SHA-256 `AFF621F5...ECBAF2`, programmer checksum `0x01DC7F73`. Seeds 1-55 swept on the new RTL: 21 close, 34 have negative slack, none fail to fit (the seed-7 RTL: 3 closed, 22 did not fit). Design worst-case MTBF about 4,000 s (seed 7: 1,210 s). `compile.ps1` defaulted to seed 55.
- Validated on the board (D1-D2 jumper and MCP4725 DAC fitted): flash_and_verify.ps1 with `HW_VALIDATION_JUMPER_PRESENT=1` all steps passed (codec 46/46 x3, full suite 449/449, 0 skipped); new 126/126, analog 3/3, accel 6/6, soak 4/4; MCP4725 within 9 mV on AIN4, 1 Hz sine max error 7.6 mV.

## 2026-11-25 - Seed 7 image: Index_Hold, clock-crossing and packed-mode fixes (superseded by seed 55, seed 24, then seed 6 on 2026-11-26)

The FPGA image was seed 7, built from RTL with four bug fixes (ee664b8).

- FPGA: `Index_Hold` is now wired, so status reads no longer tear the 32-bit ring indices across clock domains; `live_fifo_overflow` uses its synchroniser in both dispatcher branches; `mso_capture` reset follows the FLA's fast_clk Run (new `Packed_Run_F`), fixing dropped deltas and stale first frames with a hardware trigger; `READ_REG REG_FLAGS` returns bit 20 (packed mode). New `tb_top_wiring` testbench; GHDL 76/76.
- Host (cbd2e4c): uncached `REG_FLAGS` read-modify-writes restore bit 20 from the `MODE_PACKED_MSO` shadow, so older images keep packed mode. Host suite 1,551 tests.
- Image: seed 7 (sys_clk +0.526 ns, fast_clk +0.204 ns, sdram_core_clk +0.114 ns; 8,013/8,064 LEs, 504/504 LABs); POF SHA-256 `8D8A23AD...89FF05`, programmer checksum `0x01DDE292`. Seeds 1-55 swept on the new RTL: only 7, 11 and 1 close; 22 do not fit. Design worst-case MTBF 1,210 s. `compile.ps1` defaults to seed 7.
- Validated on the board (D1-D2 jumper and MCP4725 DAC fitted): flash_and_verify.ps1 with `HW_VALIDATION_JUMPER_PRESENT=1` all steps passed (codec 46/46 x3, full suite 449/449, 0 skipped); new 126/126, analog 3/3, accel 6/6, soak 4/4; MCP4725 within 6 mV on AIN4, 1 Hz sine max error 6.8 mV.
- Note: with the jumper fitted, set `HW_VALIDATION_JUMPER_PRESENT=1`; an unattended run without it fails Test 15b (crosstalk).

## 2026-11-24 - Seed 52 image, faster raw readback (superseded by seed 7 on 2026-11-25, then seed 55, seed 24 and seed 6 on 2026-11-26)

The FPGA image was seed 52 (same RTL as seed 1, better timing margin), raw
readback is about 29% faster, and live rle on a busy source is 2.4x faster.

- FPGA: image was seed 52 (sys_clk +0.232 ns, fast_clk +0.094 ns, sdram_core_clk +0.098 ns; 8,003/8,064 LEs); POF SHA-256 `87771D0A...02967C`, programmer checksum `0x01DE87CA`. Seeds 1-55 swept: only 1 and 52 close.
- FPGA: design worst-case MTBF 608 s (seed 1: 1,930 s, seed 42: 313 s); typical about 10^9 years. Chosen for setup margin; the worst chains are Gray-coded dcfifo pointers.
- Host: raw readback through held-CS raw streams (~1.15 -> ~1.5 MS/s); throughput is set by USB round trips, not the 3.3 MB/s link.
- Host: live rle stream chunk scales with the request (live rle on a busy source x2.4).
- Host: batched compressed read slot keeps its window when the gap changes (first rle readback after a raw stream 4.0-4.25 -> 4.75-4.9 MS/s).
- Build: compile.ps1 always starts from a clean Quartus database and reproduces the sweep POF byte for byte; default seed 52. seed_sweep_parallel.ps1 no longer hangs after a seed reaches the target.
- Tests: Test 39 requires rle >= 2.5x raw; Test 40 forces its small chunk; `uart` mode finds real serial ports (cannot pass on this image, which has no UART); GHDL runner uses a source snapshot (75/75).
- Validated on the board: flash_and_verify.ps1 all steps passed (codec 46/46 x3, full suite 431/431 with 8 jumper skips); new 126/126, analog 3/3, accel 6/6, soak 4/4 (60 s live rle at 3.34 MS/s lossless); live browser hardware e2e 39 passed, 1 skipped (all 5 hardware feature tests).
- Rejected: afifo rdsync/wrsync_delaypipe 4/4 -> 5/5 (12 of seeds 1-15 did not fit; seed 10 closed at +0.070 ns but worst-case MTBF only 3,930 s).

## 2026-11-23 - LIS3DH isolation, cut-short stream cleanup, live-stream fixes

The FPGA image was seed 1 (superseded by seed 52 on 2026-11-24). Generator tests no longer disturb the onboard
accelerometer, a stream the host stops early no longer shifts the next read,
live rle with 4,096-sample windows is about twice as fast, and the occasional
6 s live stall at 16 MS/s is gone.

- FPGA: LIS3DH bus driven only for accelerometer bursts (no more intermittent first-read NACK).
- FPGA: a CS rise that ends a raw or rle stream early cancels the SDRAM readout (next read was 247/297 samples late; now exact).
- FPGA: MOSI sampled a stage earlier (late margin ~2 -> ~7 ns); third live_fifo synchroniser register (worst-case MTBF 0.0 -> 227 years for its chains).
- FPGA: image was seed 1 (fast_clk +0.026 ns, sys_clk +0.043 ns, sdram_core_clk +0.044 ns; 8,035/8,064 LEs).
- Host: live-stream capability probed per capture, not latched off after one failure.
- Host: accelerometer I2C retries once after a bus clear.
- Host: live rle read-ahead back (4,096-sample windows 2.1 -> 4.0-4.4 MS/s).
- Host: 16 MS/s live-stream livelock fixed (full ring reads as count + 1).
- Tests: hardware Test 40 (cut-short contract), `--allow-skips`, `flash_and_verify.ps1` release gate; full suite 431/431 (8 jumper skips), codec 46/46 x3.
- Measured, not changed on 2026-11-23 (held-CS raw readback followed on 2026-11-24): raw readback is at the USB transport's limit (~2.2 MB/s); afifo's third synchroniser stage does not close timing at this fill.

## 2026-11-18 - FPGA timing closure and faster readback

The FPGA image is now seed 16. MISO is constrained at its real 30 MHz (setup
-3.2 ns -> +13.4 ns), live `rle` capture reaches about 4.5 MS/s with no dropped
samples at 100 MS/s, and compressed readback is about twice as fast.

- FPGA: three narrow compares out of the worst timing paths and a shared watchdog tick (seed 7, then seed 16).
- FPGA: MISO launched on the SCK rising edge; SPI constrained at its real 30 MHz (MISO setup -3.2 ns -> +13.4 ns).
- FPGA: continuous-read cool-down 80 -> 16 cycles (live rle ceiling ~3.7 -> ~4.5 MS/s, 0 dropped samples at 100 MS/s).
- FPGA: current image is seed 16 (sys_clk +0.043 ns, fast_clk +0.047 ns, sdram_core_clk +0.311 ns; 8,014/8,064 LEs).
- Host: batched compressed readback slot sized from observed responses (rle readback 1.6 s -> 0.74 s per 4M samples; busy signals 3.35 -> 1.9 s).
- Host: delta_rle falls back to rle on overflow.
- Host: live rle requests up to 16384 samples on images with a generation (0.25 -> 1+ MS/s at 4096 windows); 1 KB live read chunks; request and first chunk in one USB round trip.
- Host: chained-delta decoder (gated on feature bit 6, unused by the current image).
- Tests: hardware tests 36-39 (dropped samples, live bit-exact, sustained rate, readback speed).
- Rejected: response-kind rsp_buf rework (bigger), chained delta anchors in RTL (did not fit), seed-16 cone fixes (0/12 seeds closed).

## 3.0.0 - 2026-07-22

The `codex/software-feature-roadmap` branch delivers the 3.0.0 host, backend,
frontend, and FPGA capability set. The exact seed-23 image was rebuilt and
programmed on 2026-07-22 with SOF checksum `0x004FDDF3`; its POF was written
to configuration flash with checksum `0x01D65FD0`.

The board was power-cycled after programming and reconnected successfully from
the persisted configuration; post-boot metadata, status, capture, and full
hardware validation completed without failures.

- Bit Banger scripts, presets, protocol templates, JSON import/export, bounded previews, and generator session metadata.
- New protocol decoders for CAN, I²S, LIN, MIDI, PS/2, quadrature, JTAG, HDLC/PPP, infrared, and SMBus/PMBus.
- Protocol/sequence/nth-match trigger search, duration/consecutive qualifiers, and match navigation.
- Timing/analog statistics, spectrograms, spectrum peaks, correlation delay, derived filters, and a protocol dashboard.
- Stable JSON/CSV/VCD/NPZ/HTML exports, batch/CLI workflows, and CI assertions with JUnit output.

The 2026-07-22 full connected-board regression recorded 369/369 checks passed,
with 0 failures and 0 skips after the digital loopback jumper was installed.
See `FEATURE_CAPABILITY_MATRIX.md` for
mock/hardware boundaries.
