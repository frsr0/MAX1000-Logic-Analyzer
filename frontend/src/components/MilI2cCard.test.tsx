// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { I2cScanResult, I2cTransferResult } from '../api/types';
import { useApp } from '../state/appStore';
import { MilI2cCard } from './MilI2cCard';

const toast = vi.fn();
beforeEach(() => {
  useApp.setState(useApp.getInitialState(), true);
  useApp.setState({ controlMode: true, toast });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); toast.mockReset(); });

const reply = { mock: false, sda: 'PIO_01 (PMOD/1)', scl: 'PIO_02 (PMOD/2)', speed_hz: 100_000 };
const scanned = (over: Partial<I2cScanResult> = {}): I2cScanResult => ({
  ...reply, found: [0x50, 0x68], probed: 112, first_address: 8, last_address: 0x77, ...over,
});
const moved = (over: Partial<I2cTransferResult> = {}): I2cTransferResult => ({
  ...reply, address: 0x50, register_address: 0, ok: true, error: null, acks: [], data_hex: '', ...over,
});
const route = { sda_pin: 15, scl_pin: 16, speed_hz: 100_000 };
const target = { ...route, address: 0x50, register_address: 0, register_bytes: 1, allow_reserved: false };
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;
const change = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

it('says the bus needs pull-ups and scans into an address grid', async () => {
  const scan = vi.spyOn(api, 'milI2cScan').mockResolvedValue(scanned());
  render(<MilI2cCard />);
  expect(screen.getByText(/need pull-up resistors/)).toBeTruthy();
  fireEvent.click(button('Scan bus'));
  await waitFor(() => expect(scan).toHaveBeenCalledWith(route));
  await waitFor(() => expect(screen.getByRole('status').textContent).toContain('2 found: 0x50, 0x68'));
  expect(screen.getByRole('status').textContent).toContain('HARDWARE');
  expect(document.querySelectorAll('.i2c-cell')).toHaveLength(112);
  fireEvent.click(button('Select address 0x68'));
  expect((screen.getByLabelText('Address (hex)') as HTMLInputElement).value).toBe('68');
  expect(button('Select address 0x68').getAttribute('aria-pressed')).toBe('true');
});

it('says when nothing answered on a simulated bus', async () => {
  vi.spyOn(api, 'milI2cScan').mockResolvedValue(scanned({ mock: true, found: [] }));
  render(<MilI2cCard />);
  fireEvent.click(button('Scan bus'));
  await waitFor(() => expect(screen.getByRole('status').textContent).toContain('SIMULATED · No device answered'));
});

