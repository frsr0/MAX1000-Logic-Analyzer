# Pages

**Directory:** `frontend/src/pages/`

## Purpose

Top-level page components rendered by `AppShell` based on navigation selection.

## CapturePage (`CapturePage.tsx`)

Main capture view: waveform centre, collapsible side panel with 11 tabs, packet
table at bottom.

```
┌─────────────┬──────────────────────────────┐
│ Side Panel  │  Waveform Canvas             │
│ (tabs)      │                              │
│ Capture     │                              │
│ Channels    │                              │
│ Trigger     │                              │
│ Decoders    │                              │
│ Measure     │                              │
│ Analog      │                              │
│ Markers     │                              │
│ Export      │                              │
│ Raw         │                              │
│ Dashboard   │                              │
│ Eye         │                              │
├─────────────┴──────────────────────────────┤
│  Packet Table (decoder events)             │
└────────────────────────────────────────────┘
```

Key behaviour: auto-loads most recent session on mount, opens new session on capture complete.

## SessionsPage (`SessionsPage.tsx`)

Lists saved sessions in searchable, 100-row pages. Supports open, delete,
duplicate, JSON/CSV/VCD import, and two-session comparison/alignment. Each row
shows the start of the session's notes; click it (or **Add notes**) to edit.
The search covers name, id, tags and notes.

## DevicePage (`DevicePage.tsx`)

Device discovery, connect/disconnect, hardware overview:
- Key facts table (clock, SDRAM depth, ADC specs)
- **Link health** card (`GET /api/device/health`): an overall line, then link,
  capture memory, last capture, generator and sensor counters with their
  meaning on demand; asks again every 5 s while the tab is visible; **Copy as
  text** for a bug report, with addresses, paths and tokens cut out
- Digital pin map (capture channel → board label → header → FPGA pin, and what
  each pin can be used for)
- Analog input table
- Raw debug inspector (registers, metadata)
- Self-test runner

![Link health on the board](../../../frontend/test-results/screenshots/link-health.png)

![The capture pin table](../../../frontend/test-results/screenshots/capture-pin-table.png)

## GeneratorPage (`GeneratorPage.tsx`)

Capability-driven protocol, payload, timing, and pin controls; Bit Banger
scripts/presets; exact rate preview; parameter sweeps; one-shot, live-repeat,
loopback capture, stop, and self-test actions. It also has a
[Modbus request form](../generator-routing.md#payload-length-and-modbus), an
[SWD request form](../generator-routing.md#swd-requests) and the
[timing margin sweep](../generator-routing.md#timing-margin-sweep) grid.

## MachineInLoopPage (`MachineInLoopPage.tsx`)

The Hardware lab (`page === 'mil'`): a launchpad grid of apps, one tile per
entry of the registry in `src/mil/apps.tsx` (LIS3DH accelerometer, MCP4725 DAC,
GP8600 DAC, MAX6675 logger, MAX485 RS-485 module, I2C bus tool, SPI bus tool, machine-in-loop emulator). A tile opens the app full width under
an "Apps" back button and title bar. The open app id is `milApp` in the store
(null = launchpad), persisted in `localStorage` (`msa_mil_app`; unknown ids show
the launchpad), set by the MCP tool `show_app_page(page="mil", app=...)` and
cleared by clicking the Hardware lab sidebar entry while on the page.

Every app stays mounted; the closed ones are hidden with `.mil-app-hidden`
(`display: none`, plus `aria-hidden` and `inert`), so timers, the accelerometer
waveform worker and a running MAX6675 logger survive opening and closing apps.
Apps that work in the background publish a tile badge with `useMilAppBadge`
(`streaming`, `logging`, `listening`, `scoping`, `monitoring`, `bridging`, `looping`; the GP8600 app shows `looping` over `scoping` when its loop and live view both run).

Adding an app: write its component, add one entry to `MIL_APPS` in
`src/mil/apps.tsx` and its id to `MIL_APPS` in `backend/app/mcp/server.py`.
The emulator (presets, commands, register map, TX/RX waveforms, events) is the
`emulator` app, `src/mil/MilEmulatorApp.tsx`.

![The Hardware lab launchpad](../../images/rs485/launchpad.png)

The RS-485 app (`src/components/MilRs485Card.tsx`, with its transcript, bus
monitor and COM bridge panels) is described with screenshots in the
[RS-485 module guide](../rs485-module.md).

The GP8600 app (`src/components/MilGp8600Card.tsx`, with `MilGp8600Pattern.tsx`
for the looping pattern and `MilGp8600Scope.tsx` for the live output view) is
described in the [GP8600 guide](../gp8600.md). While a pattern loops the board
is reserved: captures, the generator and the other lab apps are refused until
it stops.

The [I2C bus tool](../i2c-tool.md) (`src/components/MilI2cCard.tsx`) scans for
devices, reads and writes registers and clears a stuck bus. It is not yet
checked on the board.

The [SPI bus tool](../spi-tool.md) (`src/components/MilSpiCard.tsx`) clocks
bytes to a device and shows sent and received bytes side by side. The transfer
is checked on the board with the on-board sensor only, not on the header pins
or an external device.

## DiagnosticsPage (`DiagnosticsPage.tsx`)

Log viewer, debug bundle download, self-test, mock capture with scenario selector.

## SettingsPage (`SettingsPage.tsx`)

Theme, capture defaults, control-lock acquire/force/release, decoder presets,
keyboard shortcuts, and virtual COM/SWD bridge controls.

## UI feature gallery

These Playwright captures show the main application surfaces in mock mode:

![Device page](../../../frontend/test-results/screenshots/device-page.png)

![Capture controls](../../../frontend/test-results/screenshots/capture-controls.png)

![Generator page](../../../frontend/test-results/screenshots/generator-page-latest.png)

![Session dashboard](../../../frontend/test-results/screenshots/session-dashboard.png)

![Settings](../../../frontend/test-results/screenshots/settings-page.png)

![Diagnostics](../../../frontend/test-results/screenshots/diagnostics-page-latest.png)

![Command palette (Ctrl+K) over the Hardware page](../../../frontend/test-results/screenshots/command-palette.png)

![Control lock: taking control is refused while another client holds it](../../../frontend/test-results/screenshots/settings-control-denial.png)

![A capture that fails to start reports the device error in a toast](../../../frontend/test-results/screenshots/capture-start-failure-toast.png)

![A capture error on the WebSocket appears as a toast](../../../frontend/test-results/screenshots/capture-ws-error-toast.png)
