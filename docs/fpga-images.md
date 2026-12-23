# FPGA Image History

This page keeps the history of each FPGA image and is the full record for each one: builds up to 2026-11-23 are listed oldest first, and from 2026-11-24 on newest first, so the current image is the first of those. The README and the wiki only summarise the current image. Each section gives the build date, the Quartus seed, and the timing, resource, hash and validation results for that image. Each image is rebuilt with `.\compile.ps1 -Seed <n>` from `hdl\proj`.

## 2026-09-28 final build (seed 7)

The 2026-09-28 final build used Quartus seed `7`. The compile, timing gate, and
flash programming completed successfully; verify-only at 17:46:54 confirmed
that the image matched MAX 10 configuration flash before the physical retests.
The POF SHA-256 is
`C65DDA0E8042156024F1170EF967316D072CBF9BADFA67A735EC51BE7FFEC18C` and its
Programmer checksum is `0x01DE1DE1`. Slow 85 °C post-fit setup slack is
`fast_clk` +0.046 ns, `sys_clk` +0.183 ns, and SDRAM +0.396 ns. See the
[current-status wiki](wiki/current-status.md) and [final image evidence](evidence/mcp4725-fast-timing-clean/README.md).

```powershell
cd hdl\proj
.\compile.ps1 -Seed 7
```

## 2026-11-16 build (seed 17)

The image uses 8,022 of 8,064 logic elements and 19 of 42 M9K blocks. Its POF
SHA-256 is
`59DBC40464DD95A4AD1869EBBD952D2B89ECC1CD0D4F2FF3E20326831FC168C0`, and slow
85 °C post-fit setup slack is `sdram_core_clk` +0.038 ns, `fast_clk` +0.073 ns,
and `sys_clk` +0.109 ns (the `sdram_dq[*]` to `sdram_s_readdata[*]` path keeps
+2.417 ns setup and +7.595 ns hold at slow 85 °C, and +6.200 ns setup and
+4.713 ns hold at fast 0 °C). Timing is seed-sensitive: seeds 1, 2, 3, 5, 7, 9,
11 and 13 failed the timing gate for this RTL (seed 3 by 4 ps) and seed 17 is
the first that passed, so re-sweep seeds after any RTL change. On the attached
board (2026-11-16) the image passed the hardware validation suite (433/433,
with the bench jumper not decoding so three checks did not run), the
74-testbench GHDL regression, a 20 s live 16-channel stream at 100.2 MS/s
(producer slope within 0.001 % of the request, dropped-sample counter at zero),
and ten full-depth 4,194,304-sample captures at 100.2 MS/s with uniform run
lengths and no dropped samples.

## 2026-11-17 build (seed 7, generation 4)

This image is generation 4, rebuilt on 2026-11-17 with seed `7` (what
the project file selects) for timing margin; host-visible behaviour is the
same as the 2026-11-16 seed-17 build described above. On top of the 2026-11-13 read-timing fix (the
controller latches DQ inside the chip's CL3 data window,
`RD_WAIT_EXTRA_CYCLES = 3` in `hdl/rtl/SDRAM_Controller_Custom.vhd`) it keeps
the SDRAM write pump running between bursts of host reads in continuous mode,
fixes the 1-in-17 word loss in narrow 200 MHz capture, adds a dropped-sample
counter (register `0x60`, bits 15:0), makes the RLE stream always send its
last run, and removes the fixed 50 ms limit on a generator-synchronised
capture: a burst now ends when `Gen_Busy` falls or the capture fills, with a
2 s watchdog instead of a 50 ms cut, so a legitimate burst of any length is
mirrored and captured whole. `CMD_GET_METADATA` returns 12 bytes ending
`3F 04`: byte 10 holds feature flags (bit 5 = no fixed generator-capture
limit) and byte 11 the image generation, and the host driver selects its read
compensations from them, so it also works with older images.

The 2026-11-17 rebuild takes three narrow compares out of the worst timing
paths (the read loop's "one sample left" check, the analog packer's DRAIN
step and the compressed-stream sample count) and runs the dispatcher timeouts
off one shared tick. It uses 8,019 of 8,064 logic elements; slow 85 °C setup
slack is `fast_clk` +0.161 ns, `sdram_core_clk` +0.163 ns and `sys_clk`
+0.215 ns, and all 66 timing checks pass. Its POF SHA-256 is
`1CCF7E14DBECF4258C4FEEB33D9B7338BA26A711DD7A3FC1F83A9275ACB2619C`
(Programmer checksum `0x01DDB7C1`). On the attached board it passed the smoke
test (10/10), the hardware validation suite (415/415, with 8 jumper checks
skipped because the jumper fixture was not selected), the codec suite (28/28)
and the 75-testbench GHDL regression; `CMD_GET_METADATA` still ends `3F 04`.

## 2026-11-18 build (seed 7, MISO on SCK rising edge)

The 2026-11-18 rebuild (still seed 7, same core slack) launches MISO on the
SCK rising edge, the edge the FT2232H samples on, and the SDC now constrains
the SPI link at the 30 MHz the host actually runs instead of 15 MHz. At
30 MHz the FT2232H needs 11 ns MISO setup; the old falling-edge launch left
about 4.7 ns for an 8 ns path and failed STA by 3.2 ns (it worked only because
the FTDI samples better than its worst case). MISO now has +13.4 ns setup at
slow 85 °C and at least +1.06 ns hold at fast 0 °C, and all 66 timing checks
pass. Its POF SHA-256 is
`63CD7FC007DC171EFB837B8051E102D4DF938982C1B28D26F7C82DA111EA1690`
(Programmer checksum `0x01DDB91A`). On the attached board it passed the smoke
test (10/10), the hardware validation suite (415/415, 8 jumper checks
skipped), the codec suite (28/28), the 75-testbench GHDL regression and
bit-exact live and readback checks.

## 2026-11-18 build (seed 16)

This image (2026-11-18, seed 16) also shortens the idle gap after each
16-read burst of continuous-capture SDRAM reads from 80 to 16 cycles. The
capture FIFO stays protected by the existing gate that only starts a burst
while it holds under 512 of 4096 words. Live `rle` with 16,384-sample windows
rises from about 3.7 to about 4.5 MS/s. Timing is tighter: of 21 seeds swept,
seed 16 is the best at slow 85 °C setup slack `sys_clk` +0.043 ns, `fast_clk`
+0.047 ns and `sdram_core_clk` +0.311 ns, with all 66 checks passing and
8,014 of 8,064 logic elements used. Its POF SHA-256 is
`DCA287B6528EEBE2FBB10055E8DDD9EA363E5EAB3DFAA0C5AF3DF9FCD6B7FE72`
(Programmer checksum `0x01DE8153`). On the attached board it passed the smoke
test (10/10), the hardware validation suite (415/415, 8 jumper checks
skipped; one earlier run had a single LIS3DH I2C NACK at 50 kHz that did not
recur in 7 later runs), the codec suite (28/28), the 75-testbench GHDL
regression, bit-exact live checks, and continuous capture at 100.2, 50.1 and
25.1 MS/s under maximum live readback with the dropped-sample counter at 0.

## 2026-11-23 build (seed 2)

Gates the onboard LIS3DH bus on the generator's Accel_Attach flag
(REG_GEN_DATA bit 4, set by every accelerometer path in the host driver):
SEN_CS, SEN_SDI and SEN_SPC are driven only for accelerometer bursts. Before,
every generator burst also drove the sensor's SCL/SDA, so UART/SPI tests on the
MKR/PMOD pins clocked random I2C traffic into it and could leave it holding SDA
low; the next accelerometer read then NACKed (the intermittent Test 36 failure).
host/debug/lis3dh_isolation_probe.py: a non-accelerometer burst reached the
sensor in 5/5 trials on seed 16 and 0/5 on this image. As a consequence Test
8's "Bit_Engine RX echoes UART symbols" oracle (the default RX source is the
sensor's SDA pin) is now informational.

Seed 2 is the best of 12 seeds swept with seed_sweep_parallel.ps1: slow 85 °C
setup slack `fast_clk` +0.054 ns, `sdram_core_clk` +0.061 ns, `sys_clk`
+0.446 ns; hold `fast_clk` +0.269 ns, `sdram_core_clk` +0.297 ns, `sys_clk`
+0.340 ns; all 66 checks pass; 8,026 of 8,064 logic elements. POF SHA-256
`0D9FE1D80A5D8DB113B269CC5F15CC2580DAC87CA7C434BC80577E1F84AF4FB2`
(Programmer checksum `0x01DE0056`). On the attached board, with the host
driver at the stream-latch fix (e239d20) and the I2C bus-clear (9c21f91): smoke
10/10, the hardware validation suite 427/427 (8 jumper checks skipped), the
codec suite 42/42 three times in a row, the isolation probe 0/5, and the
75-testbench GHDL regression.

