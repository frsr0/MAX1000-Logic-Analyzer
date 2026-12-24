// @vitest-environment jsdom
// The Modbus request form, where it is used, and the guard against repeating a write.
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { ModbusBuild, ModbusTransaction, Rs485Result } from '../api/types';
import { GeneratorPage } from '../pages/GeneratorPage';
import { useApp } from '../state/appStore';
import { MilRs485Card } from './MilRs485Card';
import { ModbusRequestForm } from './ModbusRequestForm';
import { Rs485Monitor } from './Rs485Monitor';
import { DEFAULT_FIELDS, isModbusWrite, requestFrom, wholeNumber } from './modbus';
import { DEFAULT_CONFIG, uartFormat } from './rs485Scope';

const READ = '01 03 00 00 00 0A C5 CD';
const WRITE = '11 06 00 01 00 03 9A 9B';

const built = (frame_hex: string, more: Partial<ModbusBuild> = {}): ModbusBuild => ({
  frame_hex, length: 8, limit: 64, writes: false, broadcast: false,
  breakdown: [{ name: 'Unit', hex: '01', text: 'unit 1' }], ...more,
});
const result = {
  mock: true, session_id: null, capture_id: 'c1', action: 'exchange', sample_rate: 100000, baud: 9600,
  data_bits: 8, polarity: 'A>B is 1', a_v: [3, 3, 1, 1], b_v: [1, 1, 3, 3], ro: null, bytes: [], ro_bytes: null,
  frames: null, sent_hex: '010300000001840a', passed: true, warnings: [], triggered: true, reply: [],
  reply_after_ms: null,
} as unknown as Rs485Result;
const transaction = (more: Partial<ModbusTransaction['reply']> = {}): ModbusTransaction => ({
  frame_hex: READ, result,
  reply: {
    status: 'ok', ok: true, message: 'Read registers 0 to 1', reply_hex: '01 03', simulated: true,
    values: [{ address: 0, value: 4096 }, { address: 1, value: 5 }], ...more,
  },
});

