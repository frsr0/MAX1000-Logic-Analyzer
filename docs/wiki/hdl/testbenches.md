# HDL Testbenches

**Directory:** `hdl/tb/`

All 80 `tb_*.vhd` files are part of the required GHDL 6.0 gate. There are no
orphan, toolchain-blocked, expected-failure, or ignored testbench lists.

## Run the gate

```bash
# Complete required gate
bash hdl/tb/run_all_tbs.sh

# One bench, using the same analysis and pass criteria
FILTER=tb_bit_engine_div24 bash hdl/tb/run_all_tbs.sh
```

The runner analyzes shared RTL/support once, then runs every bench. A bench
passes only when it explicitly calls `finish` with no error/failure assertion.
Reaching `--stop-time`, hanging until the wall timeout, or merely producing no
failure is not a pass. Per-bench stop-time overrides cover deliberately long
scenarios without weakening those rules.

CI pins `ghdl/ghdl:6.0.0-mcode-ubuntu-22.04` (the mcode backend). The 6.0.0
llvm and gcc images fail VHDL-2008 external names (`<<signal ...>>`) at run
time with "NULL access dereferenced" or a core dump, even in a 20-line design
(checked 2026-11-17). `tb_cont_read` and `tb_refresh_readback` use external
names, so use an mcode build of GHDL to run them. The Windows GHDL 6.0.0 build
used for the 2026-11 runs is mcode.

On this workstation GHDL 6.0 LLVM is installed in WSL at
`/home/fraser/.local/opt/ghdl-6.0.0-llvm/bin/ghdl`, with
`GHDL_PREFIX=/home/fraser/.local/opt/ghdl-6.0.0-llvm/lib/ghdl`. Both settings
are exported from `/home/fraser/.profile`, so a fresh login shell can run the
gate without a one-off path override.

## Current result

The current signoff run (2026-11-28, generation 10) reports:

```text
HDL TB SUMMARY: 83 passed, 0 expected failures, 0 failed
Excluded orphaned TBs:
Excluded toolchain-blocked TBs:
Tracked by SUITE=known-failures:
```

The formerly excluded generator benches were migrated to the active public
interfaces. Benches that used fragile external hierarchical names now assert
public ready/valid, status, and data contracts instead. All benches have
bounded scenarios and explicit completion.

## Repaired expected failures

The previous eight XFAILs are now ordinary required tests:

| Bench | Repair and strict contract |
|---|---|
| `tb_sdram_controller` | Corrected command/data skew; checks exact write/read ordering and DQ ownership |
| `tb_core_stream` | Corrected stream pipeline behavior; checks exact public stream data and teardown |
| `tb_raw_stream_teardown` | Repaired readback unwind; verifies bounded data integrity and clean return to command mode |
| `tb_analog_preamble` | Removed the ADC metavalue stall; checks complete, balanced packed preamble output |
| `tb_continuous_wedge` | Completed the command handshake and continuous capture renewal path |
| `tb_gen_loopback` | Repaired generator start/read-valid behavior; checks generated transitions through capture |
| `tb_ols_rle_raw_stream` | Bounded the RLE run counter and requested-sample budget; checks exact decoded length |
| `tb_led_controller` | Corrected DONE-to-IDLE sequencing; checks the visible LED state transitions |

## Coverage by subsystem

| Area | Required benches |
|---|---|
| SPI/CRC | `tb_crc`, `tb_crc2`, `tb_spi_slave`, `tb_spi_protocol`, `tb_spi_packet_tx`, `tb_spi_rx_oversize`, `tb_spi_packet_link`, `tb_ols_interface`, `tb_ols_capture_contract` |
| Capture/readout | `tb_minimal_capture`, `tb_capture_path`, `tb_capture_compressor`, `tb_delta_rle_backpressure`, `tb_batched_reads`, `tb_core_batched_reads`, `tb_core_stream`, `tb_repeated_blockreads`, `tb_stream_readout`, `tb_stream_tput`, `tb_raw_stream_teardown`, `tb_ols_rle_raw_stream`, `tb_top` |
| FAST/continuous | `tb_fast_analyzer`, `tb_fast_capture_budget`, `tb_fast_capture_elastic_buffer`, `tb_continuous`, `tb_continuous_rate1`, `tb_continuous_wedge`, `tb_fifo_bridge`, `tb_fla_drop`, `tb_flush_path`, `tb_pump_tput` |
| Packed/MSO/compression | `tb_analog_packer`, `tb_analog_wrap`, `tb_analog_preamble`, `tb_mso_capture_probe`, `tb_mso_full_roundtrip`, `tb_rle_compressor`, `tb_delta_rle_compressor`, `tb_digital_rle_exactly_once`, `tb_packed_continuous_renew` |
| Generator/trigger | `tb_signal_gen`, `tb_gen_full`, `tb_gen_loopback`, `tb_gen_start`, `tb_gen_start_sim`, `tb_gen_spi_decode`, `tb_gen_uart_decode`, `tb_gen_uart_repeat_decode`, `tb_bit_engine_repeat`, `tb_bit_engine_div24`, `tb_bit_engine_fifo_counts`, `tb_bit_engine_finish`, `tb_protocol_trigger`, `tb_level_match_cdc` |
| Peripheral/control | `tb_adc_controller`, `tb_uart_interface`, `tb_sdram_controller`, `tb_sdram_interface`, `tb_led_controller` |
| Diagnostic/seams | `tb_probe_core`, `tb_probe_run`, `tb_tiny` |

