// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { EyePanel } from './EyePanel';
import { useApp } from '../state/appStore';
import { useAnalysisViews } from '../state/analysisViews';
import { session } from '../test/session';
import type { ChannelInfo } from '../api/types';

const digital = (id: string, type: ChannelInfo['type'] = 'digital'): ChannelInfo => ({ id, name: id,
  type, enabled: true, units: '', volts_per_div: 1, offset: 0, probe_attenuation: 1,
  cal_gain: 1, cal_offset: 0, threshold: 0.5, coupling: '', members: [], display_base: 'hex' });

beforeEach(() => {
  localStorage.clear(); useApp.setState(useApp.getInitialState(), true); useAnalysisViews.getState().clear();
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it.each([
  [null, 'No session open.'],
  [session('bus', { channels: [digital('bus', 'bus')] }), 'No digital or analog channels in this capture.'],
] as const)('renders the unavailable state', (activeSession, text) => {
  useApp.setState({ activeSession });
  render(<EyePanel />);
  expect(screen.getByText(text)).toBeTruthy();
});

it('requests the selected line and opens the eye as a main-view tab', async () => {
  const fetcher = vi.fn(async () => Response.json({ grid: [[0, 2], [1, 0]], traces: 1234, unit_samples: 8.5 }));
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ activeSession: session('s', { channels: [digital('d0'), digital('f0', 'derived'), digital('bus', 'bus')] }) });
  render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'd0'));
  fireEvent.change(screen.getByLabelText('Channel'), { target: { value: 'f0' } });
  fireEvent.change(screen.getByLabelText('Bit/clock rate (baud)'), { target: { value: '0' } });
  expect(screen.getByLabelText('Bit/clock rate (baud)')).toHaveProperty('value', '1');
  fireEvent.click(screen.getByRole('button', { name: 'Compute eye diagram' }));
  expect(await screen.findByText('1,234 folded traces · 8.50 samples/UI')).toBeTruthy();
  expect(fetcher).toHaveBeenCalledWith('/api/sessions/s/eye?channel=f0&baud=1', expect.anything());
  // The chart opens as a tab in the main view; the panel holds no canvas.
  expect(document.querySelector('canvas')).toBeNull();
  const { views, active } = useAnalysisViews.getState();
  expect(active).toBe('eye:f0');
  expect(views).toEqual([{ id: 'eye:f0', kind: 'eye', title: 'Eye: f0', sessionId: 's',
    sampleRate: 1000, range: null, request: { kind: 'eye', channel: 'f0', baud: 1, options: {} },
    data: { grid: [[0, 2], [1, 0]], traces: 1234, unit_samples: 8.5 },
    summary: ['1,234 folded traces · 8.50 samples/UI', 'hits 1,234–2,468'] }]);
});

it('shows busy state, reports analysis errors, and safely accepts an empty grid', async () => {
  let fail!: (error: Error) => void;
  const fetcher = vi.fn()
    .mockImplementationOnce(() => new Promise<Response>((_resolve, reject) => { fail = reject; }))
    .mockResolvedValueOnce(Response.json({ grid: [], traces: 0, unit_samples: 0 }));
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ activeSession: session('s', { channels: [digital('d0')] }) });
  render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'd0'));
  fireEvent.click(screen.getByRole('button', { name: 'Compute eye diagram' }));
  expect(screen.getByRole('button', { name: 'Computing…' }).hasAttribute('disabled')).toBe(true);
  fail(new Error('insufficient transitions'));
  await waitFor(() => expect(useApp.getState().toasts.some((toast) => toast.message === 'insufficient transitions')).toBe(true));
  expect(useAnalysisViews.getState().views).toEqual([]);
  fireEvent.click(screen.getByRole('button', { name: 'Compute eye diagram' }));
  expect(await screen.findByText('0 folded traces · 0.00 samples/UI')).toBeTruthy();
  expect((useAnalysisViews.getState().views[0].data as { grid: number[][] }).grid).toEqual([]);
});

it('does not show an old analysis result after the user changes sessions', async () => {
  let finish!: (response: Response) => void;
  vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>((resolve) => { finish = resolve; })));
  useApp.setState({ activeSession: session('old', { channels: [digital('d0')] }) });
  const { rerender } = render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'd0'));
  fireEvent.click(screen.getByRole('button', { name: 'Compute eye diagram' }));
  useApp.setState({ activeSession: session('new', { channels: [digital('d1')] }) });
  rerender(<EyePanel />);
  finish(Response.json({ grid: [[1]], traces: 999, unit_samples: 4 }));
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(screen.queryByText(/999 folded traces/)).toBeNull();
});

