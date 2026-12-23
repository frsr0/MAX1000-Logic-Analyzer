# Hardware Validation

Hardware validation runs against the FPGA image flashed on the MAX1000. These
tests exercise register writes, capture timing, SDRAM readback, SPI transport,
and lossless decompression on the real board.

Scripts named in older sections below (`host/debug/hwt_test_*.py`,
`backend/probes/*.py` and similar one-off probes) were removed on 2026-12-12;
they are in git history at commit `8213838`, for example
`git show 8213838:host/debug/hwt_test_compression_matrix.py`. Only
`host/debug/live_rle_cut_short_probe.py` is still in the tree.

## Current exact-image result — 2026-12-22 (fitter seed 13, generation 14)

Built with Quartus Prime Lite 25.1, full mixed-signal profile, fitter seed `13`,
and flashed 2026-12-22. POF SHA-256
`AD7113429B7DBBBAD1C7B94013C94AB55699106A84BC2C4497DB0B408BC53018`; SOF
SHA-256 `C67E0609974870DF249B9861403BB04D7AE302563FE997DE2128BD02348890CB`;
Programmer checksum `0x01D2C159`. Utilisation is 7,565/8,064 logic elements
(94%). Slow 85 C setup slack is `fast_clk` +0.118 ns, `sdram_core_clk` +0.506 ns,
`sys_clk` +0.632 ns; all 66 timing checks pass (of 15 seeds swept, 13, 11, 4, 9
and 2 closed). A `REG_DIVIDER` write now changes the sample rate of a running capture without a restart or a lost sample; Fast Live uses it to slow down when signals turn too busy.

| Check | Result |
|---|---|
| GHDL | 86 testbenches pass; `tb_live_rate_change` is new |
| `flash_and_verify.ps1` | flash PASS; cut-short probe PASS |
| `python -m app.hw_validation codec` | PASS, three times |
| Full board suite (GP8600 on PMOD 1-2, no jumper, no MAX6675 wired) | 429/429 passed, 13 skipped for bench fixtures that were not fitted |
| Rate change of a running capture | see "Fast Live" below |

## Previous exact-image result — 2026-12-22 (fitter seed 3, generation 13, superseded)

Built with Quartus Prime Lite 25.1, full mixed-signal profile, fitter seed `3`,
and flashed 2026-12-22. POF SHA-256
`80AA0B8BBD6E1B440C56BDD501866B9FBB56543AD1B57619B3D57BDDC8FE6C9D`; SOF
SHA-256 `6D3E53A7898C2A0B0268F135E2269FB8F9854156BF0DC7BD7B2A5BC6128EAC9E`;
Programmer checksum `0x01D38C38`. Utilisation is 7,566/8,064 logic elements
(94%). Slow 85 C setup slack is `sdram_core_clk` +0.257 ns, `fast_clk` +0.350 ns, `sys_clk` +0.605 ns;
all 66 timing checks pass (of 12 seeds swept, 3, 4, 12, 8, 2 and 11 closed). The
board reported `CMD_GET_METADATA` payload `10 10 00 f0 01 d0 0e 03 00 0f bf 0d`.
The plain configuration registers now read back from a block-RAM copy of what was written instead of through the read multiplexer; an out-of-range value reads back as written, not as clamped. No host change was needed.

| Check | Result |
|---|---|
| GHDL | 85 testbenches pass; `tb_spi_rsp_bytes` checks the defaults and read-back of all 17 registers |
| `flash_and_verify.ps1` | flash PASS; cut-short probe PASS |
| `python -m app.hw_validation codec` | PASS, three times |
| Full board suite (GP8600 on PMOD 1-2, no jumper, no MAX6675 wired) | 429/429 passed, 13 skipped for bench fixtures that were not fitted |
| Register read-back | 13 registers written and read back 50 times, no mismatch |
| Live | 1 MHz, and 1.25 MHz with a 4,194,304-sample window: no dropped samples or gaps |
| GP8600 | 5, 6, 10 and 12 V sweeps within limits on AIN3; 0-10 V loops at 2 and 50 Hz, back to zero when stopped |
| Browser hardware suites | In the browser, `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1` and `PLAYWRIGHT_JUMPER_TX_PIN=none` passed 5/5 and `hardware.spec.ts` passed 53/53 (its live tests plus those that use mock fixtures). The launchpad test that failed on generation 12 has since been changed to accept a "No sensor" reading when no MAX6675 is wired. |

## Previous exact-image result — 2026-12-16 (fitter seed 2, generation 12, superseded)

The board ran the finish-edge image (RTL commit 1c4546f), built and flashed
2026-12-16 with Quartus Prime Lite 25.1, full mixed-signal profile, fitter seed
`2`. POF SHA-256
`2F9292372A17602027D4117F6E123BB951656BEA66D64DB24C9BAF4894D8AD14`; SOF
SHA-256 `083CF786EAF7DC43CE1AAD94907F82102C88648E3A4F5F5F19F26799EF3B8345`;
Programmer checksum `0x01D86F32`. Utilisation is 7,692/8,064 logic elements
(95%). Slow 85 C setup slack is `sdram_core_clk` +0.068 ns, `fast_clk`
+0.085 ns, `sys_clk` +0.353 ns; all 66 timing checks pass (of 9 seeds swept, 2,
8 and 7 closed). `CMD_GET_METADATA` byte 11 is `0x0C` (the board reported
payload `10 10 00 f0 01 d0 0e 03 00 0f bf 0c`). Two changes from generation 11:
the finish-at-end-of-pass FIFO clear in `Bit_Engine` now goes through the single
net count update, so a TX write on that exact clock is dropped (as in a Clear)
instead of leaving a stale count with both pointers at 0; and `REG_GEN_DATA`
readback returns bit 5 (Finish). No host or backend change was needed.

| Check | Result |
|---|---|
| GHDL | 85 testbenches pass; new `tb_bit_engine_finish_edge` (a write on the clear cycle, which failed on the generation-11 RTL with `TX_Used` = 3, and a finish with a full 256-byte FIFO); `tb_spi_rsp_bytes` checks the bit-5 readback and generation `0x0C` |
| `flash_and_verify.ps1` (2026-12-16) | flash PASS; cut-short probe PASS |
| `python -m app.hw_validation codec` | 46/46, three times |
| Full board suite (GP8600 on PMOD 1-2, no jumper, no MAX6675 wired) | 429/429 passed, 13 skipped for bench fixtures that were not fitted |
| Browser hardware suites (2026-12-16) | `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1` and `PLAYWRIGHT_JUMPER_TX_PIN=none` 5/5 (the matrix test passed); `hardware.spec.ts` live 35/36. The one failure, "hardware lab launchpad opens apps...", starts the MAX6675 logger and expects channel 1 plotted. With no MAX6675 wired every reading is `bad_frame`, so nothing plots; it had passed earlier the same day only because the graph first drew stale readings from 2026-11-17 still in the log. This is a bench limitation, not an image fault, and it is not counted as a pass. |

## Previous exact-image result — 2026-12-14 (fitter seed 4, generation 11, superseded)

The board runs the finish-pass image (55a0c17), built and flashed 2026-12-14
with Quartus Prime Lite 25.1, full mixed-signal profile, fitter seed `4`. POF
SHA-256 `B503A6974B27DE5B62E3D66D1311815551EC3FA1462A8C6CFBFE4DA1AEEEDC5F`;
Programmer checksum `0x01D76A6F`. Utilisation is 7,690/8,064 logic elements
(95%). Slow 85 C setup slack is `sdram_core_clk` +0.193 ns, `fast_clk`
+0.277 ns, `sys_clk` +0.546 ns; all 66 timing checks pass (of 9 seeds swept, 4,
11, 6 and 8 closed). `CMD_GET_METADATA` byte 11 is `0x0B`.

