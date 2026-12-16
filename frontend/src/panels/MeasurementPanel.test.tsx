// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { api } from '../api/client';
import { MeasurementPanel } from './MeasurementPanel';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { session } from '../test/session';
import type { ChannelInfo } from '../api/types';

const ch = (id: string, type: ChannelInfo['type']): ChannelInfo => ({ id, name: id, type, enabled: true,
  units: '', volts_per_div: 1, offset: 0, probe_attenuation: 1, cal_gain: 1,
  cal_offset: 0, threshold: 0, coupling: '', members: [], display_base: 'hex' });
const types = [
  { id: 'dig_frequency', name: 'Frequency', category: 'digital' },
  { id: 'dig_setup_hold', name: 'Setup/hold', category: 'digital' },
  { id: 'dig_channel_skew', name: 'Skew', category: 'digital' },
  { id: 'analog_mean', name: 'Mean', category: 'analog' },
  { id: 'protocol_count', name: 'Protocol count', category: 'protocol' },
] as never[];

beforeEach(async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true }); useApp.setState(useApp.getInitialState(), true);
  await waveformView.load('', 100, 1000, null); waveformView.selectionStart = waveformView.selectionEnd = null;
});
afterEach(() => { cleanup(); vi.clearAllTimers(); vi.useRealTimers(); vi.unstubAllGlobals(); });

it('requires an open session', () => {
  render(<MeasurementPanel />);
  expect(screen.getByText('No session open.')).toBeTruthy();
});

it('renders all result formats and deletes and recomputes through the API', async () => {
  const current = session('s', { channels: [ch('d0', 'digital')], measurements: [
    { id: 'error', type: 'missing', channels: [], scope: 'capture', settings: {}, error: 'bad input' },
    { id: 'none', type: 'missing', channels: [], scope: 'capture', settings: {}, result: null },
    { id: 'note', type: 'missing', channels: [], scope: 'capture', settings: {}, result: { value: null, note: 'quiet' } },
    { id: 'na', type: 'missing', channels: [], scope: 'capture', settings: {}, result: { value: undefined } },
    { id: 'text', type: 'missing', channels: [], scope: 'capture', settings: {}, result: { value: 'locked' } },
    { id: 'seconds', type: 'missing', channels: [], scope: 'capture', settings: {}, result: { value: 0.002, unit: 's' } },
    { id: 'mhz', type: 'dig_frequency', channels: ['d0'], scope: 'capture', settings: {}, result: { value: 2e6, unit: 'Hz' } },
    { id: 'khz', type: 'missing', channels: [], scope: 'capture', settings: {}, result: { value: 2000, unit: 'Hz' } },
    { id: 'hz', type: 'missing', channels: [], scope: 'capture', settings: {}, result: { value: 2, unit: 'Hz' } },
    { id: 'large', type: 'missing', channels: [], scope: 'capture', settings: {}, result: { value: 1234, unit: 'V' } },
    { id: 'small', type: 'missing', channels: [], scope: 'capture', settings: {}, result: { value: 1.23456, unit: '' } },
  ] as never[] });
  const fetcher = vi.fn(async (input: RequestInfo | URL) => String(input).includes('/api/sessions/s')
    && !String(input).includes('/measurements') ? Response.json(current) : Response.json({ measurements: current.measurements }));
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ activeSession: current, measurementTypes: types });
  render(<MeasurementPanel />);
  expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(1);
  for (const value of ['bad input', 'quiet', 'n/a', 'locked', '2.000 ms', '2.0000 MHz', '2.0000 kHz', '2.00 Hz', '1,234 V', '1.2346']) {
    expect(screen.getByText(value)).toBeTruthy();
  }
  waveformView.cursorA = 4; waveformView.cursorB = 8; waveformView.notify();
  waveformView.cursorA = null; waveformView.cursorB = null;
  fireEvent.click(screen.getByRole('button', { name: '↻ Recompute all' }));
  await waitFor(() => expect(fetcher.mock.calls.some(([url]) => String(url).endsWith('/measurements/results'))).toBe(true));
  waveformView.cursorA = 2; waveformView.cursorB = 9;
  fireEvent.click(screen.getByRole('button', { name: '↻ Recompute all' }));
  await waitFor(() => expect(fetcher.mock.calls.some(([url]) => String(url).endsWith('/measurements/results?cursor_a=2&cursor_b=9'))).toBe(true));
  fireEvent.click(screen.getAllByRole('button', { name: /^Remove / })[0]);
  await waitFor(() => expect(fetcher.mock.calls.some(([url]) => String(url).endsWith('/measurements/error'))).toBe(true));
});