it('ignores compute without a selected channel and suppresses stale errors', async () => {
  let fail!: (error: Error) => void;
  const fetcher = vi.fn(() => new Promise<Response>((_resolve, reject) => { fail = reject; }));
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ activeSession: session('old', { channels: [digital('d0')] }) });
  const { rerender } = render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'd0'));
  fireEvent.change(screen.getByLabelText('Channel'), { target: { value: '' } });
  fireEvent.click(screen.getByRole('button', { name: 'Compute eye diagram' }));
  expect(fetcher).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('Channel'), { target: { value: 'd0' } });
  fireEvent.click(screen.getByRole('button', { name: 'Compute eye diagram' }));
  await waitFor(() => expect(fetcher).toHaveBeenCalledOnce());
  useApp.setState({ activeSession: session('new', { channels: [digital('d1')] }) }); rerender(<EyePanel />);
  fail(new Error('old failure'));
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(useApp.getState().toasts.some((toast) => toast.message === 'old failure')).toBe(false);
});

it('offers common rates and pre-fills baud and rx channel from a UART decoder', async () => {
  const uart = (id: string, baud: unknown, rx?: string) => ({ id, decoder_id: 'uart', name: id, enabled: true,
    channels: (rx ? { rx } : {}) as Record<string, string>, settings: { baud }, status: 'done' as const, event_count: 1, warning_count: 0 });
  useApp.setState({ activeSession: session('u', { channels: [digital('d0'), digital('d1')],
    decoders: [{ ...uart('bad', 'x'), decoder_id: 'uart' }, uart('good', 9600, 'd1')] }) });
  render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'd1'));
  expect(screen.getByLabelText('Bit/clock rate (baud)')).toHaveProperty('value', '9600');
  expect(document.querySelectorAll('#eye-common-rates option')).toHaveLength(9);
  expect(screen.queryByRole('button', { name: /Use UART decoder rate/ })).toBeNull();
  fireEvent.change(screen.getByLabelText('Bit/clock rate (baud)'), { target: { value: '115200' } });
  fireEvent.click(screen.getByRole('button', { name: 'Use UART decoder rate (9600)' }));
  expect(screen.getByLabelText('Bit/clock rate (baud)')).toHaveProperty('value', '9600');
});

it('falls back to the first channel when the UART rx line is not a digital channel', async () => {
  useApp.setState({ activeSession: session('u2', { channels: [digital('d0')],
    decoders: [{ id: 'x', decoder_id: 'uart', name: 'x', enabled: true, channels: { rx: 'nope' },
      settings: { baud: 19200 }, status: 'done', event_count: 0, warning_count: 0 }] }) });
  render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'd0'));
  expect(screen.getByLabelText('Bit/clock rate (baud)')).toHaveProperty('value', '19200');
});

it('re-opens the eye in the main view after its tab was closed', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({ grid: [[1]], traces: 1, unit_samples: 2 })));
  useApp.setState({ activeSession: session('r', { channels: [digital('d0')] }) });
  render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'd0'));
  expect(screen.queryByRole('button', { name: 'Show eye diagram in main view' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Compute eye diagram' }));
  const show = await screen.findByRole('button', { name: 'Show eye diagram in main view' });
  act(() => useAnalysisViews.getState().close('eye:d0'));
  expect(useAnalysisViews.getState().views).toEqual([]);
  fireEvent.click(show);
  expect(useAnalysisViews.getState().active).toBe('eye:d0');
  // changing the session drops the button along with the result
  useApp.setState({ activeSession: session('r2', { channels: [digital('d0')] }) });
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Show eye diagram in main view' })).toBeNull());
});

const rs485 = (settings: Record<string, unknown>, channels: Record<string, string>) => ({ id: 'r', decoder_id: 'rs485', name: 'r',
  enabled: true, channels, settings, status: 'done' as const, event_count: 0, warning_count: 0 });
const analogEye = (extra: Record<string, unknown> = {}) => ({ grid: [[0, 2], [1, 0]], traces: 500, unit_samples: 51.6,
  kind: 'analog', subtract: 'a1', v_min: -3.5, v_max: 3.5, threshold: 0.5, eye_height_v: 2.345, eye_width_ui: 0.81, ...extra });

it('lists analog channels in their own group and passes subtract and threshold', async () => {
  const fetcher = vi.fn(async () => Response.json(analogEye()));
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ activeSession: session('m', { channels: [digital('d0'), digital('a0', 'analog'), digital('a1', 'analog')] }) });
  render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'd0'));
  expect(Array.from(document.querySelectorAll('optgroup')).map((g) => g.label)).toEqual(['Digital', 'Analog']);
  expect(screen.queryByLabelText('Subtract (differential)')).toBeNull();
  expect(screen.queryByLabelText('Threshold (V)')).toBeNull();
  fireEvent.change(screen.getByLabelText('Channel'), { target: { value: 'a0' } });
  const options = Array.from(screen.getByLabelText('Subtract (differential)').querySelectorAll('option')).map((o) => o.textContent);
  expect(options).toEqual(['None', 'a1 (a1)']);
  fireEvent.change(screen.getByLabelText('Subtract (differential)'), { target: { value: 'a1' } });
  fireEvent.change(screen.getByLabelText('Threshold (V)'), { target: { value: '0.5' } });
  fireEvent.click(screen.getByRole('button', { name: 'Compute eye diagram' }));
  expect(await screen.findByText('Eye height: 2.35 V · Eye width: 0.81 UI')).toBeTruthy();
  expect(fetcher).toHaveBeenCalledWith('/api/sessions/m/eye?channel=a0&baud=115200&subtract=a1&threshold=0.5', expect.anything());
  expect(screen.getByText('500 folded traces · 51.60 samples/UI')).toBeTruthy();
  expect(useAnalysisViews.getState().views.map(({ id, title, summary }) => ({ id, title, summary }))).toEqual([{
    id: 'eye:a0-a1', title: 'Eye: a0 − a1',
    summary: ['500 folded traces · 51.60 samples/UI', 'hits 500–1,000', 'Eye height: 2.35 V · Eye width: 0.81 UI'] }]);
});

