# Feature and Coverage Matrix

This page is the cross-layer index for the implemented product. It identifies
where a feature lives, how it is exposed, and what evidence supports it. A
feature marked **HW** has been exercised on the physical MAX1000; **SW** means
software/mock or simulation coverage; **limited** means the feature exists but
has an explicit scope boundary.

## Acquisition and signal processing

| Feature | Frontend / backend surface | HDL / host implementation | Evidence and scope |
|---|---|---|---|
| Digital capture | Capture controls, CaptureManager | `Fast_Logic_Analyzer_SDRAM`, `OLSDeviceSPI` | **HW**; 16 channels, up to 200.4 MHz |
| Deep SDRAM capture | Depth selector, capture strategies | SDRAM controller and write pump | **HW**; 4,194,304 × 16-bit words |
| BRAM fast capture | Fast/narrow strategy | 1,024-word BRAM path | **HW** |
| Continuous/ring capture | Live capture and session streaming | Triple-buffer ring path | **HW**; lifecycle and recovery checks |
| Accelerometer direct live waveform | Live accelerometer card and worker | Ordered binary FPGA FIFO tap with legacy text fallback | **SW + HW**; per-client lossless transport, sequence-gap reset, and separate queue/timing metrics |
| Narrow packed capture | "High-speed few channels" Single and Live, "Packed channels" picker and decoder | 16 / L samples of 1, 2, 4 or 8 adjacent channels per word (feature bit 7 for more than one) | **HW**: 1 lane at 200.4 MHz, 1/2/4/8 lanes gap-free Live at 20/10/5/2.5 MHz (2026-11-27); maintained simulation coverage |
| Analog-fast | Analog-fast mode and analog waveform | One MAX10 ADC lane | Input selectable (AIN3 default; selection checked on the board with only AIN3 driven, 2026-12-24). **HW**; ADC1/AIN3 profile and physical analog checks; 992.08 kS/s on generation 7 (99.4 kS/s before), lower rates by frame decimation, Live at the full rate |
| Two-channel analog | "Analog - two channels" source, two input selects | Packed MSO path with `REG_FLAGS` bit 7 (Packed_Pair): lanes A, B, A, B; bits 9:8 and 11:10 name the lanes; host merges lanes 0+2 and 1+3 | **HW** (generation 8); any two different inputs of `AIN3`, `AIN1`, `AIN4`, `AIN6` at 496.04 kS/s per channel, single and Live (gap-free, 300 s soak) |
| Maximum analog | Maximum-analog single/live modes | Packed MSO path, ADC1-ADC4 (`AIN3`, `AIN1`, `AIN4`, `AIN6`) | **HW**; four distinct lanes at 248.02 kS/s each on generation 7 (24.85 kS/s on generation 6); Live is gap-free on a generation-6 image (`REG_FLAGS` bit 23 drops the digital packets); since generation 8 deltas wrap modulo 4096 so steps over 1023 codes decode exactly |
| Mixed-signal capture | Mixed mode and analog/digital panels | Raw five-byte frames: 16 digital bits plus two ADC results | **HW**; 500,000 packed words; 496.04 kframes/s on generation 7 (49.7 before), Live up to 496.04 kHz |
| Digital RLE | Readback codec selection | Full-word/direct RLE | **HW**; bit-exact matrix through 200.4 MHz |
| Packed `delta_rle` | Readback codec selection | Delta calculator + digital RLE + MSO stream | **HW**; lossless finite matrix and live characterization |
| Raw readback | Session waveform transport | SPI block read path | **HW** |
| Triggering | Trigger panel and backend trigger service | Level/edge trigger (`REG_TRIGGER_MASK`), UART byte hardware trigger, generic pattern trigger, plus software search | **HW**; Test 14f (internal FSM) and 14g (UART 0x55 through physical jumper, match_mask=0xFF); Test 14b2 level and two-channel pattern triggers; from generation 9 the level compare runs on the coherent 200 MHz word (`level_match_cdc`), so it cannot fire on a torn mix of two states |
| Measurements | Measurements panel/API | Digital, analog, bus measurement services | **SW** and frontend E2E coverage |
| Waveform LOD/downsampling | Canvas viewer | WaveformStore, worker, MSAW/LOD services | **SW**; transport and zoom performance coverage |

## Protocol decoding and generation

