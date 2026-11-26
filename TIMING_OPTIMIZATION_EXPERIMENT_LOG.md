# Timing Optimisation Experiment Log

## Baseline checkpoint

The current clean starting point is commit `0fe96156` (`Checkpoint compression fixes and timing constraints`).

Baseline full-feature fit, seed 30, slow 1200 mV / 85 C setup:

- `fast_clk`: **-0.049 ns**, TNS **-0.097 ns**
- `sdram_core_clk`: **+0.380 ns**
- `sys_clk`: **+0.244 ns**
- Logic elements: **7,868 / 8,064 (98%)**
- Registers: **4,788**
- Memory bits: **46,212 (12%)**

The measured critical path is the FAST capture budget write cone:

```text
narrow_enable_f / analog_burst_active
    -> sample_remaining[17:18]
```

It has five logic levels, approximately 4.925 ns data delay, and approximately 68% interconnect delay. The design is also globally congested, so a source-level reduction in one hierarchy can cause the fitter to move another hierarchy into the hot region.

## Rejected experiment: generic budget-owner seam

### Intended change

Move FAST-mode `sample_remaining` ownership out of the producer cascade. Producers would emit a one-bit `budget_consume` event, and one budget process would perform the existing pipelined decrement/reload.

### Pre-checks that should have stopped the implementation

The existing evidence already showed:

1. The critical endpoint was `sample_remaining[17:18]`.
2. The critical source included `narrow_enable_f` and `analog_burst_active`.
3. The existing `sample_rem_dec_r` pipeline was deliberately introduced to avoid a wide subtractor in the hot path.
4. A generic consume expression still had to inspect the same mode and acceptance signals, including `narrow_enable_f`, before deciding whether to update the counter.
5. The fit was 98% full and placement/congestion, not merely RTL depth, dominated the delay.

Therefore the proposed seam did not remove the critical dependency. It only moved and widened the counter-selection cone. It should have been rejected before editing RTL.

### Measured result

The temporary implementation compiled successfully but regressed timing:

- `fast_clk`: **-0.049 ns -> -0.479 ns**
- `fast_clk` TNS: **-0.097 ns -> -5.027 ns**
- `sdram_core_clk`: **+0.380 ns -> -0.002 ns**
- Logic elements: **7,868 -> 7,924**

The experiment was discarded. No source changes from it remain.

## Decision rule for the next attempt

Do not implement another refactor unless its pre-fit reasoning demonstrates that it removes `narrow_enable_f`/`analog_burst_active` from the `sample_remaining` D path, or changes the physical locality of that path. A one-bit interface that still depends on those signals is not a valid optimisation.

The next candidate must pass these checks first:

- identify the exact RTL fan-in to the failing `sample_remaining` bits;
- prove the candidate removes a dependency or adds a legal pipeline boundary;
- prove capture count, single-shot completion, continuous renewal, and narrow/analog acceptance semantics remain representable;
- run a focused regression before a full Quartus fit;
- compare timing, resource count, and placement against this checkpoint.

## Placement sensitivity check

The same unchanged HDL was fitted with seed 31 as a behavior-preserving check:

- `fast_clk`: **-0.265 ns**, TNS **-1.181 ns**
- `sdram_core_clk`: **-0.028 ns**, TNS **-0.112 ns**
- Logic elements: **7,921 / 8,064**

Seed 31 is worse than the seed-30 checkpoint. This confirms that “try another seed” is not, by itself, a solution. Although the timing report shows routing dominates the path, that does **not** prove a manual placement constraint will help; locality is not being treated as a fix without a controlled constraint experiment.

## Next candidate: delayed acceptance event

The first RTL candidate with a direct timing prediction is to register the producer’s one-bit word-accepted event and update the wide budget counter from that delayed event. Prediction: `narrow_enable_f` and `analog_burst_active` disappear from the counter D mux, while the counter’s existing decrement pipeline remains intact.

This candidate is not approved for fitting yet. The one-cycle event delay must first pass the packed continuous-renewal and single-shot completion tests, because an uncorrected delay could admit one extra word or move the done toggle.

### Measured result

The implementation compiled, but the full seed-30 fit rejected it:

- `fast_clk`: **-0.049 ns -> -0.491 ns**, TNS **-4.732 ns**
- `sdram_core_clk`: **+0.380 ns -> -0.309 ns**
- Logic elements: **7,868 -> 7,881**
- Registers: **4,788 -> 4,789**

The delayed-event implementation was reverted. The added register did not buy timing because the remaining counter/decrement routing and new control fan-out dominated. This candidate is closed; do not retry it without a different counter representation or a proven legal timing boundary.

## Compression ablation: remove analog delta-packing only

As a controlled resource experiment, the analog `delta_calc` + `analog_packer` half of `mso_capture` was temporarily elided while digital RLE remained active.

Result:

- Logic elements: **7,868 -> 7,556**
- `fast_clk`: **-0.049 ns -> +0.129 ns**
- `sys_clk`: **+0.244 ns -> -0.190 ns**

This identifies the analog compressor as the main congestion lever, but deleting it is not a valid product fix because it creates a system-clock violation and removes analog compression. The next implementation must reduce the analog path while preserving its interface and lossless behavior.

## Functional baseline regressions

Before changing the analog path, the focused format tests were run from the restored baseline:

```text
ghdl -r --std=08 tb_analog_packer --stop-time=20us
  PASS: bit-exact W=5/W=8 payloads and both DRAIN branches

ghdl -r --std=08 tb_mso_capture_probe --stop-time=250us
  PASS: analog_words=5621 digital_words=15076

ghdl -r --std=08 tb_mso_full_roundtrip --stop-time=250us
  PASS: 2680 packed words across IDLE, TOGGLE, and CYCLE sections
```

These are the minimum functional gates for the next analog resource experiment. The next candidate must preserve the 16-bit packed word format, analog output production, digital RLE production, and both backpressure/drain behaviors before it is allowed into a full fit.

## Rejected candidate: reduce analog accumulator width

The analog packer accumulator was reduced from 26 to 25 bits. The width proof is sound: the maximum state is 14 residual bits plus one 11-bit chunk, so bit 24 is the highest required bit. All focused functional tests remained identical.

The fit nevertheless regressed:

- Logic elements: **7,868 -> 7,892**
- Registers: **4,788 -> 4,786**
- `fast_clk`: **-0.049 ns -> -0.062 ns**
- `sys_clk`: **+0.244 ns -> -0.053 ns**
- `sdram_core_clk`: **+0.380 ns -> -0.015 ns**

