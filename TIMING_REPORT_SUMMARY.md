# Timing Report Summary
## Current status (2026-12-22)

| Slow 1200 mV 85 C setup | Generation 13, seed 3 (built, not flashed) | Generation 12, seed 2 (last verified on the board) |
| --- | --- | --- |
| `sdram_core_clk` (167.0 MHz) | +0.257 ns | +0.068 ns |
| `fast_clk` (200.4 MHz) | +0.350 ns | +0.085 ns |
| `sys_clk` (100.2 MHz) | +0.605 ns | +0.353 ns |
| Logic elements | 7,566 / 8,064 (94 %) | 7,692 / 8,064 (95 %) |
| Seeds closed | 6 of 12 | 3 of 9 |

Both pass all 66 timing checks; the smallest slack of any check on generation
13 is +0.089 ns. [docs/fpga-images.md](docs/fpga-images.md) has the record of
every image, including those between the sections here.

## Earlier status (2026-11-26)

The image flashed then was built with fitter seed 6 on 2026-11-26 (QSF `SEED 6`,
`compile.ps1` default) from the block-RAM pass (d83086e, 7e9416c, 3389102; no
host-visible change; see docs/fpga-images.md). It is timing-clean at every
corner: all 66 setup/hold/recovery/removal/pulse checks pass.

```text
Total logic elements : 7,676 / 8,064 (  95 % )
Total registers      : 4,573
Total memory bits    : 111,455 / 387,072 ( 29 % )
```

| Slow 1200 mV 85 C | Setup |
| --- | --- |
| `fast_clk` (200.4 MHz) | +0.395 ns |
| `sdram_core_clk` (167.0 MHz) | +0.464 ns |
| `sys_clk` (100.2 MHz) | +0.631 ns |

Fast 0 C worst hold is `sys_clk` +0.091 ns (`fast_clk` +0.104 ns,
`sdram_core_clk` +0.151 ns). All 66 checks are positive; the worst setup overall
is `fast_clk` +0.395 ns.

The superseded seed-24 image (2026-11-26, RTL f09e67d) was +0.300 ns
(`sys_clk`), +0.307 ns (`fast_clk`) and +0.313 ns (`sdram_core_clk`) at 7,772
logic elements (slow hold worst +0.285 ns `fast_clk`; fast 0 C hold worst
`fast_clk` +0.103 ns). The superseded seed-55 image (2026-11-26, RTL 6eb736c) was +0.549 ns
(`sys_clk`), +0.335 ns (`fast_clk`) and +0.428 ns (`sdram_core_clk`) at 7,933
logic elements and 504/504 LABs (slow hold worst +0.282 ns `sys_clk`; fast 0 C
hold `fast_clk` +0.095 ns, `sys_clk` +0.101 ns, `sdram_core_clk` +0.110 ns).
The superseded seed-7 image (2026-11-25) was +0.526 ns (`sys_clk`), +0.204 ns
(`fast_clk`) and +0.114 ns (`sdram_core_clk`) at 8,013 logic elements. The
superseded seed-52 image (2026-11-24, old RTL) was +0.232 ns (`sys_clk`),
+0.094 ns (`fast_clk`) and +0.098 ns (`sdram_core_clk`); the seed-1 image
(2026-11-23) was +0.047 ns worst (sys_clk +0.047, sdram_core_clk +0.096,
fast_clk +0.103 from a clean build).

Since 2026-11-18 the SDC constrains the SPI link at the 30 MHz the host runs
(it was 15 MHz) and MISO launches on the SCK rising edge, the edge the
FT2232H samples on. The 2026-11-23 images add the LIS3DH bus gating, the
cut-short stream cancel and (seed 1 and seed 52, same RTL, kept in seeds 7, 55, 24 and 6) the MOSI second stage and a third
live_fifo synchroniser register (see docs/fpga-images.md).

