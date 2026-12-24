// @vitest-environment jsdom
import { render, screen, cleanup, act, fireEvent } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { Rs485BridgeStatus, Rs485Frame, Rs485MonitorStatus, Rs485Result } from '../api/types';
import { useApp } from '../state/appStore';
import { MilRs485Card } from './MilRs485Card';
import { Rs485Bridge } from './Rs485Bridge';
import { Rs485Monitor, framesCsv } from './Rs485Monitor';
import { DEFAULT_CONFIG, configProblem, firstByteView, range, tracePath } from './rs485Scope';

const bridge: Rs485BridgeStatus = {
  running: false, port: null, baud: null, mock: false, tx_bytes: 0, rx_bytes: 0, rx_errors: 0,
  dropped: 0, gaps: 0, last_tx_hex: '', last_rx_hex: '', error: null,
};
const monitor: Rs485MonitorStatus = { running: false, baud: 9600, mock: false, frames_total: 0, gaps: 0, error: null };
const frame: Rs485Frame = {
  seq: 1, time: 1_700_000_000.005, t_s: 0.005, length: 1, data_hex: '2a', text: '*', errors: 2, modbus: null,
};
const empty = { ...monitor, frames: [], next_since: 0 };

const toast = vi.fn();
beforeEach(() => {
  window.localStorage.clear();
  toast.mockReset();
  useApp.setState({ controlMode: true, toast });
  vi.spyOn(api, 'milRs485Bridge').mockResolvedValue(bridge);
  vi.spyOn(api, 'milRs485MonitorLog').mockResolvedValue(empty);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const click = (name: string) => act(async () => { fireEvent.click(screen.getByRole('button', { name })); });
const settle = () => act(async () => { await Promise.resolve(); });

describe('Rs485Bridge', () => {
  it('opens the chosen port, shows the counts and closes it', async () => {
    vi.useFakeTimers();
    const open: Rs485BridgeStatus = {
      ...bridge, running: true, port: 'COM7', baud: 9600, mock: true, tx_bytes: 3, rx_bytes: 2,
      rx_errors: 1, dropped: 4, last_rx_hex: 'ab', error: 'slow reader',
    };
    const start = vi.spyOn(api, 'milRs485BridgeStart').mockResolvedValue(open);
    const stop = vi.spyOn(api, 'milRs485BridgeStop').mockResolvedValue({ ...bridge, tx_bytes: 3 });
    render(<Rs485Bridge config={DEFAULT_CONFIG} />);
    await settle();
    vi.mocked(api.milRs485Bridge).mockResolvedValue(open);
    fireEvent.change(screen.getByLabelText('Bridge opens'), { target: { value: 'COM7' } });
    fireEvent.click(screen.getByLabelText('Echo my own bytes back'));
    await click('Start bridge');
    expect(start).toHaveBeenCalledWith(expect.objectContaining({ port: 'COM7', echo: true, ro_pin: 15 }));
    expect(window.localStorage.getItem('msa_rs485_bridge_port')).toBe('COM7');
    await act(async () => { await vi.advanceTimersByTimeAsync(1100); });
    expect(screen.getByRole('status').textContent).toMatch(/COM7.*simulated.*framing error.*dropped.*AB.*slow reader/);
    vi.mocked(api.milRs485Bridge).mockResolvedValue({ ...bridge, tx_bytes: 3 });
    await click('Stop bridge');
    expect(stop).toHaveBeenCalled();
    expect(screen.getByRole('status').textContent).toMatch(/Bridge stopped/);
  });

  it('reports a refusal and survives unavailable storage', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('blocked'); });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('blocked'); });
    vi.mocked(api.milRs485Bridge).mockRejectedValue(new Error('offline'));
    vi.spyOn(api, 'milRs485BridgeStart').mockRejectedValue(new Error('no such port'));
    render(<Rs485Bridge config={DEFAULT_CONFIG} />);
    expect((screen.getByLabelText('Bridge opens') as HTMLInputElement).value).toBe('COM20');
    await click('Start bridge');
    expect(toast).toHaveBeenCalledWith('error', 'no such port');
  });

  it('needs DI and RO', () => {
    render(<Rs485Bridge config={{ ...DEFAULT_CONFIG, di_pin: null }} />);
    expect(screen.getByText('The bridge needs DI and RO connected.')).toBeTruthy();
  });

  it('ignores a status that arrives after it is gone', async () => {
    const { unmount } = render(<Rs485Bridge config={DEFAULT_CONFIG} />);
    unmount();
    await settle();
  });
});

