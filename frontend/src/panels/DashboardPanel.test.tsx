// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { DashboardPanel, eventTypeLabel } from './DashboardPanel';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { session } from '../test/session';

beforeEach(async () => {
  useApp.setState(useApp.getInitialState(), true);
  await waveformView.load('', 1000, 1000, null);
  waveformView.setView(0, 100);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('requires an open session', () => {
  render(<DashboardPanel />);
  expect(screen.getByText('No session open.')).toBeTruthy();
});

it('renders protocol health, heatmap, event and timing navigation from server results', async () => {
  const dashboard = { event_count: 7, error_count: 2, events_per_second: 3.25,
    by_type: { uart: 4, uart_byte: 3, decoder_error: 1, i2c: 0 }, timeline: [0, 2], error_timeline: [0, 1],
    bus_health: {
      can: { frames: 3, error_frames: 1, load_pct: 12.34, crc_errors: 1, ack_errors: 2 },
      lin: { frames: 2, error_frames: 0, load_pct: 4, checksum_errors: 1 },
    },
    events: [{ id: 'e', start_sample: 400, start_time: 0.4, type: 'UART', label: '', severity: undefined }],
  };
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => String(input).includes('timing-suspects')
    ? Response.json({ suspects: [{ start_sample: 600, end_sample: 610, duration_samples: 10, level: 1, expected_samples: 20 }], channel: 'd0', count: 1 })
    : Response.json(dashboard)));
  useApp.setState({ activeSession: session('s', { num_samples: 100, sample_rate: 1000, channels: [{ id: 'd0', type: 'digital' }] as never[] }) });
  render(<DashboardPanel />);
  expect(await screen.findByText('7')).toBeTruthy();
  expect(screen.getByText('UART byte')).toBeTruthy();
  expect(screen.getByText('Decoder error')).toBeTruthy();
  expect(screen.getByText('I²C')).toBeTruthy();
  expect(document.querySelector('.dashboard-stats')?.textContent).toBe('7 events2 errors3.25 events/s');
  expect(screen.getByText('0 s').parentElement?.textContent).toBe('0 s100.00 ms');
  expect(screen.getByText(/CAN health/).parentElement?.textContent).toContain('1 CRC · 2 ACK error(s)');
  expect(screen.getByText(/LIN health/).parentElement?.textContent).toContain('1 checksum error(s)');
  expect(screen.getByTitle('event activity over capture time').children).toHaveLength(2);
  fireEvent.click(screen.getByTitle('0.400000 s · UART'));
  expect([waveformView.start, waveformView.end]).toEqual([350, 450]);
  fireEvent.click(await screen.findByText('10 samples'));
  expect([waveformView.start, waveformView.end]).toEqual([550, 650]);
});

it('shows empty outcomes and handles unavailable dashboard and timing services', async () => {
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json({ event_count: 0, error_count: 0, events_per_second: 0,
      by_type: {}, timeline: [], error_timeline: [], bus_health: { can: { frames: 0 } } }))
    .mockRejectedValueOnce(new Error('timing unavailable'));
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ activeSession: session('timing-failure', { channels: [{ id: 'd0', type: 'digital' }] as never[] }) });
  const { rerender } = render(<DashboardPanel />);
  expect(await screen.findByText('No decoded transactions available.')).toBeTruthy();
  expect(screen.getByText('No decoded events yet. Add a decoder on the Decoders tab.')).toBeTruthy();
  expect(screen.queryByText('Events by type')).toBeNull();
  // The empty-suspects text is also the initial render, so first make sure
  // the timing request was made and its failure has been handled.
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
  await act(async () => { await Promise.resolve(); });
  expect(screen.getByText('Could not be checked: d0')).toBeTruthy();
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
  useApp.setState({ activeSession: session('broken') });
  rerender(<DashboardPanel />);
  await waitFor(() => expect(screen.getByText('Loading protocol dashboard…')).toBeTruthy());
});

it('uses a derived channel for timing analysis when no digital channel exists', async () => {
  const fetcher = vi.fn(async (input: RequestInfo | URL) => String(input).includes('timing-suspects')
    ? Response.json({ suspects: [] })
    : Response.json({ event_count: 0, error_count: 0, events_per_second: 0,
      by_type: {}, timeline: [], error_timeline: [], bus_health: {}, events: [] }));
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ activeSession: session('derived', { channels: [{ id: 'filtered', type: 'derived' }] as never[] }) });
  render(<DashboardPanel />);
  await screen.findByText('No decoded transactions available.');
  expect(fetcher.mock.calls.some(([url]) => String(url).includes('/timing-suspects?channel=filtered'))).toBe(true);
});

const emptyDashboard = { event_count: 1, error_count: 1, events_per_second: 0.5, by_type: { uart_byte: 1 },
  timeline: [1], error_timeline: [1], bus_health: {}, events: [] };
const decoder = (event_count: number) => ({ id: 'u1', decoder_id: 'uart', name: 'UART', enabled: true,
  channels: {}, settings: {}, status: 'done' as const, event_count, warning_count: 0 });