Synchroniser MTBF (Quartus `report_metastability`, worst-case silicon at the
slow corner): about 1,180 s for the design on seed 6 (about 2,810 s on seed 24, 4,000 s on seed 55, 1,210 s on seed 7, 608 s on the old-RTL seed 52, 1,930 s on seed 1,
313 s on seed 42); typical silicon about 10^9 years. Seeds are chosen for timing
margin: a setup miss corrupts data, while the worst MTBF chains are Gray-coded
dcfifo pointers, where a late resolution only delays a full/empty flag by a cycle. The weakest chains are the capture
FIFO's (afifo) gray-pointer synchronisers; adding a third register there as
well closed on none of 40 seeds. A sweep of seeds 1-40 on the current (block-RAM pass, 3389102) RTL closed timing at 21 seeds (best 6 +0.395 ns, then 29 +0.348 and 27 +0.345) and none failed to fit; the second-area-pass RTL (f09e67d) closed at 19 of 55 (best 24 +0.300 ns, then 3 +0.278 and 10 +0.221); the earlier area-reduced RTL (6eb736c) closed at 21 seeds (best 55 +0.335 ns, then 48 +0.300 and 43 +0.274); the seed-7 RTL closed only at seeds 7, 11 and 1 (22 seeds did not fit), and the old RTL only at seeds 1 and 52. The design uses every LAB, so the slack mix is dominated by the
fitter seed: re-sweep (`hdl/proj/seed_sweep_parallel.ps1`) after any RTL, SDC or pin
change. Narrow cone fixes did not help at this fill (see
`TIMING_OPTIMIZATION_EXPERIMENT_LOG.md`, 2026-11-18). The image record with
POF hash and board results is in the README.

### SPI MOSI sampling margin (analysis, 2026-11-18)

MOSI is a false path in the SDC because SPI_Slave2 oversamples SCK and MOSI on
`fast_clk` (200.4 MHz, 4.99 ns) instead of clocking MOSI with SCK, so STA does
not check it. From the RTL: SCK passes a two-FF synchroniser (`sck_meta`,
`sck_sync`); `sck_rise` is registered at e0+10 ns, where e0 is the first
`fast_clk` edge after SCK rises; at e0+15 `rx_shift` takes `mosi_d`, which holds
MOSI as sampled at e0+10. MOSI is therefore sampled about 10-15 ns after SCK
rises at the pins (about +-1 ns of SCK/MOSI pin-to-register skew, and 5 ns
later if the synchroniser resolves a cycle late).

The FT2232H drives MOSI 1-7.15 ns after SCK falls (datasheet table 4.3). At
30 MHz a bit is valid from 9.5 ns before to 17.67 ns after the rising edge, so
the sample point has about 20 ns of early margin but only about 1.5-2.5 ns
late margin against the datasheet minimum output delay (more in practice: the
link has passed every hardware run). Taking MOSI from a second delay stage
(`mosi_d2`, sampled at e0+5, about 5-10 ns after SCK rises) would centre the
sample with roughly 7 ns of late margin for one extra register; it is a
placement-changing RTL edit, so it needs a seed sweep.

Tried on 2026-11-18: it closed timing at seed 30 (+0.049 ns) but the image failed the codec suite's live-stream checks, so it was not adopted (see TIMING_OPTIMIZATION_EXPERIMENT_LOG.md). That failure was later traced to the host capability latch (e239d20), not the RTL. Shipped on 2026-11-23 in the seed-1 and seed-52 images, which sample MOSI from `mosi_d2` and pass the codec suite 46/46 three times and the full suite 431/431.

## Earlier status (2026-07-29)

A focused recompile on fitter seed 29 is timing-clean and is the best current
local build in this neighborhood. The exact post-fit excerpts are:

```text
; Fitter Status                      ; Successful - Thu Jul 30 00:39:21 2026       ;
; Total logic elements               ; 7,924 / 8,064 ( 98 % )                      ;
; Total registers                    ; 4804                                        ;
; Total memory bits                  ; 38,020 / 387,072 ( 10 % )                   ;
```