describe('Rs485Monitor', () => {
  it('stops, clears and exports the log', async () => {
    vi.useFakeTimers();
    const running = { ...monitor, running: true, gaps: 1 };
    vi.mocked(api.milRs485MonitorLog)
      .mockResolvedValueOnce(empty)
      .mockResolvedValue({ ...running, frames_total: 1, frames: [frame], next_since: 1 });
    vi.spyOn(api, 'milRs485MonitorStart').mockResolvedValue(running);
    const stop = vi.spyOn(api, 'milRs485MonitorStop').mockResolvedValue({ ...monitor, mock: true, error: 'unplugged' });
    const clear = vi.spyOn(api, 'milRs485MonitorClear').mockResolvedValue(monitor);
    vi.stubGlobal('URL', { createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() });
    const saved = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    render(<Rs485Monitor config={DEFAULT_CONFIG} />);
    await settle();
    fireEvent.change(screen.getByLabelText('Frame gap (characters)'), { target: { value: '5' } });
    fireEvent.click(screen.getByLabelText('Check frames as Modbus RTU'));
    await click('Start monitoring');
    await act(async () => { await vi.advanceTimersByTimeAsync(600); });
    expect(screen.getByRole('status').textContent).toMatch(/gaps in the stream/);
    expect(screen.getAllByText(/2 framing errors/).length).toBeGreaterThan(0);
    await click('Export CSV');
    expect(saved).toHaveBeenCalled();
    await click('Stop monitoring');
    expect(stop).toHaveBeenCalled();
    await settle();
    await click('Clear log');
    expect(clear).toHaveBeenCalled();
    expect(screen.queryByRole('table')).toBeNull();
    expect(framesCsv([frame])).toContain('"2a","",');
  });

  it('reports refusals, waits for a slow read and needs RO', async () => {
    vi.useFakeTimers();
    let finish: (value: typeof empty) => void = () => {};
    const log = vi.mocked(api.milRs485MonitorLog).mockImplementation(
      () => new Promise((resolve) => { finish = resolve; }),
    );
    vi.spyOn(api, 'milRs485MonitorStart').mockResolvedValueOnce({ ...monitor, running: true });
    const { unmount } = render(<Rs485Monitor config={DEFAULT_CONFIG} />);
    await click('Start monitoring');
    const before = log.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(1600); });
    expect(log.mock.calls.length).toBe(before);
    unmount();
    await act(async () => { finish(empty); });

    log.mockRejectedValue(new Error('offline'));
    vi.spyOn(api, 'milRs485MonitorStart').mockRejectedValue(new Error('busy'));
    render(<Rs485Monitor config={DEFAULT_CONFIG} />);
    await click('Start monitoring');
    expect(toast).toHaveBeenCalledWith('error', 'busy');
    cleanup();
    render(<Rs485Monitor config={{ ...DEFAULT_CONFIG, ro_pin: null }} />);
    expect(screen.getByText('The monitor needs RO connected.')).toBeTruthy();
  });

  it('reports a failed clear', async () => {
    vi.mocked(api.milRs485MonitorLog).mockResolvedValue({
      ...monitor, frames: [frame, { ...frame, seq: 2, errors: 0 }], next_since: 2,
    });
    vi.spyOn(api, 'milRs485MonitorClear').mockRejectedValue(new Error('not yours'));
    render(<Rs485Monitor config={DEFAULT_CONFIG} />);
    await settle();
    await click('Clear log');
    expect(toast).toHaveBeenCalledWith('error', 'not yours');
  });
});

