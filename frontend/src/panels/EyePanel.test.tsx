// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { EyePanel } from './EyePanel';
import { useApp } from '../state/appStore';
import { session } from '../test/session';
import type { ChannelInfo } from '../api/types';

const digital = (id: string, type: ChannelInfo['type'] = 'digital'): ChannelInfo => ({ id, name: id,
  type, enabled: true, units: '', volts_per_div: 1, offset: 0, probe_attenuation: 1,
  cal_gain: 1, cal_offset: 0, threshold: 0.5, coupling: '', members: [], display_base: 'hex' });
const draw = vi.fn();
const ctx = new Proxy({} as Record<string, unknown>, {
  get(object, property) { return object[property as string] ?? ((...args: unknown[]) => draw(String(property), ...args)); },
  set(object, property, value) { object[property as string] = value; return true; },
}) as unknown as CanvasRenderingContext2D;

beforeEach(() => {
  localStorage.clear(); useApp.setState(useApp.getInitialState(), true); draw.mockClear();
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(ctx);
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => 480 });
  Object.defineProperty(window, 'devicePixelRatio', { configurable: true, value: 2 });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); Reflect.deleteProperty(HTMLElement.prototype, 'clientWidth'); });

it.each([
  [null, 'No session open.'],
  [session('bus', { channels: [digital('bus', 'bus')] }), 'No digital or analog channels in this capture.'],
] as const)('renders the unavailable state', (activeSession, text) => {
  useApp.setState({ activeSession });
  render(<EyePanel />);
  expect(screen.getByText(text)).toBeTruthy();
});

it('requests the selected line and draws a normalized eye-density grid', async () => {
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
  // The canvas is drawn in an effect after the result text renders.
  const canvas = screen.getByLabelText('Eye diagram') as HTMLCanvasElement;
  await waitFor(() => expect(draw.mock.calls).toContainEqual(['moveTo', 240, 0]));
  expect([canvas.width, canvas.height, canvas.style.width]).toEqual([960, 560, '']);
  expect(draw.mock.calls.filter(([method]) => method === 'fillRect')).toHaveLength(4);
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
  const canvas = screen.getByLabelText('Eye diagram');
  Object.defineProperty(canvas, 'parentElement', { configurable: true, value: null });
  Object.defineProperty(window, 'devicePixelRatio', { configurable: true, value: 0 });
  fireEvent.click(screen.getByRole('button', { name: 'Compute eye diagram' }));
  expect(await screen.findByText('0 folded traces · 0.00 samples/UI')).toBeTruthy();
  await waitFor(() => expect((canvas as HTMLCanvasElement).width).toBe(480));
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

it('redraws at the canvas content width when the panel is resized', async () => {
  let resize!: ResizeObserverCallback;
  vi.stubGlobal('ResizeObserver', class {
    constructor(callback: ResizeObserverCallback) { resize = callback; }
    observe() {}
    disconnect() {}
  });
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({ grid: [[1]], traces: 1, unit_samples: 2 })));
  useApp.setState({ activeSession: session('r', { channels: [digital('d0')] }) });
  render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'd0'));
  fireEvent.click(screen.getByRole('button', { name: 'Compute eye diagram' }));
  const canvas = await screen.findByLabelText('Eye diagram') as HTMLCanvasElement;
  await waitFor(() => expect(canvas.width).toBe(960));
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => 300 });
  act(() => resize([], {} as ResizeObserver));
  expect(canvas.width).toBe(600);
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
  // y axis labels and the dashed threshold line are drawn
  await waitFor(() => expect(draw.mock.calls).toContainEqual(['fillText', '3.50 V', 4, 12]));
  expect(draw.mock.calls).toContainEqual(['fillText', '-3.50 V', 4, 260]);
  expect(draw.mock.calls).toContainEqual(['moveTo', 0, 140 - 20]);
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
  await waitFor(() => expect(draw.mock.calls.some(([method]) => method === 'fillRect')).toBe(true));
  expect(draw.mock.calls.some(([method, text]) => method === 'fillText' && String(text).endsWith(' V'))).toBe(false);
});

it('draws analog labels without a threshold line when the backend omits it', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json(analogEye({ threshold: undefined, v_min: 1, v_max: 1 }))));
  useApp.setState({ activeSession: session('t', { channels: [digital('a0', 'analog')] }) });
  render(<EyePanel />);
  await waitFor(() => expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'a0'));
  fireEvent.click(screen.getByRole('button', { name: 'Compute eye diagram' }));
  await waitFor(() => expect(draw.mock.calls).toContainEqual(['fillText', '1.00 V', 4, 12]));
  expect(draw.mock.calls).not.toContainEqual(['moveTo', 0, expect.anything()]);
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
