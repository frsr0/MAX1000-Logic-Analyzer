// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api, ApiError } from '../api/client';
import type { ReplayPlayResult, ReplayReport } from '../api/types';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { session } from '../test/session';
import { ReplayPanel } from './ReplayPanel';

const toast = vi.fn();
const channel = (id: string, type: 'digital' | 'derived' | 'analog' = 'digital') =>
  ({ id, name: id.toUpperCase(), type }) as never;

beforeEach(() => {
  useApp.setState(useApp.getInitialState(), true);
  useApp.setState({
    controlMode: true, toast,
    activeSession: session('s', {
      num_samples: 1000, sample_rate: 1_000_000,
      channels: [channel('d0'), channel('d1'), channel('a0', 'analog')],
    }),
  });
  waveformView.selectionStart = waveformView.selectionEnd = null;
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); toast.mockReset(); });

const report = (over: Partial<ReplayReport> = {}): ReplayReport => ({
  symbol_count: 100, divider: 867, symbol_rate_hz: 115_174.2, duration_asked_s: 1e-3,
  duration_played_s: 1.01e-3, edges_in: [2], edges_out: [2], worst_error_ns: 250,
  rms_error_ns: 120, worst_error_pct: 2.9, shortest_pulse_s: 8.68e-6, start_shift_ns: -100,
  loop: false, wrap_levels_equal: null, period_difference_ns: null, warnings: [],
  lanes: [{ channel: 'd0', initial: 1, source_edges_s: [1e-4, 2e-4], replay_edges_s: [1e-4, 2e-3] }],
  simulated: false, clock_assumed: false, ...over,
});
const played = (over: Partial<ReplayPlayResult> = {}): ReplayPlayResult =>
  ({ ...report(), pins: [8], ...over });
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;
const change = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const select = (start: number, end: number) => act(() => {
  waveformView.selectionStart = start;
  waveformView.selectionEnd = end;
  waveformView.notify();
});

it('needs a session with a digital channel', () => {
  useApp.setState({ activeSession: null });
  const { rerender } = render(<ReplayPanel />);
  expect(screen.getByText('No session open.')).toBeTruthy();
  useApp.setState({ activeSession: session('a', { channels: [channel('a0', 'analog')] }) });
  rerender(<ReplayPanel />);
  expect(screen.getByText('This capture has no digital channels to replay.')).toBeTruthy();
});

it('previews the whole capture both ways and draws it', async () => {
  const preview = vi.spyOn(api, 'replayPreview').mockImplementation(async (body) => report(body.loop
    ? { loop: true, wrap_levels_equal: true, period_difference_ns: -50, clock_assumed: true,
      simulated: true, warnings: ['Look out.'] }
    : {}));
  render(<ReplayPanel />);
  expect(screen.getByText(/never\s+above 3.3 V/)).toBeTruthy();
  expect(screen.getByText(/Samples 0 to 1000, 1 ms\./)).toBeTruthy();
  fireEvent.click(button('Preview'));
  await screen.findByRole('img', { name: 'd0: captured and replayed waveform' });
  expect(preview).toHaveBeenCalledWith({
    session_id: 's', channel: 'd0', channel2: null, start: 0, end: 1000, loop: false,
  });
  expect(screen.getByText('100 of 1,024 symbols at 115.2 kHz (divider 867).')).toBeTruthy();
  expect(screen.queryByText(/Each repeat/)).toBeNull();
  change('Preview shows', 'loop');
  expect(screen.getByText(/Each repeat is 50 ns shorter/).textContent).toContain('equal levels');
  expect(screen.getByText('Look out.')).toBeTruthy();
  expect(screen.getByText('SIMULATED: mock device.')).toBeTruthy();
  expect(screen.getByText(/100 MHz generator clock is assumed/)).toBeTruthy();
});

it('words a longer repeat, unequal wrap levels and zero times', async () => {
  vi.spyOn(api, 'replayPreview').mockResolvedValue(report({
    loop: true, wrap_levels_equal: false, period_difference_ns: 2000, start_shift_ns: 0,
    duration_asked_s: 2,
  }));
  render(<ReplayPanel />);
  fireEvent.click(button('Preview'));
  await screen.findByText(/Each repeat is 2 µs longer/);
  expect(screen.getByText(/different levels/)).toBeTruthy();
  expect(screen.getByText(/moved by 0 ns/)).toBeTruthy();
  expect(screen.getByText(/the range is 2 s\./)).toBeTruthy();
});