| Protocol / feature | Decode support | Generate / hardware support | Evidence and scope |
|---|---|---|---|
| UART | UART decoder, parity/framing/break | Bit Banger UART, one-shot or live repeat | **HW** loopback, live capture, and 1,200-115,200 baud sweep |
| I²C | START/STOP, address, ACK/NACK, 7/10-bit | Master write/read Bit Banger | **HW** via jumper and LIS3DH |
| SPI | Configurable CPOL/CPHA, MOSI/MISO/CS | SPI mode 0 and mode 3, CS/MISO routes | **HW** loopback and LIS3DH mode-3 reads |
| RS-485 | Half-duplex decoder | UART-compatible generator plus DE route | **HW** loopback and generator matrix |
| SWD | SWD packet decoder | SWD line-reset/turnaround/ACK generator, open-drain SWDIO/SWCLK (external pull-ups) with the SWDIO pin captured; [request form and per-request answers](generator-routing.md#swd-requests) | **SW** protocol path and mock target; no real SWD target tested |
| Modbus RTU | Stacked UART decoder with CRC/function parsing | MIL/generator workflows | **SW/HW** where a loopback or device is available |
| Parallel bus | Clocked multi-channel decoder | Not a dedicated generator protocol | **SW** decoder coverage |
| 1-Wire | Reset, presence, and byte decoder | No dedicated hardware generator | **SW** decoder coverage |
| PWM | Pulse/frequency/duty decoder | Bit Engine/Bit Banger templates and FPGA repeat | **HW** loopback and repeat path |
| Raw Bit Banger | Raw waveform capture through normal channels | Two-output 2-bit symbol engine | **HW** through loopback and peripheral routes |
| [Waveform replay](generator-routing.md#waveform-replay) (Replay tab, MCP `replay_preview`/`replay_play`) | One or two captured digital channels | Bit Banger pattern of at most 1,024 symbols, once or looping | **HW** on D0 and D1 with nothing connected (loop, one-shot, two channels, 2026-12-24); **SW** for the rest |
| LIS3DH accelerometer | Standard I²C decoder on live session | I²C and SPI register reads | **HW**; see [accelerometer.md](accelerometer.md) |
| Manchester / differential Manchester | Manchester decoder | Software encoder and preview | **SW** decoder/encoder tests |
| NRZ | NRZ decoder | Software encoder and preview | **SW** |
| I²S | I²S decoder | Preview/decode only; requires data, clock, and word-select | **SW** |
| CAN/CAN-FD-style | CAN decoder with CRC/frame fields | No dedicated board generator route | **SW** |
| LIN | LIN decoder with PID/checksum | No dedicated board generator route | **SW** |
| MIDI | MIDI decoder with running status | No dedicated board generator route | **SW** |
| PS/2 | PS/2 scan-code decoder | No dedicated board generator route | **SW** |
| Quadrature | A/B count/direction decoder | No dedicated board generator route | **SW** |
| HDLC | Flag, unstuffing, CRC decoder | No dedicated board generator route | **SW** |
| JTAG | TAP and scan decoder | SWD/JTAG generator path is separate | **SW** decoder; external target required |
| Infrared | NEC/RC5/RC6 decoder | No dedicated board generator route | **SW** |
| SMBus/PMBus | SMBus decoder with PEC | No dedicated board generator route | **SW** |

## Application features

| Feature | Documentation | Evidence / boundary |
|---|---|---|
| Device discovery and capabilities | [API Layer](backend/api-layer.md), [Hardware Abstraction](backend/hardware-abstraction.md) | **HW** backend smoke |
| Real and mock hardware adapters | [Existing Host Adapter](backend/existing-host-adapter.md), [Mock Device](backend/mock-device.md) | **SW/HW** |
| Session persistence | [Session Model](backend/session-model.md), [Session Stores](backend/session-stores.md) | **SW** JSON/NPZ/session tests |
| REST API | [API Layer](backend/api-layer.md) | **SW** backend test suite |
| WebSockets and live diagnostics | [WebSocket Diagnostics](backend/websocket-diagnostics.md) | **SW** reconnect/topic tests; live browser evidence |
| CSV/JSON/VCD/PulseView-VCD/NPZ/HTML/PDF export | [Export Formats](backend/export-formats.md) | **SW** export/API and Playwright coverage |
| Decoder annotations and packet table | [Decoder UI](frontend/decoder-ui.md) | **SW** Playwright coverage |
| Cursor, markers, zoom, density shading | [Waveform Viewer](frontend/waveform-viewer.md) | **SW** Playwright coverage |
| Generator page and route capability gating | [Generator Controller](backend/generator-controller.md), [Generator Routing](generator-routing.md) | **HW/SW** |
| Machine-in-loop testing | [Machine-In-Loop](backend/machine-in-loop.md) | **SW** service/API coverage; external fixtures required for device claims |
| MCP4725 DAC test and stepped signal generator | [MCP4725 guide](mcp4725.md), MIL card | **HW** on SDA D3/SCL D4/VOUT AIN4 at `0x60` (re-measured 2026-11-16; the 2026-09-28 record lists SDA D4/SCL D3); **SW** for 506 selectable ordered pin pairs; saved trace replays preflight voltages, with host-timed rate and physical ACKs. [Evidence](../evidence/mcp4725-fast-2026-09-28/README.md) |
| MAX485 RS-485 module app (A/B scope, send/receive transcript, bus monitor, COM bridge, MCP) | [RS-485 guide](rs485-module.md), MIL card | **HW** for sends and self-sent frames across serial formats; no second bus device, com0com pair, or reply from another device tried |
| Modbus RTU requests from fields (RS-485 app, monitor, generator, MCP `modbus_request`) | [Modbus requests](rs485-module.md#modbus-requests) | **HW** frames out of the generator over UART and RS-485, pins included (2026-12-24); the RS-485 app, the open bus and real replies **SW** only |
| GP8600 voltage/current DAC app (set, sweep, looping six-value pattern, live waveform, MCP) | [GP8600 guide](gp8600.md), MIL card | **HW** at `0x58` on PMOD 1-2, read back on AIN3 through a 6.8k/2.32k divider: 0-6, 0-10 and 0-12 V and 0-20 mA sweeps (2026-12-14); 110 loop starts and stops on generation 11 with the module still working. 0-5 V checked at one low value only. |
| MAX6675 thermocouple datalogger | [MAX6675 guide](max6675.md), MIL card | **HW** for two sensors on separate lines (PMOD 1-3 and D4/D3/D2): live readings, logging through a capture, CSV export, offsets, high alarm, notes, °F display, resume after a backend restart, automatic reconnect, run length and Clear; **SW** for four channels, shared SO/SCK, desktop alerts and long runs, which were not tested on hardware. |
| MCP server, `app_api`/`app_request` gateway and `app_ui`/`app_ui_act` window bridge | WEBAPP.md "AI / MCP integration", [desktop/README.md](../../desktop/README.md) | **SW** backend and frontend unit tests |
| I2C bus tool (scan, register read and write, bus clear, MCP) | [I2C bus tool](i2c-tool.md), MIL card | **HW** scan, write, NACK and bus clear with a GP8600 (2026-12-24); register read with the on-board sensor through the same driver code; stuck lines in tests only |
| SPI bus tool (modes 0-3, both bit orders, send and read, MCP) | [SPI bus tool](spi-tool.md), MIL card | **HW** mode 3 at 10 kHz to 2 MHz, a 63-byte transfer and a mode 0 ID read with the on-board sensor (2026-12-24); header pins, CS route, modes 1 and 2, LSB first and an external device not checked (**SW** unit tests only) |
| Hardware lab launchpad (eight apps; closed apps keep running) | [Pages](frontend/pages.md) | **SW** unit tests |
| Debug bundles and sanity checks | [WebSocket Diagnostics](backend/websocket-diagnostics.md) | **SW** |
| Frontend screenshot/e2e suite | [Build and Test](frontend/build-and-test.md) | Typecheck/build pass; hardware scenario includes real-board sessions |
| Bit Banger scripts and presets | [Recent Software Features](recent-software-features.md) | **SW/HW**; 256-byte (1,024 two-bit symbol) FIFO boundary |
| Exact generator rate reporting | [Generator Controller](backend/generator-controller.md) | **HW/SW**; metadata-selected 16/24-bit divider and periodic output frequency |
| Global production coverage gate | [Frontend Build and Test](frontend/build-and-test.md), [Verification](verification-traceability.md) | **SW**; backend and frontend literal 100% statement/branch gates, frontend function/line gate |
| Live generator output | [Generator Routing](generator-routing.md) | **HW** for UART/RS-485/Bit Banger during rolling capture |
| CSV/VCD waveform import | [Recent Software Features](recent-software-features.md) | **SW** importer and session tests |
| Session comparison | [Recent Software Features](recent-software-features.md) | **SW** alignment/divergence tests |
| Analysis views | [Recent Software Features](recent-software-features.md) | **SW** spectrum, spectrogram, XY, correlation, envelope, threshold sweep |
| Decoder quality scores | [Recent Software Features](recent-software-features.md) | **SW** host confidence estimate, 0–1 |
| Protocol activity dashboard | [Recent Software Features](recent-software-features.md) | **SW** event-density/error summary |
| Command palette | [Recent Software Features](recent-software-features.md) | **SW** Ctrl/Cmd+K navigation/actions |

## Hardware and build contract

| Item | Current validated value |
|---|---|
| FPGA | Intel MAX 10 `10M08SAU169C8G` |
| Full build | `FAST_SPEED=true`, `FAST_RAW_BUILD=false`, Quartus 25.1, seed 2 (2026-12-16) |
| Timing | Slow-85C setup: `sdram_core_clk` **+0.068 ns**, `fast_clk` **+0.085 ns**, `sys_clk` **+0.353 ns** |
| Logic use | 7,692/8,064 LEs (95%) |
| Generator divider | 24-bit `REG_GEN_BAUD`; feature-advertised through metadata |
| Generator finish flag | `REG_GEN_DATA` bit 5 ends a repeating pattern at the end of its pass (generation 11; `tb_bit_engine_finish`; readable back from generation 12) |
| Current POF | SHA-256 `AD7113429B7DBBBAD1C7B94013C94AB55699106A84BC2C4497DB0B408BC53018`, checksum `0x01D2C159` (generation 14, metadata byte 11 `0x0E`) |
| Current regression | Seed 13, generation 14 (2026-12-22): codec suite three times; full suite 429/429 (13 skipped for fixtures not fitted); 86 GHDL |
| Previous regression (generation 13) | Seed 3 (2026-12-22): codec suite three times; full suite 429/429 (13 skipped for fixtures not fitted); 85 GHDL; browser (no jumper, no MAX6675 wired) matrix 5/5, `hardware.spec.ts` 53/53 (live and mock-fixture tests). |
| Previous regression (generation 12) | Seed 2 (2026-12-16): codec suite 46/46 three times; full suite 429/429 (13 skipped for fixtures not fitted); 85 GHDL; browser (no jumper, no MAX6675 wired) matrix test 5/5, `hardware.spec.ts` live 35/36 (the failure is the MAX6675 launchpad test, a bench limitation: no MAX6675 wired, so no reading plots). |
| Previous regression (generation 11) | Seed 4 (2026-12-14): codec suite three times; full suite 429/429 (13 skipped for fixtures not fitted); 84 GHDL; browser (2026-12-15, no jumper) matrix 48/48, `hardware.spec.ts` 36/36 live, feature tour 7/7. |
| Previous regression | Seed 3, generation 10 (2026-11-28): codec 46/46 three times; full suite 450/450 passed, 4 skipped (Test 12c mixed-lane identity on the floating AIN3 and AIN1, as on generation 9); browser `hardware-features.spec.ts` with `PLAYWRIGHT_HARDWARE_MATRIX=1`, `PLAYWRIGHT_JUMPER_TX_PIN=2` and `PLAYWRIGHT_JUMPER_RX_CHANNEL=1` 5/5 (matrix 48/48 cases); `hardware.spec.ts` 35/35 live; 83 GHDL. Earlier images and their results: [docs/fpga-images.md](../fpga-images.md) |
| Historical full-device reference SOF | `0x0050492F` (seed 10), programmed into configuration flash 2026-09-09 |
| Historical full-device reference regression | 436/436 cold-power-cycle full suite; 57/57 GHDL (2026-09-09); browser hardware suites 5/5 and 34/34. Later MCP4725 pin-map work has [focused evidence](../evidence/mcp4725-fast-2026-09-28/README.md), not this full-suite signoff. |

## How to interpret coverage

Passing the complete hardware regression proves the analyzer’s current
board-level contract, not every possible external electrical configuration.
In particular, SWD requires a real target for response validation; MIL tests
need their external device fixtures; and accelerometer validation is a
protocol/connection check rather than a sensor calibration characterization.
For accelerometer live transport, source backlog, browser packet continuity,
disconnects, and decode/render latency are separate signals; a zero FPGA
backlog is not a claim that the browser transport queue is empty.
The authoritative current snapshot is [Current Status](current-status.md),
while the detailed test evidence is in [Hardware Validation](hardware-validation.md).