## 2026-11-23 build (seed 42)

Cancels the SDRAM readout when a CS rise ends a raw or rle stream early. The
FLA used to keep streaming the rest of the abandoned request into the response
FIFO while the CS-rise drain stopped on its first empty cycle, so the next read
began with leftover samples: on seed 2, host/debug/live_rle_cut_short_probe.py
measured every post-cut read 247 (rle) or 297 (raw) samples late. OLS_Interface
now toggles a cancel (Blk_Rd_Cancel_Tog) on the CS rise that ends a raw stream,
the FLA drops the stream and its pending read, and the drain runs until the
next command has started. Block reads are not affected. Also includes the
LIS3DH bus gating of the seed-2 build above.

Seed 42 is the best of 13 seeds swept with seed_sweep_parallel.ps1 (a first
version with a 5-bit drain-hold counter needed 505 of the 504 LABs on 4 of 9
seeds): slow 85 °C setup slack `fast_clk` +0.089 ns, `sdram_core_clk`
+0.151 ns, `sys_clk` +0.332 ns; hold `fast_clk` +0.278 ns, `sdram_core_clk`
+0.330 ns, `sys_clk` +0.320 ns; all 66 checks pass; 8,026 of 8,064 logic
elements. POF SHA-256
`D9FE64C7E323B88C2B364B58C8BFA06FEA108D1C1FB439D43E63B083FE664329`
(Programmer checksum `0x01DF83A3`). On the attached board: the cut-short probe
12/12 iterations byte-identical to the block reference with sample offset 0
(6 rle, 6 raw), the codec suite 42/42 three times in a row (rle readback
4.95-5.04 MS/s against raw 1.15-1.17 MS/s), the hardware validation suite 427/427 (8 jumper checks
skipped), and the 75-testbench GHDL regression, where tb_core_stream now cuts
two streams short and fails on the old RTL.

## 2026-11-23 build (seed 1)

Two margin changes on top of the seed-42 build above, which it otherwise
matches:

- SPI MOSI is shifted in from a second delay register (`mosi_d2`), i.e. MOSI
  as sampled 5-10 ns after SCK rises instead of 10-15 ns. The FT2232H changes
  MOSI 1-7.15 ns after SCK falls, so at 30 MHz the late margin against the
  datasheet minimum goes from about 1.5-2.5 ns to about 7 ns. This was tried
  on 2026-11-18 (seed 30) and rejected on codec-suite evidence later traced to
  the host capability latch (e239d20); it passes now.
- live_fifo's write-side pointer synchroniser (`wrsync_delaypipe`) has three
  registers instead of two. Quartus's metastability report on seed 42 gave
  those chains a worst-case MTBF of 0.0 years and the design 313 s (typical
  silicon over 10^9 years). On this image the worst live_fifo chain is 227
  years and the design figure 1,930 s, now set by the capture FIFO (afifo),
  whose own third stage closed on none of 40 seeds.

Seed 1 is the only closing seed of 44 swept with seed_sweep_parallel.ps1; built
in hdl/proj it places a little differently from the sweep's copy: slow 85 °C
setup slack `fast_clk` +0.026 ns, `sys_clk` +0.043 ns, `sdram_core_clk`
+0.044 ns; hold `fast_clk` +0.198 ns, `sys_clk` +0.289 ns, `sdram_core_clk`
+0.305 ns; all 66 checks pass; 8,035 of 8,064 logic elements, 5,185
registers. POF SHA-256
`4A0D8E38DDFA1B9BC05A0441A3CF2FF995BFBE299992CA1F48B9C0F097B4CA3A`
(Programmer checksum `0x01DD7F0F`). On the attached board, through
hdl/proj/flash_and_verify.ps1 with the host at 7dcb8b7 (read-ahead and the
16 MS/s stall fix): the cut-short probe 12/12, the codec suite 46/46 three
times in a row (rle readback 5.06-5.33 MS/s against raw 1.18 MS/s; no live case
stalled in 396), the hardware validation suite 431/431 (8 jumper checks
skipped), and the 75-testbench GHDL regression.

## 2026-12-22 build (seed 13, generation 14)

A `REG_DIVIDER` write now changes the sample rate of a running capture without a restart or a lost sample; Fast Live uses it to slow down when signals turn too busy. A
write used to wait for the next run. `OLS_Interface` toggles `Rate_Tog` once
`Rate_Div` holds the write; the capture core copies the divider into its sample
clock domain and uses it from the next sample on, so the interval in progress is
neither cut short nor stretched. `CMD_GET_METADATA` byte 11 is `0x0E`. Older
hosts are unaffected: none wrote the divider during a capture.
`tb_live_rate_change` is new: every step between stored samples is the old
divider up to one sample and the new one after it, in both directions and at
several clock phases; 86/86 benches pass.

It uses 7,565 of 8,064 logic elements (94%) and 115,563 memory bits. All 66
timing checks pass; slow 85 °C post-fit setup slack is `fast_clk` +0.118 ns,
`sdram_core_clk` +0.506 ns and `sys_clk` +0.632 ns. Five of 15 seeds swept
closed: 13 (+0.118 ns), 11 (+0.084), 4 and 9 (+0.082) and 2 (+0.029). The SOF
SHA-256 is
`C67E0609974870DF249B9861403BB04D7AE302563FE997DE2128BD02348890CB` and the POF
SHA-256 is
`AD7113429B7DBBBAD1C7B94013C94AB55699106A84BC2C4497DB0B408BC53018`.

It was flashed and verified on 2026-12-22 (POF programming checksum
`0x01D2C159`) through `flash_and_verify.ps1`: flash PASS, cut-short probe PASS,
codec suite PASS three times, full hardware validation suite 429/429 with 13
skipped for bench fixtures not fitted. The rate change itself is measured in
"Fast Live" in [hardware-validation.md](wiki/hardware-validation.md).

To repeat that check:

```powershell
cd hdl\proj
.\flash_and_verify.ps1 -Pof seed_sweep_best.pof
```

## 2026-12-22 build (seed 3, generation 13)

The 17 plain configuration registers (divider, counts, trigger, pattern
trigger and generator pin/baud/capture settings) now answer `CMD_READ_REG` from
a 128 x 32 block-RAM copy of what was written, instead of each having a leg in
the read multiplexer. Values in range read back exactly as before; an
out-of-range value now reads back as written, not as clamped. Status registers,
`REG_FLAGS`, `REG_CONT_MODE`, `REG_GEN_DATA` and `REG_GEN_RX_DATA` are still
read live. `CMD_GET_METADATA` byte 11 is `0x0D`. No host change is needed.
`tb_spi_rsp_bytes` now checks the power-up defaults, a write and read-back of
all 17 registers, and that pin-map writes and addresses above `0x7F` do not
disturb the copy; 85/85 benches pass.

It uses 7,566 of 8,064 logic elements (94%, 126 fewer than generation 12) and
115,563 memory bits. All 66 timing checks pass; slow 85 °C post-fit setup slack
is `sdram_core_clk` +0.257 ns, `fast_clk` +0.350 ns and `sys_clk` +0.605 ns.
Six of 12 seeds swept closed: 3 (+0.257 ns), 4 (+0.145), 12 (+0.124), 8
(+0.116), 2 (+0.092) and 11 (+0.045). These figures and hashes are for the
sweep's seed-3 image. The SOF SHA-256 is
`6D3E53A7898C2A0B0268F135E2269FB8F9854156BF0DC7BD7B2A5BC6128EAC9E` and the POF
SHA-256 is
`80AA0B8BBD6E1B440C56BDD501866B9FBB56543AD1B57619B3D57BDDC8FE6C9D`.

It was flashed and verified on 2026-12-22 (POF programming checksum
`0x01D38C38`); the board reported `CMD_GET_METADATA` payload
`10 10 00 f0 01 d0 0e 03 00 0f bf 0d`. Through `flash_and_verify.ps1`: flash
PASS, cut-short probe PASS, codec suite PASS three times, and the full hardware
validation suite 429/429 with 13 skipped for bench fixtures not fitted. The
bench had the GP8600 on PMOD 1-2, no jumper and no MAX6675. On top of the gate:
13 configuration registers written and read back 50 times with no mismatch (the
pin, protocol and pattern-control registers were left to the simulation), Live
at 1 and 1.25 MHz (the second with a 4,194,304-sample window) with no dropped
samples or gaps, GP8600 sweeps of the 5, 6, 10 and 12 V ranges all within
limits on AIN3, and 0-10 V loops at 2 and 50 Hz that returned to zero when
stopped. In the browser, `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1` and `PLAYWRIGHT_JUMPER_TX_PIN=none` passed 5/5 and `hardware.spec.ts` passed 53/53 (its live tests plus those that use mock fixtures). The launchpad test that failed on generation 12 has since been changed to accept a "No sensor" reading when no MAX6675 is wired.

