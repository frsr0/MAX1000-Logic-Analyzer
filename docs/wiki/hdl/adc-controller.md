# ADC Controller: `ADC_Controller`

**File:** `hdl/rtl/ADC_Controller.vhd`

`ADC_Controller` adapts up to four requested MAX 10 ADC mux channels onto the
`altera_modular_adc_control` command/response interface. Capture-profile policy
lives in `OLS_SDRAM_Top`; the controller itself is an indexed round-robin
request sequencer.

## Interface

| Port group | Purpose |
|---|---|
| `sys_clk`, `adc_clk`, `reset` | Command FSM clock, 9.92 MHz conversion clock, reset |
| `ch0_sel`-`ch3_sel` | ADC mux indices, each 0-31 |
| `ch0_start`-`ch3_start` | Per-channel request bits |
| `ch0_result`-`ch3_result` | 12-bit conversion results |
| `ch0_valid`-`ch3_valid` | One-cycle result strobes |

After ADC initialization, the controller latches the requested-channel vector,
walks indices 0-3 and issues one command for every asserted request. It keeps
`cmd_valid` high and puts the next channel on the bus the cycle after each
acceptance, so a command is always waiting while a conversion runs. Results come
back one conversion late; an in-order queue of issued channels matches each
result to its channel slot.

Why the commands are pipelined: the modular ADC IP takes the next command while
a conversion runs and acknowledges it (`cmd_ready`) as the conversion ends. With
no command waiting it flushes the result and waits two more conversion periods
(WAIT_PEND, then PRE_CONV). The earlier controller issued one command and waited
for its result before the next, so only one conversion period in three produced
a result.

## Active capture profiles

`OLS_SDRAM_Top` translates `REG_FLAGS` into request/select behavior:

| Product profile | ADC behavior | User-facing rate |
|---|---|---:|
| Analog fast | Request one selected mux channel | 992.08 kS/s (one frame per conversion) |
| Mixed scan | Request two ADC results alongside 16 digital inputs | 496.04 kframes/s (half the conversion rate) |
| Maximum analog | Packed MSO mode requests ADC1-ADC4 in round robin | 248.02 kS/s per physical lane (one-channel ADC rate / 4) |

These are the generation-7 rates (conversion rate 992,080 per second). Images
before generation 7 convert at 99,400 per second and give 99.4 kS/s,
49.7 kframes/s and 24.85 kS/s per lane.

`REG_FLAGS` bits 31:24 hold the analog frame decimation: the frame path
(one-channel and mixed) keeps one ADC frame in every (value + 1), counted in
real ADC frames, so a lower rate is exactly the full rate / K. Packed
four-channel does not use it.
The maximum-analog backend deliberately uses packed MSO output. The legacy
raw `MODE_ANALOG_ALL` frame path did not represent eight independent physical
lanes and is not the product contract.

## MAX1000 physical inputs

| ADC mux | Board label | Header |
|---:|---|---|
| 1 | AIN3 | J1/5 |
| 2 | AIN1 | J1/3 |
| 3 | AIN4 | J1/6 |
| 4 | AIN6 | J1/8 |

Other MAX1000 mux inputs are represented in board metadata where physically
available, but the current four-lane packed product profile is ADC1-ADC4.

## Clocking and framing

The MAX 10 ADC hard IP receives a 9.92 MHz clock from PLL c3 (12 MHz x 167 / 202;
counter 101 of the 1002 MHz VCO). The IP's clock divider is set to divide-by-10
(clkdiv 2), so the ADC core clock is 992.08 kHz, just under the 1 MS/s rating.
Before generation 7, c3 was 11.93 MHz with divide-by-40 (clkdiv 4, meant for a
40 MHz input), a 298 kHz core clock. The SDC `adc_clk` constraint matches. The
top-level capture logic converts valid strobes into either a single-lane raw
frame, mixed framing, or packed four-lane MSO blocks. ADC codes are converted
to volts in the host/backend with a 3.3 V, 12-bit scale.

## Verification

- `tb_adc_controller.vhd` is in the maintained GHDL gate and checks request
  ordering, channel selection, and result strobes. The ADC model
  (`tb/support/altera_modular_adc_control_model.vhd`) follows the IP handshake:
  acknowledge at conversion end, results one conversion late, slow path when no
  command waits. Test 4 checks 400 conversions in 400 slots with every result on
  its channel and none lost.
- Packed four-lane behavior is covered by the MSO simulations and the
  connected-board maximum-analog single/live matrix.
- `tb_analog_preamble.vhd` is a required passing regression and checks that
  the packed analogue preamble completes with balanced channel output.

See [MSO Capture](mso-capture.md), [Capture Strategies](../backend/capture-strategies.md),
and [Hardware Validation](../hardware-validation.md).
