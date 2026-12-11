// @vitest-environment jsdom
import { render, screen, cleanup, act, fireEvent } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { Rs485Result } from '../api/types';
import { useApp } from '../state/appStore';
import { framesCsv } from './Rs485Monitor';
import { MilRs485Card } from './MilRs485Card';
import {
  DEFAULT_CONFIG, clampView, configProblem, firstByteView, hexBytes, textToHex, tracePath,
} from './rs485Scope';

const result: Rs485Result = {
  mock: true, session_id: 's1', action: 'send', sample_rate: 100_000, baud: 9600, polarity: 'A>B is 1',
  a_v: Array.from({ length: 400 }, (_, i) => (i % 20 < 10 ? 3.5 : 1.5)),
  b_v: Array.from({ length: 400 }, (_, i) => (i % 20 < 10 ? 1.5 : 3.5)),
  ro: Array.from({ length: 400 }, (_, i) => (i % 20 < 10 ? 1 : 0)),
  bytes: [{ start_s: 0.0005, end_s: 0.0016, byte: 0x41, error: false }],
  ro_bytes: [{ start_s: 0.0005, end_s: 0.0016, byte: 0x41, error: false }],
  frames: null, sent_hex: '41', passed: true, warnings: [],
};

beforeEach(() => {
  window.localStorage.clear();
  useApp.setState({ controlMode: true });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

const click = (name: string) => act(async () => { fireEvent.click(screen.getByRole('button', { name })); });

describe('rs485 helpers', () => {
  it('parses and formats bytes', () => {
    expect(hexBytes('01 03 ff')).toEqual([1, 3, 255]);
    expect(hexBytes('1')).toBeNull();
    expect(hexBytes('zz')).toBeNull();
    expect(textToHex('Hi')).toBe('48 69');
  });

  it('names what the backend would refuse', () => {
    expect(configProblem(DEFAULT_CONFIG)).toBeNull();
    expect(configProblem({ ...DEFAULT_CONFIG, de_pin: 18 })).toMatch(/different pins/);
    expect(configProblem({ ...DEFAULT_CONFIG, b_adc: 1 })).toMatch(/different analog/);
    // RO is captured with any pair of analog inputs.
    expect(configProblem({ ...DEFAULT_CONFIG, a_adc: 3, b_adc: 4 })).toBeNull();
    expect(configProblem({ ...DEFAULT_CONFIG, di_pin: null })).toMatch(/DI pin/);
    expect(configProblem({ ...DEFAULT_CONFIG, data_hex: '' })).toMatch(/at least one/);
    expect(configProblem({ ...DEFAULT_CONFIG, trigger: false, action: 'listen', window_ms: 2 })).toMatch(/window/);
  });

  it('keeps the view inside the capture and bins long traces', () => {
    expect(clampView(1000, 990, 100)).toEqual({ start: 900, length: 100 });
    expect(clampView(1000, -5, 5000)).toEqual({ start: 0, length: 1000 });
    expect(firstByteView([], 100_000, 9600, 500)).toEqual({ start: 0, length: 500 });
    const long = Array.from({ length: 100_000 }, (_, i) => i % 2);
    const path = tracePath(long, { start: 0, length: long.length }, 0, 1, 0, 100);
    expect(path.split('L').length).toBeLessThan(2000);
    expect(tracePath([0, 1], { start: 0, length: 2 }, 0, 1, 0, 100)).toMatch(/^M.*L/);
  });
});

describe('MilRs485Card', () => {
  it('sends the config, shows the decode and opens the saved capture', async () => {
    const run = vi.spyOn(api, 'milRs485Run').mockResolvedValue(result);
    render(<MilRs485Card />);
    await click('Send and scope');
    expect(run).toHaveBeenCalledWith(expect.objectContaining({
      action: 'send', di_pin: 18, de_pin: 17, re_pin: 16, ro_pin: 15, save: false,
    }));
    expect(screen.getByText(/SIMULATED PASS/)).toBeTruthy();
    expect(screen.getByRole('img', { name: /RS-485 scope/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Open in Capture view' })).toBeTruthy();
    await click('Zoom in');
    await click('Whole capture');
  });

  it('lets each data pin be changed and remembers it', async () => {
    const run = vi.spyOn(api, 'milRs485Run').mockResolvedValue(result);
    const { unmount } = render(<MilRs485Card />);
    fireEvent.change(screen.getByLabelText('DI (driver input)'), { target: { value: '3' } });
    fireEvent.change(screen.getByLabelText('RE (receiver enable)'), { target: { value: '' } });
    unmount();
    render(<MilRs485Card />);
    await click('Send and scope');
    expect(run).toHaveBeenCalledWith(expect.objectContaining({ di_pin: 3, re_pin: null }));
  });

  it('waits for a signal by default and offers a fixed window instead', async () => {
    const run = vi.spyOn(api, 'milRs485Run').mockResolvedValue(result);
    render(<MilRs485Card />);
    fireEvent.change(screen.getByLabelText('Trigger when A − B exceeds (V)'), { target: { value: '1.5' } });
    await click('Send and scope');
    expect(run).toHaveBeenCalledWith(expect.objectContaining({ trigger: true, trigger_v: 1.5, quiet_ms: 5 }));
    fireEvent.change(screen.getByLabelText('Capture'), { target: { value: 'window' } });
    expect(screen.queryByLabelText('Trigger when A − B exceeds (V)')).toBeNull();
  });

  it('starts the monitor and logs the frames it reads', async () => {
    const status = { running: true, baud: 9600, mock: true, frames_total: 1, gaps: 0, error: null };
    const frame = {
      seq: 1, time: 1_700_000_000.25, t_s: 0.25, length: 2, data_hex: '68 69', text: 'hi', errors: 0,
      modbus: { label: 'short (2 bytes)', crc_ok: false },
    };
    vi.spyOn(api, 'milRs485MonitorLog')
      .mockResolvedValueOnce({ ...status, running: false, frames_total: 0, frames: [], next_since: 0 })
      .mockResolvedValue({ ...status, frames: [frame], next_since: 1 });
    const start = vi.spyOn(api, 'milRs485MonitorStart').mockResolvedValue(status);
    render(<MilRs485Card />);
    await click('Start monitoring');
    expect(start).toHaveBeenCalledWith(expect.objectContaining({ ro_pin: 15, baud: 9600, gap_chars: 3.5, modbus: true }));
    expect(screen.getByRole('table', { name: 'RS-485 frame log' })).toBeTruthy();
    expect(screen.getByText('68 69')).toBeTruthy();
    expect(framesCsv([frame]).split('\n')[1]).toBe('1,2023-11-14T22:13:20.250Z,0.25,2,0,"68 69","short (2 bytes)","hi",received');
    expect(framesCsv([{ ...frame, sent: true }]).split('\n')[1]).toMatch(/,sent$/);
  });

  it('blocks a run on a pin clash', () => {
    render(<MilRs485Card />);
    fireEvent.change(screen.getByLabelText('DE (driver enable)'), { target: { value: '18' } });
    expect(screen.getByText(/different pins/)).toBeTruthy();
    expect((screen.getByRole('button', { name: 'Send and scope' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('repeats without saving until stopped, and stops on an error', async () => {
    vi.useFakeTimers();
    const run = vi.spyOn(api, 'milRs485Run').mockResolvedValue({ ...result, session_id: null });
    render(<MilRs485Card />);
    await click('Repeat');
    await act(async () => { await vi.advanceTimersByTimeAsync(600); });
    expect(run.mock.calls.length).toBeGreaterThan(1);
    expect(run.mock.calls.every(([body]) => body.save === false)).toBe(true);
    await click('Stop repeating');
    const stopped = run.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(run.mock.calls.length).toBe(stopped);

    run.mockRejectedValue(new Error('capture running'));
    await click('Repeat');
    expect(screen.getByRole('button', { name: 'Repeat' })).toBeTruthy();
  });
});
