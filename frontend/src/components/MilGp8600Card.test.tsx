// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { Gp8600Result } from '../api/types';
import { useApp } from '../state/appStore';
import { MilGp8600Card } from './MilGp8600Card';

const toast = vi.fn();
const idle = {
  running: false, points: 6, min_frequency_hz: 0.1, max_frequency_hz: 396,
  presets: {
    sine: [0, 0.25, 0.75, 1, 0.75, 0.25], triangle: [0, 1 / 3, 2 / 3, 1, 2 / 3, 1 / 3],
    sawtooth: [0, 0.2, 0.4, 0.6, 0.8, 1], square: [0, 0, 0, 1, 1, 1], pulse: [1, 0, 0, 0, 0, 0],
  },
};
beforeEach(() => {
  useApp.setState(useApp.getInitialState(), true);
  useApp.setState({ controlMode: true, toast });
  vi.spyOn(api, 'milGp8600Status').mockResolvedValue(idle);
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

const looping = (values: number[]) => ({
  ...idle, running: true, mock: false, mode: '6v' as const, unit: 'V' as const,
  values, frequency_hz: 1, actual_frequency_hz: 1,
});

it('fills a preset, lets a value be edited, loops it and stops', async () => {
  const start = vi.spyOn(api, 'milGp8600PatternStart')
    .mockImplementation(async (body) => looping(body.values));
  const stop = vi.spyOn(api, 'milGp8600PatternStop').mockResolvedValue(idle);
  render(<MilGp8600Card />);
  await waitFor(() => expect(button('Fill the six values').disabled).toBe(false));
  expect(button('Stop loop').disabled).toBe(true);
  change('Preset', 'square');
  change('Preset low (V)', '0.5');
  change('Preset high (V)', '2');
  fireEvent.click(button('Fill the six values'));
  change('Value 6 (V)', '3');
  change('Pattern frequency (Hz)', '1');
  fireEvent.click(button('Start loop'));
  await waitFor(() => expect(start).toHaveBeenCalledWith({
    address: 0x58, sda_pin: 15, scl_pin: 16, adc_channel: 1, mode: '6v', shunt_fitted: false,
    values: [0.5, 0.5, 0.5, 2, 2, 3], frequency_hz: 1,
  }));
  expect((await screen.findByRole('status')).textContent).toContain('HARDWARE LOOPING');
  await waitFor(() => expect(useApp.getState().milBadges).toEqual({ gp8600: 'looping' }));
  expect(button('Restart loop').disabled).toBe(false);
  await waitFor(() => expect(button('Stop loop').disabled).toBe(false));
  fireEvent.click(button('Stop loop'));
  await waitFor(() => expect(stop).toHaveBeenCalled());
  await waitFor(() => expect(screen.queryByRole('status')).toBeNull());
  await waitFor(() => expect(useApp.getState().milBadges).toEqual({}));
});

it('blocks unusable patterns and reports pattern errors', async () => {
  vi.spyOn(api, 'milGp8600Status').mockResolvedValue({ ...looping([1, 1, 1, 1, 1, 1]), mock: true });
  vi.spyOn(api, 'milGp8600PatternStop').mockRejectedValue(new Error('stop failed'));
  render(<MilGp8600Card />);
  expect((await screen.findByRole('status')).textContent).toContain('SIMULATED LOOPING');
  fireEvent.click(button('Stop loop'));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'stop failed'));
  change('Value 1 (V)', '7');
  expect(screen.getByText('Every value must be 0 to 6 V.')).toBeTruthy();
  expect(button('Restart loop').disabled).toBe(true);
  change('Value 1 (V)', '1');
  change('Pattern frequency (Hz)', '500');
  expect(screen.getByText('Frequency must be 0.1 to 396 Hz.')).toBeTruthy();
  expect(button('Restart loop').disabled).toBe(true);
});

it('previews an all-zero pattern as a flat line', async () => {
  render(<MilGp8600Card />);
  for (let i = 1; i <= 6; i += 1) change(`Value ${i} (V)`, '0');
  const path = screen.getByRole('img', { name: 'Pattern preview' }).querySelector('path')!;
  expect(path.getAttribute('d')).toContain('M0.0,62.0');
  expect(path.getAttribute('d')).not.toContain('NaN');
});

it('reports a status that cannot be read, using the built-in limits', async () => {
  vi.spyOn(api, 'milGp8600Status').mockRejectedValue(new Error('offline'));
  render(<MilGp8600Card />);
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'offline'));
  expect(button('Fill the six values').disabled).toBe(true);
  expect(button('Stop loop').disabled).toBe(true);
});

it('badges the tile while the live view samples, and a loop wins', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.spyOn(api, 'milGp8600Scope').mockResolvedValue({
    mock: false, unit: 'V', running: false, loop_frequency_hz: null, duration_s: 0.005,
    values: [1, 1], input_confirmed: true, ain_min_v: 0.2, ain_max_v: 0.2, warning: null,
  });
  const status = vi.spyOn(api, 'milGp8600Status').mockResolvedValue(idle);
  const view = render(<MilGp8600Card />);
  await screen.findByRole('button', { name: 'Start loop' });
  expect(useApp.getState().milBadges).toEqual({});
  fireEvent.click(button('Start live view'));
  expect(useApp.getState().milBadges).toEqual({ gp8600: 'scoping' });
  status.mockResolvedValue(looping([1, 1, 1, 1, 1, 1]));
  await act(() => vi.advanceTimersByTimeAsync(2000));
  expect(useApp.getState().milBadges).toEqual({ gp8600: 'looping' });
  status.mockResolvedValue(idle);
  await act(() => vi.advanceTimersByTimeAsync(2000));
  expect(useApp.getState().milBadges).toEqual({ gp8600: 'scoping' });
  fireEvent.click(button('Stop live view'));
  expect(useApp.getState().milBadges).toEqual({});
  view.unmount();
  vi.useRealTimers();
});

it('follows a loop started elsewhere', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const status = vi.spyOn(api, 'milGp8600Status').mockResolvedValue(idle);
  const view = render(<MilGp8600Card />);
  await screen.findByRole('button', { name: 'Start loop' });
  status.mockResolvedValue({
    ...idle, running: true, mock: false, unit: 'V', mode: '10v', values: [0, 2, 4, 10, 4, 2],
    frequency_hz: 0.1, actual_frequency_hz: 0.0992,
  });
  await act(() => vi.advanceTimersByTimeAsync(2000));
  expect((screen.getByLabelText('Value 4 (V)') as HTMLInputElement).value).toBe('10');
  expect((screen.getByLabelText('Output range') as HTMLSelectElement).value).toBe('10v');
  expect(screen.queryByText(/Every value must be/)).toBeNull();
  expect((screen.getByLabelText('Pattern frequency (Hz)') as HTMLInputElement).value).toBe('0.1');
  expect(screen.getByRole('button', { name: 'Restart loop' })).toBeTruthy();
  expect(useApp.getState().milBadges).toEqual({ gp8600: 'looping' });
  // a failed poll keeps the last state without a toast
  status.mockRejectedValue(new Error('gone'));
  await act(() => vi.advanceTimersByTimeAsync(2000));
  expect(toast).not.toHaveBeenCalled();
  view.unmount();
  expect(useApp.getState().milBadges).toEqual({});
  vi.useRealTimers();
});
