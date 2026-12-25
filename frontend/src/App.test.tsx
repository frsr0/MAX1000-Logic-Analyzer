// @vitest-environment jsdom
import { act, cleanup, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const socketHarness = vi.hoisted(() => {
  type Handler = (message: any) => any;
  const instances: Array<{
    url: string;
    handler?: Handler;
    binaryHandler?: (buffer: ArrayBuffer) => any;
    onStateChange?: (connected: boolean) => void;
    unsubscribe: ReturnType<typeof vi.fn>;
    unsubscribeBinary: ReturnType<typeof vi.fn>;
    close: ReturnType<typeof vi.fn>;
  }> = [];
  class Socket {
    url: string;
    handler?: Handler;
    binaryHandler?: (buffer: ArrayBuffer) => any;
    onStateChange?: (connected: boolean) => void;
    unsubscribe = vi.fn();
    unsubscribeBinary = vi.fn();
    close = vi.fn();
    constructor(url: string) { this.url = url; instances.push(this); }
    subscribe(handler: Handler) { this.handler = handler; return this.unsubscribe; }
    subscribeBinary(handler: (buffer: ArrayBuffer) => any) {
      this.binaryHandler = handler;
      return this.unsubscribeBinary;
    }
  }
  return { instances, Socket };
});

vi.mock('./api/websocket', () => ({ ReconnectingSocket: socketHarness.Socket }));
vi.mock('./layout/AppShell', () => ({ AppShell: () => <div>shell</div> }));

import App, { LIVE_REFRESH_MS } from './App';
import { api } from './api/client';
import { useApp } from './state/appStore';
import { waveformView } from './state/waveformStore';
import { session } from './test/session';

const socket = (url: string) => socketHarness.instances.find((item) => item.url === url)!;
const message = async (url: string, type: string, data: any = {}) => {
  await act(async () => { await socket(url).handler?.({ type, data }); });
};

beforeEach(() => {
  socketHarness.instances.length = 0;
  useApp.setState(useApp.getInitialState(), true);
  document.documentElement.removeAttribute('data-theme');
  document.title = '';
});

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it('initializes sockets, catalogs, status messages, logs, and cleans up', async () => {
  const refreshStatus = vi.fn();
  const refreshSessions = vi.fn();
  const refreshCapabilities = vi.fn();
  const loadCatalogs = vi.fn();
  const setWsConnected = vi.fn();
  const pushLog = vi.fn();
  useApp.setState({ refreshStatus, refreshSessions, refreshCapabilities, loadCatalogs,
    setWsConnected, pushLog, viewerSettings: { ...useApp.getState().viewerSettings, theme: 'light' } });

  const view = render(<App />);
  expect(view.getByText('shell')).toBeTruthy();
  expect(refreshStatus).toHaveBeenCalledTimes(1);
  expect(refreshSessions).toHaveBeenCalledTimes(1);
  expect(refreshCapabilities).toHaveBeenCalledTimes(1);
  expect(loadCatalogs).toHaveBeenCalledTimes(1);
  expect(document.documentElement.dataset.theme).toBe('light');
  expect(document.title).toBe('MAX1000 Logic Analyzer');
  expect(socketHarness.instances.map((item) => item.url)).toEqual(['/ws/status', '/ws/capture', '/ws/logs']);

  act(() => socket('/ws/status').onStateChange?.(true));
  act(() => socket('/ws/status').onStateChange?.(false));
  expect(setWsConnected).toHaveBeenNthCalledWith(1, true);
  expect(setWsConnected).toHaveBeenNthCalledWith(2, false);
  expect(refreshStatus).toHaveBeenCalledTimes(2);
  expect(refreshSessions).toHaveBeenCalledTimes(2);

  const snapshot = { capture_state: 'idle', session_count: 7 };
  await message('/ws/status', 'status_snapshot', snapshot);
  expect(useApp.getState().status).toBe(snapshot);
  await message('/ws/status', 'device_connected');
  await message('/ws/status', 'device_disconnected');
  expect(refreshCapabilities).toHaveBeenCalledTimes(3);
  await message('/ws/status', 'session_created');
  expect(refreshSessions).toHaveBeenCalledTimes(3);
  expect(refreshStatus).toHaveBeenCalledTimes(5);
  await message('/ws/status', 'ignored');
  const claim = vi.spyOn(api, 'uiClaim').mockResolvedValue({ yours: false });
  await message('/ws/status', 'ui_command', { id: 'u1', action: 'list' });
  expect(claim).toHaveBeenCalledWith('u1');
  claim.mockRestore();

  const log = { level: 'info', message: 'ready', timestamp: 1 };
  await message('/ws/logs', 'log', log);
  await message('/ws/logs', 'ignored');
  expect(pushLog).toHaveBeenCalledOnce();
  expect(pushLog).toHaveBeenCalledWith(log);

  view.unmount();
  for (const item of socketHarness.instances) {
    expect(item.unsubscribe).toHaveBeenCalledOnce();
    expect(item.close).toHaveBeenCalledOnce();
  }
});

it('re-applies the theme when the system scheme flips, only while following it', () => {
  let flip: (() => void) | undefined;
  const removeEventListener = vi.fn();
  vi.stubGlobal('matchMedia', () => ({ matches: false,
    addEventListener: (_: string, fn: () => void) => { flip = fn; }, removeEventListener }));
  useApp.setState({ viewerSettings: { ...useApp.getState().viewerSettings, theme: 'amber' } });
  const view = render(<App />);
  expect(document.documentElement.dataset.theme).toBe('amber');
  flip!();
  expect(document.documentElement.dataset.theme).toBe('amber');
  useApp.setState({ viewerSettings: { ...useApp.getState().viewerSettings, followSystem: true } });
  flip!();
  expect(document.documentElement.dataset.theme).toBe('light');
  view.unmount();
  expect(removeEventListener).toHaveBeenCalledWith('change', flip);
  vi.unstubAllGlobals();
});

it('opens an accelerometer session announced by the status stream', async () => {
  const openSession = vi.fn();
  useApp.setState({ openSession, refreshStatus: vi.fn(), refreshSessions: vi.fn(),
    refreshCapabilities: vi.fn(), loadCatalogs: vi.fn() });
  render(<App />);
  await message('/ws/status', 'session_created', {
    id: 'accelerometer-live', tags: ['mil', 'accelerometer'],
  });
  expect(openSession).toHaveBeenCalledWith('accelerometer-live');
});

it('rereads the status when a run starts or ends', async () => {
  const refreshStatus = vi.fn().mockResolvedValue({ device_connected: true } as never);
  useApp.setState({ refreshStatus });
  render(<App />);
  await act(async () => {});
  refreshStatus.mockClear();
  await message('/ws/status', 'run_changed');
  expect(refreshStatus).toHaveBeenCalled();
});

it('switches page when an MCP agent publishes ui_show_page', async () => {
  useApp.setState({ refreshStatus: vi.fn(), refreshSessions: vi.fn(),
    refreshCapabilities: vi.fn(), loadCatalogs: vi.fn() });
  render(<App />);
  expect(useApp.getState().page).not.toBe('mil');
  await message('/ws/status', 'ui_show_page', { page: 'mil' });
  expect(useApp.getState().page).toBe('mil');
});

it('shows what an MCP agent is doing, where, and the capture it made', async () => {
  const openSession = vi.fn();
  useApp.setState({ refreshStatus: vi.fn(), refreshSessions: vi.fn(), refreshCapabilities: vi.fn(),
    loadCatalogs: vi.fn(), milApp: null, page: 'capture', agent: null, openSession });
  render(<App />);
  const act1 = { id: 1, tool: 'rs485_scope', label: 'Scoping the RS-485 bus', page: 'mil', app: 'rs485' };
  await message('/ws/status', 'agent_activity', { ...act1, state: 'running' });
  expect(useApp.getState().page).toBe('mil');
  expect(useApp.getState().milApp).toBe('rs485');
  expect(useApp.getState().agent?.state).toBe('running');
  await message('/ws/status', 'agent_activity', { ...act1, state: 'done', capture_id: 'cap1' });
  expect(useApp.getState().agentCapture).toBe('cap1');
  // Quiet actions name no page; a finished one does not move the user again.
  await message('/ws/status', 'agent_activity', { id: 2, tool: 'connect_analyser', label: 'Connecting', page: null, app: null, state: 'running' });
  expect(useApp.getState().page).toBe('mil');
  await message('/ws/status', 'agent_activity', { id: 3, tool: 'capture', label: 'Capturing', page: 'capture', app: null, state: 'done', session_id: 's7' });
  expect(openSession).toHaveBeenCalledWith('s7');
  // A capture it opened is shown.
  expect(useApp.getState().page).toBe('capture');
  // The capture tool returns first; the session it saves is opened when it comes.
  await message('/ws/status', 'agent_activity', { id: 5, tool: 'capture', label: 'Capturing', page: 'capture', app: null, state: 'done' });
  useApp.setState({ page: 'mil', refreshSessions: vi.fn(), refreshStatus: vi.fn() });
  await message('/ws/status', 'session_created', { id: 's8', tags: [] });
  expect(openSession).toHaveBeenCalledWith('s8');
  expect(useApp.getState().page).toBe('capture');
  await message('/ws/status', 'agent_activity', { id: 4, tool: 'x', label: 'x', page: 'generator', app: 'nope', state: 'running' });
  expect(useApp.getState().milApp).toBe('rs485');
});

it('opens a Hardware lab app when ui_show_page names one', async () => {
  useApp.setState({ refreshStatus: vi.fn(), refreshSessions: vi.fn(),
    refreshCapabilities: vi.fn(), loadCatalogs: vi.fn(), milApp: null });
  render(<App />);
  await message('/ws/status', 'ui_show_page', { page: 'mil', app: 'max6675' });
  expect(useApp.getState().page).toBe('mil');
  expect(useApp.getState().milApp).toBe('max6675');
  // An unknown or non-string app leaves the open app alone; another page ignores app.
  await message('/ws/status', 'ui_show_page', { page: 'mil', app: 'nope' });
  await message('/ws/status', 'ui_show_page', { page: 'mil', app: 7 });
  expect(useApp.getState().milApp).toBe('max6675');
  await message('/ws/status', 'ui_show_page', { page: 'capture', app: 'emulator' });
  expect(useApp.getState().page).toBe('capture');
  expect(useApp.getState().milApp).toBe('max6675');
});

it('ignores ui_show_page with an unknown, non-string or missing page', async () => {
  useApp.setState({ refreshStatus: vi.fn(), refreshSessions: vi.fn(),
    refreshCapabilities: vi.fn(), loadCatalogs: vi.fn(), page: 'sessions' });
  render(<App />);
  await message('/ws/status', 'ui_show_page', { page: 'nope' });
  await message('/ws/status', 'ui_show_page', { page: 42 });
  await message('/ws/status', 'ui_show_page', {});
  await message('/ws/status', 'ui_show_page', undefined);
  await act(async () => { await socket('/ws/status').handler?.({ type: 'ui_show_page' }); });
  expect(useApp.getState().page).toBe('sessions');
});

it('automatically connects the real hardware scope without selecting the mock', async () => {
  const refreshStatus = vi.fn()
    .mockResolvedValueOnce({ device_connected: false } as never)
    .mockResolvedValue({ device_connected: true } as never);
  const refreshCapabilities = vi.fn();
  const toast = vi.fn();
  useApp.setState({ refreshStatus, refreshCapabilities, refreshSessions: vi.fn(),
    loadCatalogs: vi.fn(), toast, controlMode: true });
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url === '/api/devices') return Response.json({ devices: [
      { id: 'mock', available: true, mock: true },
      { id: 'hardware', available: true, mock: false },
    ] });
    if (url === '/api/connect') return Response.json({ connected: true });
    return Response.json({});
  });
  vi.stubGlobal('fetch', fetcher);

  render(<App />);
  await waitFor(() => expect(fetcher).toHaveBeenCalledWith('/api/connect', expect.objectContaining({
    body: JSON.stringify({ device_id: 'hardware' }),
  })));
  expect(toast).toHaveBeenCalledWith('success', 'Connected to the available MAX1000 hardware scope');
  expect(refreshCapabilities).toHaveBeenCalledTimes(2);
});

