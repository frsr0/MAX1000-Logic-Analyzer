# ADR-003: Cut-Short Stream Contract

**Status:** Accepted  
**Date:** 2026-11-23

## Context

The host reads SDRAM captures over SPI in three ways:

- generic block reads, with the request and the response in separate CS frames;
- raw streams and rle streams, with CS held low for the whole stream (up to 16,384 samples per request).

A host may end a held-CS stream early by raising CS. Typical causes are a timeout, a cancelled live window, or a watchdog.

Before 2026-11-23 the FPGA did not handle this. It kept reading the abandoned request from SDRAM into its 1,024-word response FIFO. The CS-rise drain also stopped on the first empty cycle, so the next read started late, by 199 to 297 samples (seed 2 image: rle 247 samples late, raw 297 samples late, 6 of 6 reads affected).

## Decision

Shipped in commit `f82e808` on the seed-42 image.

- **SPI interface (`OLS_Interface`, FPGA):** on a CS rise, it toggles a cancel signal (`Blk_Rd_Cancel_Tog`) if a raw or rle stream request was issued in that frame.
- **SDRAM side (`Fast_Logic_Analyzer_SDRAM`):** the cancel toggle is synchronised (2 flip-flops plus an edge detector). The core then stops its stream readout: it clears `stream_active`, drops the pending read, and stops FIFO writes.
- **Drain:** `OLS_Interface` keeps draining the response FIFO, popping one word every other cycle because the FIFO empty flag lags a pop. It finishes only when the FIFO is empty AND the next command has left IDLE.

Generic block reads are not cancelled by a CS rise, because their response legitimately arrives in a later frame.

## Contract

After any held-CS raw or rle stream, whether it completes or is cut short, the next read of any kind returns data from its own requested address with zero sample offset.

`CMD_START_LIVE_STREAM` direct streams use a separate live FIFO and are outside this contract.

## Evidence

- `host/debug/live_rle_cut_short_probe.py --mode both` on seed 42: 12/12 reads are byte-identical to a block read at offset 0.
- GHDL `tb_core_stream` assertion D cuts two raw streams short, then checks that block reads start at their own address. It fails on the old RTL.

## Consequences

**Positive:**
- Host drivers may abandon a stream at any point without a reset.
- Retrying long multi-window streams (for example live rle read-ahead) is no longer blocked by stale-state risk.

**Negative:**
- Any future change to the readout path must keep `tb_core_stream` assertion D and the cut-short probe passing. Either one failing means the contract is broken, even if the other tests pass.
