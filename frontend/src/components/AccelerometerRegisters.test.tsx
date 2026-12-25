// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { AccelRegister, AccelRegisterSnapshot } from '../api/types';
import { useApp } from '../state/appStore';
import { AccelerometerRegisters } from './AccelerometerRegisters';

const register = (name: string, address: number, value: number | null,
  extra: Partial<AccelRegister> = {}): AccelRegister => ({
  name, address, value, access: 'rw', description: `${name} description`, side_effect: null,
  hex: value === null ? null : `0x${value.toString(16).padStart(2, '0').toUpperCase()}`,
  binary: value === null ? null : value.toString(2).padStart(8, '0'),
  summary: `${name} summary`, fields: [], skipped: null, ...extra,
});
const ctrl1 = register('CTRL_REG1', 0x20, 0x27, {
  fields: [{ label: 'Data rate', bits: '7:4', value: 2, meaning: '10 Hz' }],
});
const reference = register('REFERENCE', 0x26, null, {
  side_effect: 'Reading resets the filter.', skipped: 'Reading resets the filter.',
});
const who = register('WHO_AM_I', 0x0f, 0x33, { access: 'r' });
const snapshot = (...registers: AccelRegister[]): AccelRegisterSnapshot =>
  ({ mock: true, i2c_address: 0x19, fifo_on: false, registers });

