# OLS Logic Analyzer — Project Wiki

> A mixed-signal logic analyzer, capture backend, and signal-generator stack for the Arrow MAX1000 board (Intel MAX 10 10M08).

```mermaid
graph TB
    subgraph FPGA["FPGA (hdl/)"]
        TOP[OLS_SDRAM_Top] --> PLL[SDRAM_PLL]
        TOP --> CORE[OLS_Logic_Analyzer_SDRAM_Core]
        TOP --> ADC[ADC_Controller]
        TOP --> LED[LED_Controller]
        CORE --> IFACE[OLS_Interface]
        CORE --> FLA[Fast_Logic_Analyzer_SDRAM]
        CORE --> GEN[Signal_Gen]
        FLA --> SDRAM[SDRAM Controller]
        FLA --> MSO[mso_capture pipeline]
    end

    subgraph HOST["Host driver (host/)"]
        SPI[ols_spi.py - FTDI MPSSE]
        DEV[OLSDeviceSPI]
    end

    subgraph BACKEND["Backend Server (backend/)"]
        ADAPTER[ExistingHostAdapter]
        MOCK[MockDevice]
        CM[CaptureManager]
        SESS[Session Store]
        API[REST + WS API]
        DEC[Decoder Service]
    end

    subgraph FRONTEND["Web Frontend (frontend/)"]
        SHELL[AppShell]
        PAGES[Pages]
        PANELS[Side Panels]
        WAVEFORM[Waveform Canvas]
        STORE[Zustand + WaveformView]
    end

    FPGA -- FT2232H MPSSE SPI --> HOST
    HOST -- shared driver --> BACKEND
    ADAPTER --> DEV
    CM --> ADAPTER
    CM --> MOCK
    API --> CM
    API --> SESS
    API --> DEC
    FRONTEND -- HTTP/WS --> BACKEND
```

## Repository Layout

| Directory | Purpose |
|---|---|
| `hdl/` | FPGA RTL (VHDL), Quartus project, constraints, testbenches |
| `backend/` | FastAPI Python backend server |
| `frontend/` | React/TypeScript web UI |
| `host/` | Python host driver (SPI + device class) and hardware validation |
| `desktop/` | Electron/PyInstaller Windows packaging |
| `docs/` | Design notes, ADRs, (this wiki) |
| `.github/workflows/` | Software, HDL, and self-hosted hardware CI gates |

## Wiki Sections

- [Current Implementation Status](current-status.md) - validated hardware contract, supported routes, limits, and verification baseline
- [Generator Routing and Bit Banger Contract](generator-routing.md) - two-output engine, RS-485 DE, SPI CS/MISO, pin pool, and registers
- [Hardware Validation](hardware-validation.md) - real-board smoke tests, PWM regression, compression matrix, and full validation
- [Hardware Screenshot Matrix](hardware-screenshot-matrix.md) - linked MAX1000 capture-mode and sample-rate screenshots
- [Feature and Coverage Matrix](feature-matrix.md) - cross-layer feature inventory, implementation locations, and evidence
- [On-board LIS3DH Accelerometer](accelerometer.md) - physical wiring, I²C/SPI access, live capture, and validation
- [MCP4725 DAC and Signal Generator](mcp4725.md) - MIL wiring, selectable I²C and analogue routes, waveform limits, and physical evidence
- [GP8600 Voltage and Current DAC](gp8600.md) - 0-10 V / 0-20 mA wiring through a divider, and the Hardware lab app
- [MAX485 RS-485 Module](rs485-module.md) - wiring, serial format, A/B scope with transcript, bus monitor, COM bridge and MCP tools, with screenshots
- [MAX6675 Thermocouple Logger](max6675.md) - wiring, logging, alarms and export
- [Recent Software Features](recent-software-features.md) - expanded decoders, Bit Banger scripts, analysis, imports, comparisons, triggers, and UI tools
- [Verification and Change Traceability](verification-traceability.md) - commit-to-evidence matrix, validation boundaries, and audit rules

- [HDL — FPGA Design](hdl/README.md) — VHDL entities, clock domains, SDRAM controller, capture pipeline, signal generator, testbenches, build flow
- [Backend — Python Server](backend/README.md) — FastAPI app, hardware abstraction, capture manager, session model, decoders, exports, WebSockets
- [Frontend — Web UI](frontend/README.md) — React components, state management, waveform viewer, API client, E2E tests
- [Frontend User Guide](frontend/user-guide.md) — screenshots and the end-to-end UI workflow

## Key Architecture Decisions

