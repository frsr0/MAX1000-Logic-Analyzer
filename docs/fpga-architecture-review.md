# FPGA architecture review (2026-11-25)

Scope: the shipped image (seed 52, checksum `0x01DE87CA`, RTL as of 52ca474) on
the MAX 10 10M08. This was a read-only review of every RTL file in the build,
the QSF/SDC, the seed-52 fit/map/sta reports and the experiment log. Nothing
was built or flashed for it. The seed-7 image (2026-11-25, checksum
`0x01DDE292`) replaced that image with the bug fixes in section 3; the area
numbers below still describe the design within about 10 LEs.

Status update (2026-11-26): the Tier 1 area recovery was done (-465 LEs at
synthesis, 9,836 -> 9,371): the ADC command channel, generator TX RAM bypass,
CRC cone, RLE `pend_val`, pattern-trigger muxes and timer, SDRAM ring
addressing and snapshot, and two `OLS_Interface` register copies. That gave the
seed-55 image (checksum `0x01DC7F73`, 7,933 LEs, 21 of 55 seeds close timing).
A second pass then did the 16-bit `block_buf` (512 x 16, addressed by the byte
counter), the readout width trims (`Max_Blk_Count` generic), the rate-reload
merge (`cfg_rate_reload`) and the SDRAM controller power-up counter merge (-203
LEs at synthesis, 9,371 -> 9,168). The pump single-shot budget removal was
rejected: in raw single-shot the 200 MHz producer keeps writing after its
FAST_CLK budget is spent, so the pclk budget is what truncates to the exact
sample count, and removing it would need new gating on the fast_clk path. The
result was the seed-24 image (checksum `0x01D933E1`, 7,772 LEs, 19 of 55 seeds
close timing).

A block-RAM pass then moved small register arrays into M9K (synthesis estimate
9,168 -> 8,873 LEs, -295, before the timing fix): `delta_calc` `prev[]` in a
4 x 12 M9K (write delayed one cycle, never a same-entry read and write), the
analog anchors in a two-bank 8 x 12 M9K in `analog_packer` instead of registers
in `delta_calc` plus a copy in the packer, and `capture_compressor`'s packed
deltas in a 5 x 15 M9K (d83086e, 7e9416c). One more register after both 200 MHz
RAM outputs (3389102) was needed: without it a 30-seed sweep closed none
(fast_clk -0.87 ns or worse at every seed). "`rsp_buf` built at feed time" was
implemented (GHDL 77/77) and reverted (a60838f, 2200df7): synthesis showed -122
registers but +83 LUTs, a net +60 LEs, so the review's estimate did not hold.
Tier 0 experiments: physical-synthesis combinational logic OFF closed 5 of 20
seeds (best +0.095 ns) for about 45 LEs, so it stays ON; `OPTIMIZATION_TECHNIQUE
AREA` instead of `SPEED` on `Fast_Logic_Analyzer_SDRAM` gave fits identical to
SPEED on every seed (no effect). The result is the seed-6 image (checksum
`0x01D61500`, 7,676 LEs, 21 of 40 seeds close timing, worst setup +0.395 ns).
The rest of this document is the point-in-time review.

How to read the numbers: **measured** figures come from the fit or map report.
Savings figures are **estimates** from reading the RTL, good to about ±30%.
Fitter entity totals are not additive (packing crosses hierarchy boundaries,
about 170 LEs for `OLS_Interface`), so judge any change by a `quartus_map`
per-entity ALUT diff, which is deterministic, before spending a seed sweep.

## 1. Verdict

The architecture is sound for what it does. Clock domains are cleanly
separated, the SDRAM path has no refresh-starvation route, and most
crossings are properly synchronised. The problem is headroom, not design:

- 8,003 / 8,064 LEs, 504 / 504 LABs, an average of 15.88 of 16 LEs used per LAB
  (measured). Synthesis estimates 9,821 LEs before the fitter packs registers
  into LUTs, so the image fits only because packing is near perfect.
- Only seeds 1 and 52 of 1-55 met timing. fast_clk is 1.8% from its
  minimum-pulse-width limit, so the clock cannot be relaxed.

Every RTL change, however small, is a new seed lottery. So changes should be
**batched**: each image should carry bug fixes and enough area recovery to pay
for its sweep. The goal is LAB headroom (about 5%, 25 LABs), measured as the
seed closure *rate* over 1-55, not one closing seed.

The review also found **four real bugs**, one of them a missing connection that
has disabled a fix since it was written (section 3).

