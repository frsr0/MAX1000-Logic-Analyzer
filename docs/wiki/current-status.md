The board now runs the 2026-12-22 generation-14 image (fitter seed **13**; POF
SHA-256 `AD7113429B7DBBBAD1C7B94013C94AB55699106A84BC2C4497DB0B408BC53018`,
Programmer checksum `0x01D2C159`, metadata byte 11 `0x0E`). A `REG_DIVIDER` write now changes the sample rate of a running capture without a restart or a lost sample; Fast Live uses it to slow down when signals turn too busy.
It uses 7,565/8,064 logic elements (94%); slow 85 C setup slack is `fast_clk`
+0.118 ns, `sdram_core_clk` +0.506 ns, `sys_clk` +0.632 ns (5 of 15 seeds
closed). Board evidence (GP8600 on PMOD 1-2, no jumper, no MAX6675 wired),
through `flash_and_verify.ps1`: flash PASS, cut-short probe PASS, codec suite
PASS three times, full suite 429/429 with 13 skipped for bench fixtures not
fitted. Software gates: 86 GHDL testbenches, backend 1,668, host 1,441, frontend 1,074.

Before it, the board ran the 2026-12-22 generation-13 image (fitter seed **3**; POF
SHA-256 `80AA0B8BBD6E1B440C56BDD501866B9FBB56543AD1B57619B3D57BDDC8FE6C9D`,
Programmer checksum `0x01D38C38`, metadata byte 11 `0x0D`). The plain configuration registers now read back from a block-RAM copy of what was written instead of through the read multiplexer; an out-of-range value reads back as written, not as clamped. No host change was needed.
It uses 7,566/8,064 logic elements (94%); slow 85 C setup slack is
`sdram_core_clk` +0.257 ns, `fast_clk` +0.350 ns, `sys_clk` +0.605 ns
(6 of 12 seeds closed). Board evidence (2026-12-22, GP8600 on PMOD 1-2, no
jumper, no MAX6675 wired), through `flash_and_verify.ps1`: flash PASS,
cut-short probe PASS, codec suite PASS three times, full suite 429/429 with 13
skipped for bench fixtures not fitted. The GP8600 5, 6, 10 and 12 V sweeps and
0-10 V loops also passed. In the browser, `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1` and `PLAYWRIGHT_JUMPER_TX_PIN=none` passed 5/5 and `hardware.spec.ts` passed 53/53 (its live tests plus those that use mock fixtures). The launchpad test that failed on generation 12 has since been changed to accept a "No sensor" reading when no MAX6675 is wired.
Software gates: 85 GHDL testbenches, backend 1,641, frontend 1,072.

Before it, the board ran the 2026-12-16 generation-12 image (fitter seed **2**; POF
SHA-256 `2F9292372A17602027D4117F6E123BB951656BEA66D64DB24C9BAF4894D8AD14`,
Programmer checksum `0x01D86F32`, metadata byte 11 `0x0C`). It changes only the
generator. The finish-at-end-of-pass FIFO clear in `Bit_Engine` now goes through
the single net count update, so a TX FIFO write landing on that exact clock is
dropped (as in a Clear) instead of leaving a stale count with both pointers at
0; and `REG_GEN_DATA` readback now returns bit 5 (Finish). No host or backend
change was needed. It uses 7,692/8,064 logic elements (95%); slow 85 C setup
slack is `sdram_core_clk` +0.068 ns, `fast_clk` +0.085 ns, `sys_clk` +0.353 ns
(3 of 9 seeds closed: 2, 8 and 7). Board evidence (2026-12-16, GP8600 on
PMOD 1-2, no jumper, no MAX6675 wired), through `flash_and_verify.ps1`: flash
PASS, cut-short probe PASS, codec suite 46/46 three times, full suite 429/429
passed with 13 skipped for bench fixtures not fitted. Browser suites
(2026-12-16): `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1`
and `PLAYWRIGHT_JUMPER_TX_PIN=none` 5/5 (the matrix test passed);
`hardware.spec.ts` live 35/36. The one failure, "hardware lab launchpad opens
apps...", starts the MAX6675 logger and expects channel 1 plotted; with no
MAX6675 wired every reading is `bad_frame`, so nothing plots. It had passed
earlier the same day only because the graph first drew stale readings from
2026-11-17 still in the log. That is a bench limitation, not an image fault, and
is not counted as a pass. Software gates (2026-12-16): GHDL 85 testbenches
(new `tb_bit_engine_finish_edge`), backend 1,482, host 1,412, frontend 771 unit
tests, all at 100% coverage.