The change was reverted. Removing one accumulator bit is too small to overcome placement movement at 98% utilisation and is not a viable closure strategy by itself.

## Rejected candidate: explicit child AREA directives

The build already assigns `OPTIMIZATION_TECHNIQUE AREA` to `mso_capture`. Temporary explicit AREA assignments were added for `analog_packer` and `delta_calc` to test whether the child entities were escaping that setting.

The fit was identical to baseline:

- Logic elements: **7,868**
- `fast_clk`: **-0.049 ns**
- `sys_clk`: **+0.244 ns**
- `sdram_core_clk`: **+0.380 ns**
- `analog_packer`: **301 LEs**

The directives were reverted. Quartus is already applying the effective area strategy to these children; further QSF area annotations are not a lever.

## Seed-44 verification

The build documentation claimed that seed 44 closed the full mixed-signal image. A fresh seed-44 fit on the current committed HDL disproves that claim:

- Logic elements: **7,894 / 8,064**
- `fast_clk`: **-0.502 ns**, TNS **-5.443 ns**
- `sys_clk`: **-0.046 ns**, TNS **-0.506 ns**
- `sdram_core_clk`: **+0.081 ns**
- `fast_clk` hold: **+0.305 ns**

Seed 44 is rejected. The build-flow documentation must not present it as a timing-closed full-profile seed.

## Fresh eight-seed full-profile sweep

The current full RTL and constraints were swept across seeds 21, 30, 5, 12, 42, 7, 3, and 17. All values below are slow 1200 mV / 85 C setup slack in ns:

| Seed | sys_clk | fast_clk | sdram_core_clk | Chip out | LEs |
|---:|---:|---:|---:|---:|---:|
| 21 | -0.263 | -0.158 | -0.077 | +1.098 | 7,887 |
| 30 | +0.244 | -0.049 | +0.380 | +1.098 | 7,868 |
| 5 | -0.065 | -0.676 | -0.049 | +1.098 | 7,899 |
| 12 | +0.246 | -0.382 | +0.115 | +1.098 | 7,907 |
| 42 | -0.374 | -0.339 | +0.072 | +1.098 | 7,899 |
| 7 | +0.175 | -0.151 | -0.176 | +1.098 | 7,879 |
| 3 | +0.267 | -0.413 | -0.033 | +1.098 | 7,898 |
| 17 | -0.361 | -0.103 | +0.101 | +1.098 | 7,856 |

Seed 30 is the best of this sweep by worst-clock slack, but no tested full-profile seed closes all setup clocks. The historical 94%-LE table is obsolete for the current HDL.

## Fitter-setting test: `OPTIMIZATION_MODE SPEED`

This test was rejected before fit. Quartus 18.1 does not accept `SPEED` as an `OPTIMIZATION_MODE` value; the legal value is `Aggressive Performance` (along with `Balanced`, `Aggressive Area`, and power variants). No timing or resource result was produced. The build script was restored to `Balanced`.

The legal `Aggressive Performance` setting was then tested. Analysis completed, but the fitter rejected the design before timing signoff:

- Required LABs: **538**
- Available LABs: **504**
- Result: **fit failure**

This confirms that fitter-side performance optimization increases area beyond device capacity; `Balanced` remains the only viable current setting.

## Fitter-setting test: physical combinational synthesis

The QSF was temporarily changed to enable `PHYSICAL_SYNTHESIS_COMBO_LOGIC` with register duplication and retiming still disabled. The fit completed, but regressed sharply:

- Logic elements: **7,868 -> 7,961**
- `fast_clk`: **-0.049 ns -> -0.861 ns**, TNS **-3.833 ns**
- `sys_clk`: **+0.244 ns -> +0.731 ns**
- `sdram_core_clk`: **+0.380 ns -> +0.518 ns**

The setting was reverted. Physical combinational synthesis consumes the remaining logic budget and damages the 200 MHz path; the existing OFF setting is validated.

## Fitter-setting test: physical register retiming

The QSF was temporarily changed to enable `PHYSICAL_SYNTHESIS_REGISTER_RETIMING` while keeping combinational physical synthesis and register duplication disabled. The run compiled through analysis and synthesis, but the fitter failed:

- Required LABs: **505**
- Available LABs: **504**
- `fast_clk`: **-0.049 ns**
- `sys_clk`: **+0.244 ns**
- `sdram_core_clk`: **+0.380 ns**
- `Total logic elements`: **8,021 / 8,064**
- `Total registers`: **4,840**

The retiming setting was reverted. It did not improve the slow-clock slack and pushed the design one LAB beyond device capacity.

## Fitter-setting test: physical register duplication

The QSF was then temporarily changed to enable `PHYSICAL_SYNTHESIS_REGISTER_DUPLICATION` with combinational physical synthesis and retiming still disabled. The build completed successfully, but the result matched the baseline exactly:

- `fast_clk`: **-0.049 ns**
- `sys_clk`: **+0.244 ns**
- `sdram_core_clk`: **+0.380 ns**
- Logic elements: **7,868 / 8,064 (98%)**
- Registers: **4,788**

The duplication setting was reverted. It did not move the critical path or reduce congestion enough to change the fit outcome, so it is not a useful closure lever for this design.

## Rejected candidate: isolate FAST sample budget into `fast_capture_budget`

The FAST-speed writer was temporarily wired through the existing `fast_capture_budget` helper so the wide counter lived outside the hot process and the writer only saw one-bit budget-open and consume signals.

The fit compiled successfully, but timing regressed sharply:

- `fast_clk`: **-0.049 ns -> -1.016 ns**, TNS **-42.940 ns**
- `sys_clk`: **+0.244 ns -> +0.472 ns**
- `sdram_core_clk`: **+0.380 ns -> +0.276 ns**
- Logic elements: **7,868 -> 7,861**
- Registers: **4,788 -> 4,769**

The critical path remained the FAST writer budget cone from `narrow_enable_f` / `analog_burst_active` into `sample_remaining[17:18]`, just with much worse slack. This candidate was rejected and reverted.

## Rejected candidate: convert FAST sample budget to local `unsigned`

The FAST-speed writer was temporarily rewritten to keep the budget counter as local `unsigned` signals inside `gen_fast_speed`, with the intention of shrinking the wide `natural` compare/decrement cone in place.

The build completed successfully, but the result regressed versus the baseline:

