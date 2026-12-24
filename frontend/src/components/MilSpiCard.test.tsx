// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { SpiTransferResult } from '../api/types';
import { useApp } from '../state/appStore';
import { MilSpiCard } from './MilSpiCard';

const toast = vi.fn();
beforeEach(() => {
  useApp.setState(useApp.getInitialState(), true);
  useApp.setState({ controlMode: true, toast });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); toast.mockReset(); });

const reply = (over: Partial<SpiTransferResult> = {}): SpiTransferResult => ({
  mock: false, sclk: 'D8 (J2/3)', mosi: 'D9 (J2/4)', miso: 'D10 (J2/5)', cs: 'D11 (J2/6)',
  mode: 0, clock_hz: 1_000_000, bit_order: 'msb', sent_hex: '9f', fill_hex: 'ff', read_length: 3,
  received_hex: 'ff', read_hex: '5a4100', hint: null, warnings: [], ...over,
});
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;
const change = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const cells = () => Array.from(document.querySelectorAll('.spi-table tbody tr'))
  .map((row) => Array.from(row.querySelectorAll('td')).map((td) => td.textContent).join('|'));

it('warns, shows what will be clocked out and sends the default request', async () => {
  const send = vi.spyOn(api, 'milSpiTransfer').mockResolvedValue(reply());
  render(<MilSpiCard />);
  expect(screen.getByText(/can change a device/)).toBeTruthy();
  expect(screen.getByText(/each needs a pull-up/)).toBeTruthy();
  expect(document.querySelector('.spi-preview')!.textContent)
    .toBe('Clocks out 4 bytes: 9F, then FF FF FF (fill, for the read)');
  fireEvent.click(button('Transfer'));
  await waitFor(() => expect(screen.getByRole('status').textContent).toContain('HARDWARE'));
  expect(send).toHaveBeenCalledWith({
    sclk_pin: 8, mosi_pin: 9, miso_pin: 10, cs_pin: 11, mode: 0, clock_hz: 1_000_000,
    data_hex: '9F', read_length: 3, fill: 255, bit_order: 'msb', allow_extra_edge: false,
  });
  expect(cells()).toEqual([
    '0|send|9F|.|FF|.', '1|read|FF|.|5A|Z', '2|read|FF|.|41|A', '3|read|FF|.|00|.',
  ]);
});

it('takes every setting and presets only fill the boxes', async () => {
  const send = vi.spyOn(api, 'milSpiTransfer').mockResolvedValue(reply({
    mock: true, mosi: null, sent_hex: '', fill_hex: '00', read_length: 1, received_hex: '', read_hex: '41',
    hint: 'Nothing drives MISO.', warnings: ['CS needs a pull-up.'], mode: 3,
  }));
  render(<MilSpiCard />);
  fireEvent.click(button('Read register (0x80 | reg)'));
  expect((screen.getByLabelText('Bytes to send (hex)') as HTMLInputElement).value).toBe('8F');
  fireEvent.click(button('JEDEC ID (9F, read 3)'));
  expect((screen.getByLabelText('Bytes to read') as HTMLInputElement).value).toBe('3');
  expect(send).not.toHaveBeenCalled();
  change('SCLK pin', '1');
  change('MOSI pin', '-1');
  expect(screen.getByText(/empty the bytes to send/)).toBeTruthy();
  expect(button('Transfer').disabled).toBe(true);
  change('MISO pin', '2');
  change('CS pin', '3');
  change('Mode', '3');
  change('Clock speed', '10000');
  change('Bytes to send (hex)', '');
  change('Bytes to read', '1');
  change('Fill byte', '0');
  change('Bit order', 'lsb');
  expect(screen.getByText(/sampled on the rising edge/)).toBeTruthy();
  expect(document.querySelector('.spi-preview')!.textContent).toBe('Clocks in 1 bytes. Nothing is sent.');
  fireEvent.click(button('Transfer'));
  await waitFor(() => expect(screen.getByRole('status').textContent).toContain('SIMULATED'));
  expect(send).toHaveBeenCalledWith({
    sclk_pin: 1, mosi_pin: null, miso_pin: 2, cs_pin: 3, mode: 3, clock_hz: 10_000,
    data_hex: '', read_length: 1, fill: 0, bit_order: 'lsb', allow_extra_edge: false,
  });
  expect(screen.getByText('Nothing drives MISO.')).toBeTruthy();
  expect(screen.getByText('CS needs a pull-up.')).toBeTruthy();
  expect(cells()).toEqual(['0|read|–||41|A']);
});

