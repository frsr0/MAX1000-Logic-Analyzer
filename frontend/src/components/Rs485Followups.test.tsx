// @vitest-environment jsdom
// Sending while monitoring, decoding and saving a run afterwards, the
// Auto-baud hint and generator pins by name.
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { DecoderDescription, DecoderInstance, Rs485Result } from '../api/types';
import { GeneratorPage } from '../pages/GeneratorPage';
import { DecoderPanel } from '../panels/DecoderPanel';
import { useApp } from '../state/appStore';
import { session } from '../test/session';
import { MilRs485Card } from './MilRs485Card';

const result: Rs485Result = {
  mock: true, session_id: null, capture_id: 'cap1', action: 'send', sample_rate: 100_000, baud: 9600,
  polarity: 'A>B is 1', a_v: Array.from({ length: 400 }, () => 3.5), b_v: Array.from({ length: 400 }, () => 1.5),
  ro: null, bytes: [{ start_s: 0.0005, end_s: 0.0016, byte: 0x41, error: false }], ro_bytes: null,
  frames: null, sent_hex: '41', passed: true, warnings: [],
};

beforeEach(() => {
  window.localStorage.clear();
  useApp.setState({ controlMode: true, toasts: [] });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

const click = (name: string) => act(async () => { fireEvent.click(screen.getByRole('button', { name })); });
const pause = () => act(async () => { await vi.advanceTimersByTimeAsync(500); });
const baud = (value: string) => fireEvent.change(screen.getByLabelText('Baud rate'), { target: { value } });
const transcript = () => screen.getByRole('table', { name: 'RS-485 transcript' }).textContent;
const toasts = () => useApp.getState().toasts.map((toast) => toast.message);

describe('a run decoded and saved afterwards', () => {
  const ran = async () => {
    vi.useFakeTimers();
    const run = vi.spyOn(api, 'milRs485Run').mockResolvedValue(result);
    render(<MilRs485Card />);
    await click('Send and scope');
    return run;
  };

  it('decodes the same capture again when the format changes', async () => {
    const decode = vi.spyOn(api, 'milRs485Decode').mockResolvedValue(
      { ...result, baud: 4800, passed: false, bytes: [{ ...result.bytes[0], byte: 0x7e }] });
    const run = await ran();
    await pause();
    expect(decode).not.toHaveBeenCalled();
    baud('4800');
    await pause();
    expect(decode).toHaveBeenCalledWith('cap1', expect.objectContaining({ baud: 4800, save: false, data_hex: '' }));
    expect(run).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/4800 baud/)).toBeTruthy();
    // The run's transcript line is replaced, not added to.
    expect(screen.getAllByText('TX')).toHaveLength(1);
    expect(transcript()).toContain('did not read back');
  });

  it('leaves a cleared transcript empty', async () => {
    vi.spyOn(api, 'milRs485Decode').mockResolvedValue(result);
    await ran();
    await click('Clear transcript');
    baud('4800');
    await pause();
    expect(screen.queryByRole('table', { name: 'RS-485 transcript' })).toBeNull();
  });

  it('says why a capture cannot be decoded that way', async () => {
    const decode = vi.spyOn(api, 'milRs485Decode').mockRejectedValue(new Error('too slow: capture again'));
    await ran();
    baud('230400');
    await pause();
    expect(screen.getByText('too slow: capture again')).toBeTruthy();
    expect(toasts()).toEqual([]);
    await pause();
    expect(decode).toHaveBeenCalledTimes(1);
  });

  it('waits for control and a usable format before decoding again', async () => {
    const decode = vi.spyOn(api, 'milRs485Decode').mockResolvedValue(result);
    await ran();
    baud('1');
    await pause();
    act(() => useApp.setState({ controlMode: false }));
    baud('4800');
    await pause();
    expect(decode).not.toHaveBeenCalled();
    act(() => useApp.setState({ controlMode: true }));
    await pause();
    expect(decode).toHaveBeenCalledTimes(1);
  });

  it('saves a session only when asked', async () => {
    const decode = vi.spyOn(api, 'milRs485Decode').mockRejectedValueOnce(new Error('gone'))
      .mockResolvedValue({ ...result, session_id: 's9' });
    await ran();
    await click('Save as session');
    expect(toasts()).toEqual(['gone']);
    await click('Save as session');
    expect(decode).toHaveBeenLastCalledWith('cap1', expect.objectContaining({ save: true }));
    expect(screen.getByRole('button', { name: 'Open in Capture view' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Save as session' })).toBeNull();
  });

  it('drops a late answer once a newer run has started', async () => {
    let answer!: (value: Rs485Result) => void;
    let refuse!: (reason: Error) => void;
    vi.spyOn(api, 'milRs485Decode')
      .mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }))
      .mockImplementationOnce(() => new Promise((_, reject) => { refuse = reject; }));
    await ran();
    baud('4800');
    await pause();
    await click('Send and scope');
    await act(async () => { answer({ ...result, baud: 1234 }); });
    expect(screen.queryByText(/1234 baud/)).toBeNull();
    await click('Save as session');
    await click('Send and scope');
    await act(async () => { refuse(new Error('late')); });
    expect(toasts()).toEqual([]);
  });
});