## 2026-12-16 build (seed 2, generation 12)

Two generation-11 review fixes. In `Bit_Engine`, the finish-at-end-of-pass
clear now goes through the single net FIFO-count update: a TX write landing on
exactly the clear cycle is dropped (as in a `Clear`) instead of leaving
count = 1 with both pointers at 0 and replaying stale RAM on the next Start.
`REG_GEN_DATA` readback now returns the Finish flag (bit 5). `CMD_GET_METADATA`
byte 11 is `0x0C`. New bench `tb_bit_engine_finish_edge` (clear-cycle write,
which failed before the fix; full 256-byte FIFO finish); 85/85 benches pass.
The SOF SHA-256 is
`083CF786EAF7DC43CE1AAD94907F82102C88648E3A4F5F5F19F26799EF3B8345` and the POF
SHA-256 is
`2F9292372A17602027D4117F6E123BB951656BEA66D64DB24C9BAF4894D8AD14`. All 66
timing checks pass; slow 85 °C post-fit setup slack is `sdram_core_clk`
+0.068 ns, `fast_clk` +0.085 ns and `sys_clk` +0.353 ns. It uses 7,692 of
8,064 logic elements (95%). Seeds 2 (+0.068 ns), 8 (+0.061 ns) and 7
(+0.018 ns) of 9 swept closed; `compile.ps1` defaults to seed 2.

It was built and flashed on 2026-12-16 and verified (POF programming checksum
`0x01D86F32`); the board reported `CMD_GET_METADATA` payload
`10 10 00 f0 01 d0 0e 03 00 0f bf 0c`. Through `flash_and_verify.ps1`: flash
PASS, cut-short probe PASS, codec suite 46/46 three times, and the full hardware
validation suite 429/429 passed with 13 skipped for bench fixtures not fitted.
The bench had the GP8600 on PMOD 1-2, no jumper and no MAX6675 wired. In the
browser, `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1` and
`PLAYWRIGHT_JUMPER_TX_PIN=none` passed 5/5 (the matrix test passed), and
`hardware.spec.ts` live passed 35/36. The one failure, "hardware lab launchpad
opens apps...", starts the MAX6675 logger and expects channel 1 plotted; with no
MAX6675 wired every reading is `bad_frame`, so nothing plots. It had passed
earlier the same day only because the graph first drew stale readings from
2026-11-17 still in the log. This is a bench limitation, not an image fault, and
it is not counted as a pass.

```powershell
cd hdl\proj
.\compile.ps1 -Seed 2
```

## 2026-12-14 build (seed 4, generation 11, superseded 2026-12-16)

A repeating `Bit_Engine` pattern can now be stopped at the end of its current
pass (`REG_GEN_DATA` flag bit 5) instead of part way through, so a bus
transaction in the pattern is never cut off. `CMD_GET_METADATA` byte 11 is
`0x0B`. The SOF SHA-256 is
`352EAB5D9A6F6AED09B24BAF48E08BD58A24FBD1D70129F97C71B295F69EF02C` and the POF
SHA-256 is
`B503A6974B27DE5B62E3D66D1311815551EC3FA1462A8C6CFBFE4DA1AEEEDC5F`. All 66
timing checks pass; slow 85 °C post-fit setup slack is `sdram_core_clk`
+0.193 ns, `fast_clk` +0.277 ns and `sys_clk` +0.546 ns. It uses 7,690 of 8,064
logic elements (95%). Seeds 4, 11, 6 and 8 of 9 swept closed.

It was flashed on 2026-12-14 and verified (POF programming checksum
`0x01D76A6F`). On the board, loaded into configuration RAM before that, 110
pattern starts, stops and restarts left a GP8600 DAC on the generator working;
the previous image hung it after about 25. With the DAC's SDA and SCL
unplugged, the image then passed the codec suite three times and the full
hardware validation suite (429/429, 13 checks skipped for missing bench
fixtures). The cut-short probe that `flash_and_verify.ps1` calls first was
missing from the tree that day, so it did not run; it was restored the same
day (06aed0c).

```powershell
cd hdl\proj
.\compile.ps1 -Seed 4
```

## 2026-11-28 build (seed 3, generation 10)

Code-review fixes (image commit 8952601).

- `Bit_Engine`: a host TX write during a burst load, or an RX read during a
  push, assigned the FIFO count twice in one cycle, so one update was lost: the
  TX FIFO could look empty with bytes left (the burst ended early) and the RX
  FIFO could look full when it was not (captured bytes dropped). Each count now
  gets one net update per cycle.
- `spi_packet_rx`: LEN was stored before it was checked, so a LEN over
  `MAX_RX_PAYLOAD_BYTES` was an out-of-range assignment (a range failure in
  simulation, an undefined value in hardware). It is now checked first and is a
  clean oversize error.
- `capture_compressor`: it reported ready in the cycle a block's 16th sample
  waited in its pipeline, and a sample accepted then was lost. It is now not
  ready in that cycle. The OLS drains feed it several cycles apart and never hit
  this; a back-to-back feeder did.
- `spi_packet_tx`: a build request that arrived in the SEND_DONE cycle was
  dropped; SEND_DONE now goes idle only when no build is pending.
- `OLS_SDRAM_Top`: duplicate and overridden ADC select assignments (one of
  them an out-of-range `analog_channel + 1`) removed; behaviour is unchanged.

`CMD_GET_METADATA` bytes 10 and 11 are now `BF 0A`; the host needs no change.

Built and flashed 2026-11-28 with Quartus Prime Lite 25.1, full mixed-signal
profile. Slow 1200 mV 85 °C setup slack `sys_clk` +0.308 ns, `fast_clk` +0.143 ns, `sdram_core_clk` +0.344 ns; all 66 timing checks pass.
7,736 of 8,064 logic elements (96%). POF SHA-256 `73D7D1A1D4BDFE3418BEFC7865CF5515F759B2E4BDECF34ED1B0A4C26E9CD7B5`, Programmer checksum
`0x01D501DB`. `seed_sweep_parallel.ps1` ran seeds 7, 5, 2, 8, 3, 9 and 1 and stopped
once seed 3 passed the 0.05 ns target; seeds 3 (+0.143) and 8 (+0.017) closed,
2 (-0.007) and 5 (-0.016) came next. `compile.ps1` now defaults to seed 3 (it
was 5).

```powershell
cd hdl\proj
.\compile.ps1          # default seed 3
.\flash_and_verify.ps1 -ExpectedChecksum 0x01D501DB
```

On the attached board (2026-11-28): `flash_and_verify` cut-short probe pass,
codec 46/46 three times; full suite 450/450 passed, 4 skipped (Test 12c mixed-lane identity on the floating AIN3 and AIN1, as on generation 9); the board reports metadata `BF 0A`. Browser: `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1`, `PLAYWRIGHT_JUMPER_TX_PIN=2` and `PLAYWRIGHT_JUMPER_RX_CHANNEL=1` 5/5 (matrix 48/48 cases); `hardware.spec.ts` 35/35 live.

Simulation: new benches `tb_spi_rx_oversize`, `tb_bit_engine_fifo_counts` and
`tb_delta_rle_backpressure`, each failing on the old RTL; `tb_spi_rsp_bytes`
expects `BF 0A`. Full GHDL suite 83 passed.

## 2026-11-28 build (seed 5, generation 9, superseded 2026-11-28)

Level trigger compares one real sample (image commit 5298a3e).

The level trigger (`REG_TRIGGER_MASK` mode 00; the backend's `high`, `low`,
`pattern` and `bus_value` triggers) compared the pins in sys_clk on
`internal_data_r`, whose 16 bits each crossed from the 200 MHz capture clock
through their own two-flop synchroniser. Bits that changed together could land
in different sys_clk cycles, so the compare could see half the old word and half
the new one and start a capture on a state that never existed on the pins (two
channels swapping 01 -> 10 seen as 11). The new `level_match_cdc` does the masked
compare in fast_clk on the coherent capture word (`capture_data_fast`) and sends
only the one-bit result across, held for three fast_clk cycles (15 ns, longer
than one 9.98 ns sys_clk period) so a match that lasts a single 5 ns sample is
still seen. `OLS_Interface` takes the word on a new `Inputs_Fast` port and uses
it when `FAST_LEVEL_MATCH` is set (the core passes `FAST_SPEED`). Edge triggers
and the serial pattern trigger are unchanged: they look at each channel on its
own, which per-bit synchronisation keeps exact. `CMD_GET_METADATA` bytes 10 and
11 are now `BF 09`; the host needs no change (every feature check is
"generation >= N").