it('adds digital pairs, analogue, protocol and selected-region measurements with exact contracts', async () => {
  const current = session('s', { channels: [ch('d0', 'digital'), ch('d1', 'derived'), ch('a0', 'analog'), ch('bus', 'bus')] });
  const requests: unknown[] = [];
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).endsWith('/measurements') && init?.method === 'POST') requests.push(JSON.parse(String(init.body)));
    return String(input) === '/api/sessions/s' ? Response.json(current) : Response.json({});
  }));
  useApp.setState({ activeSession: current, measurementTypes: types });
  waveformView.selectionStart = 8.8; waveformView.selectionEnd = 2.2;
  const { rerender } = render(<MeasurementPanel />);
  const selects = screen.getAllByRole('combobox');
  fireEvent.change(selects[0], { target: { value: 'dig_setup_hold' } });
  fireEvent.change(screen.getAllByRole('combobox')[1], { target: { value: 'd1' } });
  fireEvent.change(screen.getAllByRole('combobox')[2], { target: { value: 'd0' } });
  fireEvent.change(screen.getAllByRole('combobox')[3], { target: { value: 'region' } });
  fireEvent.click(screen.getByRole('button', { name: 'Add measurement' }));
  await waitFor(() => expect(requests).toHaveLength(1));
  expect(requests[0]).toEqual({ type: 'dig_setup_hold', channels: ['d1', 'd0'], scope: 'region', region: [2, 9] });
  fireEvent.change(screen.getAllByRole('combobox')[0], { target: { value: 'analog_mean' } });
  expect(screen.getByText('a0 (a0)')).toBeTruthy();
  fireEvent.change(screen.getAllByRole('combobox')[0], { target: { value: 'protocol_count' } });
  expect(screen.queryByText('a0 (a0)')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Add measurement' }));
  await waitFor(() => expect(requests).toHaveLength(2));
  expect(requests[1]).toEqual({ type: 'protocol_count', channels: [], scope: 'region', region: [2, 9] });
  waveformView.selectionStart = waveformView.selectionEnd = null; rerender(<MeasurementPanel />);
  fireEvent.click(screen.getByRole('button', { name: 'Add measurement' }));
  await waitFor(() => expect(requests).toHaveLength(3));
  expect(requests[2]).toEqual({ type: 'protocol_count', channels: [], scope: 'region' });
});

it('reports add failures and debounces cursor-scoped recomputation', async () => {
  const current = session('s', { channels: [ch('d0', 'digital')], measurements: [
    { id: 'cursor', type: 'dig_frequency', channels: ['d0'], scope: 'cursors', settings: {} },
  ] as never[] });
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json({ detail: 'unsupported' }, { status: 422 }))
    .mockRejectedValueOnce(new Error('offline'));
  vi.stubGlobal('fetch', fetcher);
  const refreshActiveSession = vi.fn().mockResolvedValue(undefined);
  useApp.setState({ activeSession: current, measurementTypes: types, refreshActiveSession });
  render(<MeasurementPanel />);
  fireEvent.click(screen.getByRole('button', { name: 'Add measurement' }));
  await waitFor(() => expect(useApp.getState().toasts.some((toast) => toast.message === 'unsupported')).toBe(true));
  waveformView.cursorA = null; waveformView.cursorB = 2; waveformView.notify();
  waveformView.cursorA = 1; waveformView.notify(); waveformView.notify();
  waveformView.cursorA = 2; waveformView.notify();
  await vi.advanceTimersByTimeAsync(399);
  expect(fetcher).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(1);
  expect(fetcher).toHaveBeenCalledTimes(2);
  fetcher.mockResolvedValueOnce(Response.json({ measurements: [] }));
  waveformView.cursorA = 3; waveformView.notify();
  await vi.advanceTimersByTimeAsync(400);
  expect(refreshActiveSession).toHaveBeenCalledOnce();
});