describe('sending while the monitor runs', () => {
  const running = { running: true, can_send: true, baud: 9600, mock: true, frames_total: 1, gaps: 0, error: null };

  it('has a line to send from', async () => {
    vi.spyOn(api, 'milRs485MonitorLog').mockResolvedValue({ ...running, next_since: 1, frames: [{
      seq: 1, time: 1_700_000_000, t_s: 0, length: 1, data_hex: '01', text: '.', errors: 0, modbus: null, sent: true,
    }] });
    const send = vi.spyOn(api, 'milRs485MonitorSend').mockResolvedValueOnce(running)
      .mockRejectedValue(new Error('too long'));
    await act(async () => { render(<MilRs485Card />); });
    expect(screen.getByRole('table', { name: 'RS-485 frame log' }).textContent).toContain('sent');
    fireEvent.change(screen.getByLabelText('Send while monitoring (hex)'), { target: { value: '01 02' } });
    await click('Send');
    expect(send).toHaveBeenCalledWith('01 02');
    await click('Send');
    expect(toasts()).toEqual(['too long']);
  });

  it('is not offered by a listen-only monitor', async () => {
    vi.spyOn(api, 'milRs485MonitorLog').mockResolvedValue({ ...running, can_send: false, frames: [], next_since: 0 });
    await act(async () => { render(<MilRs485Card />); });
    expect(screen.queryByLabelText('Send while monitoring (hex)')).toBeNull();
  });
});

describe('the UART Auto-baud hint', () => {
  const uart: DecoderDescription = { id: 'uart', name: 'UART', description: '', consumes: null, channels: [], settings: [
    { key: 'auto_baud', name: 'Auto-baud', type: 'bool', default: false, help: '' },
  ] };
  const instance = (extra: Partial<DecoderInstance>): DecoderInstance => ({ id: 'd1', decoder_id: 'uart', name: 'UART',
    enabled: true, channels: { rx: 'd0' }, settings: {}, status: 'done', event_count: 10, warning_count: 0, ...extra });
  const show = (decoders: DecoderInstance[]) => {
    useApp.setState({ activeSession: { ...session(), decoders }, decoderTypes: [uart],
      refreshActiveSession: vi.fn(async () => {}) });
    render(<DecoderPanel />);
  };

  it('offers Auto-baud when most of a decode failed', async () => {
    const patch = vi.spyOn(api, 'patchDecoder').mockResolvedValueOnce(instance({}))
      .mockRejectedValue(new Error('locked'));
    const run = vi.spyOn(api, 'runDecoder').mockResolvedValue({} as never);
    show([instance({ quality_score: 0.4 })]);
    expect(screen.getByText(/Many of these bytes have errors/)).toBeTruthy();
    await click('Try Auto-baud');
    expect(patch).toHaveBeenCalledWith(expect.anything(), 'd1', { settings: { auto_baud: true } });
    expect(run).toHaveBeenCalled();
    await click('Try Auto-baud');
    expect(toasts()).toEqual(['locked']);
  });

  it('says so when nothing was decoded', () => {
    show([instance({ event_count: 0 })]);
    expect(screen.getByText(/Nothing was decoded/)).toBeTruthy();
  });

  it('stays quiet for a good decode, and one already on Auto-baud', () => {
    show([instance({}), instance({ id: 'd2', event_count: 0, settings: { auto_baud: true } })]);
    expect(screen.queryByRole('button', { name: 'Try Auto-baud' })).toBeNull();
  });

  it('mentions Auto-baud while a UART decoder is being added', async () => {
    show([]);
    await click('+ Add decoder');
    expect(screen.getByText(/Tick Auto-baud/)).toBeTruthy();
    fireEvent.click(screen.getByRole('checkbox'));
    expect(screen.queryByText(/Tick Auto-baud/)).toBeNull();
  });
});

describe('generator pins by name', () => {
  it('names board and sensor pins', async () => {
    useApp.setState({ status: { device_connected: true, device_kind: 'mock' } as never });
    vi.spyOn(api, 'generatorCapabilities').mockResolvedValue({ protocols: ['uart', 'rs485', 'spi'], routes: [] } as never);
    vi.spyOn(api, 'generatorStatus').mockRejectedValue(new Error('offline'));
    await act(async () => { render(<GeneratorPage />); });
    const choose = (value: string) => fireEvent.change(screen.getByLabelText('Generator protocol'), { target: { value } });
    choose('rs485');
    const de = screen.getByLabelText('Optional DE pin') as HTMLSelectElement;
    expect([...de.options].map((option) => option.text)).toEqual(
      expect.arrayContaining(['None (internal timing)', 'PIO_01 (PMOD/1)', 'Sensor SCL']));
    fireEvent.change(de, { target: { value: '25' } });
    expect(de.value).toBe('25');
    choose('spi');
    const cs = screen.getByLabelText('CS pin') as HTMLSelectElement;
    fireEvent.change(cs, { target: { value: '5' } });
    expect((screen.getByLabelText('CS capture channel') as HTMLSelectElement).value).toBe('14');
    fireEvent.change(cs, { target: { value: '' } });
    expect((screen.getByLabelText('CS capture channel') as HTMLSelectElement).value).toBe('');
    fireEvent.change(de, { target: { value: '' } });
  });
});