Simulation: new `tb_level_match_cdc` (a model of the old path fires on two
channels swapping 01 <-> 10, `level_match_cdc` never does, at two sys_clk phases;
a one-sample match is caught from either fast edge phase); `tb_spi_rsp_bytes`
expects `BF 09`. Full GHDL suite 80 passed.

Board test 14b2 (`test_level_trigger`, new): with a 1 kHz square on CH0, CH0-high
and CH0-low triggers start every capture in that state, a two-channel pattern
that exists fires, and one that cannot stays idle. The first stored sample comes
about 5 sample periods after the trigger fires, on generation 8 as well, so the
test uses a square slow enough that the level cannot change in between (with a
100 kHz square at 1 MS/s about one capture in four started in the other state).
The tear itself cannot be made on cue on the bench; the GHDL bench covers it.

A sweep of 15 seeds on this RTL closed timing at seeds 5 (+0.108 ns) and 7
(+0.037 ns); the next best were 2 (-0.046) and 8 (-0.05), and most misses were on
`sdram_core_clk`. `compile.ps1` now defaults to seed 5 (it was 4).

Built and flashed 2026-11-28 with Quartus Prime Lite 25.1, full mixed-signal profile. Slow 1200 mV 85 °C setup slack `sys_clk` +0.108 ns, `fast_clk` +0.169 ns, `sdram_core_clk` +0.147 ns; all 66 timing checks pass. 7,668 of 8,064 logic elements (95%), 4,636 registers, 111,467 of 387,072 memory bits. POF SHA-256 `D9E8F53AE7ED09FDCB9ABD5B216F02CE9982B6FCC31E09DDFA3D5B2A0F68A54D` (Programmer checksum `0x01D476F2`).

```powershell
cd hdl\proj
.\compile.ps1          # default seed 5
.\flash_and_verify.ps1 -ExpectedChecksum 0x01D476F2
```

On the attached board (2026-11-28): `flash_and_verify` cut-short probe pass, codec suite 46/46 three times; Test 14b2 3/3 standalone. Full board suite 453/454 passed, 0 skipped (449 + the five new 14b2 checks); the one failure is Test 12c's AIN3 lane-agreement check, which compares the mixed-mode median of an input against a one-channel capture of it; on this bench nothing drives AIN3 or AIN1, and in the mixed sweep both floating inputs read the same value (1826/1826, 1962/1961 in six reruns) while alone they read about 1343 and 1479, so the check passes only when the baseline drifts close (2 of 5 reruns failed on generation 9, 3 of 5 on the generation 8 image flashed back for comparison; a midscale DAC on AIN4 made no difference). It is a bench-dependent check, not a generation 9 change. After da7a40a (Test 12c judges mixed-lane identity only on inputs a discovered analog jumper drives) the full suite reran at 450/450 passed, 0 failed, 4 skipped: the AIN3 and AIN1 lanes, which float on this bench, are reported as skips with both medians. Browser: `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1`, `PLAYWRIGHT_JUMPER_TX_PIN=2` and `PLAYWRIGHT_JUMPER_RX_CHANNEL=1` 5/5 (matrix 48/48 cases, now including two-channel analog single and Live); `hardware.spec.ts` 35/35 live, 33 passed + 2 skipped mock.

## 2026-11-28 build (seed 4, generation 8, superseded 2026-11-28)

Two-channel analog and exact packed steps (image commit c6b79ac). Two changes.

- Packed delta fix: the packed four-channel path (`delta_calc` ->
  `analog_packer`) stored each sample as a delta from the previous sample of the
  same lane, saturated to signed 11 bits (-1024..+1023). Any step over 1023 codes
  between two samples of one lane decoded wrong until the next block's anchor, up
  to three samples later (a block is 4 anchors + 12 deltas = 4 samples per lane).
  A bench probe found it: a full-scale D0 square wave into AIN6 during a
  four-channel capture read 3071 (4095 - 1024) for up to three samples after each
  falling edge, and edges appeared only at block boundaries (half periods 80, 80,
  80, 80, 80, 76 samples instead of an even 79/80). It predates generation 7, but
  generation 7's ten-times-faster sampling made it much easier to hit (lane
  samples 4 us apart instead of 40 us). Deltas are now (sample - prev) mod 4096
  read as a signed 12-bit value, and the block width W can be 0..12 (was 0..11;
  the 4-bit header field holds it), so every step decodes exactly with the host's
  12-bit masked running sum; a full-scale step 4095 -> 3 is the tiny delta +4.
  Worst case a block is 1 header + 4 anchors + 10 payload words = 15 words per 16
  samples. The host decoders (`host/driver/mso_packed.py`,
  `backend/app/hardware/packed_decoder.py`) accept W=12 headers (aa8fd00,
  3ee13ec); they already summed modulo 4096. After the fix, the four-channel a4
  square wave has high level 4094.9 (sd 0.64) against 4065 (sd 321) before; edges
  settle within one sample and half periods are 79..80 samples (mean 79.36 =
  320.0 us, matching 248,020 S/s).
- Two-channel analog: `REG_FLAGS` bit 7 (Packed_Pair) makes the packed sweep
  convert lanes A, B, A, B instead of the four inputs. In that mode bits 9:8 name
  lane A and bits 11:10 lane B (the otherwise unused analog-channel field); lane i
  is ADC mux channel i+1 (lane 0 = AIN3 `a1`, 1 = AIN1 `a2`, 2 = AIN4 `a3`,
  3 = AIN6 `a4`). Each of the two inputs is converted every other ADC slot, evenly
  spaced, at half the ADC rate: 496,040 S/s per channel (992,080 / 2). The packer
  is unchanged; the host merges packed lanes 0+2 into A and 1+3 into B (driver
  `merge_pair_lanes`, `packed_pair_flags`; `OLSDeviceSPI.packed_pair` is true for
  generation >= 8). `CMD_GET_METADATA` bytes 10 and 11 are now `BF 08`.

Backend (3ee13ec): modes `analog_pair` (single capture) and
`analog_pair_continuous` (Live; streams the packed ring with digital packets
dropped through `REG_FLAGS` bit 23, like four-channel Live); new `CaptureSettings`
field `analog_pair: [int, int]` (two different analog channel numbers 1..4,
default [1, 2]); new strategy `backend/app/hardware/strategies/analog_pair.py` (a
subclass of the four-channel strategy). `adc_rates` gains
`PACKED_PAIR_MIN_GENERATION = 8`, `packed_pair(dev)` and `pair_rate_hz(dev)`;
capabilities `image_features` gain `packed_pair` and `analog_rate_note` mentions
the two-channel rate on generation 8. Images older than 8 get the validation error
"Two-channel analog needs FPGA image generation 8 or later". Frontend (b129dfd):
new capture source tile "Analog — two channels" (only on images reporting
`packed_pair`, or when already selected), one rate of 496.04 kHz, two selects
"First analog input" and "Second analog input" (picking the other slot's input
swaps them), Live coverage note "per channel"; the Device page lists "Two-channel
analog". On the board an AIN6 square wave in pair mode at 496.04 kS/s has half
periods of 158..159 samples (mean 158.75 = 320.0 us) and edges clean within one
2 us sample.

Simulation: new `tb_analog_wrap` round-trips 256 samples (a full-scale square, a
wrapping +1500 ramp and random codes) exactly at widths 3..12; `tb_analog_packer`
is now 12-bit; `tb_spi_rsp_bytes` expects `BF 08`. Full GHDL suite 79 passed.

A sweep of seeds 8, 9 and 4 on this RTL closed timing only at seed 4; seeds 8
(-0.165 ns) and 9 (-0.561 ns) missed on `fast_clk`. `compile.ps1` now defaults to
seed 4 (it was 8).

Built and flashed 2026-11-28 with Quartus Prime Lite 25.1, full mixed-signal
profile. Slow 1200 mV 85 °C setup slack `sys_clk` +0.600 ns, `fast_clk` +0.174 ns,
`sdram_core_clk` +0.360 ns. 7,769 of 8,064 logic elements (96%). POF SHA-256
`8860B553AACFF6D56F842687E7FAB13F67ED2FD44F8B33748390214F78FAB996`
(Programmer checksum `0x01DA86D2`).

```powershell
cd hdl\proj
.\compile.ps1          # default seed 4
.\flash_and_verify.ps1 -ExpectedChecksum 0x01DA86D2
```

Analog accuracy (2026-11-28, `backend/probes/probe_adc_fast_quality.py` (removed
2026-12-12, in git history), commit 519f03f; MCP4725 DAC on SDA D3 / SCL D4 driving AIN4, D0 -> AIN6 jumper):
one-channel AIN4 reads the same at 992 kS/s and at 99.2 kS/s (means within 1.2
codes at DAC codes 200..3900); a DAC 0.16 -> 3.14 V step rises 10-90% in 5.0 us,
which is the MCP4725's own slew; a D0 edge into AIN6 settles within one sample
(1 us) at 992 kS/s, high 4094.2 / low 3.6 codes. Limitation: in any multi-channel
sweep (four-channel or pair) AIN4 reads about 10 codes (8 mV, about 0.25% of full
scale) lower while AIN6 is high: analog coupling between inputs, not a data error;
the four-channel AIN4 reading is 1..11 codes below the one-channel reading. Analog
input bandwidth beyond these steps is not characterised.