it('shows an empty state, then rows with scope labels, a compact error and a named remove button', async () => {
  const current = session('s', { channels: [ch('d0', 'digital')], measurements: [] });
  useApp.setState({ activeSession: current, measurementTypes: types });
  const { unmount } = render(<MeasurementPanel />);
  expect(screen.getByText('No measurements yet. Add one above.')).toBeTruthy();
  expect(screen.getByText('0 measurements')).toBeTruthy();
  const add = screen.getByRole('button', { name: 'Add measurement' });
  const list = screen.getByText('0 measurements');
  expect(add.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  unmount();

  const withRows = session('s', { channels: [ch('d0', 'digital')], measurements: [
    { id: 'f', type: 'dig_frequency', channels: ['d0'], scope: 'capture', settings: {}, result: { value: 115200, unit: 'Hz' } },
    { id: 'c', type: 'dig_frequency', channels: ['d0'], scope: 'cursors', settings: {}, result: { value: 2, unit: 'Hz' } },
    { id: 'r', type: 'dig_setup_hold', channels: ['d0', 'd1'], scope: 'region', settings: {}, error: 'no edges' },
    { id: 'o', type: 'dig_channel_skew', channels: ['d0'], scope: 'weird', settings: {}, result: { value: 1, unit: 'V' } },
  ] as never[] });
  useApp.setState({ activeSession: withRows });
  const remove = vi.spyOn(api, 'deleteMeasurement').mockResolvedValue(undefined as never);
  useApp.setState({ refreshActiveSession: vi.fn().mockResolvedValue(undefined) });
  render(<MeasurementPanel />);
  expect(screen.getByText('4 measurements')).toBeTruthy();
  expect(screen.getByText('d0 · Whole capture')).toBeTruthy();
  expect(screen.getByText('d0 · Between cursors')).toBeTruthy();
  expect(screen.getByText('d0, d1 · Selected region')).toBeTruthy();
  expect(screen.getByText('d0 · weird')).toBeTruthy();
  const value = screen.getByText('115.2000 kHz');
  expect(value.className).toContain('measure-value');
  expect(screen.getByText('no edges').closest('.finding')!.className).toContain('error');
  expect(screen.getAllByRole('button', { name: 'Remove Frequency on d0' })).toHaveLength(2);
  fireEvent.click(screen.getAllByRole('button', { name: 'Remove Frequency on d0' })[0]);
  await waitFor(() => expect(remove).toHaveBeenCalledWith('s', 'f'));
  expect(screen.getByRole('button', { name: 'Remove Setup/hold on d0, d1' })).toBeTruthy();
});

it('picks a channel that suits the type, and says so when the capture has none', () => {
  const add = vi.spyOn(api, 'addMeasurement').mockResolvedValue({} as never);
  useApp.setState({ activeSession: session('s', { channels: [ch('a0', 'analog')] }), measurementTypes: types });
  render(<MeasurementPanel />);
  // Frequency needs a digital channel; this capture has only an analog one.
  expect(screen.getByText('This capture has no digital channel for this measurement.')).toBeTruthy();
  expect((screen.getByRole('button', { name: 'Add measurement' }) as HTMLButtonElement).disabled).toBe(true);
  // An analog type uses the analog channel instead of the remembered d0.
  fireEvent.change(screen.getByLabelText('Type'), { target: { value: 'analog_mean' } });
  expect((screen.getByLabelText('Channel') as HTMLSelectElement).value).toBe('a0');
  fireEvent.click(screen.getByRole('button', { name: 'Add measurement' }));
  expect(add).toHaveBeenCalledWith('s', expect.objectContaining({ channels: ['a0'] }));
  cleanup();
  useApp.setState({ activeSession: session('s', { channels: [ch('d0', 'digital')] }), measurementTypes: types });
  render(<MeasurementPanel />);
  fireEvent.change(screen.getByLabelText('Type'), { target: { value: 'analog_mean' } });
  expect(screen.getByText('This capture has no analog channel for this measurement.')).toBeTruthy();
});
