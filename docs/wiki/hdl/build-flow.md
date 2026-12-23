# Build Flow: Quartus Project

**Directory:** `hdl/proj/`

## Current target

| Property | Value |
|---|---|
| FPGA | Intel MAX 10 `10M08SAU169C8G` |
| Package | 169-ball UFBGA |
| Speed grade | C8 |
| Toolchain | Quartus Prime Lite 25.1 |
| Default profile | `FAST_SPEED=true`, `FAST_RAW_BUILD=false` |
| Fitter seed (current 2026-12-22 image) | 13 (generation 14; generation 13 used seed 3, generation 12 used seed 2, generation 11 used seed 4, generation 10 used seed 3, generation 9 seed 5, generation 8 seed 4, generation 7 seed 8, and the 2026-11-26 image seed 6; seed 24 built the superseded 2026-11-26 second-pass image; seed 55 the superseded 2026-11-26 first-pass image; seed 7 the superseded 2026-11-25 image; seed 52 the 2026-11-24 image; seed 1 the 2026-11-23 image; the earlier 2026-11-23 image used seed 42) |
| Logic use | 7,676/8,064 LEs (95%) |
| Registers / memory | 4,573 registers; 111,455/387,072 memory bits (29%) |

## Project inputs

| File | Purpose |
|---|---|
| `OLS_Logic_Analyzer.qpf` | Quartus project |
| `OLS_Logic_Analyzer.qsf` | Generated device, source, fitter, and assignment settings |
| `OLS_Logic_Analyzer.sdc` | Clock, I/O, and CDC constraints |
| `pin_assignments.csv` | Board pin source used to generate the wrapper |
| `OLS_Logic_Analyzer_wrapper.vhd` | Generated top-level wrapper; overwritten by the build |
| `compile.ps1` | Wrapper/QSF generation, compile, optional persistent programming |
| `seed_sweep.ps1` | Multi-seed timing sweep |
| `WIDE_DIVIDER_REBUILD.md` | 24-bit generator-divider build and validation record |

## Compile and program

`compile.ps1` locates Quartus through `$env:QUARTUS_DIR`, defaulting to
`C:\altera_lite\25.1std\quartus\bin64`:

```powershell
cd hdl\proj
.\compile.ps1 -NoFlash          # default seed 3
.\compile.ps1 -Flash
```

Parameters:

| Parameter | Meaning |
|---|---|
| `-Seed` | Fitter seed; default 3 (of 12 seeds swept on the current RTL, 3, 4, 12, 8, 2 and 11 closed timing) |
| `-NoFlash` | Compile without programming |
| `-Flash` | Program `output_files\OLS_Logic_Analyzer.pof` into CFM |
| `-RawOnly` | Set `FAST_RAW_BUILD=true` and omit the packed MSO pipeline |
| `-LegacyClkForward` | Use the old direct PLL c4 SDRAM clock instead of DDIO forwarding |

The script regenerates the wrapper and QSF, then runs the normal Quartus flow
through assembly and STA. `-Flash` deliberately uses the POF rather than an
SOF so the image survives power cycling. On the current Quartus 25.1 bench,
the MAX1000 JTAG interface also requires the Arrow USB-Blaster plugin from
Arrow USB Programmer2.

## Timing gate