Driver fix (01791ac): a `delta_rle` read whose sample count is not whole blocks
ends with a block that runs past the range, and its tail is stale SDRAM from an
earlier capture. When that stale data was busy (packed analog left by a Live soak)
it overflowed delta and, in a short read whose final batch had two blocks, counted
as 50% busy and switched the whole session to `rle` (the hardware compression-sweep
e2e then found no `delta_rle` timing at 1 MHz). That partial last block is now
left out of the busy count (still re-read raw if bad). The soak script
(`scripts/backend_live_soak.py`, 519f03f) gains `analog_pair_continuous` (AIN4 +
AIN6 at 496,040 Hz), lossless-checked and run only on an image reporting
`packed_pair`; otherwise it prints "skipping analog_pair_continuous: not on this
image".

On the attached board (2026-11-28): `flash_and_verify` cut-short probe pass, codec
suite 46/46 three times; backend soak over HTTP, 300 s each,
`analog_pair_continuous` at 496,040 Hz per channel and `analog_all_continuous` at
248,020 Hz per lane, PASS, 0 gaps, 0 dropped, observed 1.000; a 30 s soak of all
nine Live modes all PASS, observed 1.000, 0 gaps. Browser: `hardware.spec.ts`
35/35; `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1`,
`PLAYWRIGHT_JUMPER_TX_PIN=2` and `PLAYWRIGHT_JUMPER_RX_CHANNEL=1` 5/5. Full board
suite: 449/449 passed, 0 skipped. Software gates: GHDL 79 passed, backend 977 passed
(100% coverage), host 1,639 passed (100%), frontend 542 unit tests, soak script
tests 50.

Live with the app open: with the web app open on a Live session, Live lost
samples (digital rolling 84-95% observed, several gaps): the page refetched the status, the whole session list and the session JSON for every Live chunk (about 50 requests a second), and that work delayed the host-paced USB reader enough for the SDRAM ring to overrun. Fixed in b7e5a8b: those refreshes are throttled to once a second (leading + trailing) and `/api/status` counts sessions without sorting them; with the page open all nine Live modes kept 100% (30 s each; rolling, digital_narrow and analog_pair_continuous 180 s each).

## 2026-11-27 build (seed 8, generation 7, superseded 2026-11-28)

Analog sampling at 992 kS/s (image commit 1713559). The ADC now converts at
992,080 conversions/s; it was 99,400. Two causes held it back.

- Clock: the ADC was clocked at 11.93 MHz with the modular ADC IP's divide-by-40
  setting (clkdiv 4, meant for a 40 MHz input), a 298 kHz ADC core clock. PLL c3
  is now 9.92 MHz (12 MHz x 167 / 202; counter 101 of the 1002 MHz VCO) with the
  divide-by-10 setting (clkdiv 2): a 992.08 kHz core clock, just under the
  1 MS/s rating. The SDC `adc_clk` is updated.
- Command issue: `ADC_Controller` issued one command and waited for its result
  before the next. The IP takes the next command while a conversion runs and
  acknowledges it (`cmd_ready`) as the conversion ends, returning each result one
  conversion late. With no command waiting it flushes the result and waits two
  more conversion periods (WAIT_PEND, then PRE_CONV), so only one period in three
  converted. The controller now keeps `cmd_valid` high, puts the next channel on
  the bus the cycle after each acceptance, and matches results to channels
  through an in-order queue.

New: `REG_FLAGS` bits 31:24 are the analog frame decimation: keep one ADC frame
in every (value + 1), counted in real ADC frames, so a lower rate is exactly the
full rate / K. It applies to the frame path (one-channel and mixed), not to
packed four-channel. `CMD_GET_METADATA` bytes 10 and 11 are now `BF 07`.

Simulation: the modular-ADC model (`altera_modular_adc_control_model.vhd`) now
follows the IP handshake (acknowledge at conversion end, results one conversion
late, slow path when no command waits), and `sim_pkg` has `adc_model_tagged` for
channel-tagged data. `tb_adc_controller` Test 4 checks 400 conversions in 400
slots with every result on its channel and none lost (the old controller lost one
against this model). Full GHDL suite 78 passed.

Rates: one channel 992.08 kS/s, mixed 496.04 kframes/s (half), packed
four-channel 248.02 kS/s per lane (a quarter). Backend (15e8e29): new
`backend/app/hardware/adc_rates.py` holds the connected image's ADC rate
(992,080 Hz on generation 7, 99,400 before); one-channel and mixed captures map
the requested rate to a decimation K and stamp full / K. Live one-channel analog
fits the link at the full rate (992 k words/s); Live mixed is three words per
frame, limited to 1.25 M words/s / 3 = 416.7 kHz, so the full 496 kHz scan needs
K >= 2 (Live mixed maximum 248.02 kHz; the full scan rate since 2026-12-23, when
the driver began to queue raw reads). Frontend (a350345): one-channel analog
offers 99.208, 248.02, 496.04 and 992.08 kHz; mixed 49.604, 124.01, 248.02 and
496.04 kHz; four-channel analog 248.02 kHz per lane; older images keep 99.4 /
49.7 / 24.85 kHz.

A sweep of 3 seeds on this RTL closed timing at 2 (seeds 8 and 9; seed 4 missed
at -0.185 ns). Seed 8 was shipped; `compile.ps1` now defaults to seed 8 (it was
4).

Built and flashed 2026-11-27 with Quartus Prime Lite 25.1, full mixed-signal
profile (`FAST_SPEED=true`, `FAST_RAW_BUILD=false`). Slow 1200 mV 85 °C setup
slack `sys_clk` +0.418 ns, `fast_clk` +0.350 ns, `sdram_core_clk` +0.148 ns.
7,699 of 8,064 logic elements (95%). POF SHA-256
`DF798F3B98BD0E5CDC96111042C97D4EDF982F5CB21C1B515484E1C4CCBAB1F1`
(Programmer checksum `0x01D7AB13`).

```powershell
cd hdl\proj
.\compile.ps1          # default seed 8
.\flash_and_verify.ps1 -ExpectedChecksum 0x01D7AB13
```

On the attached board (2026-11-27, D1-D2 jumper bench), ring-producer rate probe,
5 s each: one channel 992,183 frames/s (the 5 s status-read timing has about
+-200 ppm jitter, so the clock-derived 992,080 is used), keep 1/2 496,038, keep
1/10 99,207; mixed 496,030 frames/s (1,488,090 words/s), keep 1/2 248,015;
packed four-channel 631 k words/s with the four lanes balanced. ADC codes were
steady, about 1 LSB standard deviation on a still input. Backend soak over HTTP,
300 s each: `analog_continuous` at 992,080 Hz, `mixed_continuous` at 248,020 Hz
and `analog_all_continuous` at 248,020 Hz per lane all passed with 0 gaps, 0
dropped and observed 1.000. A 60 s soak of all eight Live modes passed with
observed 1.000, 0 gaps and 0 dropped in each, and a soak session was recorded at
sample_rate 992080. Full board suite
(`HW_VALIDATION_JUMPER_PRESENT=1 python -m app.hw_validation --allow-skips`)
449/449 with 0 skipped; codec suite 46/46 three times. Browser:
`hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1`,
`PLAYWRIGHT_JUMPER_TX_PIN=2` and `PLAYWRIGHT_JUMPER_RX_CHANNEL=1` 5/5;
`hardware.spec.ts` 35/35. Software gates: backend 964 passed (100% coverage),
host 1,630 passed (100%, unchanged), frontend 539 unit tests (100%), soak script
tests 49, source hygiene 0 problems, GHDL 78 passed.

## 2026-11-27 build (seed 4, generation 6, superseded)

Packed analog only (image commits 12bcf89, 5537528, afe4342, 2460413). The
packed MSO capture (`REG_FLAGS` bit 20) interleaves analog blocks with digital
RLE packets, and every digital slice emits a packet at least every 512 fast
clocks, so idle pins alone produced about 1.6 M words/s (1,626,627 words/s
measured; 96% of the packed ring was digital packets). That is more than the
FTDI link carries (about 1.41 M words/s sustained at the time), so four-channel analog Live
could only repeat short captures and recorded about 1.4% of real time.
`REG_FLAGS` bit 23, "packed analog only", makes `mso_capture` accept and discard
the digital RLE packets (the encoder keeps running, so it cannot back up). The
packed stream then carries analog blocks only: about 61 k words/s for four lanes
(60,925 words/s measured). The new `mso_capture` port `digital_enable` is
synchronised by two flip-flops and is plumbed `OLS_Interface`
(`Packed_Analog_Only`) -> core -> top. `CMD_GET_METADATA` bytes 10 and 11 are now
`BF 06`; the feature byte is full, so the host checks generation >= 6.
`tb_mso_capture_probe` checks that no digital word leaves while the bit is set,
that analog keeps flowing and that digital resumes; the full GHDL suite is 78
passed.