describe('MilRs485Card edges', () => {
  const result: Rs485Result = {
    mock: false, session_id: 's1', action: 'send', sample_rate: 100_000, baud: 9600, polarity: 'B>A is 1',
    a_v: Array.from({ length: 4000 }, () => 3), b_v: Array.from({ length: 4000 }, () => 1), ro: null,
    bytes: [
      { start_s: 0.001, end_s: 0.002, byte: 0x01, error: true },
      { start_s: 0.003, end_s: 0.00301, byte: 0x02, error: false },
      { start_s: 0.5, end_s: 0.6, byte: 0x03, error: false },
    ],
    ro_bytes: [{ start_s: 0.001, end_s: 0.002, byte: 0, error: true }],
    frames: [{ start_s: 0.001, end_s: 0.002, label: 'addr 1', severity: 'normal' } as any],
    sent_hex: '55', passed: false, warnings: ['look here'],
  };

  it('changes every setting and shows a failed run', async () => {
    const run = vi.spyOn(api, 'milRs485Run').mockResolvedValue(result);
    const open = vi.fn().mockRejectedValue(new Error('gone'));
    useApp.setState({ openSession: open });
    render(<MilRs485Card />);
    const set = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
    set('A analog input', '3');
    set('B analog input', '4');
    set('RO (receiver output)', '14');
    set('A/B divider ratio', '3');
    set('Baud rate', '19200');
    set('Parity', 'even');
    set('Stop bits', '2');
    set('Decode threshold (V)', '0.3');
    set('Polarity', 'B>A is 1');
    set('Bytes to send (hex)', '00');
    set('Or type text', 'U');
    expect(screen.getByText(/FPGA image generation 8/)).toBeTruthy();
    set('Capture', 'window');
    expect(screen.getByText(/about 21 ms at most/)).toBeTruthy();
    // without the digital pins the backend can capture the whole window
    set('RO (receiver output)', '');
    expect(screen.queryByText(/about 21 ms at most/)).toBeNull();
    set('RO (receiver output)', '14');
    set('Action', 'listen');
    set('Listen window (ms)', '30');
    fireEvent.click(screen.getByLabelText('Decode Modbus RTU frames'));
    await click('Scope the bus');
    expect(run).toHaveBeenCalledWith(expect.objectContaining({
      a_adc: 3, b_adc: 4, ro_pin: 14, divider: 3, baud: 19200, parity: 'even', stop_bits: 2,
      threshold_v: 0.3, polarity: 'B>A is 1', window_ms: 30, modbus: true, data_hex: '',
    }));
    expect(screen.getByText('HARDWARE FAIL')).toBeTruthy();
    expect(screen.getByText(/were not read back/)).toBeTruthy();
    expect(screen.getByText('look here')).toBeTruthy();
    expect(screen.getByText(/addr 1/)).toBeTruthy();
    // The two times under the trace show what is in view.
    const times = () => Array.from(document.querySelectorAll('.rs485-scope text'))
      .map((node) => node.textContent ?? '').filter((text) => text.endsWith(' ms'));
    const span = () => parseFloat(times()[1]) - parseFloat(times()[0]);
    const first = span();
    await click('Zoom out');
    const wide = span();
    expect(wide).toBeGreaterThanOrEqual(first);
    await click('Whole capture');
    const whole = span();
    await click('Zoom in');
    expect(span()).toBeLessThan(whole);
    fireEvent.change(screen.getByLabelText('Scroll the scope'), { target: { value: '100' } });
    expect(parseFloat(times()[0])).toBeGreaterThan(0);
    await click('First byte');
    expect(span()).toBeCloseTo(first, 1);
    await click('Open in Capture view');
    expect(toast).toHaveBeenCalledWith('error', 'gone');
    open.mockResolvedValue(undefined);
    await click('Open in Capture view');
  });

  it('shows an empty listen result', async () => {
    vi.spyOn(api, 'milRs485Run').mockResolvedValue({
      ...result, passed: null, bytes: [], ro_bytes: [], frames: [], session_id: null, warnings: [],
    });
    render(<MilRs485Card />);
    await click('Send and scope');
    expect(screen.getAllByText('No bytes decoded.').length).toBe(1);
    expect(screen.getByText('No frames found.')).toBeTruthy();
  });

  it('copes with a result that names neither RO nor the bytes sent', async () => {
    vi.spyOn(api, 'milRs485Run').mockResolvedValue({ ...result, ro_bytes: null, sent_hex: undefined as any });
    render(<MilRs485Card />);
    fireEvent.change(screen.getByLabelText('DI (driver input)'), { target: { value: '' } });
    expect(screen.getByText(/Wire DI to not connected/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText('DI (driver input)'), { target: { value: '18' } });
    await click('Send and scope');
    expect(screen.getByText(/were not read back/)).toBeTruthy();
    vi.mocked(api.milRs485Run).mockResolvedValue({ ...result, sent_hex: 'zz' });
    await click('Send and scope');
    expect(screen.getByText(/were not read back/)).toBeTruthy();
  });

  it('keeps the zoom while repeating and stops when the settings turn invalid or it closes', async () => {
    vi.useFakeTimers();
    const run = vi.spyOn(api, 'milRs485Run').mockResolvedValue({ ...result, session_id: null });
    const { unmount } = render(<MilRs485Card />);
    await click('Repeat');
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });
    fireEvent.change(screen.getByLabelText('DE (driver enable)'), { target: { value: '18' } });
    await act(async () => { await vi.advanceTimersByTimeAsync(600); });
    expect(screen.getByRole('button', { name: 'Repeat' })).toBeTruthy();
    fireEvent.change(screen.getByLabelText('DE (driver enable)'), { target: { value: '17' } });
    await click('Repeat');
    const calls = run.mock.calls.length;
    unmount();
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(run.mock.calls.length).toBe(calls);
  });

  it('falls back to the defaults when storage is unusable', () => {
    window.localStorage.setItem('msa_rs485_config', '{nonsense');
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('blocked'); });
    render(<MilRs485Card />);
    expect((screen.getByLabelText('Baud rate') as HTMLSelectElement).value).toBe('9600');
  });
});