it('follows the selection and drops a preview that no longer matches', async () => {
  let finish = (_: ReplayReport) => {};
  const preview = vi.spyOn(api, 'replayPreview').mockResolvedValue(report());
  render(<ReplayPanel />);
  select(600.2, 99.5);
  expect((screen.getByLabelText('Range') as HTMLSelectElement).value).toBe('selection');
  expect(screen.getByText(/Samples 99 to 601/)).toBeTruthy();
  fireEvent.click(button('Preview'));
  await screen.findByRole('img', { name: /d0/ });
  select(200, 5000);
  expect(screen.queryByRole('img', { name: /d0/ })).toBeNull();
  expect(screen.getByText(/Samples 200 to 1000/)).toBeTruthy();
  // a reply that arrives for the old choice is not shown either
  preview.mockReturnValue(new Promise((resolve) => { finish = resolve; }));
  fireEvent.click(button('Preview'));
  change('Range', 'whole');
  await act(async () => finish(report()));
  expect(screen.queryByRole('img', { name: /d0/ })).toBeNull();
  expect(screen.getByText(/Samples 0 to 1000/)).toBeTruthy();
});

it('shows why a preview was refused', async () => {
  vi.spyOn(api, 'replayPreview').mockRejectedValue(new ApiError(400, 'No edges: nothing to replay.'));
  render(<ReplayPanel />);
  fireEvent.click(button('Preview'));
  expect((await screen.findByRole('alert')).textContent).toBe('No edges: nothing to replay.');
});

it('plays once, loops two channels and stops', async () => {
  const play = vi.spyOn(api, 'replayPlay').mockResolvedValue(played({ simulated: true }));
  const stop = vi.spyOn(api, 'generatorStop').mockResolvedValue({});
  render(<ReplayPanel />);
  expect(play).not.toHaveBeenCalled();
  fireEvent.click(button('Play once'));
  await waitFor(() => expect(screen.getByRole('status').textContent)
    .toMatch(/^SIMULATED.*Sent samples 0 to 1000 once on D8 \(J2\/3\); the pins float/));
  expect(play).toHaveBeenLastCalledWith({
    session_id: 's', channel: 'd0', channel2: null, start: 0, end: 1000, loop: false,
    pin: 8, pin2: null,
  });
  play.mockResolvedValue(played({ pins: [3, 4], warnings: ['Bent.'] }));
  // what was sent is still shown, naming its own range and pins
  change('Second channel', 'd1');
  expect(screen.getByRole('status').textContent).toContain('once on D8');
  change('Output pin', '3');
  change('Second output pin', '3');
  expect(screen.getByText('The two output pins must be different.')).toBeTruthy();
  expect(button('Play once').disabled).toBe(true);
  change('Second output pin', '4');
  fireEvent.click(button('Loop until stopped'));
  await waitFor(() => expect(screen.getByRole('status').textContent)
    .toContain('Started a loop of samples 0 to 1000 on D3 (J1/12) and D4 (J1/13)'));
  expect(screen.getByText('Bent.')).toBeTruthy();
  expect(play.mock.lastCall![0]).toMatchObject({ channel2: 'd1', loop: true, pin: 3, pin2: 4 });
  // choosing the second channel as the first one drops it
  change('Channel', 'd1');
  expect(screen.queryByLabelText('Second output pin')).toBeNull();
  await act(async () => { fireEvent.click(button('Stop')); });
  expect(screen.queryByRole('status')).toBeNull();
  expect(stop).toHaveBeenCalledOnce();
  expect(toast).toHaveBeenCalledWith('success', 'Generator stopped');
});

it('reports a lost control lock and a failed stop', async () => {
  vi.spyOn(api, 'replayPlay').mockRejectedValue(new ApiError(409, 'Another device is in control.'));
  vi.spyOn(api, 'generatorStop').mockRejectedValue(new ApiError(502, 'not connected'));
  render(<ReplayPanel />);
  await act(async () => { fireEvent.click(button('Play once')); });
  expect(screen.getByRole('alert').textContent).toBe('Another device is in control.');
  expect(screen.queryByRole('status')).toBeNull();
  await act(async () => { fireEvent.click(button('Stop')); });
  expect(screen.getByRole('alert').textContent).toBe('not connected');
  expect(toast).toHaveBeenCalledWith('error', 'not connected');
});

it('drives nothing in read-only mode', () => {
  useApp.setState({ controlMode: false });
  render(<ReplayPanel />);
  expect(button('Play once').disabled).toBe(true);
  expect(button('Loop until stopped').disabled).toBe(true);
  expect(button('Stop').disabled).toBe(true);
  expect(button('Preview').disabled).toBe(false);
  expect(screen.getByText(/Read-only mode is on/)).toBeTruthy();
});