Host side: `driver/mso_packed.py` `PackedAnalogStream` decodes the packed analog
sub-stream incrementally (a block split across chunks is carried; at start and
after a gap it resynchronises on a v2 header followed by four valid anchor
words, so the lanes restart from verbatim anchors and stay in step; digital
packets are ignored) at about 1.76 M samples/s, 17 times what four-channel Live
needs. The backend streams `analog_all_continuous` from the ring on a
generation-6 image; older images keep repeated captures. The packed lane rate is
now the one-channel ADC rate / 4 = 24,850 Hz (99,400 / 4), where it was 24,000
Hz, so four-channel analog time axes (single captures too) were 3.5% off.

A sweep of 4 seeds on this RTL closed timing at 2 (seeds 4 and 9). Seed 4 was
shipped; `compile.ps1` now defaults to seed 4 (it was 8).

Built and flashed 2026-11-27 with Quartus Prime Lite 25.1, full mixed-signal
profile (`FAST_SPEED=true`, `FAST_RAW_BUILD=false`). Slow 1200 mV 85 °C setup
slack `sys_clk` +0.159 ns, `fast_clk` +0.098 ns, `sdram_core_clk` +0.307 ns.
7,629 of 8,064 logic elements (95%). POF SHA-256
`9386EEC263A706EEF538A6619067898452781B3456409D52A81C1F2770267111`
(Programmer checksum `0x01D469FE`).

```powershell
cd hdl\proj
.\compile.ps1          # default seed 4
.\flash_and_verify.ps1 -ExpectedChecksum 0x01D469FE
```

On the attached board (2026-11-27, D1-D2 jumper bench), driver-level packed
stream probe, 20 s: 60,925 words/s, 0 gaps, 0 overruns, dropped counter 0, no
decoder resyncs, each lane 24,852 samples/s. Backend soak over HTTP:
`analog_all_continuous` for 300 s passed with 0 dropped, 0 gaps and observed
1.000. A 60 s soak of all modes (rolling, digital_narrow, narrow_2, narrow_4,
narrow_8, analog_continuous, analog_all_continuous, mixed_continuous) passed
with observed 1.000, 0 gaps and 0 dropped in each. Full board suite
(`HW_VALIDATION_JUMPER_PRESENT=1 python -m app.hw_validation --allow-skips`)
449/449 with 0 skipped; codec suite 46/46 three times. Browser:
`hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1`,
`PLAYWRIGHT_JUMPER_TX_PIN=2` and `PLAYWRIGHT_JUMPER_RX_CHANNEL=1` 5/5 (42
captures); `hardware.spec.ts` 35/35. Software gates: backend 956 passed (100%
coverage), host 1,630 passed (100%), frontend 537 unit tests (100%), soak script
tests 49, source hygiene 0 problems.

## 2026-11-27 build (seed 8, generation 5, superseded 2026-11-27)

Multi-channel narrow mode (image commit 32ddf7f). Narrow mode used to pack 16 samples of one channel into
each 16-bit SDRAM word. This image packs 16 / L samples of L = 1, 2, 4 or 8
adjacent channels per word. `REG_FLAGS` bits 22:21 hold log2 of the lane count
(0 = 1, 1 = 2, 2 = 4, 3 = 8 channels). The group is aligned to L and taken
from the narrow channel field (bits 17:14); an unaligned channel selects the
group that contains it (channel 5 with 4 lanes is D4-D7). Word layout: sample
`k` occupies bits `k*L` to `k*L+L-1`, lane `j` (channel base + j) is at bit
`k*L+j`, so bit 0 is the earliest sample of the lowest channel (unchanged for
one lane). The lane selector is shallow: lane `j` reads one of `16>>j` inputs.
`CMD_GET_METADATA` bytes 10 and 11 are now `BF 05`: feature bit 7 (0x80) is
multi-channel narrow and the image generation is 5. Bit 6 (0x40) stays
reserved for the host's chained-delta readback flag and is clear on this image.
The new testbench `hdl/tb/tb_narrow_width.vhd` covers 1, 2, 4 and 8 lanes,
aligned and unaligned groups, at rates up to 200 MS/s (every tick packed once,
in order, no drops); the full GHDL suite is 78 passed.

A sweep of 14 seeds on this RTL closed timing at 3 (seeds 8, 9 and 4) and every
seed fit. Seed 8 was shipped. The failing seeds missed on the analog packer and
the live FIFO, not on the new lane selector.

Built 2026-11-27 with Quartus Prime Lite 25.1, full mixed-signal profile
(`FAST_SPEED=true`, `FAST_RAW_BUILD=false`). Slow 1200 mV 85 °C setup slack
`sys_clk` +0.152 ns, `fast_clk` +0.189 ns, `sdram_core_clk` +0.312 ns. 7,640 of
8,064 logic elements (95%), 4,593 registers, 111,455 of 387,072 memory bits.
POF SHA-256
`0EF63792F7CA75B3DB178830F0E0955726ABC6F87573502E4264C9F81119168D`
(Programmer checksum `0x01D3A01A`). `compile.ps1` now defaults to seed 8.
Flashed 2026-11-27; the verify-only pass matched.

```powershell
cd hdl\proj
.\compile.ps1          # default seed 8
.\flash_and_verify.ps1 -ExpectedChecksum 0x01D3A01A
```

On the attached board (2026-11-27), packed lane probe through the host driver
(raw block reads, 20 s each, CH0 100 kHz debug square wave): 1 lane at
20.04 MS/s, 2 at 10.02, 4 at 5.01 and 8 at 2.505 MS/s. Each ran at 1.25 M
words/s steady with 0 gaps, 0 overruns and the dropped counter at 0, and about
4.0 million CH0 half-periods each with 0 outside tolerance (the CH0 lane is
intact and in order across every window join). Backend soak over HTTP (the real
backend): `narrow_2`, `narrow_4` and `narrow_8` for 300 s each passed with 0
dropped and 0 gaps (observed 0.993, 0.993, 0.992). Board gate:
`live_rle_cut_short_probe` 12 iterations with 0 differing, `hw_validation
codec` 46/46 three times, full suite 449/449 with 0 skipped (D1-D2 jumper,
`HW_VALIDATION_JUMPER_PRESENT=1`). `flash_and_verify.ps1` now judges steps by exit code:
with output redirected, PowerShell 5.1 turned the cut-short probe's deliberate
overflow stderr line into an error that failed a passing step.

## 2026-11-26 build (seed 6, superseded 2026-11-27)

Block-RAM pass (d83086e, 7e9416c, 3389102) with no host-visible protocol change;
no host or backend code changed. `delta_calc` keeps `prev[]` in a 4 x 12 M9K
(the write is delayed one cycle and the same entry is never read and written
together), and the anchors are no longer registers in `delta_calc` plus a copy
in `analog_packer`: `delta_calc` writes each anchor into a two-bank 8 x 12 M9K
in the packer, the bank toggling per frame (d83086e). `capture_compressor` keeps
its packed deltas in a 5 x 15 M9K; two deltas wait in a 10-bit partial register
and the flush reads 2 cycles per word (7e9416c). One more register follows both
200 MHz RAM outputs (`delta_calc` stage S1b, packer `anc_q2`) (3389102); without
it a 30-seed sweep closed none (`fast_clk` -0.87 ns or worse at every seed). The
`quartus_map` estimate fell from 9,168 to 8,873 LEs (295 fewer) before the
timing fix; the GHDL suite is 77/77. A sweep of seeds 1-40 on this RTL (3389102)
closed timing at 21 of 40 seeds and none fail to fit (the seed-24 RTL, f09e67d:
19 of 55 closed). Best: seed 6 +0.395 ns worst setup, then seed 29 +0.348 and
seed 27 +0.345.

Tried and reverted: "`rsp_buf` built at feed time" (a60838f, reverted by
2200df7). It passed GHDL 77/77, but synthesis showed -122 registers and +83
LUTs, a net +60 LEs; the architecture review's estimate did not hold. Tier 0
experiments on this RTL: physical-synthesis combinational logic OFF closed 5 of
20 seeds (best +0.095 ns) for about 45 LEs, so it stays ON;
`OPTIMIZATION_TECHNIQUE AREA` instead of `SPEED` on `Fast_Logic_Analyzer_SDRAM`
gave fits identical to SPEED on every seed (no effect).