it('leaves the app disconnected when no real hardware is available', async () => {
  const refreshStatus = vi.fn().mockResolvedValue({ device_connected: false } as never);
  const fetcher = vi.fn(async (input: RequestInfo | URL) => String(input) === '/api/devices'
    ? Response.json({ devices: [{ id: 'mock', available: true, mock: true },
      { id: 'hardware', available: false, mock: false }] })
    : Response.json({}));
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ refreshStatus, refreshSessions: vi.fn(), refreshCapabilities: vi.fn(),
    loadCatalogs: vi.fn(), controlMode: true });

  render(<App />);
  await waitFor(() => expect(fetcher).toHaveBeenCalledWith('/api/devices', expect.anything()));
  expect(fetcher.mock.calls.some(([url]) => String(url) === '/api/connect')).toBe(false);
});

it('asks to pair this browser once the backend refuses its token', async () => {
  useApp.setState({ refreshStatus: vi.fn().mockResolvedValue(null as never),
    refreshSessions: vi.fn(), refreshCapabilities: vi.fn(), loadCatalogs: vi.fn() });
  const view = render(<App />);
  expect(view.queryByRole('dialog', { name: 'Pair this browser' })).toBeNull();
  act(() => { window.dispatchEvent(new Event('msa:unpaired')); });
  expect(view.getByRole('dialog', { name: 'Pair this browser' })).toBeTruthy();
});