it('uses singular nouns for one event and one error', async () => {
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => String(input).includes('timing-suspects')
    ? Response.json({ suspects: [] }) : Response.json(emptyDashboard)));
  useApp.setState({ activeSession: session('one', { channels: [{ id: 'd0', type: 'digital' }] as never[] }) });
  render(<DashboardPanel />);
  await screen.findByText('UART byte');
  expect(document.querySelector('.dashboard-stats')?.textContent).toBe('1 event1 error0.50 events/s');
});

it('refetches when decoders change and on Refresh', async () => {
  const fetcher = vi.fn(async (input: RequestInfo | URL) => String(input).includes('timing-suspects')
    ? Response.json({ suspects: [] }) : Response.json(emptyDashboard));
  vi.stubGlobal('fetch', fetcher);
  const dashboardCalls = () => fetcher.mock.calls.filter(([url]) => String(url).includes('/dashboard')).length;
  useApp.setState({ activeSession: session('d', { channels: [{ id: 'd0', type: 'digital' }] as never[], decoders: [decoder(1)] }) });
  render(<DashboardPanel />);
  await screen.findByText('UART byte');
  expect(dashboardCalls()).toBe(1);
  act(() => useApp.setState({ activeSession: session('d', { channels: [{ id: 'd0', type: 'digital' }] as never[], decoders: [decoder(5)] }) }));
  await waitFor(() => expect(dashboardCalls()).toBe(2));
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
  await waitFor(() => expect(dashboardCalls()).toBe(3));
});

it('ignores an out-of-order dashboard reply', async () => {
  const replies: ((r: Response) => void)[] = [];
  vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => String(input).includes('timing-suspects')
    ? Promise.resolve(Response.json({ suspects: [] }))
    : new Promise<Response>((resolve) => { replies.push(resolve); })));
  useApp.setState({ activeSession: session('o', { channels: [{ id: 'd0', type: 'digital' }] as never[] }) });
  render(<DashboardPanel />);
  await waitFor(() => expect(replies).toHaveLength(1));
  useApp.setState({ activeSession: session('o', { channels: [{ id: 'd0', type: 'digital' }] as never[], decoders: [decoder(2)] }) });
  await waitFor(() => expect(replies).toHaveLength(2));
  await act(async () => { replies[1](Response.json({ ...emptyDashboard, event_count: 22 })); });
  await screen.findByText('22');
  await act(async () => { replies[0](Response.json({ ...emptyDashboard, event_count: 11 })); });
  expect(screen.queryByText('11')).toBeNull();
  expect(screen.getByText('22')).toBeTruthy();
});

const timing = (channel: string, widths: number[], count = widths.length) => ({ channel, count,
  suspects: widths.map((duration_samples, i) => ({ start_sample: 100 + i, end_sample: 101 + i, level: i % 2,
    duration_samples, expected_samples: 50 })) });
const many = (n: number) => Array.from({ length: n }, (_, i) => 1000 + i);

it('checks every shown digital channel and folds each one behind a summary', async () => {
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (!url.includes('timing-suspects')) return Response.json(emptyDashboard);
    if (url.includes('=d0')) return Response.json(timing('d0', [7, 90]));
    if (url.includes('=d2')) return Response.json({ detail: 'no such channel' }, { status: 404 });
    return Response.json(timing('d1', []));
  });
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ activeSession: session('c', { channels: [
    { id: 'a0', name: 'A0', type: 'analog' }, { id: 'd0', name: 'Data', type: 'digital', enabled: true },
    { id: 'd1', name: 'D1', type: 'derived' }, { id: 'd2', name: 'D2', type: 'digital' },
    { id: 'd3', name: 'off', type: 'digital', enabled: false }] as never[] }) });
  render(<DashboardPanel />);
  expect((await screen.findByText('No unusual widths: d1')).textContent).toBeTruthy();
  await screen.findByText('Could not be checked: d2');
  expect(document.querySelector('.timing-channel summary')?.textContent)
    .toBe('d0 Data: 2 unusual widths, furthest 7 vs 50 samples');
  const asked = fetcher.mock.calls.map(([url]) => String(url)).filter((url) => url.includes('timing'));
  expect(asked.map((url) => url.split('channel=')[1])).toEqual(['d0', 'd1', 'd2']);
  expect([screen.getByText('low'), screen.getByText('high')].length).toBe(2);
  fireEvent.click(screen.getByText('90 samples'));
  expect([waveformView.start, waveformView.end]).toEqual([51, 151]);
  expect(screen.queryByRole('button', { name: /Show more/ })).toBeNull();
});

it('says when no digital channel is shown', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json(emptyDashboard)));
  useApp.setState({ activeSession: session('none') });
  render(<DashboardPanel />);
  expect(await screen.findByText('No digital channels are shown.')).toBeTruthy();
});