Built 2026-11-26 with Quartus Prime Lite 25.1, full mixed-signal profile
(`FAST_SPEED=true`, `FAST_RAW_BUILD=false`), RTL commit 3389102, image commit
661df24. Slow 1200 mV 85 °C setup slack `sys_clk` +0.631 ns, `fast_clk`
+0.395 ns, `sdram_core_clk` +0.464 ns (worst setup overall +0.395 ns,
`fast_clk`). Worst fast 0 °C hold `sys_clk` +0.091 ns (`fast_clk` +0.104 ns,
`sdram_core_clk` +0.151 ns). All 66 checks pass. 7,676 of 8,064 logic elements
(95%), 4,573 registers, 111,455 of 387,072 memory bits (29%). POF SHA-256
`017AA139D79569A69A5800B17EC636241A8C9DB380168973648BC732F1884333`
(Programmer checksum `0x01D61500`, assembler checksum `0x00508F67`). A clean
build reproduces the sweep POF byte for byte; `compile.ps1` and the QSF default
to seed 6. Metastability (Quartus report_metastability, worst-case silicon, slow
85 °C): design worst-case MTBF about 1,180 s (seed 24 was about 2,810 s, seed 55
about 4,000 s); typical silicon about 10^9 years.

On the attached board (2026-11-26), with the D1-D2 digital jumper and the
MCP4725 DAC (SDA D3, SCL D4, VOUT AIN4) fitted and
`HW_VALIDATION_JUMPER_PRESENT=1`, through hdl/proj/flash_and_verify.ps1
`-ExpectedChecksum 0x01D61500`: all steps passed (cut-short probe, codec suite
46/46 three times in a row, full suite 449/449 with 0 skipped). Other modes: new
126/126, analog 3/3, accel 6/6, soak mode 15/16 at first. The 60 s 3.34 MS/s
live rle soak and every rollover 2**32 wrap check passed; the 50 MS/s rle CH0
check failed (2,289 bad of 1,042,965 runs; also present on seed 24 and seed 55).
That check comes from the long live-mode soaks (6e896b2, 8f4b9c2:
`HW_VALIDATION_SOAK_S`, the rollover soak, `HW_VALIDATION_ROLLOVER_RATE`,
`scripts/backend_live_soak.py`): the host reader requested windows 3.68-3.90 M
samples behind the producer and the writer lapped them while the reply streamed
out (raw transport is clean). That was a host bug, fixed in 38e075c (the reader
skips ahead before the writer can reach it); soak mode is now 16/16 on this
image (0 bad of 1,112,004 runs). The backend
live soak (30 s per mode) had all five Live modes streaming with no stall and no
dropped samples. The MCP4725 six-point tests were all acknowledged within
3.6 mV; the 1 Hz sine ran at 1.0003 Hz, max error 8 mV. The seed sweep results
folder is now keyed on the `compile.ps1` settings too (7748a85).

## 2026-11-26 build (seed 24, superseded 2026-11-26)

Second area pass (2c7daa4, 96c2f30, f09e67d) with no host-visible change; no
host or backend code changed. `OLS_Interface` `block_buf` is 512 x 16 (was
256 x 32) addressed by the byte counter; the pack register, odd-count pad step
and word/byte counters are removed and the wire format is unchanged (2c7daa4,
-108 LEs at synthesis). The SDRAM controller's own 20,000-cycle power-up wait
counter is removed, since `SDRAM_Interface`'s 5 ms reset hold already covers the
SDRAM 100 us power-up wait (96c2f30, -33). The stream remaining-count registers
are sized by the new `Max_Blk_Count` generic (the core passes 16384; 23 -> 15
bits), the response FIFO takes the SDRAM read-data register directly (the
`rdfifo_wdata` copy is removed), and the 200 MHz sample divider reloads from one
pclk register `cfg_rate_reload` (`fast_rate_reload_r` removed) (f09e67d, -58
combined); the ring-end compare was already compiled out earlier. Removing the
pclk single-shot budget was not done: in raw single-shot the 200 MHz producer
keeps writing after its FAST_CLK budget is spent, so the pclk budget is what
truncates to the exact sample count, and removing it would need new gating on
the fast_clk path. The `quartus_map` estimate fell from 9,371 to 9,168 LEs (203
fewer); the GHDL suite is 77/77. A sweep of seeds 1-55 on this RTL (f09e67d)
closed timing at 19 seeds and none fail to fit (the previous RTL, 6eb736c: 21 of
55 closed). Best: seed 24 +0.300 ns worst setup, then seed 3 +0.278 and seed 10
+0.221.

Built 2026-11-26 with Quartus Prime Lite 25.1, full mixed-signal profile
(`FAST_SPEED=true`, `FAST_RAW_BUILD=false`), image commit 3d0c75c. Slow 1200 mV
85 °C setup slack `sys_clk` +0.300 ns, `fast_clk` +0.307 ns, `sdram_core_clk`
+0.313 ns, `SDRAM_CHIP_CLK_OUT` +1.098 ns, `SPI_SCK_EXT` +11.645 ns. Worst
slow-corner hold `fast_clk` +0.285 ns; worst fast 0 °C hold `fast_clk` +0.103 ns.
All 66 checks are positive. 7,772 of 8,064 logic elements (96%), 4,758 registers
(4,738 dedicated logic registers), 111,236 of 387,072 memory bits (29%). POF
SHA-256
`86FD498AD5901AA8D7E99CA169BDFD0C3849ADA95695139376E2B8F54AA08E43`
(Programmer checksum `0x01D933E1`, assembler checksum `0x0052A087`). A clean
local build (`compile.ps1 -Seed 24`) reproduces the sweep POF byte for byte;
`compile.ps1` and the QSF default to seed 24. Metastability (Quartus
report_metastability, worst-case silicon, slow 85 °C): design worst-case MTBF
about 2,810 s (seed 55 was about 4,000 s, seed 7 1,210 s); typical silicon
about 10^9 years.

On the attached board (2026-11-26), with the D1-D2 digital jumper and the
MCP4725 DAC (SDA D3, SCL D4, VOUT AIN4) fitted, through
hdl/proj/flash_and_verify.ps1 `-ExpectedChecksum 0x01D933E1` with
`HW_VALIDATION_JUMPER_PRESENT=1`: all steps passed (cut-short probe, codec suite
46/46 three times in a row, full suite 449/449 with 0 skipped). Other modes: new
126/126, analog 3/3, accel 6/6, soak 4/4. The MCP4725 six-point tests were all
acknowledged and within 6.8 mV; the 1 Hz sine ran at 1.0003 Hz, max error
3.1 mV.

## 2026-11-26 build (seed 55, superseded 2026-11-26)

Area-recovery RTL (c85153a, e60b1de, ea5eb4d, 6eb736c) with no host-visible
change. `ADC_Controller` holds `cmd_channel` bit 4 at 0 (only channels 0-8 are
used; temperature sensor 17 and recalibrate 31 are unreachable), so synthesis
drops the Altera ADC FSM's averaging and recalibration logic. `Bit_Engine` sets
`no_rw_check` on the generator TX RAM (no read-during-write bypass).
`spi_packet_rx` uses one CRC update cone (received CRC low byte folded into the
running CRC; no `crc_rx` register). `rle_compressor` loses `pend_val` (always
equal to `prev`). `Generic_Pattern_Trigger` takes the previous clock/start bits
as one-cycle delays of the selected bits (one 16:1 mux per lane instead of two)
and counts its bit timer down to 1 with reload (no Baud_Div-1 / Baud_Div/2-1
adders or 16-bit compares), timing unchanged; the new testbench
`hdl/tb/tb_pattern_trigger_equiv.vhd` runs the previous implementation beside
the new one over 400 random configurations: 6,512 triggers, 0 mismatches.
`Fast_Logic_Analyzer_SDRAM` loses the dead `FAST_SPEED` pre-trigger BRAM branch;
power-of-two rings wrap the stream address by masking; row-aligned rings drop
the pump's `Max_Samples - waddr` subtractor; only the live producer count and a
filled flag are kept, and Oldest/Newest/Overrun are derived from the held
snapshot (oldest = producer - ring once filled, newest = producer - 1).
`tb_pump_integrity` gained a 1,024-word ring case and a newest check.
`OLS_Interface` compares the `ACK_CAPTURE_DONE` sequence straight from the
received header (no 32-bit `disp_ack_seq` copy) and reads the raw-stream base as
`block_rd_issue_addr / 2` (no separate 22-bit copy); `tb_ols_capture_contract`
now checks stale and current-sequence ACKs. The `quartus_map` estimate fell from
9,836 to 9,371 LEs (465 fewer); the GHDL suite is 77/77. A sweep of seeds 1-55
on this RTL (6eb736c) closed timing at 21 seeds; 34 have negative slack and none
fail to fit (the seed-7 RTL: 3 closed, 22 did not fit). Best: seed 55 +0.335 ns
worst setup, then seed 48 +0.300 and seed 43 +0.274.