it('shows a read as hex and ASCII rows from the register', async () => {
  const read = vi.spyOn(api, 'milI2cRead').mockResolvedValue(moved({
    register_address: 0x10, data_hex: '48692100ff7f41424344',
  }));
  render(<MilI2cCard />);
  change(/Register \(hex/, '0x10');
  change(/Bytes to read/, '10');
  change('SDA pin', '3');
  change('SCL pin', '4');
  change('Clock speed', '400000');
  fireEvent.click(button('Read'));
  await waitFor(() => expect(read).toHaveBeenCalledWith({
    ...target, sda_pin: 3, scl_pin: 4, speed_hz: 400_000, register_address: 16, length: 10,
  }));
  expect(await screen.findByText('48 69 21 00 FF 7F 41 42')).toBeTruthy();
  expect(screen.getByText('Hi!...AB')).toBeTruthy();
  expect(screen.getByText('43 44')).toBeTruthy();
  expect(screen.getByText('18')).toBeTruthy();
  expect(screen.getByRole('status').textContent).toContain('10 bytes read.');
});

it('reads without a register from offset zero and reports a NACK', async () => {
  const read = vi.spyOn(api, 'milI2cRead').mockResolvedValueOnce(moved({
    register_address: null, data_hex: 'aa',
  })).mockResolvedValueOnce(moved({
    ok: false, data_hex: null, error: 'NACK: no device answered at address 0x50.',
  }));
  render(<MilI2cCard />);
  change(/Register \(hex/, '');
  expect(screen.getByLabelText('Bytes to read (1–27)')).toBeTruthy();
  change(/Bytes to read/, '1');
  fireEvent.click(button('Read'));
  await waitFor(() => expect(read).toHaveBeenCalledWith({ ...target, register_address: null, length: 1 }));
  expect(await screen.findByText('00')).toBeTruthy();
  fireEvent.click(button('Read'));
  await waitFor(() => expect(screen.getByRole('status').textContent).toContain('no device answered'));
  expect(screen.queryByRole('table')).toBeNull();
});

it('shows exactly what a write sends before it is sent', async () => {
  const write = vi.spyOn(api, 'milI2cWrite').mockResolvedValue(moved({ data_hex: '0aff' }));
  render(<MilI2cCard />);
  expect(screen.getByText('Enter data to see exactly what a write sends.')).toBeTruthy();
  expect(button('Write').disabled).toBe(true);
  change(/Data to write/, '0a FF');
  const preview = () => document.querySelector('.i2c-preview')!.textContent;
  expect(preview()).toContain('A0 (address 0x50, write), then 00 (register), then 0A FF (data)');
  expect(preview()).toContain('can change the device');
  change('Register size', '2');
  change(/Register \(hex/, '1234');
  expect(preview()).toContain('12 34 (register)');
  change(/Register \(hex/, '');
  expect(preview()).toContain('write), then 0A FF (data)');
  change(/Register \(hex/, '00');
  change('Register size', '1');
  fireEvent.click(button('Write'));
  await waitFor(() => expect(write).toHaveBeenCalledWith({ ...target, data_hex: '0AFF' }));
  expect((await screen.findByRole('status')).textContent).toContain('2 bytes written, all acknowledged.');
});

it('blocks bad input', () => {
  render(<MilI2cCard />);
  change('Address (hex)', '80');
  expect(screen.getByText('The address is a hex number from 00 to 7F.')).toBeTruthy();
  expect(button('Read').disabled).toBe(true);
  change('Address (hex)', 'zz');
  expect(button('Read').disabled).toBe(true);
  change('Address (hex)', '050');
  expect(button('Read').disabled).toBe(true);
  change('Address (hex)', '50');
  change(/Register \(hex/, '123');
  expect(screen.getByText(/at most 2 digits/)).toBeTruthy();
  expect(button('Read').disabled).toBe(true);
  change(/Register \(hex/, '00');
  change(/Bytes to read/, '26');
  expect(button('Read').disabled).toBe(true);
  change(/Bytes to read/, '1.5');
  expect(button('Read').disabled).toBe(true);
  change(/Bytes to read/, '0');
  expect(button('Read').disabled).toBe(true);
  for (const bad of ['0', 'q0', '00'.repeat(27)]) {
    change(/Data to write/, bad);
    expect(screen.getByText('Give 1 to 26 bytes as pairs of hex digits.')).toBeTruthy();
    expect(button('Write').disabled).toBe(true);
  }
  change('SCL pin', '15');
  expect(screen.getByText('SDA and SCL must use different pins.')).toBeTruthy();
  expect(button('Scan bus').disabled).toBe(true);
  expect(button('Bus clear').disabled).toBe(true);
});

it('asks before a reserved address is used', async () => {
  const read = vi.spyOn(api, 'milI2cRead').mockResolvedValue(moved({ address: 3, data_hex: '00' }));
  render(<MilI2cCard />);
  change(/Bytes to read/, '1');
  change('Address (hex)', '78');
  expect(button('Read').disabled).toBe(true);
  change('Address (hex)', '03');
  expect(button('Read').disabled).toBe(true);
  fireEvent.click(screen.getByLabelText(/This address is reserved/));
  fireEvent.click(button('Read'));
  await waitFor(() => expect(read).toHaveBeenCalledWith(
    { ...target, address: 3, allow_reserved: true, length: 1 }));
});

it('reports what bus clear found', async () => {
  const clear = vi.spyOn(api, 'milI2cClear')
    .mockResolvedValueOnce({ ...reply, ok: true, sda_high: true, scl_high: true })
    .mockResolvedValueOnce({ ...reply, ok: false, sda_high: false, scl_high: true })
    .mockResolvedValueOnce({ ...reply, ok: false, sda_high: false, scl_high: false })
    .mockResolvedValueOnce({ ...reply, ok: false, sda_high: true, scl_high: false });
  render(<MilI2cCard />);
  for (const text of ['Both lines are free.', 'SDA still low', 'SDA and SCL still low', 'SCL still low']) {
    fireEvent.click(button('Bus clear'));
    await waitFor(() => expect(screen.getByRole('status').textContent).toContain(text));
  }
  expect(clear).toHaveBeenCalledWith(route);
});

it('shows errors, is busy meanwhile and needs control', async () => {
  let fail!: (error: Error) => void;
  vi.spyOn(api, 'milI2cScan').mockReturnValue(new Promise((_, reject) => { fail = reject; }));
  render(<MilI2cCard />);
  fireEvent.click(button('Scan bus'));
  expect(screen.getByRole('status').textContent).toBe('Working…');
  expect(button('Scan bus').disabled).toBe(true);
  fail(new Error('I2C bus unusable: SDA on PIO_01 did not go high.'));
  expect((await screen.findByRole('alert')).textContent).toContain('bus unusable');
  expect(toast).toHaveBeenCalledWith('error', expect.stringContaining('bus unusable'));
  expect(document.querySelector('.i2c-grid')).toBeNull();
  cleanup();
  useApp.setState({ controlMode: false });
  render(<MilI2cCard />);
  for (const name of ['Scan bus', 'Bus clear', 'Read', 'Write']) expect(button(name).disabled).toBe(true);
});