The generation-11 image before it (2026-12-14, seed 4, checksum `0x01D76A6F`,
metadata byte 11 `0x0B`) added `REG_GEN_DATA` flag bit 5, which stops a
repeating `Bit_Engine` pattern at the end of its current pass, holding the last
symbol its full time, so a bus transaction in the pattern is never cut off. It
used 7,690/8,064 logic elements (95%); slow 85 C setup slack was
`sdram_core_clk` +0.193 ns, `fast_clk` +0.277 ns, `sys_clk` +0.546 ns (4 of 9
seeds closed). Board evidence (2026-12-14): 110 pattern starts, stops and
restarts left a GP8600 DAC on the generator working (generation 10 hung it
after about 25); with the DAC's I²C lines unplugged, the codec suite passed
three times and the full suite 429/429 (13 skipped). Its browser hardware
suites (2026-12-15, GP8600 holding AIN3 at about 2.57 V, no jumper): matrix
48/48, `hardware.spec.ts` 36/36 live, feature tour 7/7.

The generation-10 image before that (2026-11-28, seed 3, checksum `0x01D501DB`)
carried code-review fixes and has the fuller board evidence: codec 46/46 three
times; full suite 450/450 passed, 4 skipped (Test 12c mixed-lane identity on
the floating AIN3 and AIN1); browser `hardware-features.spec.ts` with
`PLAYWRIGHT_HARDWARE_MATRIX=1`, `PLAYWRIGHT_JUMPER_TX_PIN=2` and
`PLAYWRIGHT_JUMPER_RX_CHANNEL=1` 5/5 (matrix 48/48 cases); `hardware.spec.ts`
35/35 live. See [hardware-validation](hardware-validation.md).

The web app needs the per-install access token on every API, WebSocket and
MCP request; a browser pairs once through the banner link or the Diagnostics QR
code. See WEBAPP.md, "Access token".