Built 2026-11-26 with Quartus Prime Lite 25.1, full mixed-signal profile
(`FAST_SPEED=true`, `FAST_RAW_BUILD=false`). Slow 1200 mV 85 °C setup slack
`sys_clk` +0.549 ns, `fast_clk` +0.335 ns, `sdram_core_clk` +0.428 ns,
`SDRAM_CHIP_CLK_OUT` +1.098 ns, `SPI_SCK_EXT` +11.600 ns. Slow-corner hold
`sys_clk` +0.282 ns, `fast_clk` +0.302 ns, `sdram_core_clk` +0.329 ns,
`SPI_SCK_EXT` +0.394 ns, `SDRAM_CHIP_CLK_OUT` +1.808 ns; fast 0 °C hold
`fast_clk` +0.095 ns, `sys_clk` +0.101 ns, `sdram_core_clk` +0.110 ns,
`SPI_SCK_EXT` +0.166 ns, `SDRAM_CHIP_CLK_OUT` +1.918 ns. All 66 checks are
positive. 7,933 of 8,064 logic elements (98%), 4,887 registers, 504 of 504 LABs
(average 15.74 LEs per LAB, was 15.88), 111,236 of 387,072 memory bits (29%),
78 of 130 pins. POF SHA-256
`AFF621F5EECEE5CC13583BDD57D15EEB460A7B5A1EEC07211211F3A4307ECBAF2`
(Programmer checksum `0x01DC7F73`, assembler checksum `0x0053E503`). A clean
local build (`compile.ps1 -Seed 55`) reproduces the sweep POF byte for byte;
`compile.ps1` and the QSF default to seed 55. Metastability (Quartus
report_metastability, worst-case silicon, slow 85 °C): design worst-case MTBF
about 4,000 s (seed 7 was 1,210 s); typical silicon about 10^9 years.

On the attached board (2026-11-26), with the D1-D2 digital jumper and the
MCP4725 DAC fitted, through hdl/proj/flash_and_verify.ps1
`-ExpectedChecksum 0x01DC7F73` with `HW_VALIDATION_JUMPER_PRESENT=1`: all steps
passed (checksum, codec suite 46/46 three times in a row, full suite 449/449
with 0 skipped; jumper 2 -> 1). Other modes: new 126/126, analog 3/3, accel 6/6,
soak 4/4. The MCP4725 through the backend API: codes 0, 2048, 4095 and 400,
3600, 2048 were all acknowledged, with AIN4 within 9 mV of expected (2048 ->
1.6512 V, 3600 -> 2.9011 V); the 1 Hz 16-step sine passed, actual 1.0003 Hz,
0.2007-3.1078 V, max error 7.6 mV.

## 2026-11-25 build (seed 7, superseded 2026-11-26)

New RTL (ee664b8) with four bug fixes: the FLA's `Index_Hold` input is now
wired in the core (ring-index snapshots no longer tear across clock domains);
`live_fifo_overflow` (fast_clk) uses its synchroniser in both sys_clk
dispatcher branches; the `mso_capture` reset follows the FLA's fast_clk Run
(new `Packed_Run_F` port) instead of the unsynchronised sys_clk `not armed_i`,
which stalled the analog packer and dropped deltas with a hardware trigger; and
`READ_REG REG_FLAGS` returns bit 20 (packed mode). The new testbench
`hdl/tb/tb_top_wiring.vhd` checks these through the top level; the GHDL suite
is 76/76. A sweep of seeds 1-55 on this RTL closed timing at seeds 7, 11 and 1
(+0.114, +0.089, +0.075 ns worst setup); 22 seeds need 505 of the 504 LABs and
do not fit; the rest have negative slack. The old RTL fitted on all 55 and
closed on 2.

Built 2026-11-25 with Quartus Prime Lite 25.1, full mixed-signal profile
(`FAST_SPEED=true`, `FAST_RAW_BUILD=false`). Slow 1200 mV 85 °C setup slack
`sys_clk` +0.526 ns, `fast_clk` +0.204 ns, `sdram_core_clk` +0.114 ns,
`SDRAM_CHIP_CLK_OUT` +1.098 ns, `SPI_SCK_EXT` +11.133 ns. Slow-corner hold
`fast_clk` +0.315 ns, `sdram_core_clk` +0.317 ns, `sys_clk` +0.338 ns,
`SPI_SCK_EXT` +0.394 ns, `SDRAM_CHIP_CLK_OUT` +1.808 ns; fast 0 °C hold
`fast_clk` +0.108 ns, `sdram_core_clk` +0.109 ns, `sys_clk` +0.121 ns,
`SPI_SCK_EXT` +0.166 ns. All 66 checks are positive. 8,013 of 8,064 logic
elements (99%), 5,188 registers, 504 of 504 LABs. POF SHA-256
`8D8A23ADD2A373A87FCBAAEC93479EB34B331C089C59985E3E4C69D21E89FF05`
(Programmer checksum `0x01DDE292`, assembler checksum `0x005888C6`). A clean
local build (`compile.ps1 -Seed 7`) reproduces the sweep POF byte for byte;
`compile.ps1` and the QSF default to seed 7. Metastability (Quartus
report_metastability, worst-case silicon, slow 85 °C): design worst-case MTBF
1,210 s (seed 52 was 608 s); typical silicon about 10^9 years.

On the attached board (2026-11-25/26), with the D1-D2 digital jumper and the
MCP4725 DAC (SDA D3, SCL D4, VOUT AIN4, address 0x60) fitted, through
hdl/proj/flash_and_verify.ps1 `-ExpectedChecksum 0x01DDE292` with
`HW_VALIDATION_JUMPER_PRESENT=1`: all steps passed (checksum, cut-short probe,
codec suite 46/46 three times in a row, full suite 449/449 with 0 skipped;
jumper discovered 2 -> 1). Other modes: new 126/126, analog 3/3, accel 6/6,
soak 4/4. The MCP4725 through the backend API (`/api/mil/mcp4725/test`): codes
0, 2048, 4095 and 400, 3600, 2048 were all acknowledged, with AIN4 within 6 mV
of expected (2048 -> 1.6512 V, 3600 -> 2.9059 V); the 1 Hz 16-step sine
(`/api/mil/mcp4725/waveform`) passed, actual 0.9997 Hz, 0.2007-3.1046 V, max
error 6.8 mV. An unattended run with `HW_VALIDATION_JUMPER_PRESENT` unset does
not look for the jumper, so a fitted adjacent D1-D2 jumper makes Test 15b
(crosstalk) report CH2->CH1 at 100% and fail (430/431 on 2026-11-25); set the
variable to 1 when the jumper is fitted.

## 2026-11-24 build (seed 52, superseded 2026-11-25)

The same RTL as the seed-1 build above (e853e9d: MOSI second stage and the
third live_fifo synchroniser register), built from a clean Quartus database
with a different fitter seed. Seed 1's worst setup slack was +0.047 ns in the
sweep (+0.026 ns when built locally from a stale database). A sweep of seeds
1-55 on this RTL
closed timing only at seeds 1 and 52.

Slow 85 °C setup slack `sys_clk` +0.232 ns, `fast_clk` +0.094 ns,
`sdram_core_clk` +0.098 ns (worst +0.094 ns); all 66 checks pass; 8,003 of
8,064 logic elements. POF SHA-256
`87771D0A1E75ACF22C1802706F7EB84D219ABDBF93DF04FD97FC17E15A02967C`
(Programmer checksum `0x01DE87CA`, assembler checksum `0x0058826E`).
Metastability (Quartus report_metastability, worst-case silicon, slow 85 °C):
design worst-case MTBF 608 s, against 1,930 s on seed 1 and 313 s on seed 42;
typical silicon about 10^9 years on all three. Seed 52 was chosen for timing
margin: a setup miss corrupts data, while the worst MTBF chains are Gray-coded
dcfifo pointers, where a late resolution only delays a full/empty flag by a
cycle.

On the attached board (2026-11-24), through hdl/proj/flash_and_verify.ps1: all
steps passed (the cut-short probe, the codec suite 46/46 three times in a row,
and the hardware validation suite 431/431 with 8 skips for the missing jumper
fixture). Other modes: new 126/126, analog 3/3, accel 6/6, soak 4/4 (60 s live
rle at 3.34 MS/s, lossless); jumper 5 skipped (no jumper fitted). Live rle
sustained 3.335-3.368 MS/s. The live browser hardware e2e (Playwright against
the board) passed 39 with 1 skipped, including all 5 hardware feature tests.
The opt-in `uart` mode cannot pass on this image, which has no UART (the
FT2232H channel is driven as SPI).
