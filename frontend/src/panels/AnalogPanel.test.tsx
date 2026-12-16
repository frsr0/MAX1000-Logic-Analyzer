// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

const worker = vi.hoisted(() => ({ fetchWindow: vi.fn(), dispose: vi.fn() }));
vi.mock('../workers/waveformClient', () => ({
  WaveformClient: class {
    fetchWindow = worker.fetchWindow;
    dispose = worker.dispose;
  },
}));

import { AnalogPanel } from './AnalogPanel';
import { useApp } from '../state/appStore';
import { api } from '../api/client';
import { waveformView } from '../state/waveformStore';
import { useAnalysisViews } from '../state/analysisViews';
import { session } from '../test/session';
import type { ChannelInfo } from '../api/types';
import type { WaveformPayload } from '../api/binary';

const channel = (id: string, type: ChannelInfo['type']): ChannelInfo => ({
  id, name: id.toUpperCase(), type, enabled: true, units: type === 'analog' ? 'V' : '',
  volts_per_div: 1, offset: 0, probe_attenuation: 1, cal_gain: 1, cal_offset: 0,
  threshold: 0.5, coupling: '', members: [], display_base: 'hex',
});

const views = () => useAnalysisViews.getState().views;

const mixedSession = (id = 'mixed') => session(id, {
  num_samples: 100,
  channels: [channel('a0', 'analog'), channel('a1', 'analog'),
    channel('d0', 'digital'), channel('derived', 'derived')],
});

function payload(entries: [string, Float32Array][]): WaveformPayload {
  return {
    header: { session_id: 'mixed', start: 0, end: 100, num_samples: 100,
      sample_rate: 1000, mode: 'raw', samples_per_bin: 1, arrays: [] },
    arrays: new Map(entries),
  };
}

beforeEach(() => {
  localStorage.clear();
  useApp.setState(useApp.getInitialState(), true);
  worker.fetchWindow.mockReset(); worker.dispose.mockReset();
  useAnalysisViews.getState().clear();
  waveformView.selectionStart = null; waveformView.selectionEnd = null;
  waveformView.cursorA = null; waveformView.cursorB = null;
});

afterEach(() => {
  cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals();
});

