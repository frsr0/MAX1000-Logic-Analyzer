// @vitest-environment jsdom
// The failures a review found: refused-but-hidden settings, unreadable errors,
// bad saved settings, and a bus held by something this page did not start.
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { Rs485BridgeStatus, Rs485Frame, Rs485MonitorStatus, Rs485Result } from '../api/types';
import { useApp } from '../state/appStore';
import { MilRs485Card } from './MilRs485Card';
import { Rs485Monitor } from './Rs485Monitor';
import { DEFAULT_CONFIG, configProblem, requestConfig, restoreConfig } from './rs485Scope';

const bridge: Rs485BridgeStatus = {
  running: false, port: null, baud: null, mock: false, tx_bytes: 0, rx_bytes: 0,
  rx_errors: 0, dropped: 0, last_rx_hex: '', error: null,
} as Rs485BridgeStatus;
const monitor: Rs485MonitorStatus = {
  running: false, baud: null, mock: false, frames_total: 0, gaps: 0, error: null,
};
const frame: Rs485Frame = {
  seq: 1, time: 1, t_s: 0, length: 1, data_hex: '05', text: '.', errors: 0, modbus: null, data_bits: 4,
};
const result = {
  mock: true, session_id: null, action: 'send', sample_rate: 100000, baud: 9600, data_bits: 8,
  polarity: 'A>B is 1', a_v: [3, 3, 1, 1], b_v: [1, 1, 3, 3], ro: null, bytes: [], ro_bytes: null,
  frames: null, sent_hex: '55', passed: true, warnings: [], triggered: true, reply: null,
  reply_after_ms: null,
} as unknown as Rs485Result;

let log: ReturnType<typeof vi.spyOn>;
let toast: ReturnType<typeof vi.fn>;

