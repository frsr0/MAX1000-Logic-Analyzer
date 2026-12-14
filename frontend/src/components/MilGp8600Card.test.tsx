// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { Gp8600Result } from '../api/types';
import { useApp } from '../state/appStore';
import { MilGp8600Card } from './MilGp8600Card';

const toast = vi.fn();
beforeEach(() => {
  useApp.setState(useApp.getInitialState(), true);
  useApp.setState({ controlMode: true, toast });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); toast.mockReset(); });

const answer = (over: Partial<Gp8600Result> = {}): Gp8600Result => ({
  mock: false, action: 'set', passed: true, output_on: true, address: 0x58, mode: '6v', unit: 'V',
  sda: 'D3 (J1/12)', scl: 'D4 (J1/13)', analog_input: 'AIN1 (J1/3)', steps: [], ...over,
});
const base = {
  address: 0x58, sda_pin: 15, scl_pin: 16, adc_channel: 1, mode: '6v', value: 1,
  shunt_fitted: false, read_back: true,
};
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;
const change = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

it('sets an output and shows what was read back', async () => {
  const run = vi.spyOn(api, 'milGp8600Run').mockResolvedValue(answer({ steps: [
    { value: 1, code: 10922, expected_ain_v: 0.2444, measured_ain_v: 0.245, measured_value: 1.002, passed: true },
  ] }));
  render(<MilGp8600Card />);
  fireEvent.click(button('Set output'));
  await waitFor(() => expect(run).toHaveBeenCalledWith({ ...base, action: 'set' }));
  const status = (await screen.findByRole('status')).textContent;
  expect(status).toContain('HARDWARE OK');
  expect(status).toContain('output is ON');
  expect(status).toContain('0.245 V');
  expect(status).toContain('1.00 V');
  expect(toast).toHaveBeenCalledWith('success', 'GP8600 set done');
});

it('requires the shunt box to match the range', async () => {
  const run = vi.spyOn(api, 'milGp8600Run').mockResolvedValue(answer({
    mock: true, action: 'sweep', passed: false, output_on: false, unit: 'mA', mode: '20ma',
    steps: [
      { value: 0, code: 0, expected_ain_v: 0, measured_ain_v: null, measured_value: null, passed: null },
      { value: 5, code: 16384, expected_ain_v: 0.18, measured_ain_v: 0.5, measured_value: 13.9, passed: false },
    ],
  }));
  render(<MilGp8600Card />);
  change('Output range', '20ma');
  expect(screen.getByText(/Current mode needs the 150 Ω shunt/)).toBeTruthy();
  expect(button('Set output').disabled).toBe(true);
  expect(button('Sweep and check').disabled).toBe(true);
  expect(button('Output off').disabled).toBe(false);
  fireEvent.click(screen.getByLabelText(/150 Ω shunt is fitted/));
  change(/Output \(mA/, '10');
  fireEvent.click(button('Sweep and check'));
  await waitFor(() => expect(run).toHaveBeenCalledWith(
    { ...base, action: 'sweep', mode: '20ma', value: 10, shunt_fitted: true }));
  const status = (await screen.findByRole('status')).textContent;
  expect(status).toContain('SIMULATED FAIL');
  expect(status).toContain('output is at zero');
  expect(status).toContain('not read');
  expect(toast).toHaveBeenCalledWith('warning', 'Mock sweep failed');
  change('Output range', '12v');
  expect(screen.getByText(/Remove the 150 Ω shunt/)).toBeTruthy();
  expect(button('Sweep and check').disabled).toBe(true);
});

it('can probe and switch off with an unusable value, and reports errors', async () => {
  const run = vi.spyOn(api, 'milGp8600Run')
    .mockResolvedValueOnce(answer({ action: 'probe', output_on: null }))
    .mockRejectedValueOnce(new Error('No ACK from the GP8600'));
  render(<MilGp8600Card />);
  change(/Output \(V/, '9');
  expect(button('Set output').disabled).toBe(true);
  change('I²C address', '95');
  change('SDA pin', '5');
  change('SCL pin', '6');
  change('Divider analog input', '3');
  fireEvent.click(screen.getByLabelText(/Set output also reads/));
  const route = { ...base, address: 0x5f, sda_pin: 5, scl_pin: 6, adc_channel: 3, value: 0, read_back: false };
  fireEvent.click(button('Check module'));
  await waitFor(() => expect(run).toHaveBeenCalledWith({ ...route, action: 'probe' }));
  expect((await screen.findByRole('status')).textContent).toContain('module answered');
  fireEvent.click(button('Output off'));
  await waitFor(() => expect(run).toHaveBeenLastCalledWith({ ...route, action: 'off' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'No ACK from the GP8600'));
  expect(screen.queryByRole('status')).toBeNull();
});

it('blocks everything when SDA and SCL share a pin or control is missing', () => {
  render(<MilGp8600Card />);
  change('SDA pin', '16');
  expect(screen.getByText('SDA and SCL must use different pins.')).toBeTruthy();
  expect(button('Check module').disabled).toBe(true);
  cleanup();
  useApp.setState({ controlMode: false });
  render(<MilGp8600Card />);
  expect(button('Output off').disabled).toBe(true);
});