it('uses a real digital channel and an accurate action label for event correlation', async () => {
  const eventCorrelation = vi.spyOn(api, 'eventCorrelation')
    .mockResolvedValueOnce({ threshold: 0.5, pairs: [{ lag_samples: 2 }, { lag_samples: -3 }] })
    .mockResolvedValueOnce({ threshold: 0 });
  useApp.setState({ activeSession: mixedSession() });
  render(<AnalogPanel />);
  await waitFor(() => expect(screen.getByLabelText('Analog channel')).toHaveProperty('value', 'a0'));
  fireEvent.click(screen.getByRole('button', { name: 'Event correlation' }));
  expect(screen.getByLabelText('Digital channel')).toHaveProperty('value', 'd0');
  fireEvent.change(screen.getByLabelText('Digital channel'), { target: { value: 'derived' } });
  fireEvent.click(screen.getByRole('button', { name: 'Correlate events' }));
  await waitFor(() => expect(eventCorrelation).toHaveBeenCalledWith('mixed', 'a0', 'derived'));
  expect((await screen.findByRole('table', { name: 'Event correlation result' })).textContent).toContain('Paired edges2');
  expect(screen.getByRole('table', { name: 'Event correlation result' }).textContent).toContain('Threshold0.50000');
  expect(views().map((v) => [v.id, v.title, v.summary])).toEqual([[
    'event-correlation:a0-derived', 'Event correlation: a0 ↔ derived', ['Paired edges: 2', 'Threshold: 0.50000 V']]]);
  // The chart is in the main view, not the panel; the numbers stay as text here.
  expect(document.querySelector('canvas')).toBeNull();
  expect(screen.getByRole('button', { name: 'Show event correlation in main view' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Correlate events' }));
  await waitFor(() => expect(eventCorrelation).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(screen.getByRole('table', { name: 'Event correlation result' }).textContent).toContain('Paired edges0'));
  expect(views()[0].summary).toEqual(['Paired edges: 0', 'Threshold: 0.0000 V']);
});

it.each([
  [null, 'No session open.'],
  [session('digital', { channels: [channel('d0', 'digital')] }), 'No analog channels in this capture.'],
] as const)('renders the unavailable states and disposes the worker', (activeSession, message) => {
  useApp.setState({ activeSession });
  const view = render(<AnalogPanel />);
  expect(screen.getByText(message)).toBeTruthy();
  view.unmount();
  expect(worker.dispose).toHaveBeenCalledOnce();
});

it('computes spectra for the whole capture and a reversed selection', async () => {
  const spectrum = vi.spyOn(api, 'spectrum')
    .mockResolvedValueOnce({ freqs: [0, 1000], magnitude: [0, 2], peaks: [{ frequency_hz: 1500, magnitude: 2 }] })
    .mockResolvedValueOnce({ freqs: [0], magnitude: [0] })
    .mockResolvedValueOnce({ freqs: [], magnitude: [] });
  useApp.setState({ activeSession: mixedSession() });
  render(<AnalogPanel />);
  await waitFor(() => expect(screen.getByLabelText('Analog channel')).toHaveProperty('value', 'a0'));

  fireEvent.click(screen.getByRole('button', { name: 'Compute spectrum' }));
  expect(await screen.findByText('Peaks: 1 1.5 kHz 2')).toBeTruthy();
  expect(spectrum).toHaveBeenNthCalledWith(1, 'mixed', 'a0', 0, -1);
  expect(views().map((v) => [v.id, v.title, v.summary])).toEqual([['spectrum:a0', 'Spectrum: a0', ['Peaks: 1 1.5 kHz 2']]]);
  expect(useAnalysisViews.getState().active).toBe('spectrum:a0');

  waveformView.selectionStart = 9.2; waveformView.selectionEnd = 2.8;
  act(() => waveformView.notify());
  fireEvent.click(screen.getByRole('button', { name: 'Cursors or selection' }));
  expect(screen.getByText('Using samples 2 to 10.')).toBeTruthy();
  fireEvent.change(screen.getByLabelText('Analog channel'), { target: { value: 'a1' } });
  fireEvent.click(screen.getByRole('button', { name: 'Compute spectrum' }));
  await waitFor(() => expect(spectrum).toHaveBeenNthCalledWith(2, 'mixed', 'a1', 2, 10));
  await waitFor(() => expect(views().map((v) => v.id)).toEqual(['spectrum:a0', 'spectrum:a1']));
  expect(views()[1].summary).toEqual(['Samples 2 to 10']);
  fireEvent.click(screen.getByRole('button', { name: 'Compute spectrum' }));
  await waitFor(() => expect(spectrum).toHaveBeenCalledTimes(3));
  fireEvent.click(screen.getByRole('button', { name: 'Spectrogram' }));
  fireEvent.click(screen.getByRole('button', { name: 'Spectrum' }));
  expect(screen.getByRole('button', { name: 'Compute spectrum' })).toBeTruthy();
});

it('draws spectrogram, correlation, envelope, and threshold results', async () => {
  vi.spyOn(api, 'spectrogram')
    .mockResolvedValueOnce({ freqs: [0, 2000], times: [0, 1], magnitude: [[0, 2], [1, 4]] })
    .mockResolvedValueOnce({ freqs: [], times: [], magnitude: [] })
    .mockResolvedValueOnce({ freqs: [1000], times: [0], magnitude: [[1]] });
  vi.spyOn(api, 'correlation')
    .mockResolvedValueOnce({ delay_s: null })
    .mockResolvedValueOnce({ delay_s: 0.000002, correlation: 0.75 })
    .mockResolvedValueOnce({ delay_s: 0, correlation: 0 });
  vi.spyOn(api, 'envelope')
    .mockResolvedValueOnce({ channel: 'a0', min: [1], max: [1] })
    .mockResolvedValueOnce({ channel: 'a0', min: [-2, -1], max: [1, 3] });
  vi.spyOn(api, 'thresholdSweep')
    .mockResolvedValueOnce({ channel: 'a0', levels: [] })
    .mockResolvedValueOnce({ channel: 'a0', levels: [{ level: 0.5, rising_edges: 3, frequency_hz: 12.5 }] });
  useApp.setState({ activeSession: mixedSession() });
  render(<AnalogPanel />);
  await waitFor(() => expect(screen.getByLabelText('Analog channel')).toHaveProperty('value', 'a0'));

  fireEvent.click(screen.getByRole('button', { name: 'Spectrogram' }));
  fireEvent.click(screen.getByRole('button', { name: 'Compute spectrogram' }));
  await waitFor(() => expect(api.spectrogram).toHaveBeenCalledOnce());
  await waitFor(() => expect(views().map((v) => v.id)).toEqual(['spectrogram:a0']));
  fireEvent.click(screen.getByRole('button', { name: 'Compute spectrogram' }));
  await waitFor(() => expect(api.spectrogram).toHaveBeenCalledTimes(2));
  waveformView.cursorA = 4; waveformView.cursorB = null;
  act(() => waveformView.notify());
  expect(screen.getByRole('button', { name: 'Cursors or selection' }).hasAttribute('disabled')).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: 'Compute spectrogram' }));
  await waitFor(() => expect(api.spectrogram).toHaveBeenNthCalledWith(3, 'mixed', 'a0', 0, -1));

  waveformView.cursorA = 80; waveformView.cursorB = 20;
  act(() => waveformView.notify());
  fireEvent.click(screen.getByRole('button', { name: 'Cursors or selection' }));
  fireEvent.click(screen.getByRole('button', { name: 'Correlation' }));
  fireEvent.click(screen.getByRole('button', { name: 'Correlate channels' }));
  await waitFor(() => expect(api.correlation).toHaveBeenNthCalledWith(1, 'mixed', 'a0', 'a1', 20, 80));
  expect((await screen.findByRole('table', { name: 'Correlation result' })).textContent).toContain('Delayn/a');
  fireEvent.click(screen.getByRole('button', { name: 'Correlate channels' }));
  await waitFor(() => expect(api.correlation).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(screen.getByRole('table', { name: 'Correlation result' }).textContent).toContain('Delay2.000 µs'));
  expect(screen.getByRole('table', { name: 'Correlation result' }).textContent).toContain('Correlation coefficient0.75000');
  fireEvent.click(screen.getByRole('button', { name: 'Whole capture' }));
  fireEvent.click(screen.getByRole('button', { name: 'Correlate channels' }));
  await waitFor(() => expect(api.correlation).toHaveBeenNthCalledWith(3, 'mixed', 'a0', 'a1', 0, -1));

  fireEvent.click(screen.getByRole('button', { name: 'Envelope' }));
  fireEvent.click(screen.getByRole('button', { name: 'Compute envelope' }));
  await waitFor(() => expect(api.envelope).toHaveBeenCalledOnce());
  fireEvent.click(screen.getByRole('button', { name: 'Compute envelope' }));
  await waitFor(() => expect(api.envelope).toHaveBeenCalledTimes(2));

  fireEvent.click(screen.getByRole('button', { name: 'Threshold sweep' }));
  fireEvent.click(screen.getByRole('button', { name: 'Sweep thresholds' }));
  await waitFor(() => expect(api.thresholdSweep).toHaveBeenCalledOnce());
  fireEvent.click(screen.getByRole('button', { name: 'Sweep thresholds' }));
  await waitFor(() => expect(api.thresholdSweep).toHaveBeenCalledTimes(2));
  const sweep = await screen.findByRole('table', { name: 'Threshold sweep results' });
  expect(sweep.textContent).toContain('0.50003');
  expect(sweep.textContent).toContain('12.50');
  expect(document.querySelector('canvas')).toBeNull();
  // Correlation and the threshold sweep stay in the panel; only charts get a main-view tab.
  expect(views().map((v) => v.id)).toEqual(['spectrogram:a0', 'envelope:a0']);
  expect(views()[1].data).toEqual({ min: [-2, -1], max: [1, 3], channel: 'a0', duration_s: 100 / 1000 });
  expect(screen.queryByRole('button', { name: /in main view/ })).toBeNull();
});

