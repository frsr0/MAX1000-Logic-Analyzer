// @vitest-environment jsdom
import { render, screen, cleanup, act, fireEvent } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { Rs485Result } from '../api/types';
import { useApp } from '../state/appStore';
import { MilRs485Card } from './MilRs485Card';
import { DEFAULT_CONFIG, configProblem, hexWords, toHex, uartFormat } from './rs485Scope';

const status = { running: false, mock: false, frames_total: 0, gaps: 0, error: null, baud: 9600 };

beforeEach(() => {
  window.localStorage.clear();
  useApp.setState({ controlMode: true, toast: vi.fn() });
  vi.spyOn(api, 'milRs485Bridge').mockResolvedValue({
    ...status, port: null, tx_bytes: 0, rx_bytes: 0, rx_errors: 0, dropped: 0, last_tx_hex: '', last_rx_hex: '',
  });
  vi.spyOn(api, 'milRs485MonitorLog').mockResolvedValue({ ...status, frames: [], next_since: 0 });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const click = (name: string) => act(async () => { fireEvent.click(screen.getByRole('button', { name })); });
const set = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe('RS-485 serial formats', () => {
  it('reads and checks words', () => {
    expect(hexWords(' 101  3 a5 ', 9)).toEqual([0x101, 3, 0xa5]);
    expect(hexWords('101,3', 9)).toBeNull();
    expect(toHex([0x101, 3], 9)).toBe('101 003');
    const bad = (patch: Partial<typeof DEFAULT_CONFIG>) => configProblem({ ...DEFAULT_CONFIG, ...patch });
    expect(bad({ baud: 40 })).toMatch(/baud rate/);
    expect(bad({ baud: 9600.5 })).toMatch(/baud rate/);
    expect(bad({ data_bits: 9, data_hex: '1,2' })).toMatch(/Over 8 data bits/);
    expect(bad({ data_bits: 9, data_hex: '3FF' })).toMatch(/0 to 1FF/);
    expect(bad({ data_hex: '00'.repeat(64), parity: 'even', stop_bits: 1.5 })).toMatch(/Too many words/);
    expect(bad({ data_bits: 9, data_hex: '101 003' })).toBeNull();
    expect(bad({ data_bits: 32, data_hex: 'FFFFFFFF' })).toBeNull();
    expect(bad({ data_bits: 33 })).toMatch(/Data bits/);
    expect(bad({ start_bits: 0 })).toMatch(/Start bits/);
    expect(bad({ stop_bits: 0.75 })).toMatch(/Stop bits/);
    expect(bad({ word_gap_bits: -1 })).toMatch(/gap between words/);
    expect(bad({ lead_bits: 401 })).toMatch(/before and after/);
    expect(bad({ data_hex: '0000', lead_bits: 400, trail_bits: 400, word_gap_bits: 200, stop_bits: 16 }))
      .toMatch(/Too many words/);
    expect(toHex([0x1234], 16)).toBe('1234');
    expect(Object.keys(uartFormat(DEFAULT_CONFIG))).toHaveLength(10);
  });

  it('sends nine bit words and shows them, with Modbus and the COM bridge off', async () => {
    const result: Rs485Result = {
      mock: true, session_id: null, action: 'send', sample_rate: 100_000, baud: 19200, data_bits: 9,
      polarity: 'A>B is 1', a_v: Array(400).fill(3), b_v: Array(400).fill(1), ro: Array(400).fill(1),
      bytes: [{ start_s: 0.0001, end_s: 0.002, byte: 0x101, error: false }],
      ro_bytes: [{ start_s: 0.0001, end_s: 0.002, byte: 0x101, error: false }],
      frames: null, sent_hex: '101', passed: false, warnings: [],
    };
    const run = vi.spyOn(api, 'milRs485Run').mockResolvedValue(result);
    const monitor = vi.spyOn(api, 'milRs485MonitorStart').mockResolvedValue(status);
    render(<MilRs485Card />);
    set('Data bits', '9');
    set('Start bits', '2');
    set('Gap between words (bits)', '3');
    set('Driver idle before (bits)', '5');
    set('Driver idle after (bits)', '5');
    set('Driver idle after (bits)', '');
    set('Baud rate', '19200');
    set('Stop bits', '1.5');
    set('Parity', 'space');
    set('Bit order', 'msb');
    set('Logic levels', 'inverted');
    set('Words to send (hex)', '101');
    await click('Send and scope');
    const format = { baud: 19200, data_bits: 9, parity: 'space', stop_bits: 1.5, bit_order: 'msb', invert: true,
      start_bits: 2, word_gap_bits: 3, lead_bits: 5, trail_bits: null };
    expect(run).toHaveBeenCalledWith(expect.objectContaining({ ...format, data_hex: '101' }));
    expect(screen.getAllByText('101').length).toBeGreaterThan(1);
    expect((screen.getByLabelText('Decode Modbus RTU frames') as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: 'Start bridge' }) as HTMLButtonElement).disabled).toBe(true);
    await click('Start monitoring');
    expect(monitor).toHaveBeenCalledWith(expect.objectContaining({ ...format, modbus: false }));
    set('Logic levels', 'normal');
    set('Baud rate', '');
    expect(screen.getByText(/baud rate must be/)).toBeTruthy();
  });

  it('sends, waits and shows the reply', async () => {
    const base: Rs485Result = {
      mock: true, session_id: null, action: 'exchange', sample_rate: 100_000, baud: 9600, data_bits: 8,
      polarity: 'A>B is 1', a_v: Array(400).fill(3), b_v: Array(400).fill(1), ro: null, bytes: [],
      ro_bytes: null, frames: null, sent_hex: '01', passed: true, warnings: [],
      reply: [{ start_s: 0.001, end_s: 0.002, byte: 0x4f, error: false },
        { start_s: 0.002, end_s: 0.003, byte: 0x01, error: false }],
      reply_after_ms: 5.1,
    };
    const run = vi.spyOn(api, 'milRs485Run').mockResolvedValue(base);
    render(<MilRs485Card />);
    set('Action', 'exchange');
    set('Capture', 'window');
    set('Wait for a reply (ms)', '300');
    await click('Send and receive');
    expect(run).toHaveBeenCalledWith(expect.objectContaining({ action: 'exchange', reply_ms: 300 }));
    expect(screen.getByText('4F 01')).toBeTruthy();
    expect(screen.getByText('O.')).toBeTruthy();
    run.mockResolvedValue({ ...base, reply: [] });
    await click('Send and receive');
    expect(screen.getByText('Nothing answered.')).toBeTruthy();
    run.mockResolvedValue({ ...base, reply: [], passed: false });
    await click('Send and receive');
    expect(screen.getByText(/no reply can be told apart/)).toBeTruthy();
    set('Wait for a reply (ms)', '0');
    expect(screen.getByText(/reply wait must be/)).toBeTruthy();
  });
});