beforeEach(() => {
  window.localStorage.clear();
  toast = vi.fn();
  useApp.setState({ controlMode: true, toast: toast as any, milBadges: {} });
  vi.spyOn(api, 'milRs485Bridge').mockResolvedValue(bridge);
  log = vi.spyOn(api, 'milRs485MonitorLog').mockResolvedValue({ ...monitor, frames: [], next_since: 0 });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

const set = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe('settings the user cannot see', () => {
  it('do not reach the backend as they are', () => {
    const listen = { ...DEFAULT_CONFIG, action: 'listen' as const, trigger: false, data_bits: 7, reply_ms: 0, max_ms: 0 };
    expect(configProblem(listen)).toBeNull();
    expect(requestConfig(listen)).toMatchObject({ data_hex: '', reply_ms: 200, max_ms: 500, window_ms: 100 });
    expect(requestConfig({ ...listen, trigger: true, window_ms: 1 })).toMatchObject({ window_ms: 100, max_ms: 0 });
    const exchange = { ...DEFAULT_CONFIG, action: 'exchange' as const, reply_ms: 7 };
    expect(requestConfig(exchange)).toMatchObject({ reply_ms: 7, data_hex: DEFAULT_CONFIG.data_hex });
  });

  it('refuses a message longer than the longest capture', () => {
    const slow = { ...DEFAULT_CONFIG, baud: 50, data_hex: '0102030405' };
    expect(configProblem(slow)).toMatch(/longer than the longest capture/);
    expect(configProblem({ ...slow, trigger: false })).toBeNull();
    // An exchange has almost no idle tail; a send has 20 bits of it.
    const close = { ...DEFAULT_CONFIG, baud: 300, data_hex: '0102030405', stop_bits: 1.5, max_ms: 270 };
    expect(configProblem(close)).toMatch(/longer than/);
    expect(configProblem({ ...close, action: 'exchange' })).toBeNull();
  });
});

describe('saved settings', () => {
  it('drops values the app could not have saved', () => {
    expect(restoreConfig(null)).toEqual(DEFAULT_CONFIG);
    expect(restoreConfig('x')).toEqual(DEFAULT_CONFIG);
    const kept = restoreConfig({
      a_adc: 5, b_adc: 3, data_hex: null, threshold_v: null, di_pin: 99, de_pin: null, re_pin: 'x',
      lead_bits: 4, trail_bits: 'x', action: 'dance', baud: 19200, trigger: false, unknown: 1,
    });
    expect(kept).toEqual({ ...DEFAULT_CONFIG, b_adc: 3, de_pin: null, lead_bits: 4, baud: 19200, trigger: false });
  });

  it('opens with a broken saved value', async () => {
    window.localStorage.setItem('msa_rs485_config', '{"a_adc":5,"data_hex":null}');
    await act(async () => { render(<MilRs485Card />); });
    expect(screen.getByLabelText('A analog input')).toBeTruthy();
  });

  it('keeps an emptied number box empty and says so', async () => {
    await act(async () => { render(<MilRs485Card />); });
    set('Decode threshold (V)', '');
    expect((screen.getByLabelText('Decode threshold (V)') as HTMLInputElement).value).toBe('');
    expect(screen.getByText('The threshold must be 0 to 5 V.')).toBeTruthy();
    set('Decode threshold (V)', '0.4');
    set('Frame gap (characters)', '');
    expect((screen.getByRole('button', { name: 'Start monitoring' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('draws the trace with the threshold it was decoded at', async () => {
    vi.spyOn(api, 'milRs485Run').mockResolvedValue(result);
    await act(async () => { render(<MilRs485Card />); });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send and scope' })); });
    const lines = () => Array.from(document.querySelectorAll('.rs485-scope line')).map((l) => l.getAttribute('y1'));
    const before = lines();
    set('Decode threshold (V)', '1.5');
    expect(lines()).toEqual(before);
  });
});

describe('a bus held from elsewhere', () => {
  it('shows a monitor and a bridge started over MCP, with a badge', async () => {
    vi.useFakeTimers();
    await act(async () => { render(<MilRs485Card />); });
    expect(useApp.getState().milBadges.rs485).toBeUndefined();
    log.mockResolvedValue({ ...monitor, running: true, baud: 9600, frames: [], next_since: 0 });
    await act(async () => { await vi.advanceTimersByTimeAsync(3100); });
    expect(screen.getByRole('button', { name: 'Stop monitoring' })).toBeTruthy();
    expect(useApp.getState().milBadges.rs485).toBe('monitoring');
    log.mockResolvedValue({ ...monitor, frames: [], next_since: 0 });
    vi.mocked(api.milRs485Bridge).mockResolvedValue({ ...bridge, running: true, port: 'mcp', baud: 9600 });
    await act(async () => { await vi.advanceTimersByTimeAsync(3100); });
    expect(useApp.getState().milBadges.rs485).toBe('bridging');
  });
});

describe('the monitor log', () => {
  it('exports every kept frame and says when it cannot', async () => {
    log.mockResolvedValue({ ...monitor, frames: [frame], next_since: 1, frames_total: 1 });
    const url = vi.fn(() => 'blob:x');
    Object.assign(URL, { createObjectURL: url, revokeObjectURL: vi.fn() });
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    await act(async () => { render(<Rs485Monitor config={DEFAULT_CONFIG} show={['bin']} />); });
    // The frame keeps the width it was heard at, and has no Modbus column.
    expect(screen.getByText('0101')).toBeTruthy();
    expect(screen.queryByRole('columnheader', { name: 'Modbus' })).toBeNull();
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Export CSV' })); });
    expect(log).toHaveBeenLastCalledWith(0, 5000);
    expect(url).toHaveBeenCalled();
    log.mockRejectedValue(new Error('offline'));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Export CSV' })); });
    expect(toast).toHaveBeenCalledWith('error', 'offline');
  });
});

describe('errors and storage', () => {
  it('reads a list of validation problems as sentences', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({
      detail: [{ loc: ['body'], msg: 'Value error, Sending needs a DI pin' }, { loc: ['body', 'baud'], msg: 'Too low' }, { msg: 'Odd' }],
    }), { status: 422 })));
    await expect(api.milRs485Run(DEFAULT_CONFIG)).rejects.toThrow('Sending needs a DI pin; baud: Too low; Odd');
    vi.unstubAllGlobals();
  });

  it('opens an app when storage is blocked', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('blocked'); });
    useApp.getState().setMilApp('rs485');
    expect(useApp.getState().milApp).toBe('rs485');
    useApp.getState().setMilApp(null);
  });
});