The current 2026-12-22 image (fitter seed 13, generation 14) has slow 1200 mV,
85 C setup slack `fast_clk` +0.118 ns, `sdram_core_clk` +0.506 ns and `sys_clk`
+0.632 ns (5 of 15 seeds closed; 7,565/8,064 LEs).
The earlier 2026-12-22 image (fitter seed 3, generation 13)
has slow 1200 mV, 85 C setup slack `sdram_core_clk` +0.257 ns, `fast_clk`
+0.350 ns and `sys_clk` +0.605 ns (6 of 12 seeds closed; 7,566/8,064 LEs).
The 2026-12-16 image (fitter seed 2, generation 12) has slow 1200 mV,
85 C setup slack `sdram_core_clk` +0.068 ns, `fast_clk` +0.085 ns and
`sys_clk` +0.353 ns (3 of 9 seeds closed: 2, 8 and 7; 7,692/8,064 LEs). The
2026-12-14 generation-11 image (seed 4) had +0.193 ns, +0.277 ns and +0.546 ns
(4 of 9 seeds closed: 4, 11, 6 and 8; 7,690/8,064 LEs).
Every image's figures are in [FPGA Image History](../../fpga-images.md). The
2026-11-28 generation-8 image (also seed 4) had slow 1200 mV, 85 C setup slack `sys_clk` +0.600 ns, `fast_clk` +0.174 ns and `sdram_core_clk`
+0.360 ns (3 seeds tried, only seed 4 closed; seeds 8 at -0.165 ns and 9 at
-0.561 ns missed on `fast_clk`; 7,769/8,064 LEs). The previous 2026-11-27 seed-8
generation-7 image had `sys_clk` +0.418 ns, `fast_clk` +0.350 ns and
`sdram_core_clk` +0.148 ns. The text that
follows describes the 2026-11-26 seed-6 image: it passes all 66 post-fit timing
checks at the slow 1200 mV, 85 C corner. Worst setup slack is `fast_clk`
+0.395 ns, `sdram_core_clk` +0.464 ns, and `sys_clk` +0.631 ns; fast 0 C worst
hold slack is `sys_clk` +0.091 ns (`fast_clk` +0.104 ns, `sdram_core_clk`
+0.151 ns). Utilisation is 7,676/8,064 LEs (95%), so the margin is
still thin and the fit is placement-sensitive. The superseded 2026-11-26 seed-24
image (7,772/8,064 LEs) closed at `fast_clk` +0.307 ns, `sdram_core_clk` +0.313 ns
and `sys_clk` +0.300 ns. The superseded 2026-11-26 seed-55
image (7,933/8,064 LEs) closed at `fast_clk` +0.335 ns, `sdram_core_clk` +0.428 ns
and `sys_clk` +0.549 ns. The superseded 2026-11-25 seed-7
image (8,013/8,064 LEs) closed at `fast_clk` +0.204 ns, `sdram_core_clk` +0.114 ns
and `sys_clk` +0.526 ns. The superseded 2026-11-24 seed-52 image
(old RTL, 8,003/8,064 LEs) closed at `fast_clk` +0.094 ns, `sdram_core_clk`
+0.098 ns and `sys_clk` +0.232 ns. The 2026-11-23 seed-1 image (same RTL,
8,035/8,064 LEs) had a worst setup of +0.047 ns in the sweep (+0.026 ns when built
from a stale database; `compile.ps1` now always starts from a clean one). The earlier 2026-11-23 seed-42 image (8,026/8,064
LEs) closed at `fast_clk` +0.089 ns, `sdram_core_clk` +0.151 ns, and `sys_clk`
+0.332 ns.

For comparison, the 2026-10-13 seed-1 image (8,027/8,064 LEs) closed at `fast_clk` +0.024/+0.289 ns,
`sdram_core_clk` +0.226/+0.268 ns, `sys_clk` +0.194/+0.338 ns, and
`SPI_SCK_EXT` +10.769/+0.394 ns. The 2026-09-09 reference fit (seed 10, 7,713
LEs) closed at `fast_clk` +0.253/+0.291 ns, `sdram_core_clk` +0.178/+0.340 ns,
`sys_clk` +0.278/+0.223 ns, `SDRAM_CHIP_CLK_OUT` +1.098/+1.808 ns, and
`SPI_SCK_EXT` +12.025/+0.394 ns.

The latest timing fix represents the fast capture sample budget as a modular
carry-chain accumulator, keeps packed ready registered, and separates the
continuous-budget reload pulse from the wide seed mux. This removes the live
22-bit equality/control cone from the 200.4 MHz capture path.