```text
Type  : Slow 1200mV 85C Model Setup 'fast_clk'
Slack : 0.084
Type  : Slow 1200mV 85C Model Setup 'sdram_core_clk'
Slack : 0.087
Type  : Slow 1200mV 85C Model Setup 'sys_clk'
Slack : 0.403
Type  : Slow 1200mV 85C Model Setup 'SPI_SCK_EXT'
Slack : 11.290
```

All hold checks are also positive, with the slow-85C hold slacks at
`sdram_core_clk +0.286 ns`, `sys_clk +0.332 ns`, `fast_clk +0.342 ns`, and
`SPI_SCK_EXT +0.394 ns`.

The earlier seed-23 / seed-30 notes below are historical; the current compile
to carry forward from this point is seed 29.
## Historical timing notes


**Report Date:** July 5, 2026 (seed 30 build, STA summary from latest compilation)

> Updated July 8, 2026: FAST_SPEED seed 3 now uses the DDIO-forwarded SDRAM chip clock and the
> `SDRAM_CHIP_CLK_OUT` write cone closes in STA.

> **Updated July 9, 2026 (current):** the July-9 RTL changes pushed the seed-3
> build fast_clk-negative (-0.206 ns @ Slow 85C; a fresh compile caught it —
> the July-8 numbers below predate those commits). Root cause of the worst
> sdram_core_clk cone: the rdfifo dcfifo's combinational `wrfull` (4-level
> gray-code compare) fanned out to the whole 22-bit `s_addr`/`rd_wd_cnt`
> enable cone (65% interconnect). Fixed by a registered almost-full gate
> (`rdfifo_afull_r`, threshold DEPTH-8, safe with the single-outstanding-read
> design) in `Fast_Logic_Analyzer_SDRAM.vhd`; regression-tested via
> tb_fifo_bridge / tb_stream_readout / tb_repeated_blockreads. A re-sweep
> (with the seed_sweep.ps1 best-picker bug fixed — it tracked a nonexistent
> 'adc_clk' and always kept the first seed) found **seed 30** closes every
> domain: Slow-85C setup fast_clk **+0.068**, sdram_core_clk **+0.375**,
> sys_clk **+1.000**, SDRAM_CHIP_CLK_OUT **+1.108**; all holds positive; TNS
> 0.000 everywhere; 6,691/8,064 LE (83%). compile.ps1 default seed is now 30.
> The remaining tightest cone is analog_packer `held[]→out_data[]` on
> fast_clk — the structural candidate if a future RTL change reopens timing.

> **Updated July 10, 2026 (current, superseded twice in one session):**
> two real RTL bugs were found and fixed, each reopening timing and requiring
> a re-sweep:
>
> 1. **DDIO SDRAM clock-forward phase mismatch.** The DDIO chip-clock forward
>    (`OLS_SDRAM_Top.vhd` `altddio_out`) had been driving its data inputs
>    non-inverted since it was introduced (`f911e9f2`), while the SDC
>    constrained the pin as `-invert` off `sdram_core_clk` — STA had been
>    passing against a clock phase that never existed on silicon. The SDRAM
>    chip sampled write commands/DQ at the FPGA's launch edge instead of
>    ~3 ns later, silently corrupting ~6% of writes on any capture with
>    changing data (constant data and reads were unaffected, which is why
>    this went undetected through every prior "PASSING" report and hardware
>    validation run). Fixed by inverting the DDIO data inputs to match the
>    SDC. Reopened timing on seed 30 (`sdram_core_clk` -0.412 ns); re-swept,
>    **seed 12** closed every domain (fast +0.107, sdram +0.566, sys +1.145,
>    chip_out +1.098 ns, 84% LE).
> 2. **Degenerate 1-cycle FIFO settling guard.** The write pump's
>    `rdempty_q`/`fifo_rdempty_r` "empty low for two consecutive cycles"
>    guard (`Fast_Logic_Analyzer_SDRAM.vhd`) had silently degenerated to a
>    one-cycle check since commit `852572f4` (a July-5 timing pass moved one
>    reference to the registered signal but left the other on the live
>    signal, so both ended up reading the same value). Fixed by chaining
>    `rdempty_q` off `fifo_rdempty_r`. Reopened timing on seed 12
>    (fast/sdram went negative); re-swept, **seed 5** closed every domain:
>    setup slack `fast_clk +0.078 ns`, `sdram_core_clk +0.254 ns`,
>    `sys_clk +1.078 ns`, `SDRAM_CHIP_CLK_OUT +1.098 ns`; 84% LE
>    (6,783/8,064).
>
> Both fixes are flashed and hardware-verified: 0 injected write glitches on
> a constant-low-MOSI probe, 5/5 bit-exact UART decodes, 3/3 clean
> `/api/generator/self-test` runs, and 51/51 on the broader
> `host/app/hw_validation.py` subset (run twice). Neither bug was reachable
> by prior GHDL functional simulation — both are real-silicon-only hazards
> (a clock-phase race and a show-ahead-FIFO settling race) that no
> dcfifo/SDRAM behavioral model in this repo reproduces; catching them
> required bit-exact hardware probing, not more testbench work.