it('shows more on request, fetching the rest only when it is needed', async () => {
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (!url.includes('timing-suspects')) return Response.json(emptyDashboard);
    return Response.json(timing('d0', many(url.includes('limit=2000') ? 200 : 70), 2500));
  });
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ activeSession: session('more', { channels: [{ id: 'd0', type: 'digital' }] as never[] }) });
  render(<DashboardPanel />);
  const rows = () => document.querySelectorAll('.timing-suspect').length;
  const more = () => fireEvent.click(screen.getByRole('button', { name: 'Show more of d0' }));
  await screen.findByText(/2,500 unusual widths/);
  expect(rows()).toBe(10);
  more();
  expect(rows()).toBe(40);
  more();
  await waitFor(() => expect(rows()).toBe(160));
  more();
  more();
  expect(rows()).toBe(200);
  expect(screen.getByText('Only the 2000 furthest are listed.')).toBeTruthy();
  expect(fetcher.mock.calls.some(([url]) => String(url).includes('limit=2000'))).toBe(true);
});

it('keeps the list when the longer one cannot be fetched', async () => {
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (!url.includes('timing-suspects')) return Response.json(emptyDashboard);
    if (url.includes('limit=2000')) throw new Error('offline');
    return Response.json(timing('d0', many(12), 300));
  }));
  useApp.setState({ activeSession: session('lost', { channels: [{ id: 'd0', type: 'digital' }] as never[] }) });
  render(<DashboardPanel />);
  fireEvent.click(await screen.findByRole('button', { name: 'Show more of d0' }));
  await act(async () => { await Promise.resolve(); });
  expect(document.querySelectorAll('.timing-suspect')).toHaveLength(12);
});

it('does not ask again for decoder changes, only for Refresh, and drops replies of an old session', async () => {
  const replies: ((r: Response) => void)[] = [];
  const signals: AbortSignal[] = [];
  vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    if (!String(input).includes('timing-suspects')) return Promise.resolve(Response.json(emptyDashboard));
    signals.push(init!.signal!);
    return new Promise<Response>((resolve) => { replies.push(resolve); });
  }));
  const channels = [{ id: 'd0', type: 'digital' }, { id: 'd1', type: 'digital' }] as never[];
  useApp.setState({ activeSession: session('one', { channels }) });
  render(<DashboardPanel />);
  await screen.findByText('UART byte');
  await waitFor(() => expect(replies).toHaveLength(1));       // one channel at a time
  expect(screen.getByText('Checked 0 of 2 channels…')).toBeTruthy();
  act(() => useApp.setState({ activeSession: session('one', { channels, decoders: [decoder(9)] }) }));
  expect(replies).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
  await waitFor(() => expect(replies).toHaveLength(2));
  expect(signals[0].aborted).toBe(true);
  act(() => useApp.setState({ activeSession: session('two', { channels }) }));
  await waitFor(() => expect(replies).toHaveLength(3));
  expect(signals[1].aborted).toBe(true);
  await act(async () => { replies[1](Response.json(timing('d0', [77]))); });
  expect(screen.queryByText('77 samples')).toBeNull();
  // the old run asks for nothing more
  expect(replies).toHaveLength(3);
});

it('labels event types readably', () => {
  expect([eventTypeLabel('uart_byte'), eventTypeLabel('decoder_error'), eventTypeLabel('I2C'), eventTypeLabel('')])
    .toEqual(['UART byte', 'Decoder error', 'I²C', '']);
});

it.each([[0, 1000, '0 s'], [3000, 1000, '3.00 s'], [50, 1_000_000, '50.0 µs'], [10, 0, '0 s']])(
  'labels the heatmap end with the capture duration (%i samples at %i Hz)', async (num_samples, sample_rate, label) => {
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => String(input).includes('timing-suspects')
      ? Response.json({ suspects: [] }) : Response.json({ ...emptyDashboard, event_count: 0, by_type: {} })));
    useApp.setState({ activeSession: session('dur', { num_samples, sample_rate }) });
    render(<DashboardPanel />);
    await screen.findByText('No decoded events yet. Add a decoder on the Decoders tab.');
    expect(document.querySelector('.dashboard-heatmap-axis')?.textContent).toBe(`0 s${label}`);
  });

it('drops stale successes and failures from superseded dashboard requests', async () => {
  const dash: { resolve: (r: Response) => void; reject: (e: Error) => void }[] = [];
  vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>((resolve, reject) => { dash.push({ resolve, reject }); })));
  useApp.setState({ activeSession: session('stale') });
  render(<DashboardPanel />);
  await waitFor(() => expect(dash).toHaveLength(1));
  useApp.setState({ activeSession: session('stale', { decoders: [decoder(1)] }) });
  await waitFor(() => expect(dash).toHaveLength(2));
  await act(async () => { dash[1].resolve(Response.json({ ...emptyDashboard, event_count: 8 })); });
  await screen.findByText('8');
  await act(async () => { dash[0].reject(new Error('late')); });
  expect(screen.getByText('8')).toBeTruthy();
});
