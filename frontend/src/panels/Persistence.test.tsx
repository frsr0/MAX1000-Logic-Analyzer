// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { PersistencePanel } from './PersistencePanel';
import { POLL_MS, PersistenceView } from './PersistenceView';
import { useApp } from '../state/appStore';
import { useAnalysisViews, type PersistenceTab } from '../state/analysisViews';
import type { BackendStatus, ChannelInfo } from '../api/types';
import { api, type Persistence, type PersistenceQuery } from '../api/client';
import { session } from '../test/session';
import { answer, settings } from '../test/persistence';

const channel = (id: string, type: ChannelInfo['type'] = 'digital', units = ''): ChannelInfo => ({ id, name: id,
  type, enabled: true, units, volts_per_div: 1, offset: 0, probe_attenuation: 1, cal_gain: 1, cal_offset: 0,
  threshold: 0.5, coupling: 'dc', members: [], display_base: 'hex' });

const ctx = new Proxy({} as Record<string, unknown>, {
  get(object, property) { return object[property as string] ?? (() => {}); },
  set(object, property, value) { object[property as string] = value; return true; },
}) as unknown as CanvasRenderingContext2D;

const store = () => useAnalysisViews.getState();
const tab = (extra: Parameters<typeof settings>[0] = {}): PersistenceTab => ({ id: 'persistence', kind: 'persistence',
  title: 'Persistence: a0', sessionId: 's', sampleRate: 1000, settings: settings(extra) });
const loaded = (mode = 'rolling') => session('s', { channels: [channel('a0', 'analog', 'V')],
  settings: { ...session().settings, mode: mode as 'rolling' } });
const status = (capture_state: string, last_session_id = 's') => ({ capture_state, last_session_id }) as BackendStatus;

/** Requests the view made, each settled by hand. */
let calls: { query: PersistenceQuery; signal: AbortSignal; reply: (extra?: Partial<Persistence>) => Promise<void>; fail: (message: string) => Promise<void> }[];
const flush = () => act(async () => {});
const tick = (ms = POLL_MS) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

beforeEach(() => {
  vi.useFakeTimers();
  calls = [];
  vi.spyOn(api, 'persistence').mockImplementation((_id, query, signal) => new Promise((resolve, reject) => {
    calls.push({ query, signal: signal!,
      reply: async (extra) => { await act(async () => { resolve(answer(extra)); }); },
      fail: async (message) => { await act(async () => { reject(new Error(message)); }); } });
  }));
  useApp.setState(useApp.getInitialState(), true);
  store().clear(); store().switchSession('s');
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(ctx);
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => 800 });
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, get: () => 400 });
});
afterEach(() => {
  cleanup(); vi.useRealTimers(); vi.restoreAllMocks();
  Reflect.deleteProperty(HTMLElement.prototype, 'clientWidth'); Reflect.deleteProperty(HTMLElement.prototype, 'clientHeight');
});

it.each([
  [null, 'No session open.'],
  [session('s', { channels: [channel('b', 'bus')] }), 'No digital or analog channels in this capture.'],
] as const)('the panel says when there is nothing to show', (activeSession, text) => {
  useApp.setState({ activeSession });
  render(<PersistencePanel />);
  expect(screen.getByText(text)).toBeTruthy();
});

it('the panel opens the tab with its settings, and later changes go straight to it', () => {
  useApp.setState({ activeSession: session('s', { channels: [channel('d0'), channel('a1', 'analog'), channel('a2', 'analog', 'mA')] }) });
  render(<PersistencePanel />);
  const set = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
  expect(screen.queryByLabelText(/Trigger level/)).toBeNull();
  set('Channel', 'a2');
  expect(screen.getByLabelText('Trigger level (mA)')).toHaveProperty('placeholder', '0.5');
  set('Trigger channel', 'a1');
  set('Trigger level (V)', '0.2');
  set('Trigger edge', 'falling');
  set('Before trigger (ms)', '1');
  set('After trigger (ms)', '2');
  set('Fade (Live)', 'inf');
  expect(store().views).toEqual([]);
  fireEvent.click(screen.getByRole('button', { name: 'Show persistence' }));
  expect(store().active).toBe('persistence');
  expect(store().views[0]).toMatchObject({ kind: 'persistence', title: 'Persistence: a2', sessionId: 's',
    settings: { channel: 'a2', trigger: 'a1', level: '0.2', edge: 'falling', beforeMs: '1', afterMs: '2', fade: 'inf' } });
  set('Channel', 'd0');
  expect(store().views[0]).toMatchObject({ title: 'Persistence: d0' });
  // Another trigger channel has another threshold: the typed level does not carry over.
  set('Trigger channel', '');
  expect((store().views[0] as PersistenceTab).settings.level).toBe('');
  act(() => store().setActive('waveform'));
  fireEvent.click(screen.getByRole('button', { name: 'Show persistence' }));
  expect(store().views).toHaveLength(1);
  expect(store().active).toBe('persistence');
});