- `fast_clk`: **-0.049 ns -> -0.376 ns**
- `fast_clk` TNS: **-0.097 ns -> -0.717 ns**
- `sys_clk`: **+0.244 ns -> -0.167 ns**
- `sdram_core_clk`: **+0.380 ns -> +0.140 ns**
- Logic elements: **7,868 -> 7,943**
- Registers: **4,788 -> 4,788** (fit summary reports `4,768` dedicated logic registers)

The critical path did not change in kind: it still runs through the FAST writer budget cone, now reported on `sample_remaining_u[1]~8` with `analog_burst_active~0` still in the same neighborhood. This candidate was rejected and will be reverted.

## Rejected candidate: split analog frame budget out of the FAST sample counter

The FAST-speed writer was temporarily given a separate analog frame counter so the analog burst state would no longer sit on the wide `sample_remaining` D path.

The build did not make it to timing signoff: the fitter needed **506 LABs** on a **504-LAB** device, so the design failed fit before any timing result could improve. This candidate was therefore rejected and reverted.

## Rejected candidate: delayed analog frame accept event

The analog burst path was rewritten to raise a one-bit delayed accept event instead of touching the wide sample budget directly on the frame-start cycle.

The build compiled successfully, but timing regressed hard:

- `fast_clk`: **-0.049 ns -> -0.628 ns**
- `fast_clk` TNS: **-0.097 ns -> -10.682 ns**
- `sdram_core_clk`: **+0.380 ns -> +0.181 ns**
- `sys_clk`: **+0.244 ns -> +0.346 ns**
- Logic elements: **7,868 -> 7,938**
- Registers: **4,788 -> 4,794**

The fast-clock cone stayed in the same neighborhood but got materially worse, so this candidate is rejected and will be reverted.

## Rejected candidate: collapse dead sample-count staging

The FAST-only `samples_div6` register bank and its `samples_div` staging shadow were removed, with the pclk shadow reading the source count directly in each mode.

The build still compiled to exactly the baseline timing/resource result:

- `fast_clk`: **-0.049 ns**
- `sys_clk`: **+0.244 ns**
- `sdram_core_clk`: **+0.380 ns**
- Logic elements: **7,868 / 8,064**
- Registers: **4,788**

Quartus had already optimized the dead staging away, so this cleanup did not buy useful headroom. Rejected.

## Successful diagnostic: FAST_RAW_BUILD / RawOnly

The explicit raw-only profile, which elides the MSO bit-pack capture pipeline, was compiled as a timing diagnostic.

This profile closed timing cleanly:

- `fast_clk`: **+0.249 ns**
- `sys_clk`: **+0.459 ns**
- `sdram_core_clk`: **+0.316 ns**
- Logic elements: **7,293 / 8,064 (90%)**
- Registers: **4,172**

This shows the raw capture core can meet timing, and the remaining closure problem lives in the mixed-signal / compression portion of the design rather than the basic FAST capture path.

## Successful full-build closure

The mixed-signal build was taken back from the raw-only diagnostic state and re-closed by tightening the hot fast-clock cones instead of deleting functionality:

- added an extra commit stage in `analog_packer` so the block index update is no longer on the same edge as the emit decision,
- split the `analog_packer` sample read from the mask stage with an extra register boundary,
- simplified the `digital_rle` round-robin selector into straight-line priority logic,
- reduced the FAST async FIFO depth from 1024 to 512 to trim the pointer/full-detect cone,
- added a narrow-word pending multicycle constraint for the write-data skid path,
- and added the missing narrow-enable multicycle coverage for `sample_remaining`.

Final post-fit STA result on the full mixed-signal build:

- `fast_clk`: **+0.097 ns**
- `sys_clk`: **+0.459 ns**
- `sdram_core_clk`: **+0.316 ns**

That is the actual product fix: full functionality preserved, no raw-only shortcut required, and timing now closes.

## Rejected experiment (2026-11-18): fixing the two worst cones at seed 16

Starting point: seed 16, 8,014/8,064 LEs, 504/504 LABs, worst slow-85C setup
`sys_clk` +0.043 ns (`rx_payload_header[0] -> rsp_buf[2][3]`, CMD_READ_REG's
register-address case; next path +0.237) and `fast_clk` +0.047 ns
(`pretrig_tick_cnt -> narrow_shift_r`; next path +0.121).

Changes tried together: a registered, cycle-exact `pretrig_tick_cnt < 8` flag
computed from the counter's next value, and a 2-cycle setup multicycle from
`rx_payload_header` to the dispatcher's registers (valid: EXEC runs only after
pkt_ok, at least two SPI bytes after the header bytes are written).

Result: both cones left the top of the report, but the critical paths moved
elsewhere (analog_packer `delta_valid -> acc`, `aword_idx -> fifo_wdata`,
`cap_stop -> row_r`). Twelve seeds (16, 7, 30, 23, 11, 21, 5, 17, 2, 20, 12,
42) all failed; the best was -0.022 ns. Without the changes, 3 of 21 seeds had
closed. Both changes were reverted.

Lesson: at 504/504 LABs a narrow cone fix does not buy margin; any edit
reshuffles placement and the slack distribution is dominated by the fitter
seed. Margin has to come from freeing LABs, not from cone-by-cone fixes.


## Rejected experiment (2026-11-18): page-mode SDRAM reads

Idea: SDRAM_Controller precharged the row after every single read (ST_RD_DATA
-> ST_PRE2), so sequential reads in one 256-word row paid activate + tRCD +
precharge each time (~7 of ~18 cycles). Change tried: leave the row open after
a read; on the next read with the row open, wait one cycle (ST_RD_CHK, because
same_row_buf_a is registered one edge after buf_a and pend_rn are set) and go
straight to ST_RD on a hit, else precharge as before. Refresh, cross-row reads
and capture bursts already precharge an open row. The page-mode command was
correct: s_addr defaults to col_r and s_ba to active_bank every cycle.

Correctness was fine: all SDRAM/readback testbenches passed, and the board
row-integrity probe (host/debug/readback_row_integrity_probe.py: a ~1 MHz CH0
square wave captured at 100.2 MS/s, every run checked against the measured
half period, so a wrong-row read breaks a run) passed for raw, rle and
delta_rle on two 4M-sample captures.

Throughput got worse on the same board minutes apart: live rle with
16384-sample windows 4.4-4.9 -> 4.0-4.2 MS/s; 1M-sample readback rle 5.6 ->
5.1-5.3 MS/s and raw 1.15 -> 0.83 MS/s. So read latency is not the limit; a
plausible cause (not confirmed) is that open rows make every capture write
burst and refresh precharge first. Timing also suffered: with the MOSI change
it closed 0 of 6 seeds (best -0.030 ns). Reverted.