it('handles every capture event including progress with and without status', async () => {
  const refreshStatus = vi.fn();
  const refreshSessions = vi.fn();
  const toast = vi.fn();
  const setLiveFollow = vi.spyOn(waveformView, 'setLiveFollow');
  useApp.setState({ refreshStatus, refreshSessions, toast });
  render(<App />);

  useApp.setState({ status: null });
  await message('/ws/capture', 'capture_progress', { samples_read: 1, samples_total: 2, phase: 'read', repeat: true });
  expect(useApp.getState().status).toBeNull();
  const base = { capture_state: 'idle', device_connected: true, session_count: 0, ws_clients: 0 };
  useApp.setState({ status: base as never });
  await message('/ws/capture', 'capture_progress', { samples_read: 3, samples_total: 4, phase: 'transfer', repeat: false });
  expect(useApp.getState().status).toMatchObject({ capture_state: 'capturing', capture_progress: {
    samples_read: 3, samples_total: 4, message: 'transfer', repeat: false,
  } });
  const health = {
    active: true, mode: 'rolling', dropped_samples: 12, gaps: 2,
    truncated_captures: 0,
    observed_seconds: 0.1, elapsed_seconds: 1, observed_fraction: 0.1,
  };
  await message('/ws/capture', 'capture_progress', {
    samples_read: 5, samples_total: 8, phase: 'streaming', repeat: 2, health,
  });
  expect(useApp.getState().status?.capture_health).toEqual(health);

  await message('/ws/capture', 'capture_armed');
  await message('/ws/capture', 'capture_started');
  await message('/ws/capture', 'capture_complete');
  await message('/ws/capture', 'capture_cancelled');
  await message('/ws/capture', 'capture_error', { message: 'bad wire' });
  await message('/ws/capture', 'warning', { message: 'slow clock' });
  await message('/ws/capture', 'ignored');
  expect(refreshStatus).toHaveBeenCalledTimes(6);
  expect(refreshSessions).toHaveBeenCalledTimes(3);
  // A Live stream sends capture_complete per chunk: within the window the
  // full refresh waits for one trailing run instead of firing every time.
  await message('/ws/capture', 'capture_complete');
  await message('/ws/capture', 'capture_complete');
  expect(refreshSessions).toHaveBeenCalledTimes(3);
  expect(setLiveFollow).toHaveBeenCalledWith(false);
  expect(toast).toHaveBeenNthCalledWith(1, 'error', 'Capture failed: bad wire');
  expect(toast).toHaveBeenNthCalledWith(2, 'warning', 'slow clock');
});