The build is seed-sensitive. On the 2026-10-13 RTL, only seed 1 closed timing;
every other placement tested failed by −0.082 ns or worse and seed 3 could not
fit at all (506 LABs required vs. 504 available). On the current block-RAM-pass RTL (3389102) a sweep of seeds 1-40 closed timing at 21
seeds (best 6, then 29 and 27) and none fail to fit; on the second-pass RTL (f09e67d) 19 of 55 seeds closed
(best 24, then 3 and 10); on the earlier area-reduced RTL
(6eb736c) 21 seeds closed (best 55, then 48 and 43), 34 had negative slack and none
failed to fit; on the
ee664b8 RTL only seeds 7, 11 and 1 closed and 22 seeds needed 505 of the 504 LABs (no
fit); on the one before only seeds 1 and 52 closed. The 2026-11-26 image uses seed 6
(the earlier 2026-11-26 images used seed 24 and seed 55, the 2026-11-25 image used seed 7, the 2026-11-24 image used seed 52,
the 2026-11-23 images seed 1 and seed 42). Re-run a seed sweep after any RTL, pin, SDC, QSF, tool-version, or
fitter-option change:

```powershell
.\seed_sweep.ps1 -Seeds @(1,2,3,4,5,6,7,8,9,10)
```

Do not inherit timing or hardware-validation claims from an older image.
Review all setup, hold, recovery/removal, minimum-pulse-width, I/O, and CDC
reports before programming.

## Generated evidence

The signoff artifacts are under `hdl/proj/output_files/`:

| Artifact | Use |
|---|---|
| `OLS_Logic_Analyzer.fit.summary` | Device, utilisation, and fitter status |
| `OLS_Logic_Analyzer.sta.summary` | Per-domain timing gate |
| `OLS_Logic_Analyzer.asm.rpt` | Assembler status and SOF checksum |
| `OLS_Logic_Analyzer.sof` | Volatile SRAM image |
| `OLS_Logic_Analyzer.pof` | Persistent CFM image |

The current (2026-12-22, seed 13, generation 14) build's Programmer (POF) checksum is `0x01D2C159` (generation 13, seed 3, was `0x01D38C38`; generation 12, seed 2, was `0x01D86F32`; generation 11, seed 4, was `0x01D76A6F`; generation 10, seed 3, was `0x01D501DB`; the seed-4 generation-8 build was `0x01DA86D2`, the seed-8 generation-7 build `0x01D7AB13`, the seed-4 generation-6 build `0x01D469FE`, the generation-5 seed-8 build `0x01D3A01A` and the seed-6 build `0x01D61500`; the
2026-09-09 seed-10 reference SOF was `0x0050492F`). A checksum identifies a build for bench
records; it is not a cryptographic integrity proof. The current SOF and POF
SHA-256 hashes are recorded in [FPGA Image History](../../fpga-images.md).

## Verification sequence

```mermaid
flowchart LR
    RTL[RTL + QSF + SDC] --> BUILD[Quartus compile]
    BUILD --> STA{All timing checks clean?}
    STA -->|no| REJECT[Reject or re-sweep]
    STA -->|yes| SIM[Maintained GHDL gate]
    SIM --> PROGRAM[Program POF]
    PROGRAM --> SMOKE[10-check hardware smoke]
    SMOKE --> FULL[Full host validation]
    FULL --> UI[37-case browser hardware matrix]
    UI --> SIGNOFF[Update status and traceability]
```

## Build profiles

| Profile | `FAST_SPEED` | `FAST_RAW_BUILD` | Purpose |
|---|---:|---:|---|
| Full (default) | true | false | Shipping mixed-signal image with packed MSO and 24-bit generator divider |
| Raw-only | true | true | Diagnostic image without the packed MSO pipeline |
| Slow/debug | false | profile-specific | Low-speed simulation or hardware investigation |

The current timing and connected-board claims apply only to the full seed-6
profile (2026-11-26). See [Wide-Divider Rebuild](../../../hdl/proj/WIDE_DIVIDER_REBUILD.md)
and [Verification Traceability](../verification-traceability.md).