Lesson: a full burst-read redesign (B1) is not justified by this data; the
readback/live ceilings are not set by per-read SDRAM latency alone.

## Rejected (2026-11-18): live rle read-ahead and the MOSI second stage

Two changes passed their unit tests and testbenches and the short board probes,
but failed the codec suite (Tests 34-39), so both were removed. Isolating
them on the board (same codec suite each time):

| Image | Driver without read-ahead | Driver with read-ahead |
| --- | --- | --- |
| seed 16 (shipped) | 42/42 pass | fails |
| seed 30 + MOSI second stage | fails | fails |

- Host read-ahead: when the ring held two or more windows, stream_ring_capture
  asked for up to 16384 samples in one RLE stream and split them into windows.
  It lifted 4096-sample windows from ~2 to 3.34 MS/s lossless on a healthy
  stream, but past the ceiling (10 kHz source at 12 MS/s in Test 35) the
  stream broke down and stayed broken for the rest of the session: later live
  rle windows had every sample's bits changing (word misalignment) and
  compressed readback was marked unsupported. A likely cause, not confirmed,
  is long streams being cut short and leaving the FPGA readback/stream state
  dirty (the teardown hazard the driver already documents for raw streams).
  The batched delta_rle decode from the same commit is unaffected and kept.
- MOSI second stage (`mosi_d2`, sampling MOSI one fast_clk cycle earlier for
  more late margin; see TIMING_REPORT_SUMMARY.md): closed timing at seed 30
  (+0.049 ns) and passed the full suite 428/429 (the 1 being the intermittent
  LIS3DH I2C NACK seen on other images too), but the codec suite failed the
  same way even without read-ahead. Whether the MOSI change or seed 30's
  placement is responsible was not separated. The board was reflashed to the
  seed-16 image (POF dca287b6...).

Lesson: run the codec suite (it overloads the live stream on purpose) before
accepting any change to the live path or the SPI front end; short probes at
healthy rates do not exercise recovery from overload.

## Held back (2026-11-18): gating the LIS3DH bus on Accel_Attach

The intermittent "LIS3DH WHO_AM_I over I2C @50kHz: no response/NACK" (about 3
of 11 full-suite runs) has a found and reproduced cause: OLS_SDRAM_Top drives
SEN_SPC/SEN_SDI for every generator burst (`SEN_SPC <= gen_scl when gen_busy
= '1'`), so UART/SPI tests on the MKR/PMOD pins clock random I2C traffic into
the sensor, which can be left holding SDA low. host/debug/lis3dh_stuck_bus_probe.py
reproduces it 5/5. The host now recovers with an I2C bus clear and one retry
(committed, verified 5/5 on the board).

The root fix, gating SEN_CS/SEN_SDI/SEN_SPC on gen_accel_attach (set by every
accelerometer path in the driver), works: host/debug/lis3dh_isolation_probe.py
shows a non-attach burst reaching the sensor 5/5 on the shipped image and 0/5
with the gating, and all 75 testbenches pass. Seed 2 closed timing (+0.054 ns).
But that image failed the codec suite exactly like the seed-30 MOSI image:
after Test 35's overloaded live rle cases the live stream stays broken
(word-misaligned windows, compressed readback marked unsupported). Of the
three images built and tested on 2026-11-18 only seed 16 (the shipped one,
POF dca287b6...) passes, with identical host code, so the gating is held back.
Note also that hw_validation Test 8's "Bit_Engine RX FIFO matches UART
symbols" oracle only passes because UART bursts are echoed through the
sensor's SDA pin (the default Bit_Engine RX source); with the gating it has
nothing to read and must become informational, as its comment already says.

Open question for whoever picks this up: what makes the live stream fragile
after overload on seed 2 and seed 30 but not seed 16? It is not the SPI MOSI
sampling skew (seed 16 samples MOSI later than seed 2: SCK-MOSI pin-to-register
skew 1.31 vs 0.67 ns at slow 85C). Suspects are paths STA does not time: the
asynchronous clock-group crossings in the stream/readback path (ring cursor
snapshot, response FIFO, raw_comp FSM) and the stream teardown hazard the
driver already documents. Until it is found, any new image must pass the
codec suite before it ships.

## Found (2026-11-19): the live-stream breakdown was a host capability latch

The "live rle never recovers after an overload sweep" behaviour above is not a
damaged image and not the stream teardown hazard: it is `stream_ring_capture`
remembering a *rate* symptom as an *image capability*.

`OLSDeviceSPI.stream_ring_capture` set `_rle_stream_supported = False` on
either of two overload symptoms (16 consecutive resyncs without a delivered
window, certain at 30 MS/s; or any stream `RuntimeError`/`OSError`) and every
later call consulted that latch before probing. Only the accelerometer reader
ever cleared it, and `reset()` cleared neither it nor
`_compressed_block_reads_supported`. So the first over-driven case in
hw_validation Test 35 pinned every later live read in the process to the
block-read fallback: Test 37 then measured the fallback's data, Test 38 its
rate (a window per resync, not a sample rate), and Test 39 inherited whatever
the fallback's own probe had cached. `dev.reset()` could not clear it, which
is why the suite never recovered inside a run.

Board evidence (seed 16, POF dca287b6..., codec suite): with a 30-pass repro of
Test 35's rle case plus a bit-exact check after every case, pass 8 case 45
(10 kHz source @16 MS/s) stalled for the full 6 s case watchdog (573440
samples over 140 windows) and every one of the remaining 150+ cases ran with
`rle_supported=False`, while the bit-exact check kept passing: the fallback's
data is correct, only the transport and the rate change. With the latch scoped
to its own call, an over-driven case that degrades inside itself is re-probed
by the next call (10 kHz @30 MS/s case: overruns=1633, next case
`rle_supported=True`), and three consecutive codec runs pass 42/42.

Four things were established while chasing this:

- The wire is pair-aligned. `host/debug/rle_stream_alignment_probe.py` records
  the bytes after every stream ACK on a healthy 1 MS/s stream: all 30 windows
  start with the serializer's seeded `0000` idle word at the ACK's own end
  offset (`ack_end=34`) and the decoder's leading skip is 2 or 4 bytes, never
  odd. A one-byte leak would also raise "decoded past requested sample count"
  for the Test 37 square wave rather than silently misalign it (checked
  against synthetic pair streams), so a byte handoff bug is not the
  misalignment mechanism either.