it('rebinds session sockets and handles decoder and live-waveform messages', async () => {
  const refreshActiveSession = vi.fn();
  const toast = vi.fn();
  const requestAnnotations = vi.spyOn(waveformView, 'requestAnnotations').mockResolvedValue();
  const updateLive = vi.spyOn(waveformView, 'updateLive').mockResolvedValue();
  useApp.setState({ activeSession: session('one', {
    num_samples: 50, sample_rate: 2000, trigger_sample: 8,
    tags: ['accelerometer'],
    settings: { ...session('one').settings, mode: 'rolling' },
  }),
    refreshActiveSession, toast });
  const view = render(<App />);
  await waitFor(() => expect(socket('/ws/decoder/one')).toBeTruthy());
  await message('/ws/decoder/one', 'decoder_progress', { live: true });
  await message('/ws/decoder/one', 'decoder_progress', { live: true });
  await message('/ws/decoder/one', 'decoder_progress', { live: false });
  await message('/ws/decoder/one', 'decoder_complete', { error: 'decode failed', cancelled: false, event_count: 0 });
  await message('/ws/decoder/one', 'decoder_complete', { error: '', cancelled: true, event_count: 1 });
  await message('/ws/decoder/one', 'decoder_complete', { error: '', cancelled: false, event_count: 12 });
  await message('/ws/decoder/one', 'ignored');
  // Live progress is throttled: the first refreshes at once, the second
  // waits for the end of the window (below).
  expect(refreshActiveSession).toHaveBeenCalledTimes(4);
  expect(requestAnnotations).toHaveBeenCalledTimes(5);
  expect(toast).toHaveBeenNthCalledWith(1, 'error', 'Decoder failed: decode failed');
  expect(toast).toHaveBeenNthCalledWith(2, 'success', 'Decoder finished: 12 events');

  await message('/ws/session/one', 'measurement_updated');
  expect(refreshActiveSession).toHaveBeenCalledTimes(5);
  await message('/ws/session/one', 'trigger_resolved', { trigger_sample: 42 });
  expect(waveformView.trigSample).toBe(42);
  expect(refreshActiveSession).toHaveBeenCalledTimes(6);
  // A non-numeric trigger sample must not poison the marker position.
  waveformView.trigSample = 7;
  await message('/ws/session/one', 'trigger_resolved', {});
  expect(waveformView.trigSample).toBe(7);
  expect(refreshActiveSession).toHaveBeenCalledTimes(7);
  waveformView.trigSample = 8;
  await message('/ws/session/one', 'waveform_ready', { num_samples: 80, sample_rate: 4000, rolling: true, chunk_samples: 16 });
  expect(updateLive).toHaveBeenCalledWith(80, 4000, 8, true, 16);
  // Still inside the window: the second live progress and this rolling
  // update share one trailing refresh.
  expect(refreshActiveSession).toHaveBeenCalledTimes(7);
  await waitFor(() => expect(refreshActiveSession).toHaveBeenCalledTimes(8),
    { timeout: LIVE_REFRESH_MS * 2 });
  await message('/ws/session/one', 'waveform_ready');
  expect(updateLive).toHaveBeenLastCalledWith(50, 2000, 8, false, 0);
  expect(refreshActiveSession).toHaveBeenCalledTimes(8);
  await message('/ws/session/one', 'ignored');

  const oldDecoder = socket('/ws/decoder/one');
  const oldSession = socket('/ws/session/one');
  act(() => useApp.setState({ activeSession: session('two') }));
  await waitFor(() => expect(socket('/ws/decoder/two')).toBeTruthy());
  expect(oldDecoder.unsubscribe).toHaveBeenCalledOnce();
  expect(oldDecoder.close).toHaveBeenCalledOnce();
  expect(oldSession.unsubscribe).toHaveBeenCalledOnce();
  expect(oldSession.close).toHaveBeenCalledOnce();

  await message('/ws/session/two', 'waveform_ready', {});
  expect(updateLive).toHaveBeenLastCalledWith(0, 1000, null, false, 0);
  useApp.setState({ activeSession: session('other') });
  await message('/ws/session/two', 'waveform_ready', { num_samples: 10 });
  expect(updateLive).toHaveBeenCalledTimes(3);
  view.unmount();
});

