// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { Gp8600Trace } from '../api/types';
import { useApp } from '../state/appStore';
import { MilGp8600Scope } from './MilGp8600Scope';

const toast = vi.fn();
beforeEach(() => {
  vi.useFakeTimers();
  useApp.setState(useApp.getInitialState(), true);
  useApp.setState({ toast });
});
afterEach(() => {
  cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); toast.mockReset(); onLive.mockReset();
});

const answer = (over: Partial<Gp8600Trace> = {}): Gp8600Trace => ({
  mock: false, unit: 'V', running: true, loop_frequency_hz: 1, duration_s: 0.005,
  values: [2, 4], input_confirmed: true, ain_min_v: 0.5, ain_max_v: 1, warning: null, ...over,
});
const route = {
  address: 0x58, sda_pin: 15, scl_pin: 16, adc_channel: 1 as const, mode: '10v' as const,
  shunt_fitted: false,
};
const onLive = vi.fn();
const props = { route, analog: 'AIN3', full: 10, unit: 'V' as const, ready: true, onLive };
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const pick = (value: string) =>
  fireEvent.change(screen.getByLabelText('Time across'), { target: { value } });
const wait = (ms = 0) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const path = () => screen.getByRole('img', { name: 'Live waveform' })
  .querySelector('path')!.getAttribute('d')!;

it('collects a history, one averaged point per sample, and drops old ones', async () => {
  const scope = vi.spyOn(api, 'milGp8600Scope').mockResolvedValue(answer());
  render(<MilGp8600Scope {...props} />);
  expect(screen.getByText('Live waveform on AIN3')).toBeTruthy();
  expect(scope).not.toHaveBeenCalled();
  click('Start live view');
  await wait();
  expect(scope).toHaveBeenLastCalledWith({ ...route, window_s: 0.005 });
  expect(screen.getByRole('status').textContent).toBe('MEASURED · now 3.00 V · min 3.00 · max 3.00 V');
  await wait(300);
  expect(path().split(' ').length).toBe(4);
  await wait(20_000);
  expect(path().split(' ').length).toBeLessThanOrEqual(101);
  const calls = scope.mock.calls.length;
  click('Stop live view');
  await wait(1000);
  expect(scope.mock.calls.length).toBe(calls);
  expect(screen.queryByRole('status')).toBeNull();
});

it('draws a single capture for a short span, with its warning', async () => {
  const scope = vi.spyOn(api, 'milGp8600Scope')
    .mockResolvedValue(answer({ mock: true, values: [0, 20, 5], warning: 'check the divider' }));
  render(<MilGp8600Scope {...props} />);
  pick('0.1');
  click('Start live view');
  await wait();
  expect(scope).toHaveBeenLastCalledWith({ ...route, window_s: 0.1 });
  expect(path()).toBe('M0.0,118.0 L150.0,2.0 L300.0,60.0');
  expect(screen.getByRole('status').textContent).toBe('SIMULATED · now 5.00 V · min 0.00 · max 20.00 V');
  expect(screen.getByText('check the divider')).toBeTruthy();
});

it('warns about an input nothing has confirmed', async () => {
  vi.spyOn(api, 'milGp8600Scope').mockResolvedValue(answer({ input_confirmed: false }));
  render(<MilGp8600Scope {...props} />);
  click('Start live view');
  await wait();
  expect(screen.getByText(/Nothing has confirmed yet that the divider is on AIN3/)).toBeTruthy();
});

it('plots a capture of one sample', async () => {
  vi.spyOn(api, 'milGp8600Scope').mockResolvedValue(answer({ values: [10] }));
  render(<MilGp8600Scope {...props} />);
  pick('1');
  click('Start live view');
  await wait();
  expect(path()).toBe('M0.0,2.0');
});

it('offers only short spans the input can capture', async () => {
  const view = render(<MilGp8600Scope {...props} />);
  pick('1');
  view.rerender(<MilGp8600Scope {...props} route={{ ...route, adc_channel: 3 }} analog="AIN4" />);
  const select = screen.getByLabelText('Time across') as HTMLSelectElement;
  expect([...select.options].map((option) => option.text)).toEqual(['10 ms', '10 s', '60 s']);
  expect(select.value).toBe('10');
});

it('offers long spans on every input where the image can decimate', () => {
  useApp.setState({ capabilities: { image_features: { fast_adc: true } } as never });
  render(<MilGp8600Scope {...props} route={{ ...route, adc_channel: 4 }} analog="AIN6" />);
  const select = screen.getByLabelText('Time across') as HTMLSelectElement;
  expect([...select.options].map((option) => option.text))
    .toEqual(['10 ms', '100 ms', '1 s', '10 s', '60 s']);
});

it('stops and says why when sampling fails', async () => {
  vi.spyOn(api, 'milGp8600Scope').mockRejectedValue(new Error('The hardware is busy'));
  render(<MilGp8600Scope {...props} />);
  click('Start live view');
  await wait();
  expect(toast).toHaveBeenCalledWith('error', 'The hardware is busy');
  expect(screen.getByRole('button', { name: 'Start live view' })).toBeTruthy();
  expect(onLive).toHaveBeenLastCalledWith(false);
});

it('reports when it is sampling, for the launchpad badge', async () => {
  vi.spyOn(api, 'milGp8600Scope').mockResolvedValue(answer());
  const view = render(<MilGp8600Scope {...props} />);
  expect(onLive).toHaveBeenLastCalledWith(false);
  click('Start live view');
  expect(onLive).toHaveBeenLastCalledWith(true);
  // losing control stops the sampling, though the view stays switched on
  view.rerender(<MilGp8600Scope {...props} ready={false} />);
  expect(onLive).toHaveBeenLastCalledWith(false);
  view.rerender(<MilGp8600Scope {...props} />);
  expect(onLive).toHaveBeenLastCalledWith(true);
  click('Stop live view');
  expect(onLive).toHaveBeenLastCalledWith(false);
});

it('ignores replies that arrive after it was stopped', async () => {
  const replies: { resolve: (t: Gp8600Trace) => void; reject: (e: Error) => void }[] = [];
  vi.spyOn(api, 'milGp8600Scope').mockImplementation(() =>
    new Promise((resolve, reject) => { replies.push({ resolve, reject }); }));
  render(<MilGp8600Scope {...props} />);
  click('Start live view');
  click('Stop live view');
  click('Start live view');
  click('Stop live view');
  await act(async () => { replies[0].resolve(answer()); replies[1].reject(new Error('late')); });
  expect(screen.queryByRole('status')).toBeNull();
  expect(toast).not.toHaveBeenCalled();
});

it('cannot start until the hardware is ready', () => {
  render(<MilGp8600Scope {...props} ready={false} />);
  expect((screen.getByRole('button', { name: 'Start live view' }) as HTMLButtonElement).disabled).toBe(true);
});