it('the panel falls back to a channel the capture has', () => {
  store().show(tab({ channel: 'x9', trigger: 'x8' }));
  useApp.setState({ activeSession: session('s', { channels: [channel('d3')] }) });
  render(<PersistencePanel />);
  expect(screen.getByLabelText('Channel')).toHaveProperty('value', 'd3');
  expect(screen.getByLabelText('Trigger channel')).toHaveProperty('value', '');
});

it('asks once for a finished capture and shows the passes and the window', async () => {
  useApp.setState({ activeSession: loaded('single'), status: status('done') });
  render(<PersistenceView view={tab()} />);
  expect(screen.getByText('Computing…')).toBeTruthy();
  expect(screen.getByText('Whole capture')).toBeTruthy();
  await calls[0].reply({ passes: 1, next: null, tracked: false });
  expect(screen.getByText('1 pass')).toBeTruthy();
  expect(screen.getByText(/−1 ms to \+2 ms \(auto\)/)).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Clear' })).toBeNull();
  await tick(5000);
  expect(calls).toHaveLength(1);
});

it.each([[10, 250], [0.2, 50], [0.01, 20]])('waits a quarter of a %s s window, within limits', async (data_s, pause) => {
  useApp.setState({ activeSession: loaded(), status: status('capturing') });
  render(<PersistenceView view={tab()} />);
  await calls[0].reply({ data_s });
  await tick(pause - 1);
  expect(calls).toHaveLength(1);
  await tick(1);
  expect(calls).toHaveLength(2);
});