- The misaligned-window state itself was never reproduced: about 340 overload
  cases plus three codec runs ended with `bad runs=0` and
  `other-bit changes=0`, so the mechanism behind those windows remains open.
  It is not the fallback's data either: the block fallback returns bit-exact
  windows; what a negative latch changed was the transport (stream vs block)
  and the rate, which is what Tests 38 and 39 measured. The remaining
  suspects are the untimed asynchronous crossings named above (ring cursor
  snapshot, response FIFO, raw_comp FSM); a seed sweep that closes timing is
  necessary but would not rule them out, because STA does not time those
  paths.
- The stall itself is bounded and transport-neutral: the same 6 s stall
  appeared in a delta_rle (block-read) case of a healthy codec run and the
  next case ran at full rate. It is a host read that waits for a response the
  FPGA never sends; the case watchdog releases it and no state survives now.
- A cut-short stream does leave readout state behind, but only at sample
  granularity: `host/debug/live_rle_cut_short_probe.py --control` shows both
  held-CS transports byte-identical to a block read of the same frozen range
  (6/6, sample offset 0), while after one cut the next read starts 230-235
  (rle) or 297 (raw) samples late and stays there (stable over 6 iterations,
  never an odd byte shift). The response FIFO still holds words of the
  abandoned request because the CS-rise drain stops on the first empty cycle
  and the SDRAM readout is not cancelled. That offsets the first window after
  an aborted read; it cannot produce word misalignment.

The reverted live read-ahead therefore was not the cause either: it multiplied
how often a multi-window stream was cut short, but the permanence was the
latch, and its per-window data path was the same one that passes today.

## Shipped (2026-11-23): LIS3DH bus gating on Accel_Attach

The gating held back above failed the codec suite only because of the host
stream-capability latch fixed in e239d20, not because of the RTL. With that fix
the same seed-2 image (POF 0d9fe1d8...) passed the codec suite 42/42 three
times in a row and the full suite 427/427, and the isolation probe shows 0/5
non-accelerometer bursts reaching the sensor. It is the current image. The
seed-30 MOSI second stage was rejected on the same latch-confounded evidence
and could be re-tested the same way.

## Shipped (2026-11-23): cancel the readout when CS ends a raw stream early

The leftover-sample mechanism described above is fixed in RTL. On the CS rise
that ends a raw stream (one that issued an SDRAM readout since the last CS
rise) OLS_Interface toggles Blk_Rd_Cancel_Tog, the FLA drops the stream, its
pending read and any word written in that cycle, and the residual drain runs
until the next command has left IDLE instead of stopping on its first empty
cycle. The drain also pops every other cycle: the GHDL dcfifo model showed the
old back-to-back pops reading an empty FIFO after the last word.

The first version held the drain with a 5-bit counter; 4 of 9 seeds then
needed 505 of the 504 LABs. Tying the drain's end to the next command costs
almost nothing, and seed 42 closes with more margin than seed 2 (fast_clk
+0.089, sdram_core_clk +0.151, sys_clk +0.332). On the board the cut-short
probe went from 6/6 offset (rle 247, raw 297 samples) to 12/12 byte-identical
with offset 0; codec suite 42/42 three times, full suite 427/427.

## Measured (2026-11-23): synchroniser MTBF on seed 42

Quartus's metastability report (report_metastability on the seed-42 netlist)
finds 180 synchroniser chains, shortest 2 registers, and puts the design's
worst-case MTBF at 313 s (typical-silicon MTBF over 10^9 years). The weak
chains are all dcfifo gray-pointer synchronisers on the write side (ws_dgrp,
the read pointer crossing into the write domain): live_fifo (sys_clk into
fast_clk) and afifo, with worst-case MTBF of 0.0 years. The worst chain has
3.877 ns of settling time on its first register and 0.506 ns on its second,
which is what placement leaves at 99% fill. The response FIFO (rdfifo) chains are
better (worst 0.009 years). 57% of chains (hand-built toggles and
quasi-static configuration buses) are not calculated, which is expected for
non-dcfifo crossings that Quartus does not recognise as synchronisers.

So a shallower FIFO synchroniser (delaypipe 4 to 3, an area idea) is ruled
out; the useful direction is one more stage.

- Rejected: SYNCHRONIZER_IDENTIFICATION AUTO. Seed 42 compiles bit-identically
  (same LEs, same slacks, same 313 s): identification was already effectively
  on for these chains.
- Rejected: AUTO_RESOURCE_SHARING ON. 8,039 LEs (+13) and setup -2.561 ns on
  fast_clk at seed 42.
- Does not fit: wrsync and rdsync delaypipe 5 on live_fifo and afifo. 10 of 12
  seeds need 505-506 LABs; the two that fit miss timing (-0.147, -0.426 ns).
- Write side only on both FIFOs (wrsync_delaypipe 5 on live_fifo and afifo,
  rdsync 4), with the MOSI second stage: fits on every seed (8,012-8,048 LEs)
  but 0 of 40 seeds close (best -0.011 ns).
- Write side on live_fifo only, with the MOSI second stage: 1 of 44 seeds
  closes (seed 1). Shipped; see below.

The hand-built crossings were checked by reading the RTL rather than adding
max-delay constraints. The ring-index snapshot is safe by protocol: Index_Hold
is high for the whole frame body, the snapshot is frozen two pclk cycles
later, and the dispatcher samples it only in EXEC, microseconds later. A blanket
replacement of set_clock_groups with per-path max-delay constraints would add
placement pressure for no checked benefit, so it was not done.

## Found (2026-11-23): the 6 s live-stream stall was a host livelock

The occasional live case that delivers almost nothing until its 6 s watchdog
(3 of 297 in three codec runs, all at 16 MS/s, in raw, delta_rle and rle) is
not the FPGA. OLS_RING_TRACE on a reproduced case shows 5,650 consecutive loop
iterations with next == oldest and no window delivered. With the ring full the
index snapshot reads producer - oldest = 4,194,305, one more than the ring
holds (producer can step on an accept where oldest does not), and
safe_resync_cursor treated anything over 4,194,304 as an inconsistent read
and returned Oldest: the cell the writer overwrites next. The reader was then
lapped again before its read finished, forever. Accepting count + 1 as a full
ring (7dcb8b7) fixes it: board A/B, 120 cases at 16 MS/s each, 7 stalls before,
0 after, with every case overrunning (so every case took the resync path).

## Shipped (2026-11-23): live rle read-ahead, re-tested