## 2. Architecture

```
12 MHz -> PLL: sys_clk 100.2 | fast_clk 200.4 | sdram_core_clk 167.0 | adc 11.92 MHz

FT2232H SPI -> SPI_Slave2 -> spi_packet_rx -> spi_pkt_dispatch (OLS_Interface, sys)
                                  config regs, legacy trigger, Generic_Pattern_Trigger
                                  readback: block read | SDRAM stream | live stream
                                  -> delta_rle_compressor -> spi_packet_tx -> MISO
pins -> pin_pool (fast) -> capture mux -> capture_data_fast
          -> Fast_Logic_Analyzer_SDRAM (fast): rate divider, budget, writer cascade
               -> afifo 4096x16 (fast->sdram) -> write pump -> SDRAM_Controller -> SDRAM
               <- stream readout <- rdfifo 1024x16 (sdram->sys) -> OLS_Interface
          -> mso_capture (fast): digital_rle + delta_calc/analog_packer -> mso_stream_mux
          -> 2FF -> sys trigger
Bit_Engine (generator, sys) -> pin_drive -> pins; ADC_Controller (sys) + hard ADC
```

There is no global reset. Registers start from power-up values; each domain
clears its state on arm (`cfg_valid_edge`, `run_edge_r`) or `CMD_ABORT`, and
watchdogs cover the known wedges. All four PLL clocks sit in one
`set_clock_groups -asynchronous`, so none of the hand-built crossings are
timed. They rely on quasi-static use, which makes correct synchronisers
essential.

### Where the logic goes (measured, fit LEs, self in brackets)

| Block | LEs | Notes |
|---|---|---|
| OLS_Interface | 4,051 (2,804) | Register file, a 24-byte response buffer, a 40:1 READ_REG mux, a dispatcher with seven stream serializers |
| Fast_Logic_Analyzer_SDRAM | 2,034 (1,364) | Wide address/count registers behind 3:1-6:1 muxes (pump and readout, about 550) |
| mso_capture | 799 | analog_packer 311, digital_rle 262, delta_calc 214 |
| OLS_SDRAM_Top | 751 (751) | Runtime pin steering: generator pin drive (about 230), capture mux (about 150), ADC sequencer (about 100) |
| delta_rle_compressor | 472 | Readback codecs |
| Bit_Engine, ADC_Controller, SDRAM_Controller | 326, 314, 298 | ADC includes the Altera FSM (201) |
| dcfifos (live, afifo, rdfifo) | 224 + 198 + 139 | |
| spi_packet_rx/tx, Generic_Pattern_Trigger, SPI_Slave2, LED | 190, 175, 253, 100, 88 | |

Memory is the slack resource: 112,004 of 387,072 bits, 19 of 42 M9Ks used. Moving
register arrays into M9K is the main structural lever.

## 3. Bugs found (all verified in the source)

**Status (2026-11-25): all four are fixed** in ee664b8 (RTL, shipped in the
seed-7 image) and cbd2e4c (host guard for bug 4 on older images). The
packer stall below was fixed in the same RTL commit: mso_capture now leaves
reset at Run instead of at arm. `hdl/tb/tb_top_wiring.vhd` checks the
Index_Hold connection, the mso_capture reset and the bit 20 readback
through the real top level; it fails on the old RTL.

1. **Index_Hold never reaches the capture block.** OLS_Interface drives
   `Index_Hold` into `index_hold_i` (`OLS_Logic_Analyzer_SDRAM_Core.vhd:464`),
   but the `Fast_Logic_Analyzer_SDRAM` instance never maps its `Index_Hold`
   input, so it sits at its default `'0'`. map.rpt reports it "Stuck at GND"
   and warns that `index_hold_i` is never read. The hold added in 1dfb694 to
   freeze the producer/oldest/newest ring indices (and the drop counter) during
   a status read has never worked in hardware. The 32-bit indices are read
   from another clock domain with no hold, so a read can tear mid-increment.
   `tb_index_snapshot` passes because it drives the FLA directly. The log's
   "producer - oldest occasionally N+1" note is probably this. The host's
   `max(oldest, producer - n)` masks small errors but not a torn upper bit.
   A scan of every instance found no other defaulted input left unmapped.
