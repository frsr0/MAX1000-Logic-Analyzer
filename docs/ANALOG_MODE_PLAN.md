# MAX1000 Analog And Mixed Mode Plan

This note separates the capture modes and the MAX1000 ADC mux mapping. The RTL
now has explicit profiles for mixed, high-speed analog, and maximum analog;
Quartus fitting and on-hardware timing have been run on the current bitstream.
The figures below are the 2026-11-26 measurements on the generation-5/6
images (99.4 kS/s, 49.7 kframes/s, 24.85 kS/s per lane). Since 2026-11-27 the
generation-7 image converts at 992,080 conversions/s (PLL c3 9.92 MHz, ADC IP
divide-by-10, pipelined commands): 992.08 kS/s one channel, 496.04 kframes/s
mixed and 248.02 kS/s per lane; see [fpga-images.md](fpga-images.md). The
generation-8 image (2026-11-28) adds a two-channel analog source (`REG_FLAGS` bit 7,
Packed_Pair) at 496.04 kS/s per channel and fixes the packed path's 11-bit delta
saturation (deltas now wrap modulo 4096, block width 0..12).

## Current Implementation

The FPGA has three ADC scan profiles:

| Path | RTL behavior | Host behavior | Status |
|---|---|---|---|
| Digital-only | 2-byte frames, 16 digital channels | Used for digital single/continuous/rolling captures | Good; reaches full digital rate |
| Narrow digital | 2-byte packed words; one selected digital channel, 16 time samples per word | Used for 200 MHz narrow rolling mode | Works in finite and continuous hardware validation |
| Mixed | 5-byte frames: 16 digital bits plus ADC1-ADC2 packed as two 12-bit values | Used for mixed mode | Works at 49.7 kframes/s (measured from the ring producer 2026-11-26; earlier documents said 125 kframes/s); digital is sampled once per ADC frame |
| High-speed analog | 2-byte frames: one selected 12-bit ADC mux result | Used for high-speed analog mode | Works at 99.4 kS/s (ADC-paced, one frame per conversion, measured 2026-11-26; earlier documents said 1 MSPS); default host selection is ADC1/AIN3 |
| Maximum analog | Packed MSO stream with ADC1-ADC4 round-robin samples | Used for maximum analog mode | Four distinct physical lanes at 24.85 kS/s per lane (248.02 kS/s on generation 7 and later) |
| Two-channel analog | The same packed stream with `REG_FLAGS` bit 7 (Packed_Pair): lanes A, B, A, B; bits 9:8 name lane A and bits 11:10 lane B | Used for two-channel analog mode (`analog_pair`, `analog_pair_continuous`); the host merges lanes 0+2 into A and 1+3 into B | Generation 8: two inputs at 496.04 kS/s per channel (992,080 / 2) |

Board-guide mapping is not a linear `AIN0..AIN7` sequence. The reduced mixed
frame exposes the physical ADC1/ADC2 lanes as `a1` (`AIN3`) and `a2` (`AIN1`).
Maximum analog uses the separate packed MSO path and scans the four documented
physical inputs:

| Board pin/result | ADC mux channel | Mixed ADC1-ADC2 | Maximum analog |
|---|---:|---|---|
| AIN3 | ADC1 | Yes (`a1`) | Yes |
| AIN1 | ADC2 | Yes (`a2`) | Yes |
| AIN4 | ADC3 | No | Yes |
| AIN6 | ADC4 | No | Yes |

The original root cause was RTL selection, not the frontend. That is now
addressed by widening ADC selections to 0-31, adding ADC8 to the ADC IP mask,
threading `Analog_Profile` and `Analog_Channel` out of `REG_FLAGS`, and deriving
the frame boundary from the active profile instead of always using `adc7_valid`.

## Target Four Modes

These are the four main user-facing mixed-signal modes. The separate narrow
digital mode is a digital-only rolling optimization, not a fifth analog mode.

| User mode | Goal | Current support | Required fix |
|---|---|---|---|
| Full digital | 16 digital inputs at maximum digital speed, up to 200 MHz in speed builds | Supported | Keep existing digital path |
| Mixed | A mix of analog and digital at the best practical combined speed | Supported via 16 digital + ADC1-ADC2 frame at 49.7 kframes/s | Keep pin-map/noise validation current |
| High-speed analog | Maximum analog detail for one selected physical analog input | Implemented as a one-slot ADC profile | Add UI channel selector beyond default ADC1/AIN3 |
| Maximum analog | All four current physical analog inputs at best per-channel detail | Packed MSO profile with ADC1-ADC4 at 24.85 kS/s per lane | Keep physical-input validation current |

## RTL Work

Implemented:

1. `REG_FLAGS` bit 4 selects analog-only framing.
2. `REG_FLAGS` bits 6:5 select the analog profile; profile `01` is maximum
   analog, profile `00` is high-speed analog when analog-only is set.
3. `REG_FLAGS` bits 12:8 select the ADC mux channel for high-speed analog.
4. ADC selections are widened to 0-31 and the ADC IP mask includes ADC8 and
   ADC16.
5. `OLS_SDRAM_Top` selects slots per profile. The product maximum-analog mode
   enables the packed MSO pipeline (`REG_FLAGS` bit 20), which converts ADC1-4.
6. The host decodes 5-byte mixed and 2-byte high-speed frames directly. The
   maximum-analog strategy decodes the packed MSO stream into four genuinely
   distinct lanes; it does not expose the legacy raw `MODE_ANALOG_ALL` frame
   as the product profile.
7. Narrow digital uses `REG_FLAGS` bit 13 plus bits 17:14 for the selected
   digital channel and packs 16 consecutive time samples per word.

## Host And UI Work

Implemented:

1. Frontend mode choices expose mixed, high-speed analog, and maximum analog.
2. Backend API accepts `analog_fast` and `analog_all`.
3. Host decode supports variable analog frame layouts.
4. Captured analog channel IDs preserve mux identity, for example `a1`,
   `a8`, and `a16`.
5. Frontend and backend expose `digital_narrow` as a 200 MHz rolling option.

Remaining:

1. Add a frontend selector for the high-speed analog ADC/physical input.
2. Report bitstream profile metadata directly rather than relying only on host
   mode constants.

## Verification

Completed on the current bitstream:

1. Quartus timing closes for the 100/200 MHz speed build.
2. Hardware validation passes `449/449` on the current 2026-11-26 seed-6 image (0 skipped, jumper fitted; the 2026-09-09 seed-10 reference passed `436/436`), including mixed, high-speed analog,
   maximum analog, mixed/digital recovery, and 200 MHz narrow packed digital
   finite/continuous capture.
3. Rate measurement from the ring producer (2026-11-26) gives 99.4 kS/s for
   high-speed single-channel analog and 49.7 kframes/s for mixed mode; the
   earlier 1 MSPS and 125 kframes/s figures were not the true frame rates. Maximum analog returns four physical
   lanes at 24.85 kS/s per lane.
4. The 37-case real-browser matrix passes in full, with waveform screenshots
   regenerated at 1440×1400 and visually checked for the expected lane shapes.

Still useful follow-up:

1. Open-input and grounded-input tests to explain noise: floating ADC mux inputs
   and unconnected board pins will show noise unless the UI marks them unmapped
   or the RTL stops scanning them.