The read-ahead rejected on 2026-11-18 is back (4b2cf7c): both things that broke
it are fixed (the session-wide capability latch, e239d20, and the stale
response FIFO after a cut-short stream, f82e808). Codec suite 46/46 three
times with it on seed 42. Same-process A/B: 4096-sample live windows go from
2.07-2.21 to 4.00-4.38 MS/s, and 4 MS/s becomes lossless; 16384-sample windows
are unchanged.

## Measured (2026-11-23): raw readback is at the USB transport's limit

Raw block readback of 1M samples spends 98% of its time waiting on the I/O
thread (cProfile), not in Python. Each 1024-byte block occupies a 1,228-byte
slot (12-byte request, 160-byte latency gap, 1,056-byte response slot), 83%
efficient; but reading the same range through 16384-sample held-CS raw streams,
which pay the latency once per request, is no faster (1.10 vs 0.93-1.18 MS/s).
Both land at about 2.2 MB/s through the FT2232H, against 3.75 MB/s nominal at
30 MHz SCK, so the limit is the MPSSE/USB path rather than the framing. No
host change was made; compressed readback (rle 4-5x) remains the way past it.

## Shipped (2026-11-23): MOSI second stage and a live_fifo synchroniser stage (seed 1)

The seed-1 image (e853e9d) samples MOSI from mosi_d2 (about 7 ns of late margin
at 30 MHz instead of 1.5-2.5 ns) and gives live_fifo's write-side pointer
synchroniser a third register. Built in hdl/proj: all 66 timing checks pass,
worst setup +0.026 ns (fast_clk; the sweep's copy of the same seed placed at
+0.047), 8,035 LEs. Metastability: worst live_fifo chain 0.0 -> 227 years;
design worst-case 313 s -> 1,930 s, now set by afifo. Board, through
flash_and_verify.ps1: cut-short probe 12/12, codec suite 46/46 x3, full suite
431/431 (8 jumper skips), no stalled live case in 396. The 2026-11-18 rejection
of the MOSI stage does not reproduce: that codec failure was the host latch.

The trade is timing margin: seed 42 had +0.089 ns worst setup, seed 1 has
+0.026 ns. Both pass at the slow corner; the gain is input-sampling margin on
the one untimed SPI path and a stronger synchroniser on the live stream.

## Rejected (2026-11-24): a fifth afifo synchroniser stage with the rest unchanged

Capture FIFO afifo rdsync/wrsync_delaypipe 4/4 -> 5/5, hoping to lift the
design's worst-case MTBF (set by afifo on seed 1). Of seeds 1-15, 12 did not
fit (505-506 of 504 LABs). Seed 10 closed at +0.070 ns with 8,046/8,064 LEs
(100%), but the worst-case MTBF was only 3,930 s because the worst chain moved
to rdfifo. Not adopted.

## Shipped (2026-11-24): seed 52, same RTL

The flashed image is now seed 52 of the same RTL as the seed-1 image (e853e9d),
built from a clean Quartus database. Slow 85 C setup slack: sys_clk +0.232 ns,
fast_clk +0.094 ns, sdram_core_clk +0.098 ns (worst +0.094 ns; seed 1 was
+0.047 ns: sys_clk +0.047, sdram_core_clk +0.096, fast_clk +0.103); 8,003 of
8,064 LEs. POF SHA-256
`87771D0A1E75ACF22C1802706F7EB84D219ABDBF93DF04FD97FC17E15A02967C`, programmer
checksum `0x01DE87CA`, assembler checksum `0x0058826E`. A sweep of seeds 1-55
on this RTL closed timing only at seeds 1 and 52.

Metastability (report_metastability, worst-case silicon, slow 85 C): design
worst-case MTBF 608 s on seed 52 (seed 1: 1,930 s; seed 42: 313 s); typical
silicon about 10^9 years on all. Seed 52 was chosen for timing margin: a setup
miss corrupts data, while the worst MTBF chains are Gray-coded dcfifo pointers,
where a late resolution only delays a full/empty flag by a cycle.

Build reproducibility: a stale Quartus database made a local seed-1 build close
at +0.026 ns instead of the sweep's +0.047 ns. compile.ps1 now always starts
from a clean database, and a local build reproduces the sweep POF byte for byte
(verified for seeds 10 and 52).

Board (2026-11-24), flash_and_verify.ps1: all steps passed (cut-short probe,
codec suite 46/46 three times, full suite 431/431 with 8 skips for the missing
jumper fixture). Other modes: new 126/126, analog 3/3, accel 6/6, soak 4/4 (60 s
live rle at 3.34 MS/s, lossless); jumper 5 skipped (no jumper fitted). Live rle
sustained 3.335-3.368 MS/s. Live browser hardware e2e (Playwright against the
board): 39 passed, 1 skipped, including all 5 hardware feature tests. The
opt-in `uart` mode cannot pass on this image, which has no UART (the FT2232H
channel is driven as SPI); its port enumeration used glob('COM*'), which never
finds ports on Windows, and now finds the FT2232H VCP (COM4), which gets no
reply.

## Superseded (2026-11-25; itself superseded 2026-11-26 by seed 55, seed 24, then seed 6): seed 7 on RTL with four bug fixes

The seed-52 image above is superseded by seed 7 built from new RTL (ee664b8).
Four bugs fixed: (1) the core never connected the FLA's Index_Hold input, so the
ring-index snapshot hold added in 1dfb694 never applied and status reads could
tear the 32-bit producer/oldest/newest indices across clock domains; (2)
live_fifo_overflow (fast_clk) was read without its synchroniser in two sys_clk
dispatcher branches; (3) the mso_capture reset was "not armed_i", a sys_clk level
used unsynchronised as a fast_clk reset and released at arm, so with a hardware
trigger the FLA held Packed_Ready low until Run, the analog packer stalled on its
first block and dropped deltas, and the first frames after the trigger carried
data from arm time (it now follows the FLA's fast_clk Run through the new
Packed_Run_F port); (4) READ_REG REG_FLAGS now returns bit 20 (packed mode). New
testbench hdl/tb/tb_top_wiring.vhd checks these through the real top level and
fails on the old RTL; GHDL 76/76. Host guard (cbd2e4c): uncached REG_FLAGS
read-modify-writes restore bit 20 from the MODE_PACKED_MSO shadow, so older
images that do not read bit 20 back keep packed mode.