it('plots XY data for whole/cursor ranges and rejects missing or empty arrays', async () => {
  worker.fetchWindow
    .mockResolvedValueOnce(payload([['analog:a0', new Float32Array([2, -1, 3])], ['analog:a1', new Float32Array([0, 2, -2])]]))
    .mockResolvedValueOnce(payload([['analog:a0', new Float32Array([1])], ['analog:a1', new Float32Array([1])]]))
    .mockResolvedValueOnce(payload([]))
    .mockResolvedValueOnce(payload([['analog:a0', new Float32Array([1])]]))
    .mockResolvedValueOnce(payload([['analog:a0', new Float32Array()], ['analog:a1', new Float32Array([1])]]))
    .mockResolvedValueOnce(payload([['analog:a0', new Float32Array([1])], ['analog:a1', new Float32Array()]]));
  useApp.setState({ activeSession: mixedSession() });
  render(<AnalogPanel />);
  await waitFor(() => expect(screen.getByLabelText('Analog channel')).toHaveProperty('value', 'a0'));
  fireEvent.click(screen.getByRole('button', { name: 'XY scope' }));

  fireEvent.click(screen.getByRole('button', { name: 'Plot XY' }));
  await waitFor(() => expect(worker.fetchWindow).toHaveBeenNthCalledWith(1, 'mixed', 0, 100, 8192, ['a0', 'a1']));
  await waitFor(() => expect(views().map((v) => [v.id, v.title]))
    .toEqual([['xy:a0-a1', 'XY: a0 vs a1']]));

  waveformView.cursorA = 70; waveformView.cursorB = 10;
  act(() => waveformView.notify());
  fireEvent.click(screen.getByRole('button', { name: 'Cursors or selection' }));
  for (let call = 2; call <= 6; call++) {
    fireEvent.click(screen.getByRole('button', { name: 'Plot XY' }));
    await waitFor(() => expect(worker.fetchWindow).toHaveBeenCalledTimes(call));
  }
  expect(worker.fetchWindow).toHaveBeenNthCalledWith(2, 'mixed', 10, 70, 8192, ['a0', 'a1']);
  // Repeated analysis failures share one user-facing message and are
  // intentionally deduplicated by the toast store.
  expect(useApp.getState().toasts.filter((toast) => toast.message.includes('No analog samples'))).toHaveLength(1);

  // A long window comes back as min/max pairs: each bucket's midpoint is plotted;
  // a channel with only one half of the pair has nothing to plot.
  worker.fetchWindow
    .mockResolvedValueOnce(payload([
      ['analog_min:a0', new Float32Array([0, 2])], ['analog_max:a0', new Float32Array([2, 4])],
      ['analog_min:a1', new Float32Array([-1, 1])], ['analog_max:a1', new Float32Array([1, 3, 5])]]))
    .mockResolvedValueOnce(payload([['analog_min:a0', new Float32Array([1])], ['analog:a1', new Float32Array([1])]]));
  fireEvent.click(screen.getByRole('button', { name: 'Plot XY' }));
  await waitFor(() => expect(worker.fetchWindow).toHaveBeenCalledTimes(7));
  await waitFor(() => expect(Array.from((views()[0].data as { x: Float32Array }).x)).toEqual([1, 3]));
  expect(Array.from((views()[0].data as { y: Float32Array }).y)).toEqual([0, 2]);
  fireEvent.click(screen.getByRole('button', { name: 'Plot XY' }));
  await waitFor(() => expect(worker.fetchWindow).toHaveBeenCalledTimes(8));

  fireEvent.change(screen.getByLabelText('Y channel'), { target: { value: 'a0' } });
  expect(screen.getByText('Pick two different channels for an XY plot.')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Plot XY' }).hasAttribute('disabled')).toBe(true);
});

it('draws envelope and event-correlation edge cases without spreading arrays', async () => {
  vi.spyOn(api, 'envelope')
    .mockResolvedValueOnce({ channel: 'a0', min: [1, 5], max: [3, 1] })
    .mockResolvedValueOnce({ channel: 'a0', min: [], max: [] });
  vi.spyOn(api, 'eventCorrelation')
    .mockResolvedValueOnce({ threshold: 1, pairs: [
      { lag_samples: 2 }, { lag_samples: -3 }, { lag_samples: 1 }, { lag_samples: 'bad' }] });
  useApp.setState({ activeSession: mixedSession() });
  render(<AnalogPanel />);
  await waitFor(() => expect(screen.getByLabelText('Analog channel')).toHaveProperty('value', 'a0'));

  fireEvent.click(screen.getByRole('button', { name: 'Envelope' }));
  fireEvent.click(screen.getByRole('button', { name: 'Compute envelope' }));
  await waitFor(() => expect(api.envelope).toHaveBeenCalledOnce());
  // An empty envelope must fall back to a zeroed range instead of Infinity.
  fireEvent.click(screen.getByRole('button', { name: 'Compute envelope' }));
  await waitFor(() => expect(api.envelope).toHaveBeenCalledTimes(2));

  fireEvent.click(screen.getByRole('button', { name: 'Event correlation' }));
  fireEvent.click(screen.getByRole('button', { name: 'Correlate events' }));
  await waitFor(() => expect(api.eventCorrelation).toHaveBeenCalledOnce());
  expect((await screen.findByRole('table', { name: 'Event correlation result' })).textContent).toContain('Paired edges4');
});

it('disables the cursor range without a selection and hides it for whole-capture modes', async () => {
  useApp.setState({ activeSession: mixedSession() });
  render(<AnalogPanel />);
  await waitFor(() => expect(screen.getByLabelText('Analog channel')).toHaveProperty('value', 'a0'));
  const range = screen.getByRole('button', { name: 'Cursors or selection' });
  expect(range.hasAttribute('disabled')).toBe(true);
  expect(screen.getByRole('button', { name: 'Whole capture' }).getAttribute('aria-pressed')).toBe('true');
  fireEvent.click(screen.getByRole('button', { name: 'Envelope' }));
  expect(screen.queryByRole('button', { name: 'Cursors or selection' })).toBeNull();
  expect(screen.getByText('Uses the whole capture.')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Envelope' }).getAttribute('aria-pressed')).toBe('true');
});

it('offers a named button per chart that re-opens a closed main-view tab, and forgets it on a new session', async () => {
  vi.spyOn(api, 'spectrum').mockResolvedValue({ freqs: [0, 1000], magnitude: [0, 2] });
  vi.spyOn(api, 'spectrogram').mockResolvedValue({ freqs: [0, 1000], times: [0, 1], magnitude: [[0, 1]] });
  useApp.setState({ activeSession: mixedSession() });
  render(<AnalogPanel />);
  await waitFor(() => expect(screen.getByLabelText('Analog channel')).toHaveProperty('value', 'a0'));
  expect(document.querySelector('canvas')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Show spectrum in main view' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Compute spectrum' }));
  const show = await screen.findByRole('button', { name: 'Show spectrum in main view' });
  act(() => useAnalysisViews.getState().close('spectrum:a0'));
  expect(views()).toEqual([]);
  fireEvent.click(show);
  expect(useAnalysisViews.getState().active).toBe('spectrum:a0');
  // each mode has its own button and only for its own result
  fireEvent.click(screen.getByRole('button', { name: 'Spectrogram' }));
  expect(screen.queryByRole('button', { name: 'Show spectrum in main view' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Compute spectrogram' }));
  expect(await screen.findByRole('button', { name: 'Show spectrogram in main view' })).toBeTruthy();
  useApp.setState({ activeSession: mixedSession('other') });
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Show spectrogram in main view' })).toBeNull());
  fireEvent.click(screen.getByRole('button', { name: 'Spectrum' }));
  expect(screen.queryByRole('button', { name: 'Show spectrum in main view' })).toBeNull();
});

it('shows spectrogram, envelope and XY summaries as text', async () => {
  vi.spyOn(api, 'spectrogram').mockResolvedValue({ freqs: [0, 2000], times: [0, 1], magnitude: [[0, 2], [1, 4]] });
  vi.spyOn(api, 'envelope').mockResolvedValue({ channel: 'a0', min: [-2, -1], max: [1, 3] });
  worker.fetchWindow.mockResolvedValue(payload([['analog:a0', new Float32Array([1, 2])], ['analog:a1', new Float32Array([2, 1])]]));
  useApp.setState({ activeSession: mixedSession() });
  render(<AnalogPanel />);
  await waitFor(() => expect(screen.getByLabelText('Analog channel')).toHaveProperty('value', 'a0'));
  fireEvent.click(screen.getByRole('button', { name: 'Spectrogram' }));
  fireEvent.click(screen.getByRole('button', { name: 'Compute spectrogram' }));
  expect(await screen.findByText(/2 time slices × 2 frequency bins, up to 2.0 kHz/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Envelope' }));
  fireEvent.click(screen.getByRole('button', { name: 'Compute envelope' }));
  expect(await screen.findByText('2 envelope points, -2.000 V to 3.000 V')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'XY scope' }));
  fireEvent.click(screen.getByRole('button', { name: 'Plot XY' }));
  expect(await screen.findByText('2 XY points plotted')).toBeTruthy();
});

it('shows busy/errors and suppresses stale success and failure after a session change', async () => {
  let resolveOld!: (value: { freqs: number[]; magnitude: number[] }) => void;
  let rejectOld!: (error: Error) => void;
  const spectrum = vi.spyOn(api, 'spectrum')
    .mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve; }))
    .mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectOld = reject; }))
    .mockRejectedValueOnce(new Error('current failure'));
  useApp.setState({ activeSession: mixedSession('old') });
  const { rerender } = render(<AnalogPanel />);
  await waitFor(() => expect(screen.getByLabelText('Analog channel')).toHaveProperty('value', 'a0'));

  fireEvent.click(screen.getByRole('button', { name: 'Compute spectrum' }));
  expect(screen.getByRole('button', { name: 'Working…' }).hasAttribute('disabled')).toBe(true);
  useApp.setState({ activeSession: mixedSession('new') }); rerender(<AnalogPanel />);
  await act(async () => resolveOld({ freqs: [1000], magnitude: [1] }));
  expect(screen.queryByText(/Peaks:/)).toBeNull();

  fireEvent.click(screen.getByRole('button', { name: 'Compute spectrum' }));
  useApp.setState({ activeSession: mixedSession('newer') }); rerender(<AnalogPanel />);
  await act(async () => rejectOld(new Error('stale failure')));
  expect(useApp.getState().toasts.some((toast) => toast.message === 'stale failure')).toBe(false);

  fireEvent.click(screen.getByRole('button', { name: 'Compute spectrum' }));
  await waitFor(() => expect(useApp.getState().toasts.some((toast) => toast.message === 'current failure')).toBe(true));
  expect(screen.getByRole('button', { name: 'Compute spectrum' })).toBeTruthy();
  expect(spectrum).toHaveBeenCalledTimes(3);
});

