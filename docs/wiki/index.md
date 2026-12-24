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
        MIL[Hardware lab apps]
        MCP[MCP server]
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
    API --> MIL
    MCP --> API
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
- [I2C Bus Tool](i2c-tool.md) - scan, register read and write, bus clear, limits
- [SPI Bus Tool](spi-tool.md) - wiring, modes, what CS and SCLK do, limits; checked on the board only with the on-board sensor
- [FPGA Image History](../fpga-images.md) - every image's seed, timing, hashes and board results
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

- 16-channel digital capture at 200.4 MHz (a contiguous prefix of about 15,000
  samples; full SDRAM depth up to 100.2 MS/s)
- 4,194,304-word SDRAM single-shot depth
- Analog-fast (1 ADC lane at 992.08 kS/s), two-channel analog (496.04 kS/s
  each), maximum-analog (4 physical lanes at 248.02 kS/s each), and mixed
  (16 digital + 2 analog) modes, all with single/live variants
- Narrow packed digital (200 MHz, 1, 2, 4 or 8 adjacent channels)
- UART, I²C, SPI, RS-485, SWD, raw Bit Banger, and PWM generation
- 24-bit generator divider, exact on-wire rate reporting, and repeating
  UART/RS-485/Bit Banger output during live capture; on generation 11 a
  repeating pattern can stop at the end of its pass
- Hardware route capabilities advertise optional RS-485 DE and SPI CS/MISO auxiliary routes
- Bit Engine/Bit Banger PWM loopback for hardware self-test
- Readback compression (`raw` / direct `rle` / packed `delta_rle` modes)
- [I2C bus tool](i2c-tool.md) app
- [SPI bus tool](spi-tool.md) app
- Hardware lab apps: LIS3DH accelerometer, MCP4725 DAC, GP8600 DAC, MAX6675
  thermocouple logger, MAX485 RS-485 module, machine-in-loop emulator
- MCP server over the same backend, reaching every REST operation and the
  window's own controls (see WEBAPP.md, "AI / MCP integration")
- Per-install access token on every API, WebSocket and MCP request; phones on
  the same network pair through a QR code
- Built with Quartus 25.1, targeting Intel MAX 10 `10M08SAU169C8G`, FAST_SPEED build
- The board runs the generation-14 image (2026-12-22, fitter **seed 13**; POF
  SHA-256 `AD711342…C53018`, Programmer checksum `0x01D2C159`). Slow-85C
  setup slack is `fast_clk +0.118 ns`, `sdram_core_clk +0.506 ns` and
  `sys_clk +0.632 ns`; 7,565/8,064 LEs. On it the full hardware suite passed
  429/429 (13 skipped for fixtures not fitted) and the codec suite three times.
  Every image, current and superseded, is in
  [docs/fpga-images.md](../fpga-images.md).
- Software gates (2026-12-22): backend 1,668, host 1,441 and frontend 1,074
  unit tests; GHDL 86 testbenches.

For the distinction between source coverage, simulation, build/timing evidence,
and exact-image board validation, see
[Verification and Change Traceability](verification-traceability.md).