it('refreshes status as soon as another screen is found to hold control', () => {
  const refreshStatus = vi.fn().mockResolvedValue(null as never);
  useApp.setState({ refreshStatus, refreshSessions: vi.fn(), refreshCapabilities: vi.fn(),
    loadCatalogs: vi.fn(), controlMode: false });
  const view = render(<App />);
  const before = refreshStatus.mock.calls.length;
  act(() => { window.dispatchEvent(new Event('msa:control-lost')); });
  expect(refreshStatus.mock.calls.length).toBe(before + 1);
  view.unmount();
});

it('warns while any live socket is refused and clears once each has opened', () => {
  const toast = vi.fn();
  useApp.setState({ refreshStatus: vi.fn(), refreshSessions: vi.fn(), refreshCapabilities: vi.fn(),
    loadCatalogs: vi.fn(), toast });
  render(<App />);
  const refuse = (url: string) => act(() => (socket(url) as any).onRefused?.());
  expect(useApp.getState().wsRefused).toBe(false);
  refuse('/ws/status');
  refuse('/ws/status'); // a retry that is refused again changes nothing
  refuse('/ws/capture');
  expect(useApp.getState().wsRefused).toBe(true);
  expect(toast).not.toHaveBeenCalled();
  // Another socket opening does not hide a refusal that still stands.
  act(() => socket('/ws/logs').onStateChange?.(true));
  expect(useApp.getState().wsRefused).toBe(true);
  act(() => socket('/ws/status').onStateChange?.(false));
  expect(useApp.getState().wsRefused).toBe(true);
  act(() => socket('/ws/status').onStateChange?.(true));
  expect(useApp.getState().wsRefused).toBe(true); // capture is still refused
  act(() => socket('/ws/capture').onStateChange?.(true));
  expect(useApp.getState().wsRefused).toBe(false);
});