it('sends bytes with no MISO and no CS', async () => {
  const send = vi.spyOn(api, 'milSpiTransfer').mockResolvedValue(reply({
    miso: null, cs: null, received_hex: null, read_hex: null, read_length: 1,
  }));
  render(<MilSpiCard />);
  change('MISO pin', '-1');
  change('CS pin', '-1');
  expect(screen.getByText(/do not stay in step/)).toBeTruthy();
  change('Bytes to read', '0');
  expect(document.querySelector('.spi-preview')!.textContent).toBe('Clocks out 1 bytes: 9F');
  change('Bytes to send (hex)', '');
  change('Bytes to read', '2');
  expect(document.querySelector('.spi-preview')!.textContent)
    .toBe('Clocks out 2 bytes: FF FF (fill, for the read)');
  expect(screen.getByText(/later ones are one bit off/)).toBeTruthy();
  expect(button('Transfer').disabled).toBe(true);
  fireEvent.click(screen.getByRole('checkbox', { name: /mode 0 anyway/ }));
  fireEvent.click(button('Transfer'));
  await waitFor(() => expect(cells()).toEqual(['0|send|9F|.|–|', '1|read|FF|.|–|']));
  expect(send.mock.calls[0][0]).toMatchObject({ miso_pin: null, cs_pin: null, allow_extra_edge: true });
});

it('refuses clashing pins, bad hex and lengths over the limit', () => {
  render(<MilSpiCard />);
  change('MOSI pin', '8');
  expect(screen.getByText('The pins must all be different.')).toBeTruthy();
  expect(button('Transfer').disabled).toBe(true);
  change('MOSI pin', '9');
  change('Bytes to send (hex)', '9');
  expect(screen.getByText(/pairs of hex digits/)).toBeTruthy();
  expect(screen.getByText(/exactly what is clocked out/)).toBeTruthy();
  change('Bytes to send (hex)', '00');
  for (const length of ['63', '-1', '1.5']) {
    change('Bytes to read', length);
    expect(screen.getByText(/Send and read 1 to 63 bytes/)).toBeTruthy();
    expect(button('Transfer').disabled).toBe(true);
  }
  change('Bytes to read', '62');
  expect(button('Transfer').disabled).toBe(false);
});

it('holds mode 1 behind a tick that is cleared on leaving the case', async () => {
  const send = vi.spyOn(api, 'milSpiTransfer').mockResolvedValue(reply());
  render(<MilSpiCard />);
  const tick = () => screen.queryByRole('checkbox') as HTMLInputElement | null;
  expect(tick()).toBeNull();
  change('Mode', '1');
  expect(screen.getByText(/write can hit the wrong register/)).toBeTruthy();
  expect(button('Transfer').disabled).toBe(true);
  fireEvent.click(tick()!);
  expect(button('Transfer').disabled).toBe(false);

  change('Mode', '0');
  expect(tick()).toBeNull();
  change('Mode', '1');
  expect(tick()!.checked).toBe(false);

  // CS without MOSI frames the clocks: no tick, and the old one is dropped
  fireEvent.click(tick()!);
  change('Bytes to send (hex)', '');
  change('MOSI pin', '-1');
  expect(tick()).toBeNull();
  expect(button('Transfer').disabled).toBe(false);
  change('CS pin', '-1');
  expect(tick()!.checked).toBe(false);
  expect(button('Transfer').disabled).toBe(true);

  fireEvent.click(tick()!);
  fireEvent.click(button('Transfer'));
  await waitFor(() => expect(send).toHaveBeenCalled());
  expect(send.mock.calls[0][0]).toMatchObject({ mode: 1, cs_pin: null, allow_extra_edge: true });
});

it('needs control and shows a failure', async () => {
  useApp.setState({ controlMode: false });
  vi.spyOn(api, 'milSpiTransfer').mockRejectedValue(new Error('The logger is using the hardware'));
  render(<MilSpiCard />);
  expect(button('Transfer').disabled).toBe(true);
  cleanup();
  useApp.setState({ controlMode: true });
  render(<MilSpiCard />);
  fireEvent.click(button('Transfer'));
  await waitFor(() => expect(screen.getByRole('alert').textContent).toBe('The logger is using the hardware'));
  expect(toast).toHaveBeenCalledWith('error', 'The logger is using the hardware');
});