it('does not send subtract or threshold for a digital channel and ignores a blank threshold', async () => {
  const fetcher = vi.fn(async () => Response.json({ grid: [[1]], traces: 1, unit_samples: 2, kind: 'digital' }));
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ activeSession: session('m2', { channels: [digital('d0'), digital('a0', 'analog')] }) });
  render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'd0'));
  fireEvent.change(screen.getByLabelText('Channel'), { target: { value: 'a0' } });
  fireEvent.change(screen.getByLabelText('Threshold (V)'), { target: { value: '  ' } });
  fireEvent.click(screen.getByRole('button', { name: 'Compute eye diagram' }));
  await waitFor(() => expect(fetcher).toHaveBeenLastCalledWith('/api/sessions/m2/eye?channel=a0&baud=115200', expect.anything()));
  fireEvent.change(screen.getByLabelText('Channel'), { target: { value: 'd0' } });
  fireEvent.click(screen.getByRole('button', { name: 'Compute eye diagram' }));
  await waitFor(() => expect(fetcher).toHaveBeenLastCalledWith('/api/sessions/m2/eye?channel=d0&baud=115200', expect.anything()));
  expect(screen.queryByText(/Eye height/)).toBeNull();
});

it('shows closed-eye metrics and skips analog labels when the range is absent', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json(analogEye({ eye_height_v: null, eye_width_ui: null, v_min: undefined, v_max: undefined }))));
  useApp.setState({ activeSession: session('c', { channels: [digital('a0', 'analog')] }) });
  render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'a0'));
  fireEvent.click(screen.getByRole('button', { name: 'Compute eye diagram' }));
  expect(await screen.findByText('Eye height: closed · Eye width: closed')).toBeTruthy();
});

it('pre-fills channel, subtract and baud from an RS-485 decoder and names it in the rate link', async () => {
  useApp.setState({ activeSession: session('r4', { channels: [digital('a3', 'analog'), digital('a4', 'analog')],
    decoders: [rs485({ baud: 9600 }, { a: 'a4', b: 'a3' })] }) });
  render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'a4'));
  expect(screen.getByLabelText('Subtract (differential)')).toHaveProperty('value', 'a3');
  expect(screen.getByLabelText('Bit/clock rate (baud)')).toHaveProperty('value', '9600');
  fireEvent.change(screen.getByLabelText('Bit/clock rate (baud)'), { target: { value: '19200' } });
  fireEvent.click(screen.getByRole('button', { name: 'Use RS-485 decoder rate (9600)' }));
  expect(screen.getByLabelText('Bit/clock rate (baud)')).toHaveProperty('value', '9600');
});

it('ignores an RS-485 decoder whose lanes are not analog channels or without a numeric baud', async () => {
  useApp.setState({ activeSession: session('r5', { channels: [digital('d0'), digital('a0', 'analog')],
    decoders: [rs485({ baud: 9600 }, { a: 'a0', b: 'd0' }), rs485({ baud: 'x' }, { a: 'a0', b: 'a0' })] }) });
  render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'd0'));
  expect(screen.getByLabelText('Bit/clock rate (baud)')).toHaveProperty('value', '115200');
});