describe('rs485 scope edges', () => {
  it('names every out-of-range setting', () => {
    const bad = (patch: Partial<typeof DEFAULT_CONFIG>) => configProblem({ ...DEFAULT_CONFIG, ...patch });
    expect(bad({ divider: 0 })).toMatch(/divider/);
    expect(bad({ threshold_v: 9 })).toMatch(/threshold/);
    expect(bad({ trigger_v: 0 })).toMatch(/trigger level/);
    expect(bad({ quiet_ms: 0 })).toMatch(/quiet time/);
    expect(bad({ max_ms: 1 })).toMatch(/longest capture/);
    expect(bad({ wait_s: 0 })).toMatch(/give-up/);
    expect(bad({ action: 'listen' })).toBeNull();
    expect(bad({ action: 'listen', trigger: false, window_ms: 50 })).toBeNull();
    expect(bad({ data_hex: 'zz' })).toMatch(/whole hex/);
    expect(bad({ data_hex: '00'.repeat(65) })).toMatch(/At most/);
  });

  it('handles flat, negative and badly framed data', () => {
    expect(range([-2, 5], [0.5])).toEqual([-2, 5]);
    expect(tracePath([1, 1], { start: 0, length: 2 }, 1, 1, 0, 10)).toMatch(/^M/);
    expect(tracePath(Array(3000).fill(1), { start: 0, length: 6000 }, 0, 1, 0, 10)).toMatch(/^M/);
    const only = [{ start_s: 0.1, end_s: 0.2, byte: 1, error: true }];
    expect(firstByteView(only, 1000, 100, 10_000).start).toBeGreaterThan(0);
  });
});

describe('rs485 client calls', () => {
  it('uses the bridge and monitor routes', async () => {
    vi.restoreAllMocks();
    const seen: string[] = [];
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      seen.push(`${init?.method ?? 'GET'} ${url}`);
      return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } });
    }));
    await api.milRs485Run(DEFAULT_CONFIG);
    await api.milRs485Bridge();
    await api.milRs485BridgeStart({} as any);
    await api.milRs485BridgeStop();
    await api.milRs485MonitorLog(3);
    await api.milRs485MonitorStart({} as any);
    await api.milRs485MonitorStop();
    await api.milRs485MonitorClear();
    expect(seen.map((line) => line.replace(/https?:\/\/[^/]+/, ''))).toEqual([
      'POST /api/mil/rs485/run', 'GET /api/mil/rs485/bridge', 'POST /api/mil/rs485/bridge/start',
      'POST /api/mil/rs485/bridge/stop', 'GET /api/mil/rs485/monitor?since=3&limit=500',
      'POST /api/mil/rs485/monitor/start', 'POST /api/mil/rs485/monitor/stop', 'POST /api/mil/rs485/monitor/clear',
    ]);
  });
});