| Check | Result |
|---|---|
| GP8600 loop start/stop (loaded into configuration RAM first) | 110 starts, stops and restarts at 1-396 Hz, module still working (generation 10 hung it after about 25) |
| `flash_and_verify` cut-short probe | not run: the script was missing from the tree that day; it has since been restored |
| `python -m app.hw_validation codec` | passed three times |
| Full board suite (GP8600 SDA and SCL unplugged) | 429/429 passed, 13 skipped for bench fixtures that were not fitted |
| Browser hardware suites (2026-12-15; GP8600 holding AIN3 at about 2.57 V, no jumper) | `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1` and `PLAYWRIGHT_JUMPER_TX_PIN=none` 5/5 (matrix 48/48 cases, but the two-channel cases read a floating input instead of AIN3: see [current status](current-status.md#known-boundaries)); `hardware.spec.ts` 36/36 live; `feature-tour.spec.ts` 7/7 |

## Previous exact-image result — 2026-11-28 (fitter seed 3, generation 10, superseded)

The board ran the code-review image (8952601), built and flashed 2026-11-28
with Quartus Prime Lite 25.1, full mixed-signal profile, fitter seed `3`. POF
SHA-256 `73D7D1A1D4BDFE3418BEFC7865CF5515F759B2E4BDECF34ED1B0A4C26E9CD7B5`; Programmer checksum `0x01D501DB`. Utilisation is 7,736/8,064 logic
elements (96%). Slow 85 C setup slack is `sys_clk` +0.308 ns, `fast_clk` +0.143 ns, `sdram_core_clk` +0.344 ns; all 66 timing checks pass (of
7 seeds swept, 3 and 8 closed). `CMD_GET_METADATA` ends `BF 0A`.

| Check | Result |
|---|---|
| `flash_and_verify` cut-short probe | pass |
| `python -m app.hw_validation codec` | 46/46, three times |
| Full board suite | 450/450 passed, 0 failed, 4 skipped: Test 12c's mixed-lane identity check on AIN3 and AIN1, which nothing drives on this bench (as on generation 9) |
| Browser | `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1`, `PLAYWRIGHT_JUMPER_TX_PIN=2` and `PLAYWRIGHT_JUMPER_RX_CHANNEL=1` 5/5 (matrix 48/48 cases); `hardware.spec.ts` 35/35 live |

The fixed races (a FIFO count updated twice in one cycle, a sample offered in
the one cycle the compressor cannot take it) cannot be produced on cue on the
bench; the new GHDL benches cover them and fail on the old RTL.

## Previous exact-image result — 2026-11-28 (fitter seed 5, generation 9, superseded)

The board runs the level-trigger image (5298a3e), built and flashed 2026-11-28
with Quartus Prime Lite 25.1, full mixed-signal profile, fitter seed `5`. POF
SHA-256 `D9E8F53AE7ED09FDCB9ABD5B216F02CE9982B6FCC31E09DDFA3D5B2A0F68A54D`; Programmer checksum `0x01D476F2`. Utilisation is 7,668/8,064 logic
elements (95%). Slow 85 C setup slack is `sys_clk` +0.108 ns, `fast_clk`
+0.169 ns and `sdram_core_clk` +0.147 ns; all 66 timing checks pass (of 15 seeds
swept, 5 and 7 closed). `CMD_GET_METADATA` ends `BF 09` (generation 9: the level
trigger compares the coherent fast_clk word in `level_match_cdc`).

| Check | Result |
|---|---|
| `flash_and_verify` cut-short probe | pass |
| `python -m app.hw_validation codec` | 46/46, three times |
| Level / pattern trigger (new Test 14b2) | pass 3/3 standalone on generation 9 (and on generation 8): CH0-high and CH0-low triggers start every capture in that state; a two-channel pattern that exists fires; one that cannot stays idle |
| Full board suite | 453/454 passed, 0 skipped (449 + five new 14b2 checks); the failure is Test 12c's AIN3 mixed-lane agreement: the one failure is Test 12c's AIN3 lane-agreement check, which compares the mixed-mode median of an input against a one-channel capture of it; on this bench nothing drives AIN3 or AIN1, and in the mixed sweep both floating inputs read the same value (1826/1826, 1962/1961 in six reruns) while alone they read about 1343 and 1479, so the check passes only when the baseline drifts close (2 of 5 reruns failed on generation 9, 3 of 5 on the generation 8 image flashed back for comparison; a midscale DAC on AIN4 made no difference). It is a bench-dependent check, not a generation 9 change. After da7a40a (Test 12c judges mixed-lane identity only on inputs a discovered analog jumper drives) the full suite reran at 450/450 passed, 0 failed, 4 skipped: the AIN3 and AIN1 lanes, which float on this bench, are reported as skips with both medians. |
| Browser | `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1`, `PLAYWRIGHT_JUMPER_TX_PIN=2` and `PLAYWRIGHT_JUMPER_RX_CHANNEL=1` 5/5 (matrix 48/48 cases, now including two-channel analog single and Live); `hardware.spec.ts` 35/35 live, 33 passed + 2 skipped mock |

The torn-word case itself cannot be produced on cue on the bench (it needs two
pins to change within a routing-skew window of the sys_clk edge); the GHDL bench
`tb_level_match_cdc` covers it, including a model of the old path that does fire.

## Previous exact-image result — 2026-11-28 (fitter seed 4, generation 8, superseded)

The board runs the two-channel analog image (c6b79ac), built and flashed
2026-11-28 with Quartus Prime Lite 25.1, full mixed-signal profile, fitter seed
`4`. POF SHA-256
`8860B553AACFF6D56F842687E7FAB13F67ED2FD44F8B33748390214F78FAB996`;
Programmer checksum `0x01DA86D2`. Utilisation is 7,769/8,064 logic elements
(96%). Slow 85 C setup slack is `sys_clk` +0.600 ns, `fast_clk` +0.174 ns and
`sdram_core_clk` +0.360 ns (of seeds 8, 9 and 4 only seed 4 closed; seeds 8 and 9
missed on `fast_clk` at -0.165 and -0.561 ns). `CMD_GET_METADATA` ends `BF 08`
(generation 8: `REG_FLAGS` bit 7 Packed_Pair, deltas wrap modulo 4096, block width
0..12).

| Check | Result |
|---|---|
| `flash_and_verify` cut-short probe | pass |
| `python -m app.hw_validation codec` | 46/46, three times |
| Packed step probe, four-channel, full-scale D0 square wave into AIN6 | after the fix: high level 4094.9 (sd 0.64) against 4065 (sd 321) before; edges settle within one sample; half periods 79..80 samples (mean 79.36 = 320.0 us, matching 248,020 S/s). Before the fix the signal read 3071 (4095 - 1024) for up to three samples after each falling edge and half periods were 80, 80, 80, 80, 80, 76 |
| Two-channel analog, AIN6 square wave at 496.04 kS/s | half periods 158..159 samples (mean 158.75 = 320.0 us); edges clean within one 2 us sample |
| Backend soak over HTTP, `analog_pair_continuous` 496,040 Hz per channel and `analog_all_continuous` 248,020 Hz per lane, 300 s each | PASS, 0 gaps, 0 dropped, observed 1.000 |
| Backend soak over HTTP, all nine Live modes, 30 s | all PASS, observed 1.000, 0 gaps |
| Full board suite | 449/449 passed, 0 skipped |
| Browser `hardware.spec.ts` | 35/35 |
| Browser `hardware-features.spec.ts` (`PLAYWRIGHT_HARDWARE_MATRIX=1`, `PLAYWRIGHT_JUMPER_TX_PIN=2`, `PLAYWRIGHT_JUMPER_RX_CHANNEL=1`) | 5/5 |

Analog accuracy (`backend/probes/probe_adc_fast_quality.py` (removed 2026-12-12, in git history), commit 519f03f; bench:
MCP4725 DAC on SDA D3 / SCL D4 driving AIN4, D0 -> AIN6 jumper): one-channel AIN4
reads the same at 992 kS/s and at 99.2 kS/s (means within 1.2 codes at DAC codes
200..3900); a DAC 0.16 -> 3.14 V step rises 10-90% in 5.0 us, which is the
MCP4725's own slew; a D0 edge into AIN6 settles within one sample (1 us) at
992 kS/s, high 4094.2 / low 3.6 codes. Limitation: in any multi-channel sweep
(four-channel or pair) AIN4 reads about 10 codes (8 mV, about 0.25% of full scale)
lower while AIN6 is high: analog coupling between inputs, not a data error; the
four-channel AIN4 reading is 1..11 codes below the one-channel reading. Analog
input bandwidth beyond these steps is not characterised.

Live with the app open: with the web app open on a Live session, the backend Live
soaks lost samples (digital rolling 84-95% observed, several gaps), not for lack
of CPU: the page refetched the status, the whole session list and the session JSON for every Live chunk (about 50 requests a second), and that work delayed the host-paced USB reader enough for the SDRAM ring to overrun. Fixed in b7e5a8b: those refreshes are throttled to once a second (leading + trailing) and `/api/status` counts sessions without sorting them; with the page open all nine Live modes kept 100% (30 s each; rolling, digital_narrow and analog_pair_continuous 180 s each). To check it, run `scripts/backend_live_soak.py` while the
app is open in a browser on the same PC.

Software gates: GHDL 79 passed (new `tb_analog_wrap`: 256 samples with a
full-scale square, a wrapping +1500 ramp and random codes round-trip exactly at
widths 3..12; `tb_analog_packer` is now 12-bit; `tb_spi_rsp_bytes` expects
`BF 08`), backend 977 passed (100% coverage), host 1,639 passed (100%), frontend
542 unit tests, soak script tests 50.

## Previous exact-image result — 2026-11-27 (fitter seed 8, generation 7, superseded 2026-11-28)

The board runs the 992 kS/s analog image (1713559), built and flashed
2026-11-27 with Quartus Prime Lite 25.1, full mixed-signal profile, fitter seed
`8`. POF SHA-256
`DF798F3B98BD0E5CDC96111042C97D4EDF982F5CB21C1B515484E1C4CCBAB1F1`;
Programmer checksum `0x01D7AB13`. Utilisation is 7,699/8,064 logic elements
(95%). Slow 85 C setup slack is `sys_clk` +0.418 ns, `fast_clk` +0.350 ns and
`sdram_core_clk` +0.148 ns. `CMD_GET_METADATA` ends `BF 07` (generation 7: ADC
at 992,080 conversions/s, `REG_FLAGS` bits 31:24 analog frame decimation).
D1-D2 jumper bench.

| Check | Result |
|---|---|
| Ring-producer rate probe, one channel, 5 s | 992,183 frames/s (the 5 s status-read timing has about +-200 ppm jitter; the clock-derived 992,080 is used); keep 1/2 496,038; keep 1/10 99,207 |
| Ring-producer rate probe, mixed, 5 s | 496,030 frames/s (1,488,090 words/s); keep 1/2 248,015 |
| Ring-producer rate probe, packed four-channel | 631 k words/s, four lanes balanced |
| ADC codes on a still input | steady, about 1 LSB standard deviation |
| Backend soak over HTTP, `analog_continuous` 992,080 Hz, `mixed_continuous` 248,020 Hz, `analog_all_continuous` 248,020 Hz per lane, 300 s each | PASS, 0 gaps, 0 dropped, observed 1.000 |
| Backend soak over HTTP, all eight Live modes, 60 s | all PASS, observed 1.000, 0 gaps, 0 dropped; a soak session was recorded at sample_rate 992080 |
| `HW_VALIDATION_JUMPER_PRESENT=1 python -m app.hw_validation --allow-skips` | 449/449, 0 skipped |
| `python -m app.hw_validation codec` | 46/46, three times |
| Browser `hardware-features.spec.ts` (`PLAYWRIGHT_HARDWARE_MATRIX=1`, `PLAYWRIGHT_JUMPER_TX_PIN=2`, `PLAYWRIGHT_JUMPER_RX_CHANNEL=1`) | 5/5 |
| Browser `hardware.spec.ts` | 35/35 |

Software gates: backend 964 passed (100% coverage), host 1,630 passed (100%,
unchanged), frontend 539 unit tests (100%), soak script tests 49, source hygiene
0 problems, GHDL 78 passed.

## Previous exact-image result — 2026-11-27 (fitter seed 4, generation 6, superseded)

The board runs the packed-analog-only image (12bcf89), built and flashed
2026-11-27 with Quartus Prime Lite 25.1, full mixed-signal profile, fitter seed
`4`. POF SHA-256
`9386EEC263A706EEF538A6619067898452781B3456409D52A81C1F2770267111`;
Programmer checksum `0x01D469FE`. Utilisation is 7,629/8,064 logic elements
(95%). Slow 85 C setup slack is `sys_clk` +0.159 ns, `fast_clk` +0.098 ns and
`sdram_core_clk` +0.307 ns. `CMD_GET_METADATA` ends `BF 06` (generation 6;
`REG_FLAGS` bit 23 packed analog only). D1-D2 jumper bench.

| Check | Result |
|---|---|
| Packed stream probe, host driver direct (`PackedAnalogStream`), 20 s | 60,925 words/s, 0 gaps, 0 overruns, dropped counter 0, no decoder resyncs, each lane 24,852 samples/s |
| Backend soak over HTTP, `analog_all_continuous`, 300 s | PASS, 0 dropped, 0 gaps, observed 1.000 |
| Backend soak over HTTP, all modes, 60 s | rolling, digital_narrow, narrow_2, narrow_4, narrow_8, analog_continuous, analog_all_continuous, mixed_continuous all PASS, observed 1.000, 0 gaps, 0 dropped |
| `HW_VALIDATION_JUMPER_PRESENT=1 python -m app.hw_validation --allow-skips` | 449/449, 0 skipped |
| `python -m app.hw_validation codec` | 46/46, three times |
| Browser `hardware-features.spec.ts` (`PLAYWRIGHT_HARDWARE_MATRIX=1`, `PLAYWRIGHT_JUMPER_TX_PIN=2`, `PLAYWRIGHT_JUMPER_RX_CHANNEL=1`) | 5/5 (42 captures) |
| Browser `hardware.spec.ts` | 35/35 |
| GHDL regression | 78 passed |

Before this image the packed stream carried digital RLE packets at 1,626,627
words/s on idle pins (96% of the packed ring), more than the FTDI link carries
(about 1.41 M words/s), so four-channel analog Live could only repeat short
captures.

## Exact-image result — 2026-11-27 (fitter seed 8, generation 5, superseded 2026-11-27)

The board runs the multi-channel narrow image (32ddf7f), built 2026-11-27 with
Quartus Prime Lite 25.1, full mixed-signal profile, fitter seed `8`. POF
SHA-256 `0EF63792F7CA75B3DB178830F0E0955726ABC6F87573502E4264C9F81119168D`;
Programmer checksum `0x01D3A01A`. Utilisation is 7,640/8,064 logic elements
(95%), 4,593 registers. Slow 85 C setup slack is `sys_clk` +0.152 ns, `fast_clk`
+0.189 ns and `sdram_core_clk` +0.312 ns. Flashed 2026-11-27; the verify-only
pass matched. `CMD_GET_METADATA` ends `BF 05` (feature bit 7: multi-channel
narrow).

| Check | Result |
|---|---|
| Packed lane probe, host driver direct, raw block reads, 20 s each, CH0 100 kHz square wave | 1 lane 20.04 MS/s, 2 lanes 10.02, 4 lanes 5.01, 8 lanes 2.505 MS/s; each 1.25 M words/s steady, 0 gaps, 0 overruns, dropped counter 0, about 4.0 million CH0 half-periods each with 0 outside tolerance |
| Backend soak, `narrow_2`, `narrow_4`, `narrow_8`, 300 s each | PASS, 0 dropped, 0 gaps, observed 0.993 / 0.993 / 0.992 |
| Backend soak, all modes, 60 s | rolling 0.992, digital_narrow 0.995, narrow_2 0.993, narrow_4 0.995, narrow_8 0.996, analog_continuous 0.998, mixed_continuous 0.998 (all 0 gaps, 0 dropped); analog_all_continuous 0.013 (gapped by design) |
| Backend soak, all modes, 60 s, coverage from the ring cursor (ff5fcf7) | every streamed mode 1.000 (rolling, digital_narrow, narrow_2, narrow_4, narrow_8, analog_continuous, mixed_continuous), 0 gaps, 0 dropped; analog_all_continuous 0.014 (gapped by design) |
| FPGA producer index against host time, 60 s at period 160 | 1,252,494 words/s against 1,252,500 expected (sample clock within 5 ppm of 200.4 MHz) |
| `live_rle_cut_short_probe` | 12 iterations, 0 differ |
| `python -m app.hw_validation codec` | 46/46, three times |
| GHDL regression | 78 passed |

The CH0 half-period check shows the CH0 lane is intact and in order across every
window join. The full connected-board suite (`HW_VALIDATION_JUMPER_PRESENT=1`,
D1-D2 jumper fitted) passed 449/449 with 0 skipped on this image.

## Exact-image result — 2026-11-26 (fitter seed 6, superseded 2026-11-27)

The board runs the current checked-in RTL (the block-RAM pass commits d83086e,
7e9416c and 3389102; no host-visible protocol change) built on 2026-11-26 with
Quartus Prime Lite 25.1, full mixed-signal profile (`FAST_SPEED=true`,
`FAST_RAW_BUILD=false`), fitter seed `6`, image commit 661df24.
POF SHA-256 `017AA139D79569A69A5800B17EC636241A8C9DB380168973648BC732F1884333`;
Programmer checksum `0x01D61500`, assembler checksum `0x00508F67`. Utilisation is
**7,676/8,064** logic elements (95%), 4,573 registers. All 66
setup, hold, recovery, removal, and minimum pulse-width checks pass on the slow
1200 mV 85 C model; worst setup slack is `fast_clk` **+0.395 ns**,
`sdram_core_clk` **+0.464 ns**, and `sys_clk` **+0.631 ns**; fast 0 C worst hold
slack is `sys_clk` +0.091 ns (`fast_clk` +0.104 ns, `sdram_core_clk` +0.151 ns).
Design worst-case MTBF is about 1,180 s. A clean build reproduces the sweep POF
byte for byte.

Bench: the D1-D2 digital jumper and the MCP4725 DAC (SDA D3, SCL D4, VOUT AIN4) were fitted. Set
`HW_VALIDATION_JUMPER_PRESENT=1` when the jumper is fitted (see the 2026-11-25
result below for what happens without it).

| Suite | Result | Scope |
|---|---:|---|
| `hdl/proj/flash_and_verify.ps1 -ExpectedChecksum 0x01D61500` | **all steps passed** | Flash, checksum check, cut-short probe, codec suite three times, full suite; jumper 2 -> 1 |
| `python -m app.hw_validation` (run from `host/`) | **449/449 passed, 0 skipped** | Full connected-board suite with `HW_VALIDATION_JUMPER_PRESENT=1` |
| `python -m app.hw_validation codec` | **46/46**, three consecutive runs | Codec suite |
| `python -m app.hw_validation new` / `analog` / `accel` | **126/126** / **3/3** / **6/6** | |
| `python -m app.hw_validation soak` | **16/16** | The 60 s 3.34 MS/s live rle soak and every rollover 2**32 wrap check pass, including the 50 MS/s CH0 check (0 bad of 1,112,004 runs) since the rle lap fix (see "Soak modes" below) |
| `scripts/backend_live_soak.py` (30 s per mode) | **passed** | All five Live modes streaming, no stall, no dropped samples |
| MCP4725 via backend API | six-point tests all acknowledged | AIN4 within 3.6 mV of expected |
| MCP4725 waveform | **passed** | 1 Hz sine: actual 1.0003 Hz, max error 8 mV |
| `bash hdl/tb/run_all_tbs.sh` | **77/77** | Every HDL bench |

## Earlier exact-image result — 2026-11-26 (fitter seed 24, superseded 2026-11-26)

The previous image was built from RTL f09e67d (the second area pass: 2c7daa4,
96c2f30, f09e67d; no host-visible change) with fitter seed `24`, image commit
3d0c75c: POF SHA-256
`86FD498AD5901AA8D7E99CA169BDFD0C3849ADA95695139376E2B8F54AA08E43`, Programmer
checksum `0x01D933E1`, assembler checksum `0x0052A087`. Utilisation was
**7,772/8,064** logic elements (96%), 4,758 registers. All 66 timing checks
passed; setup slack `fast_clk` +0.307 ns, `sdram_core_clk` +0.313 ns, `sys_clk`
+0.300 ns; slow-corner hold worst `fast_clk` +0.285 ns (fast 0 C worst hold
`fast_clk` +0.103 ns); MTBF about 2,810 s. A clean local build
(`compile.ps1 -Seed 24`) reproduced the sweep POF byte for byte. On the board
(jumper and MCP4725 fitted, `HW_VALIDATION_JUMPER_PRESENT=1`)
`flash_and_verify.ps1 -ExpectedChecksum 0x01D933E1` passed every step: cut-short
probe, codec 46/46 three times, full suite 449/449 with 0 skipped, new 126/126,
analog 3/3, accel 6/6, soak 4/4; the MCP4725 six-point tests were all
acknowledged within 6.8 mV, and the 1 Hz sine had actual 1.0003 Hz, max error
3.1 mV.

## Earlier exact-image result — 2026-11-26 (fitter seed 55, superseded 2026-11-26)

The previous image was built from RTL 6eb736c (the first area-recovery pass)
with fitter seed `55`: POF SHA-256
`AFF621F5EECEE5CC13583BDD57D15EEB460A7B5A1EEC07211211F3A4307ECBAF2`, Programmer
checksum `0x01DC7F73`, assembler checksum `0x0053E503`. Utilisation was
**7,933/8,064** logic elements (98%), 4,887 registers, 504/504 LABs. All 66
timing checks passed; setup slack `fast_clk` +0.335 ns, `sdram_core_clk`
+0.428 ns, `sys_clk` +0.549 ns; slow-corner hold at least +0.282 ns; MTBF about
4,000 s. On the board (jumper and MCP4725 fitted,
`HW_VALIDATION_JUMPER_PRESENT=1`) `flash_and_verify.ps1 -ExpectedChecksum
0x01DC7F73` passed every step: codec 46/46 three times, full suite 449/449 with
0 skipped, new 126/126, analog 3/3, accel 6/6, soak 4/4; the MCP4725 codes 0,
2048, 4095 and 400, 3600, 2048 were acknowledged with AIN4 within 9 mV, and the
1 Hz 16-step sine had actual 1.0003 Hz, max error 7.6 mV.

## Earlier exact-image result — 2026-11-25 (fitter seed 7, superseded 2026-11-26)

The board ran the checked-in RTL (with the ee664b8 fixes) built on
2026-11-25 with Quartus Prime Lite 25.1, full mixed-signal profile
(`FAST_SPEED=true`, `FAST_RAW_BUILD=false`), fitter seed `7`.
POF SHA-256 `8D8A23ADD2A373A87FCBAAEC93479EB34B331C089C59985E3E4C69D21E89FF05`;
Programmer checksum `0x01DDE292`, assembler checksum `0x005888C6`. Utilisation is
**8,013/8,064** logic elements (99%), 5,188 registers, 504/504 LABs. All 66
setup, hold, recovery, removal, and minimum pulse-width checks pass on the slow
1200 mV 85 C model; worst setup slack is `fast_clk` **+0.204 ns**,
`sdram_core_clk` **+0.114 ns**, and `sys_clk` **+0.526 ns**; slow-corner hold
slack is at least +0.315 ns. Design worst-case MTBF is 1,210 s. A clean local
build (`compile.ps1 -Seed 7`) reproduces the sweep POF byte for byte.

Bench: the D1-D2 digital jumper and the MCP4725 DAC (SDA D3, SCL D4, VOUT AIN4,
address 0x60) were fitted. Set `HW_VALIDATION_JUMPER_PRESENT=1` when the jumper is
fitted: an unattended run with the variable unset does not look for the jumper,
so a fitted adjacent D1-D2 jumper makes Test 15b (crosstalk) report CH2->CH1 at
100% and fail (430/431 observed 2026-11-25; 449/449 with the variable).

| Suite | Result | Scope |
|---|---:|---|
| `hdl/proj/flash_and_verify.ps1 -ExpectedChecksum 0x01DDE292` | **all steps passed** | Flash, checksum check, cut-short probe, codec suite three times, full suite; jumper discovered 2 -> 1 |
| `python -m app.hw_validation` (run from `host/`) | **449/449 passed, 0 skipped** | Full connected-board suite with `HW_VALIDATION_JUMPER_PRESENT=1` |
| `python -m app.hw_validation codec` | **46/46**, three consecutive runs | Codec suite |
| `python -m app.hw_validation new` / `analog` / `accel` / `soak` | **126/126** / **3/3** / **6/6** / **4/4** | |
| MCP4725 via backend API (`/api/mil/mcp4725/test`) | codes 0, 2048, 4095 and 400, 3600, 2048 all acknowledged | AIN4 within 6 mV of expected (2048 -> 1.6512 V, 3600 -> 2.9059 V) |
| MCP4725 waveform (`/api/mil/mcp4725/waveform`) | **passed** | 1 Hz 16-step sine: actual 0.9997 Hz, 0.2007-3.1046 V, max error 6.8 mV |
| `bash hdl/tb/run_all_tbs.sh` | **76/76** | Every HDL bench, including the new `tb_top_wiring` |

## Earlier exact-image result — 2026-11-24 (fitter seed 52, superseded)

The board ran the 2026-11-24 RTL (before the ee664b8 fixes) built with Quartus Prime Lite 25.1,
fitter seed `52` from a clean database (same RTL as the 2026-11-23 seed-1 image).
POF SHA-256 `87771D0A1E75ACF22C1802706F7EB84D219ABDBF93DF04FD97FC17E15A02967C`;
Programmer checksum `0x01DE87CA`. Utilisation is **8,003/8,064** logic elements (99%),
504/504 LABs. All 66
setup, hold, recovery, removal, and minimum pulse-width checks pass on the slow
1200 mV 85 C model; worst setup slack is `fast_clk` **+0.094 ns**,
`sdram_core_clk` **+0.098 ns**, and `sys_clk` **+0.232 ns**. Hold slack was not
re-recorded for this seed.

| Suite | Result | Scope |
|---|---:|---|
| `python -m app.hw_validation` (run from `host/`) | **431/431 passed, 8 skipped** | Full connected-board suite, including the cut-short stream check (Test 40). The 8 skips need the digital/analogue jumper fixture, which this bench does not have |
| `python -m app.hw_validation codec` | **46/46**, three consecutive runs | Codec suite |
| `hdl/proj/flash_and_verify.ps1` | **all steps passed** | Flash, checksum check, cut-short probe, codec suite three times, full suite |
| `python -m app.hw_validation new` / `analog` / `accel` / `soak` | **126/126** / **3/3** / **6/6** / **4/4** | Soak is 60 s of live rle at 3.34 MS/s, lossless; `jumper` (5 checks) is skipped with no jumper fitted |
| Live browser hardware e2e (Playwright against the board) | **39 passed, 1 skipped** | Includes all 5 hardware feature tests; the capture matrix covers every advertised mode/rate |
| `host/debug/live_rle_cut_short_probe.py --mode both` | **12/12** byte-identical | Cut-short held-CS streams followed by a block read at offset 0; see [ADR 003](../adr/003-cut-short-stream-contract.md) |
| `bash hdl/tb/run_all_tbs.sh` | **75/75** | Every HDL bench, zero XFAIL/XPASS/exclusions |

## Earlier exact-image result — 2026-11-23 (fitter seed 1, superseded)

The 2026-11-23 seed-1 image (same RTL, POF SHA-256
`4A0D8E38DDFA1B9BC05A0441A3CF2FF995BFBE299992CA1F48B9C0F097B4CA3A`, checksum
`0x01DD7F0F`, 8,035/8,064 LEs, worst setup +0.047 ns in the sweep) is superseded
by the later images. It passed the connected-board suite 431/431 (8
skipped) and the codec suite 46/46 three times.

## Earlier exact-image result — 2026-11-23 (fitter seed 42, superseded)

The earlier 2026-11-23 seed-42 image (POF SHA-256
`D9FE64C7E323B88C2B364B58C8BFA06FEA108D1C1FB439D43E63B083FE664329`, checksum
`0x01DF83A3`, 8,026/8,064 LEs) is superseded by the seed-1 and seed-52 images above. It passed
the connected-board suite 427/427 (8 skipped) and the codec suite 42/42.

## Historical exact-image result — 2026-10-13 (fitter seed 1)

The board ran the checked-in RTL built with Quartus Prime Lite 25.1, fitter
seed `1` (the selected closing seed), programmed into configuration flash on
2026-10-13. This image is superseded by the 2026-11-23 seed-1 image above. Post-fit timing gate **66/66**; slow-85C
setup slack is `fast_clk` **+0.024 ns**, `sys_clk` **+0.194 ns**, and
`sdram_core_clk` **+0.226 ns**; all setup, hold, recovery, removal, and
minimum pulse-width checks are positive (TNS 0.000). The fit uses
**8,027/8,064** logic elements, 5,048 registers, and 54,404 memory bits. The
assembler reports SOF checksum `0x0057C698`; POF SHA-256
`373C6C40CAEF54095B106142A4263C803AD3ABC0FC56B2F19AAA556B77A5D86E`; Programmer
checksum `0x01DDD65A`.

| Suite | Result | Scope |
|---|---:|---|
| `backend/hw_smoke_test.py` | **10/10** | Discovery, metadata, SDRAM capture, sanity, UART/RS-485/SPI/SWD exact loopback decode |
| `host/app/hw_validation.py` full suite (pre-fix) | **400/427 passed, 27 failed, 1 skipped** | Cold reflash followed by the complete suite on the 2026-10-13 bench (16→15 fly-wire, no analogue jumpers); 6 of the 27 (LIS3DH direct reads + UART RX oracle) were the aux-route state leak fixed on 2026-10-13 — see the attribution bullets |
| `host/app/hw_validation.py` full suite (post-fix) | **406/427 passed, 21 failed, 1 skipped** | Warm re-run of the complete suite after the driver fix (`14fe006`) + routing-restore teardown (`cdcb1f6`); the 6 RX-leak failures are gone, the residual 21 are the same bench fixtures reproduced on the fresh 09-28 image. Reproduced run-to-run (14:04–14:15 on 2026-10-13) — same 21, same TEST SET; the teardown perturbs nothing |
| `host/app/hw_validation.py` full suite (2026-10-14, test12g teardown fix) | **415/421 passed, 6 failed, 1 skipped** | Same seed-1 image (clean rebuild reproduces SOF checksum `0x0057C698`, so no reflash) and same bench; the test12g skip path now disables the analog-fast mode its discovery leaves armed. All rolling-gen and `trig_fall` failures are gone; only the 6 SPI/I2C fly-wire fixture failures remain. The as-committed suite immediately before the fix scored 405/427 (an extra `trig_fall` CH6 failure in the same leak class). Smoke 10/10 |
| Fresh-boot `host/app/hw_validation.py accel` | **6/6** on seed-1, 09-28 and 08-27 images | LIS3DH I2C @50k/@100k WHO_AM_I, CTRL_REG1, SPI mode-3, attach-capture I2C/SPI |
| Fresh-boot `host/app/hw_validation.py jumper` | **8/12** (SPI/I2C matrix fail) | Identical on the seed-1 and 09-28 images; UART/live/ring all pass |

**Attribution of the pre-fix 27 full-suite failures.** The identical full suite run
against the byte-matched 09-28 seed-7 image (a rebuild of the checked-out
`bf1ade3` tree, POF checksum `0x01DE1DE1`) reproduces the same **400/427** on
this bench — same failure set, run-to-run-only variation in the crosstalk
percentages. None of the 27 failures is therefore attributable to the reviewed
RTL bug fixes (`3f64bc0`, `759adc4`), the shared CRC-16 cone (`173e0a5`), or
the seed change; the reference-era 436/436 was achieved on a different bench
(layout 22→CH13 with analogue jumpers installed). Six of the 27 were a
host-side generator routing leak (below); after the fix the post-fix suite is
**406/427**. The residual 21 + 1 skip were then thought to be bench
fixtures, but 15 of them were a second host-side leak, fixed on 2026-10-14
(**415/421**):

- **15 rolling-gen/`trig_fall` failures** — rolling-gen mirrors on CH1/2/4/5
  (50–68% partial match, below the 95% coherent-mirror gate), `trig_fall`
  clean checks, and rolling-gen UART decode. Originally attributed to floating
  adjacent wires; root-caused on 2026-10-14 as a **host-side state leak, not
  bench crosstalk or an RTL defect**. test12g's analogue jumper discovery
  drives `_capture_physical_analog_activity`, which arms analog-fast mode
  (`analog_mode=24`); when no pair is found the test returned before its
  `set_analog_enable(False)` teardown, and the mode survives `dev.reset()`.
  Every later digital capture then carried ADC frame bits, seen as activity
  on CH1–CH10 and as a garbage UART decode on CH3 (3,598 vs 450 transitions).
  Evidence: in isolation the rolling-gen test decodes `HelloHello…` and
  `trig_fall` is clean 5/5; running each test between test8 and test13 ahead
  of rolling-gen isolates test12g as the only one that breaks it; a single
  `set_analog_enable(False)` restores a clean pass. Fix: the skip path now
  runs inside the same `try/finally` teardown (unit test
  `test_analog_jumper_skip_still_disables_discovery_analog_mode`). Post-fix
  the coherent-mirror checks are only emitted for the genuine CH3→CH5 mirror
  (100% match), so the suite total drops from 427 to 421.
- **6 physical-jumper SPI/I2C fixture failures** — I2C loopback + matrix
  decode nothing; SPI loopback + matrix decode only a 1-byte `af` fraction —
  fail identically on a fresh 09-28 image. I2C over the fly-wire lacks the
  required pull-up on the open-drain SDA (raw capture shows SDA held low on
  the wire while the generator's own dialogue `a62d08` decodes perfectly).
- **2 Bit_Engine RX FIFO oracle failures** (test8 ×2) — root-caused to the
  same aux-route leak (see below) and now fixed. The oracle drains the
  Bit_Engine RX FIFO, whose input mux a stale `REG_GEN_AUX_PINS` route had
  redirected to an idle external pin (all-`0xFF`). A controlled probe maps the
  outcome 1:1 to the register: `0x35=0` → PASS with real sampled bytes
  (`2155165b…`), armed (`0x300000`/`0x300003`) → FAIL all-`0xFF`. The test's
  own design comment marks the raw decode informational for UART; the exact
  oracle gate is now inherited-state independent.
- **4 LIS3DH direct-read failures** (test36: I2C @50k/@100k, CTRL_REG1, SPI) —
  root-caused and fixed on 2026-10-13 as a **host-side state leak, not an RTL
  defect**. The jumper SPI/I2C generator matrix latches the `REG_GEN_AUX_PINS`
  MISO route (bit 21 → pool pin 16) and never disarms it; the Bit_Engine RX
  input mux then samples that idle external pin instead of `SEN_SDI`, so every
  sensor direct-read burst fills the RX FIFO with all-`0xFF` (decode reports
  "no response/NACK") even though the attach-mirror capture proves both
  directions toggle on the wire. The attach-capture checks were therefore
  unaffected in every failing run (`320f3333` still decoded). Two-layer fix:
  `ols_spi_device._gen_run_and_rx` clears `REG_GEN_AUX_PINS` on every full
  burst setup (`14fe006`), and `hw_validation._restore_pin_map` clears the
  aux route along with recovering the identity pin map (`cdcb1f6`), so the
  UART RX oracle is also entry-state independent. Post-fix, with the leaked
  register manually re-armed (`0x35=0x300000`): the full-suite re-run scores
  **406/427** (all 4 direct reads + both RX oracles pass), a direct `accel`
  run goes **2/6 → 6/6**, a burst-level FIFO drain shows the real dialogue
  bytes (tail `…0x33`) instead of all-`0xFF`, and a targeted run of
  `test_gen_uart` + `test_accelerometer_whoami` from the armed state passes
  (with `0x35` disarmed to `0x0` as a side effect).
- **1 skip** — `test12g` analogue jumpers (not installed on this bench).

## Historical exact-image result — 2026-09-09 (seed 10 reference)

That image was built with Quartus Prime Lite 25.1, fitter seed 10, and
programmed into configuration flash. The assembler reported SOF checksum
`0x0050492F` (SOF SHA-256
`2028A05F689EA966B359359D8F0F4000A19298B8CEE98AF6A76A52003108C7D1`).
Slow-85C setup slack was `fast_clk +0.253 ns`, `sdram_core_clk +0.178 ns`, and
`sys_clk +0.278 ns`. That run's bench used a different physical layout
(digital pool pin 22 → capture channel 13) with both analogue jumpers
installed, which the 2026-10-13 bench does not.

| Suite | Result | Scope |
|---|---:|---|
| `backend/hw_smoke_test.py` | **10/10** | Discovery, metadata, SDRAM capture, sanity, UART/RS-485/SPI/SWD exact loopback decode |
| Cold-power-cycle `python host/app/hw_validation.py` | **436/436**, 0 failed, 0 skipped | Unplug/replug boot followed by the full suite, including active five-rate bit-exact codecs, 75-case crosstalk sweep, LIS3DH, physical-jumper generic trigger and exact protocols, analogue/MSO, lifecycle, concurrent readout, live codec ceilings, and both strict 60-second stress runs |
| Two-run repeat validation | **842/842**, 0 failed, 0 skipped | Two consecutive full runs, 57 artifacts each, from 17:45:56–18:04:26 on 2026-09-09 |
| Browser hardware suites | **5/5** feature tests and **34/34** hardware-aligned UI tests | Includes all 37 advertised acquisition mode/rate combinations against the attached board |
| `bash hdl/tb/run_all_tbs.sh` | **57/57** (2026-09-09; the current gate is 77/77) | Every HDL bench, zero XFAIL/XPASS/exclusions |

The browser suites and all 37 hardware-matrix acquisitions were rerun on
2026-09-16 after strengthening the screenshot contract. Each live gallery
image now proves the named session is active and its waveform payload has
loaded. The 1440×1400 captures were visually checked for distinct UART, MIL,
LIS3DH, analog-fast, maximum-analog, and mixed traces; the current files and
manifest are indexed in [Hardware Screenshot Matrix](hardware-screenshot-matrix.md).
The 26 ordinary digital and mixed cases also start a 1 MHz alternating UART
pattern on pool pin 22 and require transitions on CH13 in the stored waveform;
the observed range was 40–875 transitions. Packed-live capture is checked as
its own one-channel hardware path, but cannot use that same FPGA Bit Engine as
an independent electrical source because arming the packed ring clears it.

The board was physically unplugged and replugged on 2026-09-09, then discovered
from a fresh USB connection without reprogramming. The complete validation ran
from 18:20:44 to 18:29:38 and passed 436/436 checks. It rediscovered digital
pin 22 -> CH13 and both analogue jumpers, completed both 60-second stress halves
without exceptions, observed 60,795 driven-CH0 transitions, and passed the final
concurrent capture/readout test. The local evidence is preserved as
`run-summary-cold-power-cycle.json`.

The first live-rate run exposed a host cancellation race: a watchdog could be
set after the ring loop condition but before stream transport entry. The
transport correctly sent nothing, but the protocol layer labelled that clean
cancellation as “no stream ack”, and the characterization caught and ignored
the exception. Cancellation now returns an empty result, genuine transport
exceptions increment the hardware failure count, and focused unit tests cover
both paths. The current suite measures sustained throughput after the first
block; the 10 kHz source reached a lossless 0.50 MS/s ceiling in both raw and
delta-RLE modes, with no transport errors.

A subsequent test audit found that the `new` and `codec` entrypoints could
return success after an exception before any checks ran. Both now record a
failed check and return a failing status; regression tests reproduce that
case with initially zero failures. The stress test also used only 10 seconds
despite longer-duration comments. Its default is now 60 seconds, with an
explicit elapsed-time check and no suppression of stalled-read timeouts.
Fault-injection tests reject short streams and stalled reads. The corrected
60-second checks now run as required parts of the 421-check full suite.

The debug-enabled stress oracle now requires driven CH0 activity. The two
repeat runs captured more than 12.6 million samples in every 60-second half,
with 95,473 and 88,219 driven-CH0 transitions respectively. All four stress
halves completed without an exception. The suite discovered digital pool pin 22 to capture channel 13,
identified CH5 as a 100%-matching physical mirror of driven CH3, and found
both analogue paths (pool pin 20 to ADC7/AIN5 and pin 21 to ADC3/AIN4). Each
analogue path reached the full 4095-code span. Mixed ADC1/AIN3 and ADC2/AIN1
lanes also matched immediate independent analog-fast baselines.

A preliminary repeat completed 435/436 checks before these two clean runs.
That older summary format retained only the failure count, so the individual
failed check could not be recovered from truncated console output. This is why
the manifest now records the exact failure messages. The two fully attributable
repeat runs performed after that instrumentation change are the 842/842 result
reported above; the preliminary run is not included in that total.

The authoritative machine-readable record is generated locally as
`hdl/hw_test/hw_results/run-summary-full.json` (the hardware-results directory
is intentionally git-ignored). Focused modes write separate manifests so they
cannot overwrite the full-suite evidence. Run summaries now include the exact
failure messages as well as counts, so an intermittent failure remains
attributable even when console output is truncated. The two repeat manifests
were preserved locally as `run-summary-full-repeat-1.json` and
`run-summary-full-repeat-2.json`.

The current image's direct on-wire generator sweep also passed **7/7** at
1,200, 2,400, 4,800, 9,600, 19,200, 57,600, and 115,200 baud. Every measured
rate was within +0.79% of its request.

## Software and live-transport validation — 2026-09-16

With the same board connected through the backend at `127.0.0.1:8002`, the
focused live-transport checks reported:

| Check | Result | Scope |
|---|---:|---|
| Backend live backlog watch | **1/1 passed** in about 5.07 s | `MAX1000_LIVE_BACKLOG_TEST=1`; connected binary stream, bounded backlog observation |
| Frontend connected binary-packet test | **11/11 reported passing** | Worker decoder exercised against the live board stream |
| Backend software gate | **633 passed**, 1 opt-in hardware skip | 10,968 statements and 3,386 branches at 100% |
| Frontend software gate | **391 passed**, 1 opt-in hardware skip | 4,412 statements, 3,359 branches, 1,110 functions, and 3,780 lines at 100% |
| Frontend production build | **Passed** | TypeScript/Vite production build |

The hardware-gated tests are opt-in (`MAX1000_LIVE_BACKLOG_TEST=1` for the
backend and `LIVE_HW_TEST=1` for the frontend), so an ordinary software run
reports them as skipped rather than silently claiming board coverage. These
focused checks complement the full connected-board regression (449/449 with 0 skips on the 2026-11-26 seed-6 image); they do not
replace a full-duration FIFO/USB soak or sensor calibration test.

The temporary live server was stopped and disconnected after validation. A
later teardown status reported a direct FIFO-overflow fault from the
long-running stream. That observation is recorded as an operational boundary,
not claimed as a pass for indefinite direct streaming. The browser and backend
diagnostics must therefore be read by layer: `source_backlog_samples=0` proves
the FPGA/ring source is clear, while packet counts, sequence gaps, disconnects,
and decode latency measure the browser transport separately.

## Historical exact-image result — 2026-08-27 to 2026-08-30

That historical full mixed-signal image was built with Quartus Prime Lite 25.1,
fitter seed 10, and the 24-bit generator divider, then programmed into MAX 10
configuration flash on 2026-08-27. The assembler reports SOF checksum
`0x0050ADC8`. Slow-85C setup slack is `fast_clk +0.083 ns`,
`sdram_core_clk +0.111 ns`, and `sys_clk +0.410 ns`; all reported setup and
hold domains are positive.

Connected-board evidence for this image:

| Suite | Result | Scope |
|---|---:|---|
| `backend/hw_smoke_test.py` | **10/10** | Discovery, metadata, capture, routes, generator loopbacks, decode |
| `host/app/hw_validation.py` | **383/383** | Register/capture contract, SDRAM, codecs, analog/MSO, triggers, generator, recovery, LIS3DH |
| Generator rate sweep | **6/6** | 1,200-115,200 baud, every case within +0.79% |
| Browser hardware matrix | **37/37** | Every advertised source/acquisition/rate combination |

Additional focused checks passed a 1,000,000-sample capture at 200 MHz,
generator traffic during rolling capture, and clean live stop/recovery. The
historical matrix run recorded `failed=0`; its PNGs remain under the older
`hardware-matrix-*` names. The machine-readable `hardware-validated-matrix`
manifest is intentionally regenerated by the current run and now records the
2026-09-09 persistent image.

Test 12g no longer assumes fixed analogue jumper wiring. It drives UART from
each generator pool pin, watches each ADC lane in analog-fast mode, discovers
connected pairs, and runs the analogue checks for the detected fixture. With
no analogue jumper, that fixture-dependent test skips explicitly rather than
producing a false failure. Digital jumper discovery remains independent.

The host SPI decoder also bounds sampling of the final SCLK plateau. After a
burst, SCLK may remain high while the released data line falls; sampling the
geometric middle of that unbounded idle plateau intermittently changed the
last byte from `0xff` to `0xfe`. The current decoder samples an anomalously
long final plateau at a normal bit offset.

## Exact-image rerun — 2026-07-26 / exhaustive closure — 2026-07-27

The repaired seed-30 SOF (`0x0050CF93`) was rerun on the connected board after
the packed-MSO fixes. The suite completed **357/380 passed, 23 failed, 0
skipped**. After correcting the mixed-frame contract and ring/codec test
assumptions, focused regression completed **117/117 passed** and the
accelerometer capture check completed **2/2 passed**.

The final exhaustive rerun completed **391/391 passed, 0 failed, 0 skipped**.

Full log: `host/fullsuite_postfix_2026-07-27-rerun.txt` (a local file on the bench machine; it was never committed).

## Historical web-app smoke result — 2026-08-07

The connected MAX1000 passed the current `backend/hw_smoke_test.py` real-hardware path **10/10** at a 200 MHz sample clock. This covers the same `CaptureManager -> ExistingHostAdapter -> host/driver/OLSDeviceSPI` path used by the web app. The default plain capture now uses **10 MHz and 40,960 samples** (about 4.1 ms), keeping the same observation window as the old 1 MHz / 4,096-sample check while giving ten times more samples per pulse.

| Check | Result |
|---|---|
| Discovery, connect, metadata | PASS — 200 MHz sample clock |
| Capabilities and control-plane self-test | PASS — 16 digital channels, 200 MHz maximum, RS-485 DE and SPI CS/MISO routes advertised |
| 40,960-sample digital capture and sanity checks | PASS — 40,960 samples; 0 edges and 0 warnings after the pin/pull-up fix |
| UART generator loopback/decode | PASS — session `ses_6016ac5eaa` |
| RS-485 generator loopback/decode | PASS — session `ses_cb40d27542` |
| SPI generator loopback/decode | PASS — session `ses_92ff31d215` |
| SWD generator loopback/decode | PASS — one decoded transaction, session `ses_114c6beaca` |

The pre-fix digital capture was saved as session `ses_1aae405834` and reported one CH13 narrow-pulse warning. This was not intermittent readback corruption: repeated direct captures changed only bit 13, and the existing jumper-discovery routine identified a real generator path from pre-fix pool pin 22 to capture channel 13. A controlled UART burst on that path decoded correctly in both SDRAM and fast capture modes.

The investigation found two hardware-definition issues behind the warning's misleading label. The pre-fix fitted Quartus report showed the QSF `GPIO[0..7]` weak-pull assignments were ignored, while the actual `MKR_D` inputs—including `MKR_D[13]`—had weak pull-up **Off**. The descending `MKR_D(14 downto 0)` / `PMOD(7 downto 0)` vectors were also assigned a D0-to-D14 / PIO1-to-PIO8 pin list, reversing the physical labels: fitted `MKR_D[13]` was board D1/K10, not D13/H13.

The fix reversed the wrapper pin lists and moved pull-up assignments to the real `MKR_D`/`PMOD` ports. Quartus compiled successfully with SOF checksum `0x0051801E`; the image was programmed to the attached board and persisted as POF checksum `0x01D53118`. The final post-program smoke capture is session `ses_440cd83d82`, with 40,960 samples, 0 edges, and 0 warnings. Twelve additional direct captures at 10 MHz / 40,960 samples all remained constant with no changed bits. Post-fix jumper discovery now reports the expected pool pin 1 to capture channel 15 pair.

`--rate` and `--samples` remain available for targeted rate or duration experiments; when `--samples` is omitted, the test preserves the ~4.1 ms observation window as the rate changes.

Reproduce from `backend/` with the MAX1000 and FTDI driver connected:

```text
python hw_smoke_test.py
```

The focused packed-MSO check and both physical analogue jumper checks passed.
The decodable analogue MSO proof was `mso-analog-uart-live.png` (removed from the
tree in 57c19c3; `git show 57c19c3^:frontend/test-results/screenshots/mso-analog-uart-live.png`).

## Historical smoke result — 2026-07-20

On 2026-07-20 the connected MAX1000 was programmed with SOF checksum
`0x004ADCB4`. The end-to-end smoke test passed **10/10**:

| Check | Result |
|---|---|
| Discovery, connect, metadata | PASS |
| Capabilities and self-test | PASS |
| 4096-sample digital capture and sanity checks | PASS |
| UART loopback/decode | PASS |
| RS-485 loopback/decode with DE route | PASS |
| SPI loopback/decode with CS/MISO auxiliary capture | PASS |
| SWD generator loopback/decode | PASS |

The full evidence, including session IDs and the programmed image, is in
[docs/hardware-smoke-2026-07-20.md](../hardware-smoke-2026-07-20.md).

The previous successful real-hardware run on 2026-07-23 completed
**358/358 passed, 0 failed, 0 skipped** against the freshly rebuilt and
programmed seed-44 SOF checksum `0x00515DB0`.  Two new hardware-trigger tests
were added:

| Test | What it proves |
|---|---|
| **14f** — `test_generic_pattern_trigger_hw` | Internal `Generic_Pattern_Trigger` FSM: baud counter to shift register to comparator to trigger to capture complete (match_mask=0, any pattern) |
| **14g** — `test_generic_pattern_trigger_jumper` | Full external path: Bit_Engine UART 0x55 through physical jumper wire to pattern trigger with match_mask=0xFF |

The on-board jumper (post-fix pool pin 1 to capture channel 15; pre-fix it
appeared as pool pin 22 to capture channel 13) is now discovered
at the start of the suite via `_get_jumper_pair()`, and `_floating_except()`
automatically excludes the jumper RX channel from noise-floor checks.
Continuous ring, 200 MHz narrow capture, packed digital/MSO, analog/mixed
signal, codec, readout-stress, generator matrix, trigger, full-depth SDRAM,
both physical analog jumper paths, lifecycle, and on-board LIS3DH
accelerometer I2C/SPI checks all passed.

The post-regression automation checks also cover the operational paths around
that hardware run: the live CLI queue command completed a real capture as
`ses_ffa381dba9`, and the pre-trigger strategy test verifies 25%, 50%, and 75%
sample positions reach the device driver and are recorded as the trigger
sample. The Sessions page now requests filtered, bounded pages (100 rows by
default), so comparison remains usable on large soak-test libraries.

CAN/LIN health remains a hardware-fixture dependency: the software and mock
dashboard checks pass, but an electrical end-to-end check still requires a
CAN transceiver and an active LIN source connected to the board.

The compact evidence record and reproduction commands are in
[hardware-validation-2026-07-22.md](../hardware-validation-2026-07-22.md).

The earlier complete suite on the prior flashed image was **432/434 passed,
2 failed, 0 skipped**.

The PMOD5 jumper was reseated before the final run; it now reaches 4095-code
full scale with 728 detected edges, while the cross-check ADC remains free of
repeated activity. PMOD6 likewise passes at 4095 codes and 727 edges.

The raw live-ring characterization measured an approximately 1.00 MS/s
lossless ceiling on this USB host path; packed `delta_rle` measured an
approximately 0.50 MS/s lossless ceiling. Direct `rle` and `delta_rle` remain
bit-exact in the finite readback matrix through 200.4 MS/s; live throughput is
reported separately because it is transport- and source-dependent.

Run the smoke test from `backend/` and the validation suite from `host/`,
with the FTDI/JTAG hardware connected:

```powershell
cd ..\backend
python hw_smoke_test.py
cd ..\host
python -m app.hw_validation           # full suite
python -m app.hw_validation codec     # compression codecs and live rate ceiling
python -m app.hw_validation analog
python debug/live_rle_cut_short_probe.py --mode both
```

`debug/hwt_test_bitbang_pwm.py` and `debug/hwt_test_compression_matrix.py`
were retired on 2026-12-12 (they are in git history). The codec suite's
`test_codec_readback_matrix` compares every codec against raw readback, and
Bit Banger PWM patterns run in the full suite and in the smoke test's Bit
Engine loopback self-test.

## PWM/Bit Engine regression

PWM hardware tests use the normal two-output Bit Engine/Bit Banger path. Encode
a finite period/duty symbol pattern, load it through the generator API, capture
the loopback, and check edge count, duty ratio, and compression round trips.
The old debug-CH0 register test is retired because registers `0x42-0x44` no
longer exist in the production HDL.

The 2026-07-22 board result includes the `89b84898` FPGA-side repeat-mode
change for raw symbols, PWM, and RS-485; focused simulation, host-driver, and
full connected-board coverage now agree on that path.

## Compression matrix

The retired `hwt_test_compression_matrix.py` captured 4096 digital samples for idle,
10 kHz PWM, 100 kHz PWM, and 1 MHz PWM at 1 MHz, 10 MHz, and 50 MHz sample
rates. Every compressed result is expanded and compared byte-for-byte with
raw readback.

Historical 2026-07 connected-board ratios:

| Source | 1 MHz | 10 MHz | 50 MHz |
|---|---:|---:|---:|
| Idle | 85.33x | 256.00x | 256.00x |
| PWM 10 kHz | 13.04x | 128.00x | 128.00x |
| PWM 100 kHz | 2.36x | 22.76x | 24.38x |
| PWM 1 MHz | 256.00x* | 2.49x | 2.69x |

Ratios are encoded payload bytes only; SPI packet headers, USB latency, and
host decode time are excluded. The 1 MHz PWM sampled at 1 MHz is
phase/alias-sensitive and is not a useful waveform-compression benchmark.

The readback matrix covers raw, exact full-word `rle`, and packed-delta-plus-RLE
`delta_rle`; the two compressed modes are distinct hardware selections.

## Soak modes

`python -m app.hw_validation soak` runs two timed live-mode soaks on the board.
First the live `rle` soak holds 3.34 MS/s lossless for `HW_VALIDATION_SOAK_S`
seconds (float, > 0, default 60). Then the rollover soak streams at the top
digital live rate (50 MS/s requested, 50.1 MS/s realised) with the internal CH0
square wave as the known pattern, long enough for the FPGA's 32-bit producer
sample index to cross 2**32: the computed time is 2**32 / rate + 10 % + 10 s
(about 104 s), overridable with `HW_VALIDATION_ROLLOVER_S`. It checks that
windows keep arriving, that the producer index and logical cursor wrap and stay
monotonic and continuous, that every CH0 run inside a contiguous span is valid
on both sides of the wrap, and that there is no block-path fallback and no
dropped sample. 50 MS/s is a windowed rate (the reader reads about 2.7 MS/s, so
it falls behind and skips ahead, flagging a gap, before the writer can reach
it), so gaps, overruns and the steady rate are reported, not checked. `HW_VALIDATION_ROLLOVER_RATE` (Hz) changes the rate; at or below
3.34 MS/s the run is lossless and also requires the full rate with no gap or
overrun, but the wrap then takes about 21 minutes (24 minutes with the margin).

Fixed host bug (found 2026-11-26 by this soak on the seed-55, seed-24 and seed-6
images; fixed in 38e075c): at 50 MS/s the `rle` live reader returned about one
window in 40 with roughly 54 samples silently wrong mid-window (no gap or
overrun flag; about 0.2% of CH0 runs). Each bad window was requested with the
cursor 3.68-3.90 M samples behind the producer: it passed the lap check at the
request's ACK, then the writer overwrote it while the reply streamed out. The
reader now skips ahead (flagged as a gap) once the backlog, judged on the
producer reading aged by the time since it was taken, leaves less than an
eighth of the ring plus 10 ms of writer progress (`RLE_LAP_HEADROOM_SAMPLES`,
`RLE_LAP_GUARD_S` in `driver/ols_spi_device.py`). After the fix: 0 bad of
1,112,004 runs across the wrap, 16/16.
The `soak` watchdog grows to soak + rollover + 120 s when that exceeds 300 s;
bad values for either variable are rejected with exit code 2.
`scripts/backend_live_soak.py` soaks the web Live modes of an already-running
backend over HTTP (with `auto_rearm` and uncompressed readback, as the Live
view does), polling the capture state, progress and health fields and
optionally the backend's RSS (`--pid`, needs `psutil`). It sends the current
Live rates: rolling 1.25 MHz (16 channels), digital_narrow 20 MHz (one
channel), narrow_2, narrow_4 and narrow_8 at 10, 5 and 2.5 MHz (D0 upwards),
analog_continuous 992.08 kHz, mixed_continuous 248.02 kHz, and
analog_all_continuous 248.02 kHz (99.4, 49.7 and 24.85 kHz on a generation-6 or older image; 24 kHz for four-channel before 2026-11-27). A mode fails if it leaves streaming, no new chunk
arrives for `--stall` seconds (default 20), samples are dropped, or memory
grows past the limit. The ring-streamed modes (rolling, digital_narrow,
narrow_2, narrow_4, narrow_8, analog_continuous, mixed_continuous) are also checked lossless by default: gaps
may not grow and `observed_fraction` must be at least 0.999 after the warmup.
analog_all_continuous is in that set too when `/api/device/capabilities`
reports `packed_analog_stream` (generation 6); for older images it is dropped
from the lossless set.
For ring streams the backend measures `observed_fraction` from the ring cursor:
samples kept divided by the samples the stream spanned (a lap skip counts as
spanned but not kept), so a gap-free stream reads exactly 1.000. Repeated
finite captures (four-channel analog) use wall-clock time from the first
sample. Before ff5fcf7 the measure was wall-clock time from the start of
the capture worker, which counted device setup and read latency as missing
time: gap-free streams read 0.992-0.999.
On an image older than generation 6, analog_all_continuous still repeats
finite captures, so its gaps and observed fraction are reported only
(`--max-gap-growth` and `--min-observed` override the defaults for every
selected mode). It exits non-zero on any failure and
always stops the capture and releases control. First run (2026-11-26, 30 s per
mode, before Live streamed the ring): all five modes streamed with no stall or
dropped sample.

Results through the backend on the seed-8 generation-7 image (2026-11-27): `analog_continuous` at 992,080 Hz, `mixed_continuous` at 248,020 Hz and `analog_all_continuous` at 248,020 Hz per lane, 300 s each, passed with 0 gaps, 0 dropped and observed 1.000. A 60 s run of all eight modes passed with observed 1.000, 0 gaps and 0 dropped in each.

Results through the backend on the seed-4 generation-6 image (2026-11-27):
analog_all_continuous for 300 s passed with 0 dropped, 0 gaps and observed
1.000. A 60 s run of all eight modes (rolling, digital_narrow, narrow_2,
narrow_4, narrow_8, analog_continuous, analog_all_continuous, mixed_continuous)
passed with observed 1.000, 0 gaps and 0 dropped in each.

Results through the backend on the seed-8 image (2026-11-27): `narrow_2`,
`narrow_4` and `narrow_8` for 300 s each passed with 0 dropped and 0 gaps
(observed 0.993, 0.993, 0.992). A 60 s run of all modes had rolling 0.992,
digital_narrow 0.995, narrow_2 0.993, narrow_4 0.995, narrow_8 0.996,
analog_continuous 0.998 and mixed_continuous 0.998, each with 0 gaps and 0
dropped; analog_all_continuous was 0.013 (gapped by design). These figures
used the earlier wall-clock measure; with the ring-cursor measure (ff5fcf7)
the same 60 s run reads 1.000 for every streamed mode (analog_all_continuous
was gapped on this generation-5 image and streams only from generation 6).

Results through the backend on the seed-6 image (2026-11-26/27, after commits
6085e36, c73b2ca, 21ddc5e, 6731941, 8ed161c, c5fd17a, 7fab65c, 4210d63):

| Run | Result |
| --- | --- |
| 600 s, 16-channel rolling 1.25 MHz | 0 gaps, 0 dropped, observed at least 99.3% |
| 600 s, narrow 20 MHz | 0 gaps, 0 dropped, observed at least 99.3% |
| 60 s, rolling 1.25 MHz, narrow 20 MHz, analog 99.4 kHz, mixed 49.7 kHz | each 0 gaps, 0 dropped, 99.1-99.8% observed |
| 60 s, four-channel analog | 1.3% observed (gapped by design on this image; gap-free from generation 6) |

The soak found two backend bugs, both fixed: the per-bit Python narrow unpack
kept up with only about 5.5 MS/s (now `np.unpackbits`), and the narrow mode
note was attached to every chunk, so the session diagnostics and the per-chunk
session JSON rewrite grew without bound (now the first chunk only; the Live
window cap is 65,536 samples, about 50 ms).

### Fast Live (2026-12-22, generation 14)

`fast_live` raises 16-channel Live to 5 MHz with RLE readback. A long read is
split into 16,384-sample requests that are queued in the FTDI chip, so the wire
does not wait for the host between them. That raised what the driver carries from
5.2 to 7.5 MS/s; the FPGA encodes about 8.6 MS/s, which is now the next limit.

Each run of equal samples costs 4 bytes and the link moves 3.33 MB/s, so one
change of any line costs the same at every compressed rate. Signals with more than
about 790,000 changes/s in total do not fit (one line at 300 kHz fits, at 500 kHz
does not). There are two answers to that, and neither loses a sample:

- When the first chunk is already too busy, Live runs at 1.5 MHz uncompressed,
  which carries any signal, before anything is shown.
- When signals turn busy later, the driver lets a quarter of the ring fill and then
  writes a lower sample rate (1/4 of 5 MHz, 1/3 of 4, 1/2 of 2, 2.5 and 3) into the
  running capture. What waits in the ring is still read, compressed or raw,
  whichever is faster for those samples. The Live window keeps its first rate:
  each slower sample is held for as long as it lasted. Live stays there until it
  is stopped, and says so. A computer that pauses gets the same treatment at three
  eighths of the ring (about 0.3 s at 5 MHz).

The driver places the change from the producer index read 48 bytes behind the write.
On the board that was right to about 3 samples of 5 MHz (0.6 us), so a time measured
across the change can be off by that much; the samples themselves are all there.

What can still cost samples is a computer that stops reading for longer than the
ring lasts: about 0.7 s at 5 MHz, 3 s at 1.25 MHz. That is flagged as a gap.
An image before generation 14 cannot change a running rate, and restarts at
1.5 MHz with one flagged gap.

Until driver commit 62f44f2 a compressed reply queued behind one that got too few
bytes began with leftovers of it: 0.5 to 2.4 MHz signals lost their shape for about
30 samples per 16,384, without a flagged gap. Such replies are now read again; 346
queued reads with mostly too small budgets matched raw reads of the same samples.

Measured with the uncompressed ceiling still at 1.25 MHz and
the FPGA's debug square wave on CH0, the other channels steady; every
CH0 run length in the saved window was checked in the backend runs:

| Run at 5 MHz | Result |
| --- | --- |
| Backend, 10 and 300 kHz, 100 ms window, 6-8 s | 0 gaps, 100% kept |
| Backend, 100 kHz, 4,194,304-sample window, 15 s | 0 gaps, 100% kept |
| Backend, 500 kHz | 1.25 MHz from the start, 0 gaps, 100% kept |
| Backend, 10 kHz turning into 500 kHz, 2 MHz or 2.4 MHz; 100 kHz into 1 MHz | 0 gaps, 100% kept, 1.25 MHz from there on |
| Backend at 4, 2.5 and 2 MHz, 10 kHz turning into 2, 1.2 and 1 MHz | 0 gaps, 100% kept |
| Driver, 10 kHz turning into 0.5, 1, 2 and 2.4 MHz | every sample index once; the signal stays exactly periodic on both sides of the change |
| Browser open, 10 kHz turning into 500 kHz and 2.4 MHz, 24 s each | 0 gaps, 100% kept |
| Browser open, 10 kHz and 500 kHz, 20 s each | 0 gaps, 100% kept |
| Browser open, 300 kHz, 20 s and twice 40 s | 0 gaps, 100% kept |

With the queued driver the full hardware suite passed 429/429 (13 skipped), the codec
suite 46/46 and the cut-short probe 100 iterations without a difference.

Several toggling channels were not measured; their changes add up unless they fall
on the same sample.

### Uncompressed Live at 1.5 MHz (2026-12-23, generation 14)

Two waits were taken out of the raw path; the FPGA image did not change.

- The driver queues the 16,384-sample requests of a long raw read in the FTDI chip,
  as it already did for RLE: 1.66 MS/s instead of 1.46, the link's own speed.
- Above 1.3 M words/s the backend reads the next window in a thread while it unpacks
  and stores this one. Without that, narrow Live at 12 and 24 MHz had no gap in 20 s
  but fell further behind all the time.

Ceilings went from 1.25 to 1.5 M words/s: 16 channels 1.5 MHz, narrow 24, 12, 6 and
3 MHz (24 MHz really samples at 25.05, the nearest divider), mixed the full
496.04 kHz scan. RS-485 Live keeps its old limit: a read-ahead thread could delay
the moment a send lets go of the bus.

Measured through the capture manager, test square wave on CH0. "Waiting" is what
the ring (4,194,304 words) held when the driver looked; it levelled off in each run.

| Live mode | Real rate | Result | Waiting, most |
| --- | --- | --- | --- |
| 16 channels, 4,194,304-sample window, 7 s | 1.4955 MHz | 0 gaps, 100% kept | 137,423 |
| 1, 2, 4 and 8 packed channels, 7 s each | 25.05, 11.79, 6.07, 2.99 MHz | 0 gaps, 100% kept | 185,831 |
| Mixed, 7 s | 496.04 kHz | 0 gaps, 100% kept | 150,693 |
| Browser open, 16 channels, 16 s | 1.4955 MHz | 0 gaps, 100% kept | 165,037 |
| Browser open, 1 channel, 80 s | 25.05 MHz | 0 gaps, 100% kept | 328,045 |
| Fast Live turning busy at 5, 4, 3 and 2.5 MHz | - | 0 gaps, 100% kept | - |

The square wave in each saved digital window stayed exactly periodic (largest phase
step 0.001 periods; a lost sample would be 0.04 or more).

A raw stream has no checksum, and the FPGA repeats a byte if its read FIFO runs dry.
300 queued reads of 98,304 samples, 60 at each of five running captures (16 channels
at 1.5, 5 and 20 MHz, 1 channel at 25 MHz, 2 at 11.8 MHz), matched CRC-checked block
reads of the same samples.

Suites: host 1,448 and backend 1,678 tests at 100% coverage, frontend 1,074, full hardware
suite 429/429 (13 skipped).

### Live throughput limits

Live (auto-rearm) capture streams the SDRAM ring through
`ExistingHostAdapter.stream_capture` (raw readback, numpy decode) for 16-channel
digital, narrow digital (1, 2, 4 or 8 packed channels), one-channel analog and
mixed. The backend rejects a Live start above `LIVE_DIGITAL_MAX_RATE_HZ`
(1.5 MHz) or, in narrow mode, `LIVE_NARROW_MAX_RATE_HZ` / lanes (24, 12, 6 and
3 MHz for 1, 2, 4 and 8 channels), and the UI offers only rates up to these.
The narrow ceiling is a word-rate limit: rate x lanes / 16 words/s stays at about
1.5 M at every lane count.
Basis, measured 2026-11-26/27, before raw reads were queued:

- The FTDI MPSSE link at 30 MHz SCK delivers 3.32 MB/s, 1.66 M 16-bit words/s.
- Raw block reads of large windows sustain about 1.41 M words/s. A 20 s
  continuity run is clean at 1.10-1.40 MS/s; at 1.45 MS/s the reader delivered
  1.415 MS/s and fell behind. The caps were about 12% below that.
- Driver only (`stream_ring_capture`, 16,384-word windows): the raw block path
  is lossless to 1.0 MS/s with 4,096-word windows (the Test 35 figure) and to
  about 1.4 MS/s with large windows; narrow raw is lossless to 20 MS/s.
- RLE readback is data dependent (5 MS/s lossless on a slow 100 kHz signal,
  about 0.6 MS/s on a busy one), so Live reads back uncompressed unless fast
  Live is chosen (next section).
- The held-CS raw stream path was not used for Live then; it is now (previous
  section). When its FIFO runs
  dry the SPI shifter repeats the last byte (no idle framing, no flow control),
  so samples shift silently; seen as 3-word shifts against a block re-read of
  the same region. Fixing it needs FPGA framing work (length-prefixed blocks
  with zero idle words).

Analog frames are ADC-paced: the HDL writes one frame per conversion. On a
generation-7 image the ADC rate is 992,080 conversions/s (measured from the ring
producer at 992,183 frames/s one channel and 496,030 frames/s mixed); mixed is
half that and packed four-channel a quarter per lane (248,020 samples/s; 631 k
words/s measured). `REG_FLAGS` bits 31:24 keep one ADC frame in every K, so a
requested rate becomes exactly the full rate / K, and the backend stamps full /
K (`backend/app/hardware/adc_rates.py` holds the connected image's rate). Live
limits: one-channel analog fits the link at the full rate (992 k words/s, below
the 1.5 M words/s ceiling); mixed is three words per frame, so its full 496.04 kHz
scan is 1.488 M words/s and fits too (up to 248.02 kHz before 2026-12-23).

Before generation 7 the ADC ran at 99,400 conversions/s (11.93 MHz / 120):
99,400 frames/s one channel and 49,700 frames/s mixed (stamped as
the measured ADC rates; before that the time axis
was up to 10x wrong), and four-channel analog ran at 24,850 samples/s per lane
(24,852 measured). On a generation-6 image Live streams it without gaps: `REG_FLAGS` bit 23 drops the
digital RLE packets, which on idle pins were about 1.6 M words/s (1,626,627
measured, 96% of the packed ring) and more than the link carries; the analog
blocks alone are about 61 k words/s (60,925 measured), and the incremental
`PackedAnalogStream` decoder handles about 1.76 M samples/s, 17x what Live
needs. Older images still repeat finite captures (about 1.4% of real time
recorded) because the packed stream is dominated by digital packets.

```
set HW_VALIDATION_SOAK_S=600
set HW_VALIDATION_ROLLOVER_S=120
python -m app.hw_validation soak
set HW_VALIDATION_ROLLOVER_RATE=3340000
python -m app.hw_validation soak
python scripts/backend_live_soak.py --duration 300 --base-url http://127.0.0.1:8002
python scripts/backend_live_soak.py --modes rolling,mixed_continuous --pid 1234
```

## Existing validation coverage

`host/app/hw_validation.py` also contains a codec readback matrix that checks
bit-exact raw/RLE/delta-RLE round trips across rates, live-ring throughput
characterization for all three digital modes, and digital, analog, mixed-signal,
generator, trigger, reset, and recovery tests. The live-ring throughput check
reports the measured ceiling for each codec; raw remains a hard pass gate, and
`delta_rle` is reported as a bounded characterization point rather than a
minimum-lossless assertion.

The analogue fixture is discovered instead of hard-coded. The validator sweeps
generator pool pins against ADC lanes, drives a UART pattern through each
detected jumper, requires repeated full-scale activity on the selected lane,
and checks other connected ADCs for cross-talk. `python -m app.hw_validation
analog` remains the focused command. The complete suite includes the same
check but records an explicit skip when no analogue jumper is installed.
Digital pin-to-pin jumper tests are separate and discover their own route.