Sweep of seeds 1-55 on the new RTL: seeds 7, 11 and 1 close timing (+0.114,
+0.089, +0.075 ns worst setup); 22 seeds need 505 of the 504 LABs (no fit); the
rest have negative slack. The old RTL fitted on all 55 and closed on 2 (1 and
52). Seed 7 was shipped: built 2026-11-25, Quartus Prime Lite 25.1, full
mixed-signal profile (FAST_SPEED=true, FAST_RAW_BUILD=false); POF SHA-256
`8D8A23ADD2A373A87FCBAAEC93479EB34B331C089C59985E3E4C69D21E89FF05`, programmer
checksum `0x01DDE292`, assembler checksum `0x005888C6`. A clean local build
(compile.ps1 -Seed 7) reproduces the sweep POF byte for byte; compile.ps1 and the
QSF default to seed 7. 8,013/8,064 LEs (99%), 5,188 registers, 504/504 LABs.

Slow 1200 mV 85 C setup slack: sys_clk +0.526 ns, fast_clk +0.204 ns,
sdram_core_clk +0.114 ns, SDRAM_CHIP_CLK_OUT +1.098 ns, SPI_SCK_EXT +11.133 ns
(seed 52 on the old RTL: +0.232 / +0.094 / +0.098). Slow-corner hold: fast_clk
+0.315, sdram_core_clk +0.317, sys_clk +0.338, SPI_SCK_EXT +0.394,
SDRAM_CHIP_CLK_OUT +1.808; fast 0 C hold: fast_clk +0.108, sdram_core_clk
+0.109, sys_clk +0.121, SPI_SCK_EXT +0.166. All 66 timing checks positive.
Metastability (report_metastability, worst-case silicon, slow 85 C): design MTBF
1,210 s (seed 52 was 608 s); typical silicon about 10^9 years.

Board (2026-11-25/26), D1-D2 digital jumper and MCP4725 DAC fitted:
flash_and_verify.ps1 -ExpectedChecksum 0x01DDE292 with
HW_VALIDATION_JUMPER_PRESENT=1: all steps passed (checksum, cut-short probe,
codec 46/46 three times, full suite 449/449 with 0 skipped; jumper discovered
2 -> 1). new 126/126, analog 3/3, accel 6/6, soak 4/4. MCP4725 through the
backend API: codes 0, 2048, 4095 and 400, 3600, 2048 all acknowledged, AIN4
within 6 mV of expected; 1 Hz 16-step sine passed (actual 0.9997 Hz,
0.2007-3.1046 V, max error 6.8 mV). An unattended run with
HW_VALIDATION_JUMPER_PRESENT unset does not look for the jumper, so a fitted
adjacent D1-D2 jumper makes Test 15b (crosstalk) report CH2->CH1 at 100% and
fail (430/431 on 2026-11-25; 449/449 with the variable).

## Measured and changed (2026-11-24): raw readback through held-CS raw streams

