// @vitest-environment jsdom
// The monitor's send line (one frame per submit) and its CSV export.
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { Rs485Frame, Rs485MonitorStatus } from '../api/types';
import { useApp } from '../state/appStore';
import { Rs485Monitor, framesCsv } from './Rs485Monitor';

const running: Rs485MonitorStatus = {
  running: true, can_send: true, baud: 9600, mock: true, frames_total: 0, gaps: 0, error: null,
};
const config = { data_bits: 8, ro_pin: 3, di_pin: 1, de_pin: 2, re_pin: 2 } as never;

const frame = (extra: Partial<Rs485Frame> = {}): Rs485Frame => ({
  seq: 1, time: 1_700_000_000, t_s: -0.5, length: 2, data_hex: '01 02', text: 'ok', errors: 0,
  modbus: { label: '-label', crc_ok: true }, sent: false, ...extra,
});

beforeEach(() => {
  useApp.setState({ controlMode: true, toasts: [] });
  vi.spyOn(api, 'milRs485MonitorLog').mockResolvedValue({ ...running, frames: [], next_since: 0 });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('sending while monitoring', () => {
  const open = async () => {
    await act(async () => { render(<Rs485Monitor config={config} />); });
    fireEvent.change(screen.getByLabelText('Send while monitoring (hex)'), { target: { value: '01 02' } });
  };

  it('sends once when the form is submitted twice', async () => {
    let finish!: (value: Rs485MonitorStatus) => void;
    const send = vi.spyOn(api, 'milRs485MonitorSend')
      .mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
    await open();
    const form = screen.getByRole('button', { name: 'Send' }).closest('form')!;
    await act(async () => {
      fireEvent.submit(form);
      fireEvent.submit(form);
    });
    expect(send).toHaveBeenCalledTimes(1);
    await act(async () => { finish(running); });
  });

  it('disables the button while the request is pending, then frees it', async () => {
    let finish!: (value: Rs485MonitorStatus) => void;
    const send = vi.spyOn(api, 'milRs485MonitorSend')
      .mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }))
      .mockResolvedValue(running);
    await open();
    const button = screen.getByRole('button', { name: 'Send' }) as HTMLButtonElement;
    await act(async () => { fireEvent.click(button); });
    expect(button.disabled).toBe(true);
    await act(async () => { finish(running); });
    expect(button.disabled).toBe(false);
    await act(async () => { fireEvent.click(button); });
    expect(send).toHaveBeenCalledTimes(2);
  });

  it('frees the button after a failure', async () => {
    vi.spyOn(api, 'milRs485MonitorSend').mockRejectedValue(new Error('too long'));
    await open();
    const button = screen.getByRole('button', { name: 'Send' }) as HTMLButtonElement;
    await act(async () => { fireEvent.click(button); });
    expect(button.disabled).toBe(false);
    expect(useApp.getState().toasts.map((toast) => toast.message)).toEqual(['too long']);
  });
});

describe('framesCsv', () => {
  const dataRow = (csv: string) => csv.split('\n')[1];

  it.each(['=1+1', '+1', '-1', '@SUM(A1)', '\tx', '\rx'])('neutralises text starting with %j', (text) => {
    const row = dataRow(framesCsv([frame({ text, data_hex: text })]));
    expect(row).toContain(`"'${text}"`);
    expect(row.split(`"'${text}"`).length).toBe(3);   // both the hex and the text column
  });

  it('leaves normal text and the numeric columns alone', () => {
    const csv = framesCsv([frame({ text: 'a=b', data_hex: '0A -' })]);
    const row = dataRow(csv);
    expect(row).toContain(',"0A -",');
    expect(row).toContain(',"a=b",');
    expect(row).toContain(',-0.5,');                  // a negative number stays a number
    expect(row).toContain(',"-label",');              // the app's own Modbus label is not rewritten
    expect(row.endsWith(',received')).toBe(true);
  });

  it('still doubles quotes inside a neutralised field', () => {
    expect(dataRow(framesCsv([frame({ text: '=a"b' })]))).toContain(`"'=a""b"`);
  });
});