> **Updated July 10, 2026 (current, third fix same day): packed/MSO
> capture budget was gated by the wrong counter, silently capping
> compressed live throughput.** Investigating why RLE compression only
> bought ~2x on a signal measured to be ~35x compressible by run-length
> found that the read-side RLE-over-`CMD_START_RAW_STREAM` path
> (`OLS_Interface.vhd`) is architecturally capped at ~1.85 MS/s by shared
> SDRAM read/write bus time-multiplexing, since it recompresses data
> *after* an expensive bus read rather than before — not fixable by tuning
> that path. The real fix is the already-built MSO/Packed inline pipeline
> (`mso_capture.vhd`), which has no `Rate_Div` gating at all and ingests
> digital data at the full native 200.4 MHz unconditionally — but its
> `Samples` capture-length budget (gating `Packed_Ready` via
> `packed_stop_f`) was being decremented by the legacy digital write pump's
> `Rate_Div`-gated tick instead of its own full-rate cadence, so a *higher*
> requested `rate_hz` (meaningless to packed mode) drained the budget
> *faster*, halting the packed producer sooner the more aggressively a
> caller asked for speed. Fixed in `Fast_Logic_Analyzer_SDRAM.vhd`
> (decrement every `fast_clk` cycle when `packed_mode_f='1'`); this also
> exposed a second bug (the budget never reloaded in `Continuous_Mode`,
> which would have capped every live packed capture at ~21 ms) fixed with
> an auto-renew. New regression `tb_packed_continuous_renew.vhd` confirmed
> via git-stash A/B to fail pre-fix and pass post-fix. Reopened timing on
> seed 5; re-swept, **seed 3** closed every domain: setup slack
> `fast_clk +0.094 ns`, `sdram_core_clk +0.534 ns`, `sys_clk +1.275 ns`,
> `SDRAM_CHIP_CLK_OUT +1.098 ns`; 84% LE (6,750/8,064). Flashed and
> hardware-verified: `producer_index` sustained ~3.6M words/sec
> continuously (direct register polling, up from the old ~0.1-1.85 MS/s
> ceiling), live decoded throughput ~90-105 MS/s effective 16-channel
> digital + ~25-30 kS/s per analog channel simultaneously, hw_validation
> 58/58. **Seed 3 is the current flashed board state; `compile.ps1`'s
> default and the committed `.qsf` `SEED` are both 3.**

---

## Key Metrics

### Setup Timing
| Metric | Value | Status |
|--------|-------|--------|
| **Paths Analyzed** | 20 | ✅ |
| **Violated Paths** | 0 | ✅ PASS |
| **Worst Case Slack** | 0.182 ns (clk[1]) | ✅ PASSING (positive) |
| **Filler:** | 0.343 ns (clk[2]), 0.994 ns (clk[0]) | ✅ All positive |

### Timing by Clock Domain