it('drops a refused session socket from the warning when the session changes', () => {
  useApp.setState({ refreshStatus: vi.fn(), refreshSessions: vi.fn(), refreshCapabilities: vi.fn(),
    loadCatalogs: vi.fn(), activeSession: session('s1') });
  render(<App />);
  act(() => (socket('/ws/session/s1') as any).onRefused?.());
  expect(useApp.getState().wsRefused).toBe(true);
  act(() => { useApp.setState({ activeSession: session('s2') }); });
  expect(useApp.getState().wsRefused).toBe(false);
});

it('watches the open session sockets for refusal too', () => {
  useApp.setState({ refreshStatus: vi.fn(), refreshSessions: vi.fn(), refreshCapabilities: vi.fn(),
    loadCatalogs: vi.fn(), activeSession: session('s1') });
  render(<App />);
  for (const url of ['/ws/decoder/s1', '/ws/session/s1']) {
    act(() => (socket(url) as any).onRefused?.());
    expect(useApp.getState().wsRefused).toBe(true);
    act(() => socket(url).onStateChange?.(true));
    expect(useApp.getState().wsRefused).toBe(false);
  }
});

it('merges sweep progress, and fetches a sweep it does not hold', async () => {
  const status = vi.spyOn(api, 'sweepStatus')
    .mockResolvedValueOnce({ id: 1, seq: 0, state: 'running', cells: [] } as never)
    .mockRejectedValueOnce(new Error('offline'));
  render(<App />);
  await message('/ws/status', 'sweep_progress', { id: 1, seq: 1, cells: [] });
  expect(useApp.getState().sweep?.id).toBe(1);
  await message('/ws/status', 'sweep_progress', { id: 1, seq: 2, state: 'done', cells: [] });
  expect(useApp.getState().sweep?.state).toBe('done');
  await message('/ws/status', 'sweep_progress', { id: 9, seq: 1, cells: [] });
  expect(status).toHaveBeenCalledTimes(2);
});
