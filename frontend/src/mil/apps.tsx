// Hardware lab app registry.
//
// Adding an app: write its component (a self-contained card or panel, no
// props), then add ONE entry to MIL_APPS below: { id, title, description,
// icon, Component: labApp(...) }. The launchpad tile, the open/back header, hiding while
// closed, the persisted "last open app" and the show_app_page MCP tool all
// follow from the entry. Two more places take the new id: MIL_APPS in
// backend/app/mcp/server.py (validation list) and, if the app does work in the
// background, a useMilAppBadge('<id>', label) call for its tile badge.
//
// Every app stays mounted while the launchpad or another app is showing
// (hidden with CSS), so timers, workers and running loggers keep going.
import type { ComponentType, ReactNode } from 'react';
import { labApp } from './labApp';

export interface MilAppDef {
  id: string;
  title: string;
  description: string;
  icon: ReactNode;
  Component: ComponentType;
}

const svg = (children: ReactNode) => (
  <svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor"
    strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
    {children}
  </svg>
);

export const MIL_APPS: readonly MilAppDef[] = [
  {
    id: 'accelerometer',
    title: 'LIS3DH accelerometer',
    description: 'Live 3-axis motion, orientation and waveform stream.',
    icon: svg(<><path d="M12 3v18M3 12h18" /><path d="m9 6 3-3 3 3M18 9l3 3-3 3" /></>),
    Component: labApp(async () => (await import('../components/MilAccelerometerCard')).MilAccelerometerCard),
  },
  {
    id: 'mcp4725',
    title: 'MCP4725 DAC',
    description: 'Drive the DAC and generate waveforms over I2C.',
    icon: svg(<path d="M3 16h4V8h5v8h4V8h5" />),
    Component: labApp(async () => (await import('../components/MilMcp4725Card')).MilMcp4725Card),
  },
  {
    id: 'gp8600',
    title: 'GP8600 DAC',
    description: 'Set 0-10 V or 0-20 mA outputs and check them.',
    icon: svg(<><path d="M3 19h18M5 19V9l7-5 7 5v10" /><path d="M9 14h6M12 11v6" /></>),
    Component: labApp(async () => (await import('../components/MilGp8600Card')).MilGp8600Card),
  },
  {
    id: 'max6675',
    title: 'MAX6675 thermocouple logger',
    description: 'Log, chart and alarm on thermocouple temperatures.',
    icon: svg(<><path d="M10 14.5V5a2 2 0 0 1 4 0v9.5a4 4 0 1 1-4 0Z" /><path d="M12 9v7" /></>),
    Component: labApp(async () => (await import('../components/MilMax6675Card')).MilMax6675Card),
  },
  {
    id: 'rs485',
    title: 'MAX485 RS-485 module',
    description: 'Drive a MAX485 board and scope and decode its A/B bus.',
    icon: svg(<><path d="M3 9h4V5h4v4h3V5h4v4h3" /><path d="M3 15h4v4h4v-4h3v4h4v-4h3" /></>),
    Component: labApp(async () => (await import('../components/MilRs485Card')).MilRs485Card),
  },
  {
    id: 'i2c',
    title: 'I2C bus tool',
    description: 'Scan a bus, read and write device registers.',
    icon: svg(<><path d="M3 8h18M3 16h18" /><path d="M8 8v4M16 16v-4" /><rect x="6" y="12" width="4" height="7" rx="1" /><rect x="14" y="5" width="4" height="7" rx="1" /></>),
    Component: labApp(async () => (await import('../components/MilI2cCard')).MilI2cCard),
  },
  {
    id: 'spi',
    title: 'SPI bus tool',
    description: 'Send bytes to a device and see what comes back.',
    icon: svg(<><rect x="7" y="7" width="10" height="10" rx="1" /><path d="M3 9h4M3 15h4M17 9h4M17 15h4" /></>),
    Component: labApp(async () => (await import('../components/MilSpiCard')).MilSpiCard),
  },
  {
    id: 'emulator',
    title: 'Machine-in-loop emulator',
    description: 'Respond to UART and Modbus requests from a register map.',
    icon: svg(<><rect x="4" y="5" width="16" height="14" rx="2" /><path d="M8 10h2M8 14h8M14 10h2" /></>),
    Component: labApp(async () => (await import('./MilEmulatorApp')).MilEmulatorApp),
  },
];

export function findMilApp(id: unknown): MilAppDef | undefined {
  return MIL_APPS.find((app) => app.id === id);
}