**SDRAM Clock (clk[2] - 166.7 MHz / 6 ns period):**
- Launch: `core|\gen_use_pll_fast:pll_inst|...|pll1|clk[2]`
- Setup requirement: 5.988 ns
- Period available: 6.000 ns
- **Slack:** 0.343 ns ✅ (comfortable margin)

**Fast Clock (clk[1] - 200 MHz / 5 ns period):**
- All paths within spec (worst 0.182 ns slack)

### Seed 30 Build
The fitter seed was changed from 23 → 30 to explore a different placement
optimisation. All timing corners pass with wider margins than the previous
seed 23 build.

### Previous Build for Reference
| Clock | Seed 23 Slack | Seed 30 Slack |
|-------|--------------|--------------|
| clk[1] (200 MHz) | 0.088 ns* | **0.182 ns** |
| clk[2] (167 MHz) | 0.088 ns* | **0.343 ns** |
| clk[0] (100 MHz) | 0.994 ns | **0.994 ns** |
\* On seed 23 the critical path was the SDRAM state machine write enable.
  Seed 30 redistributed the critical paths across the fast clock domain.

### Resource Utilization

| Resource | Used | Total | % |
|----------|------|-------|---|
| Logic Elements | 6,333 | 8,064 | **79%** ⚠️ Full |
| Combinational | 5,585 | 8,064 | 69% |
| Registers | 2,586 | 8,064 | 32% |
| Memory Bits | 18,432 | 387,072 | 5% |
| PLL | 1 | 1 | **100%** |
| Pins Used | 63 | 130 | 48% |

---

## Detailed Path Analysis (Top Paths)

### Path #1: Fast Clock Capture Path (0.182 ns)

**From:** `gen_scl_pin_f2[4]` (sample clock input)  
**To:** `capture_data_fast_normal_r[0]` (capture register)  
**Timing:**
```
Data Arrival:   4.808 ns
Data Required:  4.990 ns
Setup Slack:    0.182 ns ← Tightest overall
Clock Period:   4.990 ns (clk[1], 200 MHz)
```

**Path Composition:**
- uTco (register output): 0.191 ns
- Logic levels: 2 (selector → register)
- Interconnect delay: 2.841 ns (62% of total)
- Cell delays: 1.061 ns (23% of total)


### Path #2: SDRAM DQ Output [2] (0.175 ns — seed 30 improved from 0.088 ns)

**From:** `SDRAM_Controller.state.ST_STREAM_WR`  
**To:** `SDRAM_Controller.dq_out[2]`

**Slack:** 0.343 ns ✅ (seed 23 was 0.088 ns — seed 30 found a better placement)

### Paths #3+: Fast-Clock Capture and Narrow Channel Paths (0.182+ ns)

All remaining paths have ≥ 0.182 ns slack. The critical path moved from the
SDRAM state machine (seed 23) to the fast-clock capture pipeline (seed 30),
but with double the margin (0.182 ns vs 0.088 ns).

---

## Design Characteristics

### Clock Domains
1. **clk (100 MHz)** - Main control
   - SPI protocol control
   - Status/command processing
   - Low-speed sequencing

2. **clk[1] (200 MHz)** - Fast logic analyzer clock
   - Sample capture pipeline
   - Narrow channel mux
   - Decent timing margins

3. **clk[2] (166.7 MHz)** - SDRAM controller clock
   - **CRITICAL:** Tightest timing margins
   - SDRAM write/read control
   - Data path multiplexing

### Routing Congestion

**Observation:** Interconnect dominates delay (69-82% of total)
- Indicates relatively full placement
- 79% logic utilization means limited room for rearrangement
- Further timing tuning would require floorplanning changes

---

## Compilation Settings

**Mode:** Aggressive Performance
- Timing performance prioritized over area
- 10 parallel processors used
- Fit effort: Standard

**Timing Model:** Slow 1200mV 85°C
- Conservative: worst-case PVT corner
- Actual silicon likely faster

---

## Potential Issues & Mitigation

### 🟢 LOW RISK: Seed 30 Improved Timing Margins