`tb_analog_wrap` (generation 8) checks that the packed delta coding round-trips exactly: 256 samples each of a full-scale square wave, a wrapping +1500 ramp and random codes, at block widths 3..12. `tb_analog_packer` is now 12-bit and `tb_spi_rsp_bytes` expected `BF 08` then.

`tb_level_match_cdc` (generation 9) checks the level-trigger compare on the coherent fast_clk word: bits 1:0 swap 01 <-> 10 400 times (the trigger state 11 never exists) while bits 15:2 change at random; a model of the old per-bit path (bit 0 reaching sys_clk 6 ns late) fires on it, `level_match_cdc` never does, with sys_clk on the fast_clk edges and 3 ns off them. A 11 that lasts one 5 ns sample is caught from either fast edge phase within 4 sys cycles, and the mask and value select the match. The GHDL suite was 80 passed at generation 9.

Generation 10 adds three benches for code-review fixes; each passes on the new RTL and fails on the old:

- `tb_spi_rx_oversize`: a packet whose LEN is longer than `MAX_RX_PAYLOAD_BYTES` gives a clean oversize error with no payload bytes, the next good packet is received, and LEN equal to the limit is accepted (the old RTL stored LEN before checking it, an out-of-range assignment).
- `tb_bit_engine_fifo_counts`: host TX writes during a burst load and RX reads during a push keep both FIFO counts equal to the pointer distance every cycle, raise no false RX overflow, and the burst sends every loaded byte (the old RTL assigned a count twice in one cycle and lost an update).
- `tb_delta_rle_backpressure`: a feeder that offers a sample every cycle, honouring `in_ready`, pushes 4,000 samples and gets all 3,000 expected output words back; the output FIFO peaked at 3 of its 16 words (the old RTL accepted a sample while a block's 16th waited and lost it).

`tb_spi_rsp_bytes` expected `BF 0A` then; the GHDL suite was 83 passed.

Generation 11 adds `tb_bit_engine_finish`: a repeating two-byte pattern runs three whole passes, Finish is asked for in the middle of the fourth, and the engine must stop exactly at the end of that pass, hold the last symbol its full time, go idle and leave the FIFO empty; a second run proves a clean restart. `tb_spi_rsp_bytes` expected generation byte `0x0B` then; the GHDL suite was 84 passed.

Generation 12 adds `tb_bit_engine_finish_edge`: a TX FIFO write landing on the exact clear cycle of a finishing pass must be dropped (it failed on the generation-11 RTL with `TX_Used` = 3), and a finish with a full 256-byte FIFO must leave it empty. `tb_spi_rsp_bytes` checks the bit-5 readback of `REG_GEN_DATA` and expected generation byte `0x0C` then. The GHDL suite was 85 passed.

Generation 13 extends `tb_spi_rsp_bytes`: the configuration registers' power-up defaults, a write and read-back of all 17, and that a pin-map write or an address above `0x7F` leaves the block-RAM copy alone. It expected generation byte `0x0D` then; the GHDL suite was 85 passed.

Generation 14 adds `tb_live_rate_change`: a divider write during a FAST_SPEED capture of a counter that steps every FAST_CLK. The step between stored samples must be the old divider up to one sample and the new one from there on, with none lost, repeated or odd. Generics move the change across clock phases and try both directions. `tb_spi_rsp_bytes` expects generation byte `0x0E`. The GHDL suite is 86 passed.

`tb_adc_controller` Test 4 runs against a modular-ADC model that follows the IP handshake (acknowledge at conversion end, results one conversion late, slow path when no command waits; channel-tagged data through `adc_model_tagged` in `sim_pkg`). It checks 400 conversions in 400 slots with every result on its channel and none lost.

`tb_bit_engine_div24` uses divider values 1,000, 83,499, and 65,536 and
checks exact output periods; the latter two prove the value is not truncated
to 16 bits.

## Support models

`hdl/tb/support/` provides simulation packages/models for clocks, SDRAM pins
and storage, Altera megafunctions, `dcfifo`, `lpm_divide`, MAX 10 ADC control,
and common test utilities. Independent exploratory benches under `hdl/sim/`
remain outside this `tb_*.vhd` inventory and retain their own Makefile and
documentation.

The connected-board suite remains the authority for fitted-image electrical
behavior; simulation alone does not prove timing closure or pin routing. See
[Verification Traceability](../verification-traceability.md).