beforeEach(() => {
  window.localStorage.clear();
  useApp.setState(useApp.getInitialState(), true);
  useApp.setState({ controlMode: true, toast: vi.fn() as never, milBadges: {} });
  vi.spyOn(api, 'milRs485Bridge').mockResolvedValue({ running: false } as never);
  vi.spyOn(api, 'milRs485MonitorLog').mockResolvedValue({
    running: false, can_send: false, frames: [], next_since: 0, frames_total: 0, gaps: 0,
  } as never);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

const set = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const button = (name: string | RegExp) => screen.getByRole('button', { name }) as HTMLButtonElement;
const click = async (name: string | RegExp) => { await act(async () => { fireEvent.click(button(name)); }); };

/** Open the fold and let the preview be built. */
async function openForm() {
  const details = screen.getByText('Modbus request').closest('details')!;
  await act(async () => {
    details.open = true;
    fireEvent(details, new Event('toggle'));
  });
  await preview();
}
async function preview() {
  await act(async () => { await new Promise((done) => { setTimeout(done, 220); }); });
}

describe('helpers', () => {
  it('reads decimal and hex and builds each kind of request', () => {
    expect(wholeNumber(' 0x1F ')).toBe(31);
    expect(wholeNumber('10')).toBe(10);
    expect(wholeNumber('-1')).toBeNull();
    const f = { ...DEFAULT_FIELDS, unit: '0x11', address: '2' };
    expect(requestFrom(f)).toEqual({ unit: 17, function: 3, address: 2, quantity: 1 });
    expect(requestFrom({ ...f, unit: '' })).toMatch(/whole numbers/);
    expect(requestFrom({ ...f, address: 'x' })).toMatch(/whole numbers/);
    expect(requestFrom({ ...f, quantity: '' })).toMatch(/how many/);
    expect(requestFrom({ ...f, function: 5, coil: 0 })).toMatchObject({ value: 0 });
    expect(requestFrom({ ...f, function: 6, register: '0xFF' })).toMatchObject({ value: 255 });
    expect(requestFrom({ ...f, function: 6, register: '' })).toMatch(/value to write/);
    expect(requestFrom({ ...f, function: 16, values: '1, 0x2 3' })).toMatchObject({ values: [1, 2, 3] });
    expect(requestFrom({ ...f, function: 15, values: '' })).toMatch(/values to write/);
    expect(requestFrom({ ...f, function: 15, values: '1 a' })).toMatch(/values to write/);
  });

  it('knows a write by its shape', () => {
    const hex = (text: string) => text.split(' ').map((byte) => parseInt(byte, 16));
    expect(isModbusWrite(null)).toBe(false);
    expect(isModbusWrite(hex(READ))).toBe(false);
    expect(isModbusWrite(hex(WRITE))).toBe(true);
    expect(isModbusWrite(hex('11 05 00 AC FF 00 4E 8B'))).toBe(true);
    expect(isModbusWrite(hex('11 10 00 01 00 02 04 00 0A 01 02 C6 F0'))).toBe(true);
    expect(isModbusWrite(hex('11 0F 00 13 00 0A 02 CD 01 BF 0B'))).toBe(true);
    expect(isModbusWrite(hex('11 0F 00 13 00 0A 05 CD 01 BF 0B'))).toBe(false);
    expect(isModbusWrite(hex('11 06 00 01 00 03 9A'))).toBe(false);
    expect(isModbusWrite(hex('11 06 00 01 00 03 9A 9B 00'))).toBe(false);
    expect(isModbusWrite(hex('FF 06 00 01 00 03 9A 9B'))).toBe(false);
  });
});

describe('the client', () => {
  it('posts to the build and transact routes', async () => {
    const fetched = vi.fn(async () => new Response('{}', { headers: { 'content-type': 'application/json' } }));
    vi.stubGlobal('fetch', fetched);
    const request = { unit: 1, function: 3, address: 0, quantity: 1 };
    await api.milModbusBuild({ request, path: 'exchange', format: uartFormat(DEFAULT_CONFIG) });
    await api.milModbusTransact({ request, config: DEFAULT_CONFIG });
    expect(fetched.mock.calls.map((call: unknown[]) => call[0])).toEqual([
      expect.stringContaining('/api/mil/modbus/build'), expect.stringContaining('/api/mil/modbus/transact'),
    ]);
    vi.unstubAllGlobals();
  });
});

describe('the form', () => {
  it('builds only when open, shows the frame and fills the send box', async () => {
    const build = vi.spyOn(api, 'milModbusBuild').mockResolvedValue(built(READ, { broadcast: true }));
    const fill = vi.fn();
    render(<ModbusRequestForm path="monitor" format={uartFormat(DEFAULT_CONFIG)} onFill={fill} />);
    await preview();
    expect(build).not.toHaveBeenCalled();
    await openForm();
    expect(build).toHaveBeenCalledWith({
      request: { unit: 1, function: 3, address: 0, quantity: 1 }, path: 'monitor', format: uartFormat(DEFAULT_CONFIG),
    });
    expect(screen.getByText(READ)).toBeTruthy();
    expect(screen.getByText(/A broadcast/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /wait for reply/ })).toBeNull();
    await click('Fill send box');
    expect(fill).toHaveBeenCalledWith(READ);
    set('Unit id', 'x');
    expect(screen.getByText(/whole numbers/)).toBeTruthy();
    expect(button('Fill send box').disabled).toBe(true);
  });

  it('has boxes for each function, marks writes and shows a refusal', async () => {
    const build = vi.spyOn(api, 'milModbusBuild').mockRejectedValue(new Error('request: at most 27 registers'));
    render(<ModbusRequestForm path="generator" format={uartFormat(DEFAULT_CONFIG)} onFill={vi.fn()} />);
    await openForm();
    expect(screen.getByText('at most 27 registers')).toBeTruthy();
    expect(screen.getByText(/reply is read only in the RS-485 app/)).toBeTruthy();
    expect(screen.queryByText(/This changes the device/)).toBeNull();
    set('Function', '5');
    set('Coil', '0');
    expect(screen.getByText(/This changes the device/)).toBeTruthy();
    set('Function', '6');
    set('Register value', '7');
    set('Function', '15');
    set('Coil values (0 or 1)', '1 0');
    set('Function', '16');
    set('Register values', '8');
    set('Start address', '4');
    await preview();
    expect(build).toHaveBeenLastCalledWith(expect.objectContaining({
      request: { unit: 1, function: 16, address: 4, values: [8] },
    }));
    set('Function', '4');
    set('How many', '2');
  });

  it('drops a preview that arrives after the boxes changed or the form went away', async () => {
    const answers: ((value: ModbusBuild) => void)[] = [];
    const fails: ((error: Error) => void)[] = [];
    vi.spyOn(api, 'milModbusBuild').mockImplementation(() => new Promise((resolve, reject) => {
      answers.push(resolve);
      fails.push(reject);
    }));
    const view = render(<ModbusRequestForm path="monitor" format={uartFormat(DEFAULT_CONFIG)} onFill={vi.fn()} />);
    await openForm();
    set('How many', '2');
    await preview();
    await act(async () => { answers[0](built('AA')); });
    expect(screen.queryByText('AA')).toBeNull();
    set('How many', '3');
    await preview();
    await act(async () => { fails[1](new Error('late')); });
    expect(screen.queryByText('late')).toBeNull();
    view.unmount();
    await act(async () => { answers[2](built('BB')); });
  });

  it('sends once per press and shows the reply in words and values', async () => {
    vi.spyOn(api, 'milModbusBuild').mockResolvedValue(built(WRITE, { writes: true }));
    let finish: (value: ModbusTransaction) => void = () => {};
    const send = vi.fn(() => new Promise<ModbusTransaction>((resolve) => { finish = resolve; }));
    render(<ModbusRequestForm path="exchange" format={uartFormat(DEFAULT_CONFIG)} onFill={vi.fn()} onSend={send} />);
    await openForm();
    // Two presses before the screen is drawn again, then one after it.
    const press = button('Send and wait for reply');
    await act(async () => {
      press.click();
      press.click();
    });
    fireEvent.click(press);
    expect(send).toHaveBeenCalledTimes(1);
    await act(async () => { finish(transaction()); });
    expect(screen.getByRole('table', { name: 'Modbus values' }).textContent).toContain('0x1000');
    expect(screen.getByText(/SIMULATED/)).toBeTruthy();
    send.mockResolvedValueOnce(transaction({
      ok: false, status: 'no_reply', message: 'No reply', reply_hex: '', values: null, simulated: false,
    }));
    await click('Send and wait for reply');
    expect(screen.getByText(/No reply/)).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
    send.mockRejectedValueOnce(new Error('A test is using the hardware'));
    await click('Send and wait for reply');
    expect(screen.getByText('A test is using the hardware')).toBeTruthy();
    // A reply belongs to the request that asked for it.
    set('Function', '6');
    expect(screen.queryByText('A test is using the hardware')).toBeNull();
    expect(button('Write once and wait for reply').disabled).toBe(true);
  });
});

describe('the RS-485 app', () => {
  const run = () => vi.spyOn(api, 'milRs485Run').mockResolvedValue({ ...result, capture_id: undefined });

  it('runs a request as one exchange and shows the capture', async () => {
    vi.spyOn(api, 'milModbusBuild').mockResolvedValue(built(READ));
    const transact = vi.spyOn(api, 'milModbusTransact').mockResolvedValue(transaction());
    render(<MilRs485Card />);
    set('Action', 'listen');
    await openForm();
    await click('Send and wait for reply');
    expect(transact).toHaveBeenCalledWith({
      request: { unit: 1, function: 3, address: 0, quantity: 1 },
      config: expect.objectContaining({ action: 'exchange', data_hex: '', save: false }),
    });
    expect(screen.getByText(/HARDWARE|SIMULATED PASS/)).toBeTruthy();
    // Filling the box turns listening into an exchange.
    await click('Fill send box');
    expect((screen.getByLabelText('Action') as HTMLSelectElement).value).toBe('exchange');
    expect((screen.getByLabelText('Bytes to send (hex)') as HTMLInputElement).value).toBe(READ);
    set('Action', 'send');
    await click('Fill send box');
    expect((screen.getByLabelText('Action') as HTMLSelectElement).value).toBe('send');
  });

  it('does not repeat a write, or loop it in a fixed window, unless told to', async () => {
    run();
    render(<MilRs485Card />);
    set('Bytes to send (hex)', WRITE);
    expect(button('Repeat').disabled).toBe(true);
    expect(button('Send and scope').disabled).toBe(false);
    set('Capture', 'window');
    expect(button('Send and scope').disabled).toBe(true);
    expect(screen.getByText(/A fixed window loops the message/)).toBeTruthy();
    const allow = screen.getByLabelText('Allow this write to be sent more than once');
    fireEvent.click(allow);
    expect(button('Repeat').disabled).toBe(false);
    expect(button('Send and scope').disabled).toBe(false);
    fireEvent.click(allow);
    expect(button('Repeat').disabled).toBe(true);
    set('Action', 'listen');
    expect(screen.queryByLabelText('Allow this write to be sent more than once')).toBeNull();
  });

  it('stops repeating when the send box becomes a write', async () => {
    const spy = run();
    const toast = vi.fn();
    useApp.setState({ toast: toast as never });
    render(<MilRs485Card />);
    await click('Repeat');
    expect(spy).toHaveBeenCalledTimes(1);
    set('Bytes to send (hex)', WRITE);
    await act(async () => { await new Promise((done) => { setTimeout(done, 300); }); });
    expect(spy).toHaveBeenCalledTimes(1);
    expect(toast).toHaveBeenCalledWith('error', expect.stringContaining('Modbus write'));
    expect(button('Repeat')).toBeTruthy();
  });

  it('keeps repeating a write that was allowed', async () => {
    const spy = run();
    render(<MilRs485Card />);
    set('Bytes to send (hex)', WRITE);
    fireEvent.click(screen.getByLabelText('Allow this write to be sent more than once'));
    await click('Repeat');
    await act(async () => { await new Promise((done) => { setTimeout(done, 300); }); });
    expect(spy.mock.calls.length).toBeGreaterThan(1);
    await click('Stop repeating');
  });

  it('fills the monitor send box', async () => {
    vi.mocked(api.milRs485MonitorLog).mockResolvedValue({
      running: true, can_send: true, frames: [], next_since: 0, frames_total: 0, gaps: 0, baud: 9600,
    } as never);
    vi.spyOn(api, 'milModbusBuild').mockResolvedValue(built(READ));
    await act(async () => { render(<Rs485Monitor config={DEFAULT_CONFIG} />); });
    await openForm();
    await click('Fill send box');
    expect((screen.getByLabelText('Send while monitoring (hex)') as HTMLInputElement).value).toBe(READ);
  });
});

describe('the generator page', () => {
  beforeEach(() => {
    useApp.setState({ status: { device_connected: true, device_kind: 'mock' } as never, controlMode: true });
    vi.spyOn(api, 'generatorCapabilities').mockResolvedValue({
      protocols: ['uart', 'rs485', 'bitbang'], routes: [], status: {},
    } as never);
    vi.spyOn(api, 'bitbangPresets').mockResolvedValue({ presets: [] } as never);
    vi.spyOn(api, 'generatorStatus').mockResolvedValue({} as never);
  });

  it('fills the payload and will not repeat a write unasked', async () => {
    vi.spyOn(api, 'milModbusBuild').mockResolvedValue(built(WRITE, { writes: true }));
    render(<GeneratorPage />);
    await screen.findByRole('option', { name: 'RS485' });
    await openForm();
    await click('Fill send box');
    expect((screen.getByLabelText('Data hex') as HTMLInputElement).value).toBe(WRITE.replace(/ /g, ''));
    expect(button('Send pattern').disabled).toBe(false);
    for (const name of ['Stream continuously', 'Send and capture', 'Run sweep + capture']) {
      expect(button(name).disabled).toBe(true);
    }
    set('Generator protocol', 'rs485');
    fireEvent.click(screen.getByLabelText('Continuous'));
    expect(button('Send pattern').disabled).toBe(true);
    const allow = screen.getByLabelText('Allow this write to be sent more than once');
    fireEvent.click(allow);
    expect(button('Send pattern').disabled).toBe(false);
    expect(button('Stream continuously').disabled).toBe(false);
    fireEvent.click(allow);
    expect(button('Stream continuously').disabled).toBe(true);
    // The same bytes played by the bit banger's UART template are still a write.
    set('Generator protocol', 'bitbang');
    expect(screen.queryByText('Modbus request')).toBeNull();
    set('Protocol template', 'uart');
    expect(button('Stream continuously').disabled).toBe(true);
  });
});