const setField = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const compute = () => fireEvent.click(screen.getByRole('button', { name: 'Compute eye diagram' }));

it('passes adjusted eye settings in the request, clamped to the backend ranges', async () => {
  const fetcher = vi.fn(async () => Response.json(analogEye({ ui_width: 3, edge: 'rising', hysteresis_pct: 5, holdoff_ui: 1 })));
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ activeSession: session('es', { channels: [digital('a0', 'analog')] }) });
  render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'a0'));
  expect(screen.getByText('Eye settings').tagName).toBe('SUMMARY');
  setField('Window (UI)', '3'); setField('Horizontal bins', '999'); setField('Vertical bins', '1');
  setField('Max traces', '12.4'); setField('Hysteresis (%)', '5'); setField('Trigger edge', 'rising');
  setField('Holdoff (UI)', '9');
  compute();
  await waitFor(() => expect(fetcher).toHaveBeenCalledWith(
    '/api/sessions/es/eye?channel=a0&baud=115200&ui_width=3&bins_x=512&bins_y=8&max_traces=12&hysteresis_pct=5&edge=rising&holdoff_ui=3',
    expect.anything()));
  expect(await screen.findByText('Edge: rising · Hysteresis 5% · Holdoff 1 UI')).toBeTruthy();
  // blank or invalid numbers fall back to the defaults instead of sending NaN
  setField('Window (UI)', ''); setField('Horizontal bins', ''); setField('Vertical bins', 'abc');
  setField('Max traces', ''); setField('Hysteresis (%)', ''); setField('Holdoff (UI)', '');
  setField('Trigger edge', 'both');
  compute();
  await waitFor(() => expect(fetcher).toHaveBeenLastCalledWith('/api/sessions/es/eye?channel=a0&baud=115200', expect.anything()));
});

it('resets eye settings to defaults', async () => {
  vi.stubGlobal('fetch', vi.fn());
  useApp.setState({ activeSession: session('rs', { channels: [digital('a0', 'analog')] }) });
  render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'a0'));
  setField('Window (UI)', '3'); setField('Trigger edge', 'falling'); setField('Holdoff (UI)', '1.5');
  fireEvent.click(screen.getByRole('button', { name: 'Reset to defaults' }));
  expect(screen.getByLabelText('Window (UI)')).toHaveProperty('value', '2');
  expect(screen.getByLabelText('Trigger edge')).toHaveProperty('value', 'both');
  expect(screen.getByLabelText('Holdoff (UI)')).toHaveProperty('value', '0.5');
  expect(screen.getByLabelText('Hysteresis (%)')).toHaveProperty('value', '10');
  expect(screen.getByLabelText('Horizontal bins')).toHaveProperty('value', '160');
  expect(screen.getByLabelText('Vertical bins')).toHaveProperty('value', '64');
  expect(screen.getByLabelText('Max traces')).toHaveProperty('value', '10000');
});

it('hints to compute again once a setting changes after a result', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json(analogEye())));
  useApp.setState({ activeSession: session('hint', { channels: [digital('a0', 'analog')] }) });
  render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'a0'));
  expect(screen.queryByText('Settings changed — compute again')).toBeNull();
  compute();
  await screen.findByText('500 folded traces · 51.60 samples/UI');
  expect(screen.queryByText('Settings changed — compute again')).toBeNull();
  expect(screen.queryByText(/Hysteresis \d/)).toBeNull(); // mock response has no echoed settings
  setField('Max traces', '100');
  expect(screen.getByText('Settings changed — compute again')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Reset to defaults' }));
  expect(screen.queryByText('Settings changed — compute again')).toBeNull();
});

it('hides analog-only eye settings for digital channels', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({ grid: [[1]], traces: 1, unit_samples: 2, kind: 'digital' })));
  useApp.setState({ activeSession: session('dg', { channels: [digital('d0'), digital('a0', 'analog')] }) });
  render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'd0'));
  for (const label of ['Hysteresis (%)', 'Trigger edge', 'Holdoff (UI)']) expect(screen.queryByLabelText(label)).toBeNull();
  for (const label of ['Window (UI)', 'Horizontal bins', 'Vertical bins', 'Max traces']) expect(screen.getByLabelText(label)).toBeTruthy();
  fireEvent.change(screen.getByLabelText('Channel'), { target: { value: 'a0' } });
  expect(screen.getByLabelText('Trigger edge')).toBeTruthy();
});