it('ignores actions whose required channel selection is empty', async () => {
  const spectrum = vi.spyOn(api, 'spectrum');
  const spectrogram = vi.spyOn(api, 'spectrogram');
  const correlation = vi.spyOn(api, 'correlation');
  const envelope = vi.spyOn(api, 'envelope');
  const threshold = vi.spyOn(api, 'thresholdSweep');
  useApp.setState({ activeSession: mixedSession() });
  render(<AnalogPanel />);
  await waitFor(() => expect(screen.getByLabelText('Analog channel')).toHaveProperty('value', 'a0'));

  fireEvent.change(screen.getByLabelText('Analog channel'), { target: { value: '' } });
  fireEvent.click(screen.getByRole('button', { name: 'Compute spectrum' }));
  expect(spectrum).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: 'Spectrogram' }));
  fireEvent.click(screen.getByRole('button', { name: 'Compute spectrogram' }));
  expect(spectrogram).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: 'Envelope' }));
  fireEvent.click(screen.getByRole('button', { name: 'Compute envelope' }));
  expect(envelope).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: 'Threshold sweep' }));
  fireEvent.click(screen.getByRole('button', { name: 'Sweep thresholds' }));
  expect(threshold).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: 'XY scope' }));
  fireEvent.click(screen.getByRole('button', { name: 'Plot XY' }));
  expect(worker.fetchWindow).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('X channel'), { target: { value: 'a0' } });
  fireEvent.change(screen.getByLabelText('Y channel'), { target: { value: '' } });
  fireEvent.click(screen.getByRole('button', { name: 'Plot XY' }));
  expect(worker.fetchWindow).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: 'Correlation' }));
  fireEvent.change(screen.getByLabelText('X channel'), { target: { value: '' } });
  fireEvent.click(screen.getByRole('button', { name: 'Correlate channels' }));
  fireEvent.change(screen.getByLabelText('X channel'), { target: { value: 'a0' } });
  fireEvent.change(screen.getByLabelText('Y channel'), { target: { value: '' } });
  fireEvent.click(screen.getByRole('button', { name: 'Correlate channels' }));
  expect(correlation).not.toHaveBeenCalled();
});