**Issue resolved by seed 30:** The previous seed 23 build had 0.088 ns worst-case slack on clk[2] (SDRAM). Seed 30 improved this:
- clk[1] (200 MHz) worst slack: **0.182 ns** (up from 0.088 ns)
- clk[2] (167 MHz) worst slack: **0.343 ns** (up from 0.088 ns)
- clk[0] (100 MHz) slack: **0.994 ns** (unchanged)

**Mitigation:**
- ✓ All timing corners pass with positive slack
- ✓ Hardware validation: 577/577 passed
- ✓ Conservative Slow 85°C model used

### 🟡 MEDIUM RISK: High Logic Utilization

**Issue:** 79% of LABs used (6,333 / 8,064 LEs)
- Limited headroom for future features
- Dense packing increases interconnect delay

**Impact on Optimizations:**
- Option B (smaller buffers) = likely OK (small change)
- Option A (variable blocks) = might not fit without relaxing timing

---

## Summary of Changes (seed 30 build)

**Compared to previous seed 23 build:**
- Fitter seed changed from 23 → 30 for improved timing margins
- Seed 30 found a better placement: clk[1] worst slack improved 0.088→0.182 ns, clk[2] improved 0.088→0.343 ns
- No RTL or constraint changes
- Hardware validated: 577/577 tests passed

**Result:** ✅ All timing corners pass with positive slack, TNS=0.000

---

## Summary of Changes (from latest compilation)

**Compared to June 5 baseline:**
- Prefetch-on-ARM optimization added (line 914 compress gate removed)
- Prefetch gate at CMD_READ_STREAM_BLOCK removed (line 1045)
- RTL additions for streaming control signals

**Result:** ✅ Still passing with 0.088 ns margin
- Optimizations fit without violating timing
- No additional timing closure work needed
- FPGA resources still have headroom

---

## Recommendations

### ✅ Current Design Status: STABLE

1. **Timing:** Safe to deploy
   - Validated in hardware at 2.8 MB/s
   - Conservative timing model used
   - No violations detected

2. **Resource Utilization:** Moderate headroom
   - 79% logic utilization = room for features
   - Memory barely used (5%) = expandable
   - PLL at capacity (1/1)

3. **Next Steps:**
   - ✅ Current optimizations solid
   - ⚠️ Option B (smaller buffers) likely safe
   - ⚠️ Option A (variable blocks) would be tight - full timing closure needed
   - ✅ Option C (multi-prefetch) feasible within current margins

### If Further Optimization Needed

**Option B (256-sample buffers):**
- Low risk - simple constant change
- Likely to pass timing unchanged
- Would free ~50 LEs (if logic optimized away)

**Option A (Variable blocks):**
- Would require additional logic
- Might push timing past margin
- Would need timing-focused recompile with relaxed other constraints
- Not recommended without comprehensive timing analysis

**Best approach:** Test Option B first (lowest risk)

---

## Files Referenced

- **Report:** `hdl/proj/postfix_worst_setup.rpt` (July 1, 09:56)
- **Fitter Report:** `hdl/proj/OLS_Logic_Analyzer.fit.rpt` (June 5)
- **CDC Reports:** `cross_*.rpt`, `postfix_*.rpt`
- **Build:** Quartus Prime 18.1.0 (Intel MAX 10 device)

---

## Conclusion

**Timing is SAFE and STABLE.** The design operates with positive slack on all 20 measured paths, with the tightest margin at 0.088 ns on SDRAM write control. While this is tight, it's well within acceptable limits for production silicon and has been validated in hardware.

The delta-compression optimizations integrate cleanly without timing violations.

---

## July 8, 2026 Update

The FAST_SPEED seed 3 build now uses the DDIO-forwarded SDRAM chip clock. The write-side
`SDRAM_CHIP_CLK_OUT` cone closes in STA with:

- Setup slack: `+1.108 ns`
- Hold slack: `+1.791 ns`
- Worst setup endpoint: `s_addr_r[8] -> sdram_addr[8]`
- Worst hold endpoint: `s_we_r -> sdram_we_n`