The 2026-11-23 measurement above (raw readback at the transport's limit) held
for the framing it tested; reading through held-CS raw streams (755240a) takes
raw readback from about 1.15 to about 1.5 MS/s (+29%). The FT2232H MPSSE link
carries 3.3 MB/s at 30 MHz SCK; throughput is set by the number of USB round
trips (about 1-2 ms each), not the wire.

Related host fixes the same day: the live rle stream chunk scales with the
request (half the samples, 1,024-8,192 B; live rle on a busy source x2.4), and
batched compressed reads learned their reply slot relative to the request gap,
so a stale block latency made the first rle readback after a raw-stream
readback redo a batch. The slot now keeps its window when the gap changes
(first rle readback after a raw stream 4.0-4.25 -> 4.75-4.9 MS/s). Hardware
Test 39 now requires rle >= 2.5x raw (about 3.2x on the first read, about 4x
after), timing two rle reads and keeping the faster; Test 40 forces its small
chunk through rle_stream_chunk_bytes.

Ring cursor check: a frozen ring reports producer - oldest = N, occasionally
N+1 (more often while capture runs). It is not a data bug: readers start at
max(oldest, producer - n).

## Superseded (2026-11-26): area recovery, seed 55

Aim: more LAB headroom, so that a seed sweep closes more often (the seed-7 RTL
closed 3 of 55 and 22 did not fit). Tier 1 of docs/fpga-architecture-review.md,
four commits (c85153a, e60b1de, ea5eb4d, 6eb736c), no host-visible change:
ADC_Controller cmd_channel bit 4 held at 0 (drops the ADC averaging and
recalibration logic), Bit_Engine no_rw_check on the generator TX RAM,
spi_packet_rx single CRC cone, rle_compressor pend_val removed,
Generic_Pattern_Trigger one mux per lane and a count-down bit timer,
Fast_Logic_Analyzer_SDRAM dead FAST_SPEED branch removed with simpler ring
addressing and snapshot-derived Oldest/Newest/Overrun, and two OLS_Interface
register copies removed. The pattern-trigger change is checked by the new
tb_pattern_trigger_equiv (previous implementation beside the new one, 400 random
configurations, 6,512 triggers, 0 mismatches); GHDL 77/77.

Result: quartus_map estimate 9,836 -> 9,371 LEs (465 fewer). Sweep of seeds 1-55
on 6eb736c: 21 close timing (was 3 of 55), 34 have negative slack, 0 fail to fit
(was 22). Best: seed 55 +0.335 ns worst setup, seed 48 +0.300, seed 43 +0.274.
Seed 55 was shipped (POF SHA-256 `AFF621F5...ECBAF2`, programmer checksum
`0x01DC7F73`); a clean local compile.ps1 -Seed 55 reproduces the sweep POF byte
for byte. 7,933/8,064 LEs (98%), 4,887 registers, 504/504 LABs (15.74 LEs per
LAB, was 15.88). Slow 85 C setup: sys_clk +0.549, fast_clk +0.335,
sdram_core_clk +0.428, SDRAM_CHIP_CLK_OUT +1.098, SPI_SCK_EXT +11.600 ns; all 66
checks positive. Metastability: design MTBF about 4,000 s (seed 7 was 1,210 s).
Board validation (flash_and_verify.ps1 -ExpectedChecksum 0x01DC7F73): all steps
passed, full suite 449/449 with 0 skipped. Superseded the same day by seed 24
(next section).

## Superseded (2026-11-26): second area pass, seed 24

Aim: more LAB headroom still, from the remaining items of
docs/fpga-architecture-review.md; three commits (2c7daa4, 96c2f30, f09e67d), no
host-visible change. 2c7daa4: OLS_Interface block_buf is 512 x 16 (was 256 x 32)
addressed by the byte counter; the pack register, odd-count pad step and
word/byte counters are removed (-108 LEs at synthesis, wire format unchanged).
96c2f30: the SDRAM controller's own 20,000-cycle power-up wait counter is
removed, since SDRAM_Interface's 5 ms reset hold already covers the SDRAM 100 us
power-up wait (-33). f09e67d: stream remaining-count registers sized by the new
Max_Blk_Count generic (core passes 16384; 23 -> 15 bits), the response FIFO
takes the SDRAM read-data register directly (rdfifo_wdata copy removed), and the
200 MHz sample divider reloads from one pclk register cfg_rate_reload
(fast_rate_reload_r removed) (-58 combined). The ring-end compare was already
compiled out earlier.

Rejected: removing the pclk single-shot budget. The review assumed the FAST_CLK
budget already caps the producers, but in raw single-shot the 200 MHz producer
keeps writing after its budget is spent; the pclk budget is what truncates to
the exact sample count, and removing it would need new gating on the fast_clk
path.

Result: quartus_map estimate 9,371 -> 9,168 LEs (203 fewer); GHDL 77/77. Sweep
of seeds 1-55 on f09e67d: 19 close timing (6eb736c: 21), 0 fail to fit. Best:
seed 24 +0.300 ns worst setup, seed 3 +0.278, seed 10 +0.221. Seed 24 was
shipped (image commit 3d0c75c; POF SHA-256 `86FD498A...A08E43`, programmer
checksum `0x01D933E1`, assembler checksum `0x0052A087`); a clean local
compile.ps1 -Seed 24 reproduces the sweep POF byte for byte. 7,772/8,064 LEs
(96%), 4,758 registers (4,738 dedicated logic registers), 111,236/387,072 memory
bits (29%). Slow 85 C setup: sys_clk +0.300, fast_clk +0.307, sdram_core_clk
+0.313, SDRAM_CHIP_CLK_OUT +1.098, SPI_SCK_EXT +11.645 ns; worst slow hold
fast_clk +0.285 ns; fast 0 C hold worst fast_clk +0.103 ns; all 66 checks
positive. Metastability: design MTBF about 2,810 s (seed 55 was about 4,000 s,
seed 7 1,210 s). Board validation (flash_and_verify.ps1 -ExpectedChecksum
0x01D933E1, jumper and MCP4725 fitted): all steps passed, cut-short probe, codec
46/46 three times, full suite 449/449 with 0 skipped; new 126/126, analog 3/3,
accel 6/6, soak 4/4; MCP4725 six-point tests within 6.8 mV, 1 Hz sine max error
3.1 mV. Superseded the same day by seed 6 (next section).

## Shipped (2026-11-26): block-RAM pass, seed 6

Aim: more LE headroom by moving small register arrays into M9K block RAM; three
RTL commits (d83086e, 7e9416c, 3389102), no host-visible protocol change.
d83086e: delta_calc prev[] in a 4 x 12 M9K (write delayed one cycle, the same
entry is never read and written together); the anchors are no longer registers
in delta_calc plus a copy in analog_packer, delta_calc writes each anchor into a
two-bank 8 x 12 M9K in the packer, the bank toggling per frame. 7e9416c:
capture_compressor packed deltas in a 5 x 15 M9K (two deltas wait in a 10-bit
partial register; the flush reads 2 cycles per word). 3389102: one more register
after both 200 MHz RAM outputs (delta_calc stage S1b, packer anc_q2); without it
a 30-seed sweep closed none (fast_clk -0.87 ns or worse at every seed).

Tried and reverted: "rsp_buf built at feed time" (a60838f, reverted by 2200df7).
Implemented and GHDL 77/77, but synthesis showed -122 registers and +83 LUTs, a
net +60 LEs; the review's estimate did not hold.

Result: quartus_map estimate 9,168 -> 8,873 LEs (295 fewer) before the timing
fix. Sweep of seeds 1-40 on the new RTL: 21 close timing, 0 fail to fit. Best:
seed 6 +0.395 ns worst setup, seed 29 +0.348, seed 27 +0.345. (Seed-24 RTL
f09e67d: 19 of 55 closed, best +0.300.) Seed 6 was shipped (image commit
661df24, RTL commit 3389102; POF SHA-256 `017AA139...884333`, programmer
checksum `0x01D61500`, assembler checksum `0x00508F67`); a clean build
reproduces the sweep POF byte for byte, and compile.ps1 and the QSF default to
seed 6. 7,676/8,064 LEs (95%), 4,573 registers, 111,455/387,072 memory bits
(29%). Slow 85 C setup: sys_clk +0.631, fast_clk +0.395, sdram_core_clk +0.464
ns (worst +0.395, fast_clk); fast 0 C hold worst sys_clk +0.091 ns (fast_clk
+0.104, sdram_core_clk +0.151); all 66 checks pass. Metastability: worst-case
MTBF about 1,180 s.

Tier 0 experiments on this RTL: physical-synthesis combinational logic OFF
closed 5 of 20 seeds (best +0.095 ns) for about 45 LEs, so it stays ON.
OPTIMIZATION_TECHNIQUE AREA instead of SPEED on Fast_Logic_Analyzer_SDRAM gave
fits identical to SPEED on every seed (no effect).

Board validation (D1-D2 jumper, MCP4725 on SDA D3 / SCL D4 / VOUT AIN4,
HW_VALIDATION_JUMPER_PRESENT=1; flash_and_verify.ps1 -ExpectedChecksum
0x01D61500): all steps passed, cut-short probe, codec 46/46 three times, full
suite 449/449 with 0 skipped; new 126/126, analog 3/3, accel 6/6; soak mode
15/16: the 60 s 3.34 MS/s live rle soak and every rollover 2**32 wrap check
pass, the known 50 MS/s rle lapping CH0 check fails (2,289 bad of 1,042,965
runs; also on seed 24 and seed 55). Backend live soak
(scripts/backend_live_soak.py, 30 s per mode): all five Live modes streaming, no
stall, no dropped samples. MCP4725 six-point tests all acknowledged within 3.6
mV; 1 Hz sine at 1.0003 Hz, max error 8 mV. The soak tooling (6e896b2, 8f4b9c2)
found the 50 MS/s rle lapping bug: the host reader reads windows 3.68-3.90 M
samples behind the producer, the writer laps them during the roughly 7 ms read
(about 0.1% of runs; raw transport clean). Not fixed yet. The seed-sweep results
folder is now keyed on the compile.ps1 settings too (7748a85).
