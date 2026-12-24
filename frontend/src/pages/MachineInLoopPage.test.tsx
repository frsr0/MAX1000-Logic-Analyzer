// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MIL_APPS, findMilApp } from '../mil/apps';
import { useApp } from '../state/appStore';
import { MachineInLoopPage } from './MachineInLoopPage';

// The apps are covered by their own tests; stubs keep this about the launchpad.
vi.mock('../components/MilAccelerometerCard', () => ({ MilAccelerometerCard: () => <section>accelerometer body</section> }));
vi.mock('../components/MilMcp4725Card', () => ({ MilMcp4725Card: () => <section>mcp4725 body</section> }));
vi.mock('../components/MilGp8600Card', () => ({ MilGp8600Card: () => <section>gp8600 body</section> }));
vi.mock('../components/MilRs485Card', () => ({ MilRs485Card: () => <section>rs485 body</section> }));
vi.mock('../components/MilI2cCard', () => ({ MilI2cCard: () => <section>i2c body</section> }));
vi.mock('../components/MilSpiCard', () => ({ MilSpiCard: () => <section>spi body</section> }));
vi.mock('../components/MilMax6675Card', () => ({
  MilMax6675Card: () => <section><input aria-label="Interval" /></section>,
}));
vi.mock('../mil/MilEmulatorApp', () => ({ MilEmulatorApp: () => <section>emulator body</section> }));

beforeEach(() => {
  localStorage.clear();
  useApp.setState(useApp.getInitialState(), true);
});
afterEach(cleanup);

const wrapperOf = (id: string) => document.querySelector<HTMLElement>(`[data-app="${id}"]`)!;

it('lists a tile for every registered app on the launchpad', () => {
  render(<MachineInLoopPage />);
  expect(screen.getByRole('heading', { name: 'Hardware lab' })).toBeTruthy();
  const tiles = screen.getAllByRole('button').map((b) => b.getAttribute('data-app-id'));
  expect(tiles).toEqual(MIL_APPS.map((a) => a.id));
  for (const app of MIL_APPS) {
    expect(screen.getByRole('button', { name: new RegExp(app.title) })).toBeTruthy();
    expect(screen.getByText(app.description)).toBeTruthy();
  }
  expect(MIL_APPS.map((a) => a.id)).toEqual(['accelerometer', 'mcp4725', 'gp8600', 'max6675', 'rs485', 'i2c', 'spi', 'emulator']);
  expect(findMilApp('nope')).toBeUndefined();
});

it('opens an app from its tile, shows the title bar and returns with Apps', () => {
  render(<MachineInLoopPage />);
  fireEvent.click(screen.getByRole('button', { name: /MAX6675 thermocouple logger/ }));
  expect(useApp.getState().milApp).toBe('max6675');
  expect(screen.getByRole('heading', { name: 'MAX6675 thermocouple logger' })).toBeTruthy();
  expect(screen.queryByRole('heading', { name: 'Hardware lab' })).toBeNull();
  expect(wrapperOf('max6675').getAttribute('aria-hidden')).toBe('false');
  fireEvent.click(screen.getByRole('button', { name: /Apps/ }));
  expect(useApp.getState().milApp).toBeNull();
  expect(screen.getByRole('heading', { name: 'Hardware lab' })).toBeTruthy();
});

it('keeps every app mounted and hides the inactive ones', async () => {
  render(<MachineInLoopPage />);
  for (const app of MIL_APPS) {
    expect(wrapperOf(app.id).classList.contains('mil-app-hidden')).toBe(true);
    expect(wrapperOf(app.id).getAttribute('aria-hidden')).toBe('true');
  }
  const input = await screen.findByLabelText('Interval', { selector: 'input' }) as HTMLInputElement;
  // Every app loads with the page, opened or not.
  for (const body of ['accelerometer', 'mcp4725', 'gp8600', 'rs485', 'i2c', 'spi', 'emulator']) {
    expect(await screen.findByText(`${body} body`)).toBeTruthy();
  }
  fireEvent.change(input, { target: { value: 'typed' } });
  fireEvent.click(screen.getByRole('button', { name: /MAX6675/ }));
  expect(wrapperOf('max6675').classList.contains('mil-app-hidden')).toBe(false);
  expect(wrapperOf('emulator').classList.contains('mil-app-hidden')).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: /Apps/ }));
  fireEvent.click(screen.getByRole('button', { name: /Machine-in-loop emulator/ }));
  expect(wrapperOf('max6675').classList.contains('mil-app-hidden')).toBe(true);
  expect(wrapperOf('emulator').classList.contains('mil-app-hidden')).toBe(false);
  // Same DOM node, same state, mounted once: nothing was torn down on the way.
  expect(screen.getByLabelText('Interval', { selector: 'input' })).toBe(input);
  expect(input.value).toBe('typed');
});

it('restores the persisted app and falls back to the launchpad for an unknown id', async () => {
  localStorage.setItem('msa_mil_app', 'mcp4725');
  vi.resetModules();
  const fresh = await import('../state/appStore');
  expect(fresh.useApp.getState().milApp).toBe('mcp4725');
  useApp.setState({ milApp: fresh.useApp.getState().milApp });
  render(<MachineInLoopPage />);
  expect(screen.getByRole('heading', { name: 'MCP4725 DAC' })).toBeTruthy();
  cleanup();

  useApp.setState({ milApp: 'retired-app' });
  render(<MachineInLoopPage />);
  expect(screen.getByRole('heading', { name: 'Hardware lab' })).toBeTruthy();
  for (const app of MIL_APPS) expect(wrapperOf(app.id).classList.contains('mil-app-hidden')).toBe(true);
});

it('shows a status badge on the tile of an app that is working in the background', () => {
  render(<MachineInLoopPage />);
  expect(document.querySelector('.mil-tile-badge')).toBeNull();
  act(() => useApp.getState().setMilBadge('max6675', 'logging'));
  const tile = screen.getByRole('button', { name: /MAX6675 thermocouple logger/ });
  expect(tile.querySelector('.mil-tile-badge')?.textContent).toBe('logging');
  expect(document.querySelectorAll('.mil-tile-badge')).toHaveLength(1);
});