- **ADR-001**: [Capture Mode Strategy Pattern](../adr/001-capture-strategy-pattern.md) — decomposed monolithic `capture()` into 5 strategy classes
- **ADR-002**: [Wire Format Extraction](../adr/002-wire-format-extraction.md) — extracted pure wire-format functions from 2355-line driver into `wire_format.py`
- **ADR-003**: [Cut-Short Stream Contract](../adr/003-cut-short-stream-contract.md) — after a held-CS raw or rle stream is cut short, the next read starts at its own address with zero sample offset

## Current Status

- 16-channel digital capture at 200.4 MHz
- 4,194,304-word SDRAM single-shot depth
- Analog-fast (1 ADC lane), maximum-analog (4 physical lanes), and mixed
  (16 digital + 2 analog) modes, all with single/live variants
- Narrow packed digital (200 MHz, 1, 2, 4 or 8 adjacent channels)
- UART, I²C, SPI, RS-485, SWD, raw Bit Banger, and PWM generation
- 24-bit generator divider, exact on-wire rate reporting, and repeating
  UART/RS-485/Bit Banger output during live capture
- Hardware route capabilities advertise optional RS-485 DE and SPI CS/MISO auxiliary routes
- Bit Engine/Bit Banger PWM loopback for hardware self-test
- MCP4725 MIL DAC voltage test and bounded stepped waveform generation; see
  [the focused 2026-09-28 physical record](../evidence/mcp4725-fast-2026-09-28/README.md)
- Readback compression (`raw` / direct `rle` / packed `delta_rle` modes)
- Current software baseline is commit `47bce3d` (`Close global coverage gaps`)
  atop `a84501e` (`Harden accelerometer live transport`). Backend coverage is
  100% across 10,968 statements and 3,386 branches with 633 passing tests plus
  one opt-in hardware skip; frontend coverage is 100% across 4,412 statements,
  3,359 branches, 1,110 functions, and 3,780 lines with 391 passing tests plus
  one opt-in hardware skip. The frontend production build also passes.
- Built with Quartus, targeting Intel MAX 10 `10M08SAU169C8G`, FAST_SPEED build
- The current 2026-11-28 image (generation 8, two-channel analog and exact packed
  steps) was built with Quartus 25.1 and fitter **seed 4** (POF SHA-256
  `8860B553…FAB996`, checksum `0x01DA86D2`). Slow-85C setup slack is
  `sys_clk +0.600 ns`, `fast_clk +0.174 ns` and `sdram_core_clk +0.360 ns`. It
  supersedes the seed-8 generation-7 image (analog at 992 kS/s, checksum
  `0x01D7AB13`), the seed-4 generation-6 image (packed analog only, checksum `0x01D469FE`), the
  seed-8 generation-5 image (multi-channel narrow mode, checksum `0x01D3A01A`)
  and the 2026-11-26 seed-6 image below.
- The 2026-11-26 image was built with Quartus 25.1 and fitter **seed 6**
  (POF SHA-256 `017AA139…884333`, checksum `0x01D61500`). Slow-85C setup slack is
  `fast_clk +0.395 ns`, `sdram_core_clk +0.464 ns`, and `sys_clk +0.631 ns`; all
  66 timing checks are clean. The connected-board suite passes 449/449 (0
  skipped, jumper fitted, `HW_VALIDATION_JUMPER_PRESENT=1`), the codec suite
  46/46, and the GHDL gate 77/77. It supersedes the 2026-11-25 seed-7 image.
- The 2026-09-09 full mixed-signal image was built with Quartus 25.1 and fitter
  **seed 10**, then programmed into configuration flash on 2026-09-09. Slow-85C setup
  slack is `fast_clk +0.253 ns`, `sdram_core_clk +0.178 ns`, and
  `sys_clk +0.278 ns`; every reported timing check is clean. The image has SOF
  checksum `0x0050492F`.
- That 2026-09-09 image passed the 10-check smoke test, the 421-check full suite, all 57
  GHDL benches, and browser runs of 5/5 feature plus 34/34 hardware-aligned UI
  tests. The 37-case screenshot matrix was regenerated and visually reviewed
  on 2026-09-09. Live readback throughput remains transport- and
  compressibility-dependent; see
  [`hdl/mso-capture.md`](hdl/mso-capture.md#rate-behavior-and-livecontinuous-capture)
  and [Verification and Change Traceability](verification-traceability.md).

The later MCP4725 pin-map change and software have focused physical evidence.
The September full-device regression and post-fit timing figures above do not
transfer to that change; see [Current Status](current-status.md).

For the distinction between source coverage, simulation, build/timing evidence,
and exact-image board validation, see
[Verification and Change Traceability](verification-traceability.md).