it('follows Live with one request at a time, adding the new passes', async () => {
  useApp.setState({ activeSession: loaded(), status: status('capturing') });
  render(<PersistenceView view={tab({ fade: 'inf' })} />);
  expect(screen.getByText('Live')).toBeTruthy();
  await tick(5000);
  expect(calls).toHaveLength(1);
  await calls[0].reply();
  await tick();
  expect(calls[1].query).toMatchObject({ since: 50, before: 0.001, vMin: -1, vMax: 1 });
  await calls[1].reply({ passes: 3, next: 80, gap: true, skipped: 1, stream_gaps: 2 });
  expect(screen.getByText('5 passes')).toBeTruthy();
  expect(screen.getByText(/Missed passes/)).toBeTruthy();
  expect(screen.getByText('1 pass skipped: more than one request draws.')).toBeTruthy();
  expect(screen.getByText('The capture reported 2 gaps: a pass across one is distorted.')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
  expect(screen.getByText('0 passes')).toBeTruthy();
  expect(screen.queryByText(/Missed passes/)).toBeNull();
  await tick();
  expect(calls[2].query.since).toBe(80);
  expect(calls[2].query.vMin).toBeUndefined();
});

it('keeps the picture on the tab when it is left, and fades it by real time', async () => {
  store().show(tab({ fade: '1' }));
  useApp.setState({ activeSession: loaded(), status: status('capturing') });
  const first = render(<PersistenceView view={store().views[0] as PersistenceTab} />);
  await calls[0].reply();
  await tick(1000);
  await calls[1].reply({ passes: 0, grid: [[0, 0], [0, 0]] });
  first.unmount();
  const kept = store().views[0] as PersistenceTab;
  expect(kept.picture!.grid[0]).toBeCloseTo(2 * Math.exp(-1));
  expect(calls[1].signal.aborted).toBe(true);
  // Back on the tab it goes on from the same place.
  render(<PersistenceView view={kept} />);
  expect(screen.getByText('2 passes')).toBeTruthy();
  expect(calls[2].query.since).toBe(50);
});

it('grows the scale without drawing the clipped answer', async () => {
  useApp.setState({ activeSession: loaded(), status: status('capturing') });
  render(<PersistenceView view={tab({ fade: 'inf' })} />);
  await calls[0].reply();
  await tick();
  await calls[1].reply({ passes: 9, clipped_high: 4, data_max: 3 });
  expect(screen.getByText('2 passes')).toBeTruthy();
  await tick(0);
  expect(calls[2].query).toMatchObject({ since: 50, vMin: -1 });
  expect(calls[2].query.vMax).toBeCloseTo(3.35);
});

it('makes one last request when Live stops, then none', async () => {
  useApp.setState({ activeSession: loaded(), status: status('armed') });
  render(<PersistenceView view={tab({ fade: 'inf' })} />);
  await calls[0].reply();
  act(() => useApp.setState({ status: status('cancelled') }));
  expect(calls).toHaveLength(2);
  expect(calls[1].query.since).toBe(50);
  await calls[1].reply({ passes: 1 });
  expect(screen.getByText('3 passes')).toBeTruthy();
  await tick(5000);
  expect(calls).toHaveLength(2);
});

it.each([
  [status('capturing', 'other'), 'rolling'],
  [status('capturing'), 'single'],
  [null, 'rolling'],
] as const)('does not call another or a single capture Live', async (value, mode) => {
  useApp.setState({ activeSession: loaded(mode), status: value });
  render(<PersistenceView view={tab()} />);
  expect(screen.getByText('Whole capture')).toBeTruthy();
});

it('starts again when the settings change, dropping the request in flight', async () => {
  useApp.setState({ activeSession: loaded(), status: status('capturing') });
  const { rerender } = render(<PersistenceView view={tab()} />);
  await calls[0].reply();
  await tick();
  rerender(<PersistenceView view={tab({ edge: 'falling', beforeMs: '1' })} />);
  expect(calls[1].signal.aborted).toBe(true);
  expect(calls[2].query).toEqual({ channel: 'a0', trigger: 'a0', edge: 'falling', before: 0.001, after: 0 });
  await calls[1].fail('late');
  expect(screen.getByText('Computing…')).toBeTruthy();
  await calls[2].reply();
  expect(screen.getByText('2 passes')).toBeTruthy();
  expect(screen.queryByText(/\(auto\)/)).toBeNull();
});

it('drops what is in flight when it is closed', async () => {
  store().show(tab());
  useApp.setState({ activeSession: loaded(), status: status('capturing') });
  const { unmount } = render(<PersistenceView view={tab()} />);
  act(() => store().close('persistence'));
  unmount();
  expect(calls[0].signal.aborted).toBe(true);
  await calls[0].reply();
  await tick(5000);
  expect(calls).toHaveLength(1);
  expect(store().views).toEqual([]);
});

it('shows errors, and asks again only while Live', async () => {
  useApp.setState({ activeSession: loaded(), status: status('capturing') });
  render(<PersistenceView view={tab()} />);
  await calls[0].fail('no such channel');
  expect(screen.getByRole('note').textContent).toBe('no such channel');
  expect(screen.queryByText('Computing…')).toBeNull();
  await tick();
  await calls[1].reply();
  expect(screen.queryByText('no such channel')).toBeNull();
  cleanup();
  useApp.setState({ status: status('done') });
  render(<PersistenceView view={tab()} />);
  await calls[2].fail('gone');
  await tick(5000);
  expect(calls).toHaveLength(3);
});

it.each([
  [{ passes: 0, triggers: 0, level: 0.5, trigger: 'a0' }, 'No rising edge on a0 (threshold 0.5 V).'],
  [{ passes: 0, triggers: 0, level: null, trigger: 'd2', kind: 'digital' as const }, 'No rising edge on d2.'],
  [{ passes: 0, too_short: true, data_s: 0.001, before_s: 0.001, after_s: 0.002 },
    'The Live window (1 ms) is shorter than the asked-for window (3 ms).'],
  [{ tracked: false, next: null }, 'This source gives no stream position: only its current window is shown.'],
])('explains what is missing from the picture', async (extra, text) => {
  useApp.setState({ activeSession: loaded(), status: status('capturing') });
  render(<PersistenceView view={tab()} />);
  await calls[0].reply(extra);
  expect(screen.getByRole('note').textContent).toBe(text);
});

it('says a finished capture is too short', async () => {
  useApp.setState({ activeSession: loaded('single'), status: status('done') });
  render(<PersistenceView view={tab()} />);
  await calls[0].reply({ passes: 0, too_short: true });
  expect(screen.getByRole('note').textContent).toContain('The capture (10 s)');
});

it('reads out the cell under the pointer', async () => {
  useApp.setState({ activeSession: loaded('single'), status: status('done') });
  render(<PersistenceView view={tab()} />);
  const chart = screen.getByLabelText('Persistence: a0 chart').parentElement!;
  const readout = () => screen.getByLabelText('Cursor readout').textContent;
  fireEvent.pointerMove(chart, { clientX: 300, clientY: 100 });
  expect(readout()).toBe('\u00a0');
  await calls[0].reply();
  fireEvent.pointerDown(chart, { clientX: 300, clientY: 101 });
  expect(readout()).toContain('passes');
  fireEvent.pointerLeave(chart, { pointerType: 'touch' });
  expect(readout()).toContain('passes');
  fireEvent.pointerLeave(chart, { pointerType: 'mouse' });
  expect(readout()).toBe('\u00a0');
});