beforeEach(() => {
  useApp.setState(useApp.getInitialState(), true);
  useApp.setState({ controlMode: true });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;

async function unfold() {
  const details = document.querySelector('details')!;
  await act(async () => {
    details.open = true;
    fireEvent(details, new Event('toggle'));
  });
}

async function click(name: string) {
  await act(async () => { fireEvent.click(button(name)); });
}

it('reads only when unfolded, shows fields and marks what changed', async () => {
  const read = vi.spyOn(api, 'milAccelRegisters')
    .mockResolvedValueOnce(snapshot(who, ctrl1, reference))
    .mockResolvedValue(snapshot(who, register('CTRL_REG1', 0x20, 0x57), reference));
  render(<AccelerometerRegisters running={false} />);
  expect(read).not.toHaveBeenCalled();
  await unfold();
  expect(await screen.findByText('not read')).toBeTruthy();
  await click('CTRL_REG1');
  expect(screen.getByText(/bit 7:4: Data rate = 10 Hz/)).toBeTruthy();
  expect(button('Write').disabled).toBe(true);     // writes start off
  await click('CTRL_REG1');
  expect(screen.queryByRole('button', { name: 'Write' })).toBeNull();
  await unfold();                                  // does not read again
  expect(read).toHaveBeenCalledOnce();
  await click('Refresh registers');
  expect(button('CTRL_REG1').closest('tr')!.className).toBe('changed');
  expect(button('WHO_AM_I').closest('tr')!.className).toBe('');
});

it('writes in hex once allowed, restores, and reports failures', async () => {
  vi.spyOn(api, 'milAccelRegisters').mockResolvedValue(snapshot(who, ctrl1, reference));
  const write = vi.spyOn(api, 'milAccelRegisterWrite')
    .mockResolvedValueOnce({ mock: true, i2c_address: 0x19, register: register('CTRL_REG1', 0x20, 0x57) })
    .mockRejectedValue(new Error('reads back 0x07'));
  const restore = vi.spyOn(api, 'milAccelRestore').mockResolvedValue({ restored: 24 });
  render(<AccelerometerRegisters running={false} />);
  await unfold();
  await click('WHO_AM_I');
  expect(screen.queryByRole('textbox')).toBeNull();
  await click('CTRL_REG1');
  expect(button("Restore the app's settings").disabled).toBe(true);
  fireEvent.click(screen.getByRole('checkbox', { name: 'Allow writes' }));
  const input = screen.getByRole('textbox') as HTMLInputElement;
  expect(input.value).toBe('0x27');
  fireEvent.change(input, { target: { value: '5G' } });
  expect(button('Write').disabled).toBe(true);
  fireEvent.change(input, { target: { value: '57' } });
  await click('Write');
  expect(write).toHaveBeenCalledWith(0x20, 0x57, true);
  expect(screen.getByRole('status').textContent).toContain('written and read back');
  expect(screen.getByText('0x57')).toBeTruthy();
  await click('Write');
  expect(screen.getByRole('alert').textContent).toBe('reads back 0x07');
  expect(screen.queryByRole('table')).toBeNull();    // unknown values are not shown
  await click("Restore the app's settings");
  expect(restore).toHaveBeenCalledWith(true);
  expect(screen.getByRole('status').textContent).toContain('24 registers');
});

it('reads a skipped register only on request', async () => {
  vi.spyOn(api, 'milAccelRegisters').mockResolvedValue(snapshot(ctrl1, reference));
  const one = vi.spyOn(api, 'milAccelRegister').mockResolvedValue(
    { mock: true, i2c_address: 0x19, register: register('REFERENCE', 0x26, 0x05, { side_effect: 'Reading resets the filter.' }) });
  render(<AccelerometerRegisters running={false} />);
  await unfold();
  await click('REFERENCE');
  expect((screen.getByRole('textbox') as HTMLInputElement).value).toBe('');
  await click('Read');
  expect(one).toHaveBeenCalledWith(0x26);
  expect(screen.getByText('0x05')).toBeTruthy();
});

it('shows the FIFO once, in g, with its warnings', async () => {
  const fifo = {
    mock: true, i2c_address: 0x19, fifo_on: true, mode: 'stream', level: 32, overrun: true,
    watermark: true, full_scale_g: 2, operating_mode: 'high_resolution',
    samples: [{ x_g: 0, y_g: 0.5, z_g: 1 }], warnings: ['Self-test is on: the values are offset.'],
  };
  vi.spyOn(api, 'milAccelFifoRead').mockResolvedValueOnce(fifo)
    .mockResolvedValue({ ...fifo, fifo_on: false, overrun: false, level: 0, samples: [], warnings: [] });
  render(<AccelerometerRegisters running={false} />);
  await click('Read FIFO');
  expect(screen.getByText(/FIFO stream · 32 unread \(overrun\)/)).toBeTruthy();
  expect(screen.getByText('0.500')).toBeTruthy();
  expect(screen.getByText(/Self-test is on/)).toBeTruthy();
  await click('Read FIFO');
  expect(screen.getByText(/FIFO off · 0 unread ·/)).toBeTruthy();
  expect(screen.queryByRole('table')).toBeNull();
});

it('is inert while tracking runs, and needs control to write', async () => {
  const read = vi.spyOn(api, 'milAccelRegisters');
  const view = render(<AccelerometerRegisters running />);
  await unfold();
  expect(read).not.toHaveBeenCalled();
  expect(button('Refresh registers').disabled).toBe(true);
  expect(screen.getByText(/Stop tracking to use the registers/)).toBeTruthy();
  view.unmount();
  useApp.setState({ controlMode: false });
  read.mockResolvedValue(snapshot(reference, ctrl1));
  render(<AccelerometerRegisters running={false} />);
  await unfold();
  await waitFor(() => expect(button('CTRL_REG1')).toBeTruthy());
  expect(button('Read FIFO').disabled).toBe(true);
  expect((screen.getByRole('checkbox') as HTMLInputElement).disabled).toBe(true);
  await click('REFERENCE');
  expect(button('Read').disabled).toBe(true);
});

it('shows a busy label while a read is under way', async () => {
  let finish!: (value: AccelRegisterSnapshot) => void;
  vi.spyOn(api, 'milAccelRegisters').mockReturnValue(new Promise((resolve) => { finish = resolve; }));
  render(<AccelerometerRegisters running={false} />);
  await click('Refresh registers');
  expect(button('Working…').disabled).toBe(true);
  await unfold();
  await act(async () => { finish(snapshot(ctrl1)); });
  expect(button('Refresh registers').disabled).toBe(false);
});