2. **Live-FIFO overflow read without its synchroniser.** `live_fifo_overflow`
   is set in fast_clk, and a synchronised copy `live_fifo_overflow_s2` exists.
   But the sys_clk dispatcher reads the raw signal at `OLS_Interface.vhd:2467`
   and `:2644`. It fans out to several LUTs and a state change, so a
   metastable or skewed sample can split the decision. The fix is to use
   `_s2`, at no LE cost.
3. **mso_capture reset crosses clock domains unsynchronised.**
   `rst => not armed_i` (`OLS_SDRAM_Top.vhd:1027`) takes a sys_clk level as the
   synchronous reset of about 600 fast_clk registers. The entity header says
   "synchronous (fast_clk)". Release can land on different cycles across the
   fan-out, so the first packed words of a capture can be misaligned. The fix
   is a 2FF synchroniser (2 LEs); the FLA already has one (`Armed_f`).
4. **REG_FLAGS bit 20 (packed mode) does not read back.** It is written at
   `OLS_Interface.vhd:747`, but the READ_REG case (about line 2084) returns bits
   0-19 only. The host does read-modify-write on REG_FLAGS at
   `ols_spi_device.py:736` and `:2655` with an uncached read, writing back
   without bit 20. That switches packed mode off on the FPGA while the host
   still decodes the data as packed. Fast-transaction mode uses a cached
   shadow and is safe. The fix is one LE in RTL; a host-side guard (keep bit
   20 from the host's own `_raw_flags`) closes it today with no new image.

**Packer stall (fixed with bug 3):** `analog_packer.in_ready` is left open at
`mso_capture.vhd:182`, although the packer's header says `in_ready` holds the
feeder off during a pack; `delta_calc` cannot be held off at all. Deltas
arriving while the packer is not in FILL are dropped, and the next
`block_done` resynchronises with stale values in the dropped positions. The
long stall that causes it was real: mso_capture left reset at arm, but the
FLA keeps `Packed_Ready` low until Run, so with a hardware trigger the packer
sat on its first block for the whole wait. Releasing the reset at Run removes
it. Short stalls from SDRAM backpressure stay well inside the gap of about
1,000 fast_clk cycles before the next block's first delta.

**Design limitations, not bugs:**
- Fixed in image generation 9: `internal_data_r` (16 bits sampled bit by bit
  from fast to sys) fed the sys-clock level trigger, so a pattern could match
  a state that never existed. The level compare now runs in `level_match_cdc`
  on the coherent fast_clk word and only its result crosses clocks.
  `internal_data_r` still feeds the edge modes (per bit, exact) and the
  serial pattern trigger, where one channel can lag another by one sys_clk
  cycle (10 ns), well inside the half bit period it samples on.
- `gen_miso_in` muxes raw pins into sys logic with no flop.
- The analog-frame digital bits can tear in mixed frames.

## 4. Structural observations

- **The FLA is optimised for SPEED; everything else for AREA.** compile.ps1
  sets `OPTIMIZATION_TECHNIQUE SPEED` on `Fast_Logic_Analyzer_SDRAM`, both
  entity and instance (the comment beside it says area). The log does not
  record SPEED vs AREA for this block. It is a no-RTL experiment.
- **Physical-synthesis combo logic is ON in the shipped build**
  (`compile.ps1:28`); the log says OFF was validated. The log is stale; OFF is
  worth one re-test on the current RTL.
- **No AREA assignment** on mso_capture and its children, the compressors,
  spi_packet_rx/tx, Generic_Pattern_Trigger or SPI_Slave2. Expected gain is
  low (the log saw nothing from it on analog_packer/delta_calc).
- **Dead code costs no LEs but costs reading time.**
  - About 35% of OLS_SDRAM_Top and about 190 lines of the FLA are non-FAST
    branches the shipped profile never builds.
  - `Signal_Gen.vhd` and `fast_capture_budget.vhd` are in the QSF but never
    instantiated. `Protocol_Trigger.vhd` and `UART_Interface.vhd` are unused.
  - OLS_Interface still has the `raw_live_tagged` branches and never-assigned
    `preserve` counters.
- **Two monoliths.** `spi_pkt_dispatch` is one 1,250-line process with about 60
  variables and nine booleans selecting five transports. The FLA puts six
  concerns in one 2,574-line file. Splitting either costs nothing in LEs but
  moves placement once, so do it in an image that is being swept anyway.
- **The two codec families cannot share hardware.** digital_rle and
  delta_calc/analog_packer run live at 200 MHz with their own formats. The
  readback codecs run in sys_clk, paced, over SDRAM words. Different domains,
  formats (host contracts) and flow control.

## 5. Area recovery, ranked

Each row: estimated LEs saved, risk, whether the host sees any change.

### Tier 0: no RTL change (a sweep each)

| Change | Est. LEs | Risk |
|---|---|---|
| FLA `OPTIMIZATION_TECHNIQUE` SPEED -> AREA | 70-200 | Unknown; may cost fast_clk slack |
| Physical-synthesis combo OFF (re-test) | about 90 (log) | Log saw -0.86 ns |

### Tier 1: low risk, host sees nothing

| Change | Where | Est. LEs |
|---|---|---|
| Fix bug 1 by snapshotting only `producer` (+ filled flag) and deriving oldest/newest/overrun from it | FLA 239-243, 2484-2497; Core | 70-100 |
| Remove the dead `min()` in the write pump (2^22 ring, 256-aligned bursts) | FLA 2095-2128 | 25-60 |
| Readout trims: 15-bit stream count, drop ring-end compare, drop `rdfifo_wdata` copy | FLA 1940, 1999-2003, 2514 | 55-75 |
| One power-up counter instead of two (SDRAM_Interface + controller) | SDRAM_Interface 104-124 | 20-45 |
| Single rate-reload register | FLA 157-163, 794-800, 1054-1063 | 25-35 |
| Header-mirror removal: `disp_ack_seq` as a compare, one block-address register | OLS_Interface 1385, 1876, 2024-2056 | 110-125 |
| 16-bit `block_buf` + merged byte counter | OLS_Interface 874-1067 | 40-60 |
| Shared CRC cone in `spi_packet_rx` (also shortens a path) | spi_packet_rx 124-136 | 30-40 |
| Generic_Pattern_Trigger: one channel select + down-counter timer | Generic_Pattern_Trigger 46-58, 97-128 | 70-80 |
| `rle_compressor.pend_val` is always `prev` | rle_compressor 108-152 | 16-20 |
| ADC: make temp-sensor/recal channels unreachable so averaging logic prunes | ADC_Controller 177 | 60-110 |
| `no_rw_check` on Bit_Engine `tx_ram` (and `rx_ram` after checking) | Bit_Engine 36-43 | 25-65 |
| Dead pretrigger branch in the 200 MHz writer cascade; dead `cfg_ack_toggle` | FLA 1262 | about 10 |

Tier 1 total: about **560-830 LEs** (roughly 35-50 LABs), before overlap.

### Tier 2: medium risk, host sees nothing

| Change | Est. LEs |
|---|---|
| Remove the pclk single-shot budget (the FAST budget already caps producers) | 70-130 |
| `rsp_buf` built at feed time instead of latched | 100-150 |
| Analog anchors and `delta_calc.prev[]` into M9K | 145-180 |
| `capture_compressor` packed deltas into M9K | 60-90 |
| Analog frame into one M9K | 70-100 |
| Merge elastic buffer + `Packed_Data_r` | 35-45 |

### Tier 3: changes what the host sees (needs a decision)

| Change | Est. LEs | What changes |
|---|---|---|
| **Done in generation 13 (126 LEs after fitting):** config shadow RAM for READ_REG (M9K instead of the 40:1 mux) | 190-250 | Write-only config regs read back as written, not clamped |
| Compile-time slim images (generator off about 700, analog off about 1,000) | per image | New feature bits; second image to maintain |
| Dropping an unused live transport, if a host audit finds one | 100-200 | Transport removed |

## 6. Recommended plan

1. **Now, host only:** keep REG_FLAGS bit 20 from the host shadow on the two
   uncached read-modify-writes (closes bug 4 without an image).
2. **Tier 0 experiments** on the current RTL, one sweep each, to learn how
   much the settings alone buy.
3. **Image A: bugs plus Tier 1.** Fix bugs 1-4 (bug 1 via the derived-index
   rewrite, which also saves LEs) together with the Tier 1 list. Validate:
   - `quartus_map` ALUT diff per entity against today;
   - all GHDL benches, plus two new ones: a **core-level** Index_Hold bench
     (the gap in bug 1) and an analog_packer stall bench;
   - a 55-seed sweep, judged by closure rate;
   - the full hardware suite.
4. **Image B: Tier 2**, judged the same way, if Image A's headroom is not
   enough.
5. Tier 3 only on an explicit decision about each host-visible change.

Process guard: make the build fail on Quartus warning 10036 for port-level
signals and on "Input ... Stuck at GND" for ports that have no reason to be
constant. Either would have caught bug 1 when it was written.
