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
    expect(bad({ baud: 600 })).toMatch(/baud rate/);
    expect(bad({ baud: 9600.5 })).toMatch(/baud rate/);
    expect(bad({ data_bits: 9, data_hex: '1,2' })).toMatch(/9 data bits/);
    expect(bad({ data_bits: 9, data_hex: '3FF' })).toMatch(/0 to 1FF/);
    expect(bad({ data_hex: '00'.repeat(64), parity: 'even', stop_bits: 1.5 })).toMatch(/Too many words/);
    expect(bad({ data_bits: 9, data_hex: '101 003' })).toBeNull();
    expect(Object.keys(uartFormat(DEFAULT_CONFIG))).toHaveLength(6);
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
    set('Baud rate', '19200');
    set('Stop bits', '1.5');
    set('Parity', 'space');
    set('Bit order', 'msb');
    set('Logic levels', 'inverted');
    set('Words to send (hex)', '101');
    await click('Send and scope');
    const format = { baud: 19200, data_bits: 9, parity: 'space', stop_bits: 1.5, bit_order: 'msb', invert: true };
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
});