Software added since the generation-10 evidence: the Hardware lab became a
launchpad of six apps (the [MAX6675 thermocouple logger](max6675.md) dates
from 2026-11-17), adding the [MAX485 RS-485 module](rs485-module.md) and the
[GP8600 DAC](gp8600.md) (whose looping pattern needs generation 11); the tkinter desktop GUI was
retired; and the MCP server gained `app_api`/`app_request` (every REST
operation) and `app_ui`/`app_ui_act` (the window's own controls). Each app's
page says what has and has not been run on a board.

Every earlier image (generation 10 back to the 2026-09-28 build), with its
timing, hashes and board evidence, is in [docs/fpga-images.md](../fpga-images.md).
Sections below that quote seed 6 (2026-11-26) or seed 10 (2026-09-09) describe
older images.

The full-device reference signoff below describes the 2026-09-09 seed-10 image
(kept as a historical benchmark). The notes from here on describe the
2026-11-26 image, built with Quartus fitter seed **6** from a clean database
(superseded; the current image is described at the top). The POF
SHA-256 is `017AA139D79569A69A5800B17EC636241A8C9DB380168973648BC732F1884333`
and the Programmer checksum is `0x01D61500`. The fit uses **7,676/8,064** logic
elements (95%) and 4,573 registers. All 66 setup/hold/recovery/removal/pulse checks
pass on the slow 1200 mV 85 C model; worst setup slack is `sys_clk`
**+0.631 ns**, `fast_clk` **+0.395 ns** and `sdram_core_clk` **+0.464 ns**; worst
fast 0 C hold slack is `sys_clk` +0.091 ns.

The RTL is the 2026-11-26 area-reduced design after a block-RAM pass (d83086e,
7e9416c, 3389102; no host-visible protocol change, no host or backend code
changed): the synthesis estimate fell from 9,168 to 8,873 LEs (295 fewer) before
the timing fix. `delta_calc` `prev[]` is in a 4 x 12 M9K, the analog anchors are
in a two-bank 8 x 12 M9K in `analog_packer` (bank toggling per frame), and
`capture_compressor`'s packed deltas are in a 5 x 15 M9K; one more register
follows both 200 MHz RAM outputs (without it a 30-seed sweep closed none).
"`rsp_buf` built at feed time" was tried and reverted (net +60 LEs). The design's
worst-case MTBF (Quartus `report_metastability`, slow 85 C) is about 1,180 s
(seed 24 was about 2,810 s, seed 55 about 4,000 s, seed 7 1,210 s); typical
silicon is about 10^9 years. A sweep of seeds 1-40 on this RTL closed timing at
21 seeds (best seed 6 +0.395 ns, then 29 +0.348 and 27 +0.345) and none fail to
fit (the seed-24 RTL, f09e67d: 19 of 55 closed).

Current bench results on this image (2026-11-26, with the D1-D2 digital jumper
and the MCP4725 DAC fitted): the connected-board suite
(`python -m app.hw_validation`, run from `host/` with
`HW_VALIDATION_JUMPER_PRESENT=1`) passes **449/449** with 0 skipped. Without that
variable an unattended run does not look for the jumper, and a fitted jumper
makes Test 15b (crosstalk) report CH2->CH1 at 100% and fail. The codec suite
(`python -m app.hw_validation codec`) passes **46/46** on three consecutive runs,
and the GHDL gate passes **77/77** benches with zero exclusions or expected
failures. Soak mode passes 16/16, including the 50 MS/s rle CH0 check across the
2**32 wrap since the host lap fix (see [hardware-validation](hardware-validation.md)); the
backend live soak had all five Live modes streaming with no stall and no dropped
samples. The MCP4725 six-point tests were all acknowledged within 3.6 mV, and a
1 Hz sine ran at 1.0003 Hz (max error 8 mV).

Live capture (2026-11-26/27, same image, commits 6085e36 to 4210d63, backend and
front end only): Live now streams the SDRAM ring through
`ExistingHostAdapter.stream_capture` for 16-channel digital, one-channel narrow,
one-channel analog and mixed, so it is gap-free up to the measured USB readback
limit (then 16-channel 1.25 MHz, narrow 20 MHz; 1.5 and 24 MHz since 2026-12-23; the UI offers nothing higher and the
backend rejects it). Analog frames are ADC-paced, so the time base was then 99.4
kS/s (one channel) and 49.7 kframes/s (mixed); the generation-7 image runs 992.08 kS/s and 496.04 kframes/s. The backend soak, 600 s each at
16-channel 1.25 MHz and narrow 20 MHz, had 0 gaps, 0 dropped and at least 99.3%
observed; a 60 s run of all five modes was gap-free except four-channel analog
(1.3% observed, gapped by design on that image; gap-free since the generation-6
image). See "Live throughput limits" in
[hardware-validation](hardware-validation.md).

The seed-24 image (2026-11-26, RTL f09e67d; POF SHA-256 `86FD498A...A08E43`,
Programmer checksum `0x01D933E1`, 7,772/8,064 LEs, `sys_clk` +0.300 ns,
`fast_clk` +0.307 ns, `sdram_core_clk` +0.313 ns, MTBF about 2,810 s, 449/449
with 0 skipped) is superseded and kept as a historical record; on its RTL 19 of
55 seeds closed timing.

The seed-55 image (2026-11-26, RTL 6eb736c; POF SHA-256 `AFF621F5...ECBAF2`,
Programmer checksum `0x01DC7F73`, 7,933/8,064 LEs, 504/504 LABs, `sys_clk`
+0.549 ns, `fast_clk` +0.335 ns, `sdram_core_clk` +0.428 ns, MTBF about 4,000 s,
449/449 with 0 skipped) is superseded and kept as a historical record; on its
RTL 21 of 55 seeds closed timing.

The seed-7 image (2026-11-25; POF SHA-256 `8D8A23AD...89FF05`, Programmer
checksum `0x01DDE292`, 8,013/8,064 LEs, `sys_clk` +0.526 ns, `fast_clk` +0.204 ns,
`sdram_core_clk` +0.114 ns, MTBF 1,210 s, 449/449 with 0 skipped) is superseded
and kept as a historical record. Its RTL added four bug fixes (ee664b8) to the
2026-11-23/24 design, and the seed-55, seed-24 and seed-6 RTL keep them. (1) The core
now connects the FLA's `Index_Hold` input, so the ring-index snapshot hold
(1dfb694) applies and status reads no longer tear the 32-bit
producer/oldest/newest indices across clock domains. (2) `live_fifo_overflow`
(fast_clk) is read through its synchroniser in the two sys_clk dispatcher
branches that used it raw. (3) The `mso_capture` reset follows the FLA's fast_clk
Run (new `Packed_Run_F` port) instead of the sys_clk level `not armed_i`; with a
hardware trigger the old reset kept `Packed_Ready` low until Run, so the analog
packer stalled on its first block and dropped deltas, and the first frames after
the trigger carried data from arm time. (4) `READ_REG REG_FLAGS` returns bit 20
(packed mode). The new testbench `hdl/tb/tb_top_wiring.vhd` checks these through
the real top level and fails on the old RTL. The earlier changes remain: SPI MOSI
is sampled one `fast_clk` stage earlier (about 7 ns of late margin, up from
1.5-2.5 ns) and the live FIFO's write-side pointer synchroniser has a third
register. A sweep of seeds 1-55 on the seed-7 RTL closed timing only at seeds 7,
11 and 1 (+0.114, +0.089, +0.075 ns worst setup); 22 seeds needed 505 of the 504
LABs and did not fit. The old RTL fitted on all 55 and closed on 2 (1 and 52).

The seed-52 image (2026-11-24, old RTL; POF SHA-256 `87771D0A...02967C`,
Programmer checksum `0x01DE87CA`, `sys_clk` +0.232 ns, `fast_clk` +0.094 ns,
`sdram_core_clk` +0.098 ns, 431/431 with 8 jumper skips) is superseded and kept
as a historical record.

The seed-1 image flashed on 2026-10-13 is superseded and kept as a historical
record: fitter seed `1`, timing gate 66/66, `fast_clk` **+0.024 ns**, `sys_clk`
**+0.194 ns**, `sdram_core_clk` **+0.226 ns**, 8,027/8,064 LEs, SOF checksum
`0x0057C698`, POF SHA-256
`373C6C40CAEF54095B106142A4263C803AD3ABC0FC56B2F19AAA556B77A5D86E`, and
Programmer checksum `0x01DDD65A`.

The image before that, flashed on 2026-09-28 (fitter seed `7`; timing gate 66/66,
`fast_clk` **+0.046 ns**, `sys_clk` **+0.183 ns**, SDRAM **+0.396 ns**,
8,021/8,064 LEs, POF SHA-256
`C65DDA0E8042156024F1170EF967316D072CBF9BADFA67A735EC51BE7FFEC18C`, Programmer
checksum `0x01DE1DE1`) remains the historical record; it is byte-matched by a
rebuild of the checked-out `bf1ade3` tree.

Hardware validation on the flashed seed-1 image (2026-10-13):
`backend/hw_smoke_test.py` **10/10**; `host/app/hw_validation.py` full suite
**400/427 passed, 27 failed, 1 skipped** pre-fix and **406/427 passed, 21
failed, 1 skipped** after the two-layer aux-route fix (`14fe006`, `cdcb1f6`).
On 2026-10-14 a clean rebuild of the checked-in tree reproduced SOF checksum
`0x0057C698` (66/66 timing checks), and after the test12g analogue-mode
teardown fix the full suite on the same board and bench scores **415/421
passed, 6 failed, 1 skipped** — only the 6 SPI/I2C fly-wire fixture failures
remain. An A/B run of the identical suite against the byte-matched 09-28
seed-7 image reproduces the **same 400/427** on this bench, so none of the 27
failures is attributable to the reviewed RTL bug fixes, the shared CRC-16
cone, or the seed change. The failures group as:

- **15–16 rolling-gen/`trig_fall` failures** (rolling-gen mirrors on CH1/2/4/5,
  rolling-gen UART decode, `trig_fall` clean on CH1–CH5/6) — originally
  attributed to floating adjacent wires, but root-caused on 2026-10-14 as a
  **host-side state leak**: when test12g finds no analogue jumpers it skipped
  before its teardown, leaving the device in analog-fast mode
  (`analog_mode=24`), which survives `dev.reset()`. Every later digital
  capture then read ADC frame bits as channel activity. Run in isolation both
  tests pass; bisecting the suite order isolates test12g; disabling analogue
  mode restores a clean pass. Fixed by routing the test12g skip path through
  its `set_analog_enable(False)` teardown; the total check count drops to 421
  because the coherent-mirror checks are only emitted for channels with
  unexpected activity (only the genuine CH3→CH5 100% mirror remains).
- **6 physical-jumper SPI/I2C fixture failures** — I2C loopback + matrix and
  SPI loopback + matrix decode nothing or only a 1-byte `af` fraction through
  the 16→15 fly-wire. Fail identically on a fresh 09-28 image; I2C over the
  wire needs a pull-up on the open-drain SDA, which this fixture lacks.
- **2 Bit_Engine RX FIFO oracle failures** (test8 ×2) — root-caused to the
  same aux-route leak as the LIS3DH direct reads: the oracle drains the RX
  FIFO whose input the stale `REG_GEN_AUX_PINS` route had redirected to an
  idle external pin (`0x35` state maps 1:1 to the outcome). Fixed by the
  routing-restore teardown (`cdcb1f6`) and now entry-state independent; both
  passed in the post-fix suite.
- **4 LIS3DH direct-read failures** (test36: I2C @50k/@100k, CTRL_REG1, SPI) —
  root-caused and fixed on 2026-10-13 as a host state leak (see the note
  below): the jumper SPI/I2C matrix leaves the `REG_GEN_AUX_PINS` MISO aux
  route latched, redirecting the RX sampler to an idle external pin. The
  attach-capture decode still passed in the failing state (`320f3333`), which
  is what pinned the fault to the RX input routing, not the sensor or RTL.
  Post-fix the four direct reads pass in the full suite, in a direct `accel`
  run with `0x35` re-armed (2/6 → 6/6), and in a targeted run from the armed
  state.
- **1 skip** — `test12g` analogue jumpers: no analogue jumpers installed on the
  current bench, so that fixture-dependent test skips.

See [Hardware Validation](hardware-validation.md) for the full record.

The retested MCP4725 cases all passed voltage, timing, and ACK checks at 0.5 Hz
/ 8 steps, 0.25 Hz / 24 steps, 2 Hz / 8 steps, and 2 Hz / 10 steps. Wrong
address produced the expected NACK and failure. The codec validation passed
31/31 with no skips; targeted narrow digital 200 MHz, packed MSO, high-speed
analog, and mixed compressed rolling checks passed 27/27, including four packed
ADC channels and 512 analog-fast frames. The source-level Questa
`tb_mso_full_roundtrip.vhd` simulation passed in native Questa 2025.2 on
2026-09-28 at 17:56: 15 analog frames across idle, toggle, and cycle sections,
with four anchors verified per frame. Focused software checks passed: backend 96,
host 195, and frontend 110 tests. Backend hardware self-test passed. These are
targeted results, not full-suite reruns. See the
[final image and board evidence](../evidence/mcp4725-fast-timing-clean/README.md)
and [MCP4725 guide](mcp4725.md). The earlier timing-failing image's verification
record remains [historical](../evidence/max10-flash-verify-2026-09-28.md).

## Full-device reference target (2026-09-09)

| Item | Reference value (2026-09-09) |
|---|---|
| Board | Arrow MAX1000, Intel MAX 10 `10M08SAU169C8G` |
| Transport | FT2232H Channel B, MPSSE SPI |
| Application version | 3.0.0 |
| Digital channels | 16 |
| FAST sample clock | 200.4 MHz nominal |
| Deep capture | 4,194,304 16-bit SDRAM words |
| Narrow capture | 1, 2, 4 or 8 adjacent digital inputs (aligned group), 16 / L samples per channel packed per SDRAM word |
| Generator pin pool | 26 entries: MKR D0-D14, PMOD PIO1-PIO8, `SEN_SDO`, `SEN_SDI`, `SEN_SPC` |
| Generator FIFO | 256 bytes = 1,024 two-bit symbols |
| Generator divider | 24 bits when metadata feature bit 0 is set; legacy 16-bit images remain supported |
| Historical image | Full mixed-signal seed-10 image programmed on 2026-09-09 (superseded by the 2026-09-28 seed-7 image) |
| Reference SOF checksum | `0x0050492F` (Quartus Assembler report) |
| Reference SOF SHA-256 | `2028A05F689EA966B359359D8F0F4000A19298B8CEE98AF6A76A52003108C7D1` |

The reference image was built by Quartus Prime Lite 25.1. Its slow 1200 mV,
85 C post-fit timing gate was clean:

| Domain | Setup slack | Hold slack |
|---|---:|---:|
| `fast_clk` | +0.253 ns | +0.291 ns |
| `sdram_core_clk` | +0.178 ns | +0.340 ns |
| `sys_clk` | +0.278 ns | +0.223 ns |
| `SDRAM_CHIP_CLK_OUT` | +1.098 ns | +1.808 ns |
| `SPI_SCK_EXT` | +12.025 ns | +0.394 ns |

That seed-10 fit (2026-09-09) used 7,713/8,064 logic elements (96%), 4,802
registers, and 38,020/387,072 memory bits. The design remains placement-sensitive: a
48-seed sweep found seed 10 best, so any RTL, QSF, SDC, or fitter change must
be rebuilt and re-swept before it inherits this timing claim.

## Capture profiles

| UI source | Acquisition | Validated rate and scope |
|---|---|---|
| Digital deep | Single | 10 kHz-200 MHz, 16 channels, up to 4,194,304 samples |
| Digital deep | Live | 10 kHz-1.5 MHz, gap-free ring stream, uncompressed readback |
| Digital deep | Fast Live (opt-in) | up to 5 MHz, RLE readback, gap-free; sampling slows to 1.25 to 1.5 MHz when signals are too busy to compress |
| Packed narrow | Capture | 1, 2, 4 or 8 adjacent channels at 200.4 MHz; 16 / L x the SDRAM logical depth; offered in the app as Single (`digital_narrow_single`) since 2026-12-24, that mode not yet checked on the board |
| Packed narrow | Live | 1, 2, 4 or 8 channels up to 24, 12, 6 or 3 MHz, gap-free ring stream |
| Analog fast | Single/live | One physical ADC lane, on `AIN3` (default), `AIN1`, `AIN4` or `AIN6`, ADC-paced at 992.08 kS/s (generation 7; 99.4 kS/s before), lower rates by decimation; Live is a gap-free ring stream at the full rate |
| Two-channel analog | Single/live | Any two different inputs of `AIN3`, `AIN1`, `AIN4`, `AIN6` at 496.04 kS/s per channel (generation 8; `packed_pair`); Live is a gap-free ring stream |
| Maximum analog | Single/live | Four physical lanes (`AIN3`, `AIN1`, `AIN4`, `AIN6`) at 248.02 kS/s per lane (24.85 before generation 7); Live is a gap-free ring stream on a generation-6 image (older images repeat finite captures) |
| Mixed scan | Single/live | 16 digital plus physical ADC1/ADC2 results (`a1`/`a2`, AIN3/AIN1) at 496.04 kframes/s (49.7 before generation 7); Live is a gap-free ring stream at the full rate |

Digital readback supports `raw`, direct full-word `rle`, and packed
`delta_rle` (`delta` remains a compatibility spelling). Analog and mixed
readback remain raw. Captured arrays are immutable; derived channels,
decoders, measurements, and exports are stored as analysis state.

## Generator support

The MIL tab also exposes the [MCP4725 DAC test and stepped waveform
generator](mcp4725.md). It can route SDA/SCL across 23 external digital pins,
select one of four analogue inputs, check a 12-bit output against VOUT, and
save a preflight-measured scope reconstruction. D4/D3/AIN4 is the physically
verified route; software routing tests cover all 506 ordered pin pairs,
including that route.

The hardware exposes UART, RS-485, I2C, SPI, SWD, and raw Bit Banger routes.
The base engine produces data and clock symbols; optional FPGA-timed routes
provide RS-485 DE and SPI CS/MISO. Route descriptors from
`GET /api/generator/capabilities` are authoritative.

The 24-bit `REG_GEN_BAUD` represents rates down to roughly 6 symbols/s at the
100.2 MHz system clock. `CMD_GET_METADATA` byte 9 bit 0 advertises the wide
divider, and the host automatically selects a 16- or 24-bit mask. Generator
status and previews report the divider width, the exact on-wire symbol rate
(`sys_clk / (divider + 1.25)`), and periodic output frequency. The `square`
preset alternates every symbol, so its output frequency is half its symbol
rate.

UART, RS-485, and Bit Banger patterns can be armed with `live: true`. The
FPGA repeat flag keeps the FIFO pattern running across rolling-capture resets
until `POST /api/generator/stop`; the host does not schedule per-chunk restarts.

## Verification baseline

### Software baseline — 2026-12-16

On 2026-12-16 every gate passed over its full configured scope, with 100%
coverage in each (the statement and branch counts in the table were last
recorded at commit `31c858e` on 2026-12-15 and have not been recounted):

| Scope | Result | Coverage scope |
|---|---:|---|
| Backend | **1,482 passed** | 15,171 statements and 4,538 branches at 2026-12-15; 100% |
| Host | **1,412 passed** | 9,087 statements and 2,850 branches at 2026-12-15; 100% |
| Frontend | **771 unit tests passed** | 6,498 statements, 4,940 branches, 1,805 functions, 5,513 lines at 2026-12-15; 100% in every metric |
| GHDL | **86 testbenches** | every `hdl/tb/tb_*.vhd` |

### Software baseline — 2026-09-16 (historical)

The software baseline recorded here is commit `47bce3d`, following the live
accelerometer transport hardening in `a84501e`. At that baseline, global
coverage gates passed over the complete configured production scope rather
than only the accelerometer or transport modules:

| Scope | Result | Coverage scope |
|---|---:|---|
| Backend | **633 passed, 1 opt-in hardware skip** | 10,968 statements and 3,386 branches; 100%, zero partial branches |
| Frontend | **391 passed, 1 opt-in hardware skip** | 4,412 statements, 3,359 branches, 1,110 functions, 3,780 lines; 100% in every metric |
| Frontend build | **Passed** | TypeScript check plus Vite production bundle |

The one normal-run skip in each suite is deliberately hardware-gated. The
backend test requires `MAX1000_LIVE_BACKLOG_TEST=1` and a running real-board
server; the frontend test requires `LIVE_HW_TEST=1` and a live binary waveform
WebSocket. Enabling those flags makes the checks execute; they are not
coverage exclusions.

The completed coverage work added worker-level binary-stream tests, exercised
the main-thread fallback and reconnect/error paths, and closed pre-existing
backend gaps in the WebSocket manager, capture manager, host adapter, MIL
service, and accelerometer service. Coverage is still execution evidence: it
does not replace FPGA simulation, timing analysis, or connected-board tests.

The 2026-09-09 reference image has the following connected-board evidence:

- backend hardware smoke test: **10/10 passed**;
- two consecutive full connected-board suites: **421/421 passed** each
  (**842/842 combined, 0 failed, 0 skipped**), including LIS3DH and
  physical-jumper generic-trigger checks;
- a subsequent physical unplug/replug followed by fresh USB discovery and the
  complete suite: **436/436 passed, 0 failed, 0 skipped**; both 60-second stress
  halves and final concurrent capture/readout passed;
- both strict 60-second rolling stress runs passed inside the full suite, with
  debug disabled and enabled, over 10 million samples captured in each run;
- all 57 HDL testbenches passed with zero expected failures and zero exclusions;
- browser hardware validation passed **5/5** feature tests (all **37/37**
  advertised mode/rate cases) and **34/34** hardware-aligned UI tests; all 26
  ordinary digital/mixed cases require physical 22→CH13 activity, with 40–875
  transitions observed;
- that image's on-wire rate sweep passed **7/7** from 1,200 through 115,200
  baud, with every measured rate within +0.79%;
- the 2026-09-09 screenshot refresh checks exact session identity and loaded
  waveform state; visual review confirmed the expected UART, MIL, LIS3DH,
  analog-fast, four-lane analog, and mixed digital/analog traces;
- auto-discovered analogue jumpers on both installed paths, full-depth SDRAM,
  200.4 MHz narrow capture, packed MSO, pre-trigger, codec, readout-stress,
  and close/reopen lifecycle checks.

The 2026-08-27 image retains its historical 383/383 full-suite, 37/37
browser-matrix, 200 MHz million-sample, generator-rate, and LIS3DH evidence.
Those historical results are not evidence for the later MCP4725 pin-map change.

Software CI requires 100% statement and branch coverage for backend and host,
and 100% statement, branch, function, and line coverage for all production
frontend TypeScript/TSX, plus frontend build/typecheck,
Playwright mock E2E, and all 75 GHDL benches. The self-hosted hardware workflow fails when
its required MAX1000 is unavailable; it does not silently treat absence as a
pass.

At the 2026-09-16 baseline, **391 frontend tests passed**, covering all
**4,412 statements, 3,359 branches, 1,110 functions, and 3,780 lines** in the
configured production TypeScript/TSX scope. See
[Frontend Build and Test](frontend/build-and-test.md).

Current host unit tests (2026-12-15) pass **1,405 tests** with the 100%
branch-coverage gate (1,551 on 2026-11-25, before the tkinter GUI and its tests
were removed). At the 2026-09-16 software baseline, the host run passed **1,010 tests**, with
all **8,342 statements** and **2,488 branches** covered (zero missing or partial
branches). The backend run passed **633 tests**, covering all **10,968 statements**
and **3,386 branches**. These baseline results are execution evidence, not proof
of all possible behavior or electrical setups.

Run the normal software checks from the repository root:

```powershell
python -m pytest backend/app/tests -q
python -m pytest host/tests host/driver/tests -q

cd frontend
npm ci
npm run build
npm run test:unit
$env:PLAYWRIGHT_USE_MOCK='1'
npm run test:e2e -- hardware.spec.ts

cd ..
bash hdl/tb/run_all_tbs.sh
```

With the board connected, run:

```powershell
python backend/hw_smoke_test.py
cd host
python -m app.hw_validation
python debug/live_rle_cut_short_probe.py --mode both
```

`rate_sweep_probe.py`, which older notes name, was removed on 2026-12-12 and is
in git history (`git show 8213838:host/debug/rate_sweep_probe.py`).

Build and persist a new image from `hdl/proj/`:

```powershell
$env:QUARTUS_DIR='C:\altera_lite\25.1std\quartus\bin64'
.\compile.ps1 -Flash          # the current seed, 4
```

`-Flash` programs the POF/CFM image so it survives power cycles. Quartus 25.1
on this bench also needs the Arrow USB-Blaster plugin for the MAX1000's
on-board FTDI JTAG interface. See [Build Flow](hdl/build-flow.md).

## Known boundaries

- Fixed 2026-12-15: one- and two-channel analog captures could read a
  floating input instead of AIN3, depending on the mode that ran before.
  `REG_FLAGS` bits 12:8 are both the one-channel ADC select and the pair
  sweep's lanes (`OLS_Interface.vhd`); a pair after a one-channel capture swept
  AIN1 twice, and a one-channel capture after a pair selected channel 5. Each
  single-shot capture now clears the pair bits and the packed modes clear the
  one-channel select, so every mode arms the same flags whatever ran before
  (`backend/app/tests/test_analog_mode_flags.py`). On the board `a1` read AIN3
  in every order, at both 2.57 V and 1.02 V. The capture matrix now checks
  `a1` against `PLAYWRIGHT_AIN3_VOLTS`.
- The generator pattern is bounded by the 256-byte (1,024 two-bit symbol)
  generator FIFO. Large arbitrary
  waveforms must be shortened, chunked, or rejected.
- RS-485 loopback validates the generated data/DE timing and decode path, not
  differential voltage, termination, loading, or interoperability through a
  physical transceiver.
- CAN, LIN, SWD/JTAG target response, MIL, I2S, MIDI, PS/2, and 1-Wire still
  need suitable external electrical partners before decode or open-loop
  generation becomes board-level interoperability evidence.
- The analogue-jumper checks (ADC3/AIN4, ADC7/AIN5 full-scale activity and
  cross-lane isolation) apply **when the analogue jumpers are installed**. The
  2026-10-13 bench has no analogue jumpers, so `test12g` skips and the
  uncalibrated stimulus/ADC1·ADC2 baseline caveats below are not asserted on
  that run: analogue jumpers do not provide calibrated voltage, linearity,
  bandwidth, or all-lane stimulus, and ADC1/AIN3 and ADC2/AIN1 are validated by
  independent-versus-mixed baseline agreement, not a calibrated driven source.
- The digital fly-wire jumper is a bench fixture: a 16→15 single-wire loopback
  without a pull-up cannot carry open-drain I2C SDA (the generator dialogue
  decodes on the internal mirror while the wire holds SDA low), and SPI master
  loopback through the same route recovers only a truncated frame. UART and
  live/ring paths through the same wire pass.
- The four LIS3DH direct checks and two Bit_Engine RX FIFO oracle checks that
  failed in the post-full-suite state on the 2026-10-13 bench were root-caused
  on that date: the jumper SPI/I2C generator matrix leaves the `REG_GEN_AUX_PINS`
  MISO aux route latched (bit 21, pool pin 16), which redirects the Bit_Engine
  RX sampler away from `SEN_SDI` to an idle external pin (all-`0xFF` FIFO → the
  direct reads report "no response/NACK" while the attach mirror still decodes
  the dialogue). No RTL defect was involved. Fixed in two layers:
  `_gen_run_and_rx` clears the aux route on every full burst setup (`14fe006`),
  and `_restore_pin_map` clears it when restoring routing defaults (`cdcb1f6`),
  making both the direct reads and the test8 RX oracle entry-state independent.
  Post-fix evidence: full suite **406/427** (all four direct reads + both RX
  oracles pass); `accel` immediately after a jumper-mode run goes 2/6 → 6/6
  with the leaked register re-armed; a targeted `test_gen_uart` +
  `test_accelerometer_whoami` run from the armed `0x35=0x300000` state passes
  and disarms the register itself; a FIFO burst drain shows `…0x33` dialogue
  bytes instead of all-`0xFF`.
- Live readback capacity depends on USB transport (about 1.66 M 16-bit words/s
  for queued raw reads); Live is capped at 1.5 MHz (16-channel) and 24 MHz
  (narrow) and reads back uncompressed, because RLE throughput depends
  on the signal. The opt-in fast Live reads back RLE, up to 5 MHz. The ring still reports overwrite loss if the reader falls
  behind.
- Packed-live and the on-board generator share the FPGA Bit Engine/capture-arm
  state, so a driven packed-live electrical test needs an independent external
  source; the current on-board proof covers the packed hardware path and data
  contract.
- The 2026-09-09 reference-board cold USB/power-cycle check recorded that the board was physically
  unplugged/replugged, rediscovered without reprogramming, and passed 436/436.
- The HDL gate requires every one of the 75 `tb_*.vhd` benches; there are no
  exclusion or expected-failure lists. See [HDL Testbenches](hdl/testbenches.md).

## Contract change checklist

When adding a hardware-facing feature, update the RTL register definitions and
wiring, host protocol/driver, backend capabilities and adapter, frontend
controls, focused simulations, real-board tests, the feature matrix, and the
verification traceability page together.
