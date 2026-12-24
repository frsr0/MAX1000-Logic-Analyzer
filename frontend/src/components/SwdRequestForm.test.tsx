// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import type { SwdReport, SwdReportRow } from '../api/types';
import { SwdRequestForm } from './SwdRequestForm';
import { SwdResults } from './SwdResults';
import {
  ADDRESSES, PRESETS, SWD_DEFAULT_CLOCK_HZ, hasWrite, listProblem, maxRequests, parseData, registerName,
  requestByte, routeProblem, shapeProblem, swdCaptureRate,
} from './swd';
import type { SwdRequest } from './swd';

afterEach(cleanup);

it('builds the published request bytes', () => {
  // Start bit in bit 0. DPIDR read by hand: 1, APnDP 0, RnW 1, A2 0, A3 0, parity 1, stop 0, park 1.
  const bytes = (ap: boolean, read: boolean) => ADDRESSES.map((addr) => requestByte(ap, read, addr));
  expect(bytes(false, true)).toEqual([0xa5, 0x8d, 0x95, 0xbd]);
  expect(bytes(false, false)).toEqual([0x81, 0xa9, 0xb1, 0x99]);
  expect(bytes(true, true)).toEqual([0x87, 0xaf, 0xb7, 0x9f]);
  expect(bytes(true, false)).toEqual([0xa3, 0x8b, 0x93, 0xbb]);
});

it('names registers by port and direction', () => {
  expect(ADDRESSES.map((a) => registerName(false, true, a))).toEqual(['DPIDR', 'CTRL/STAT', 'RESEND', 'RDBUFF']);
  expect(ADDRESSES.map((a) => registerName(false, false, a))).toEqual(['ABORT', 'CTRL/STAT', 'SELECT', 'TARGETSEL']);
  expect(registerName(true, true, 0xc)).toBe('AP (MEM bank 0: DRW)');
  expect(registerName(true, false, 8)).toBe('AP register');
  expect(registerName(false, true, 5)).toBe('not a register');
});

it('checks typed data and whole lists as the backend does', () => {
  expect(parseData(' 0xF0 ')).toBe(0xf0);
  expect(parseData('FFFFFFFF')).toBe(0xffffffff);
  for (const bad of ['', '0x', '1FFFFFFFF', '-1', 'xyz']) expect(parseData(bad)).toBeNull();
  expect(shapeProblem({})).toBe('SWD requests must be a list.');
  for (const [entry, message] of [
    [1, 'not an object'], [null, 'not an object'], [[], 'not an object'],
    [{ ap: 'false' }, 'true or false'], [{ read: 2 }, 'true or false'],
    [{ addr: 5 }, 'addr must be'], [{ addr: '4' }, 'addr must be'],
    [{ data: -1 }, 'data must be'], [{ data: 0x100000000 }, 'data must be'], [{ data: 'ab' }, 'data must be'],
    [{ data: 1.5 }, 'data must be'], [{ ack: 8 }, 'ack must be'],
  ] as const) expect(shapeProblem([{}, entry])).toContain(message);
  expect(shapeProblem([{ ap: 1, read: 0, addr: 12, data: 0xffffffff, ack: 7 }])).toBeNull();
  expect(listProblem([], 7)).toContain('at least one');
  expect(listProblem([], 4, true)).toBeNull();
  expect(listProblem(Array(7).fill({}), 7)).toBeNull();
  expect(listProblem(Array(8).fill({}), 7)).toContain('8 requests do not fit the generator: it holds 7');
});

it('counts anything that is not clearly a read as a write', () => {
  expect(hasWrite([{ read: true }, {}])).toBe(false);
  for (const read of [false, 0, '']) expect(hasWrite([{ read }])).toBe(true);
  expect(hasWrite('nonsense')).toBe(false);
  expect(hasWrite([null])).toBe(false);
});

it('has the limits of the two encoders', () => {
  // The same figures the backend tests pin against the driver and the encoder.
  expect(maxRequests({}, false)).toBe(7);
  expect(maxRequests({ jtag_to_swd: false }, false)).toBe(8);
  expect(maxRequests({ jtag_to_swd: 0 }, false)).toBe(8);
  // The same table as test_bit_banger_swd_limit, which checks it against the encoder.
  const limits: [Record<string, unknown>, number][] = [
    [{}, 7],
    [{ jtag_to_swd: false }, 8],
    [{ idcode_discovery: true }, 6],
    [{ idle_cycles: 0 }, 8],
    [{ jtag_to_swd: false, idle_cycles: 0 }, 9],
    [{ idle_cycles: 100 }, 2],
    [{ repeat: 2 }, 2],
    [{ line_reset_cycles: 8 }, 7],
    [{ line_reset_cycles: 100 }, 5],
    [{ turnaround_cycles: 4 }, 6],
    [{ jtag_to_swd: false, idle_cycles: 0, turnaround_cycles: 2, line_reset_cycles: 50 }, 9],
  ];
  for (const [extra, limit] of limits) expect([extra, maxRequests(extra, true)]).toEqual([extra, limit]);
  expect(maxRequests({ repeat: 100 }, true)).toBe(0);
});

const onChange = vi.fn();
const onProblem = vi.fn();

function Harness({ initial, limit = 7, discovery = false }: { initial?: unknown; limit?: number; discovery?: boolean }) {
  const [requests, setRequests] = useState<unknown>(initial);
  return (
    <SwdRequestForm requests={requests} limit={limit} discovery={discovery} onProblem={onProblem}
      onChange={(next) => { onChange(next); setRequests(next); }} />
  );
}

const last = () => onChange.mock.lastCall![0] as SwdRequest[];
const control = (name: string) => screen.getByLabelText(name) as HTMLSelectElement;
const change = (name: string, value: string) => fireEvent.change(control(name), { target: { value } });
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));

it('adds, edits, moves and removes rows and shows each request byte', () => {
  render(<Harness />);
  expect(screen.getByText('SWD needs at least one request.')).toBeTruthy();
  click('Add request');
  expect(last()).toEqual([{ ap: false, read: true, addr: 0, data: 0 }]);
  expect(screen.getByText('0xA5')).toBeTruthy();
  change('Request 1 register', '4');
  expect(last()[0].addr).toBe(4);
  expect(screen.getByText('0x8D')).toBeTruthy();
  click('Add request');
  click('Move request 2 up');
  expect(last().map((r) => r.addr)).toEqual([0, 4]);
  expect(screen.queryByText(/expects a DP read of DPIDR first/)).toBeNull();
  click('Move request 1 down');
  expect(last().map((r) => r.addr)).toEqual([4, 0]);
  expect(screen.getByText(/expects a DP read of DPIDR first/)).toBeTruthy();
  click('Remove request 1');
  expect(last().map((r) => r.addr)).toEqual([0]);
});

it('drops the register and data when the port or direction changes, and says so', () => {
  render(<Harness initial={[{ ap: false, read: false, addr: 8, data: 0xf0 }]} />);
  expect(control('Request 1 data (hex)').value).toBe('0x000000F0');
  expect(screen.getByText('changes the target')).toBeTruthy();
  change('Request 1 direction', 'read');
  expect(last()[0]).toEqual({ ap: false, read: true, addr: 0, data: 0 });
  expect(screen.getByRole('status').textContent).toContain('0x0 DPIDR and data cleared');
  expect(screen.queryByLabelText('Request 1 data (hex)')).toBeNull();
  change('Request 1 direction', 'write');
  expect(screen.getByRole('status').textContent).toContain('0x0 ABORT');
  change('Request 1 data (hex)', '12');
  expect(screen.queryByRole('status')).toBeNull();
  change('Request 1 port', 'ap');
  expect(last()[0]).toEqual({ ap: true, read: false, addr: 0, data: 0 });
  change('Request 1 port', 'dp');
  expect(last()[0].ap).toBe(false);
});

it('keeps data text as typed and refuses it until it is a 32-bit hex number', () => {
  render(<Harness initial={[{ read: false, addr: 4 }]} />);
  const data = () => control('Request 1 data (hex)');
  expect(data().value).toBe('0x00000000');
  change('Request 1 data (hex)', '0x5');
  expect(data().value).toBe('0x5');
  expect(last()[0].data).toBe(5);
  change('Request 1 data (hex)', '0x5g');
  expect(last()[0].data).toBe('0x5g');
  expect(data().getAttribute('aria-invalid')).toBe('true');
  expect(screen.getByText(/Request 1: data must be/)).toBeTruthy();
  fireEvent.blur(data());
  expect(data().value).toBe('0x5g');
  change('Request 1 data (hex)', '50000000');
  fireEvent.blur(data());
  expect(data().value).toBe('0x50000000');
});

it('fills the list from presets without sending anything', () => {
  render(<Harness />);
  click('Read DPIDR');
  expect(last()).toEqual(PRESETS[0].requests);
  click('Power up debug');
  expect(last().map((r) => [r.read, r.addr, r.data])).toEqual([[true, 0, 0], [false, 4, 0x50000000], [true, 4, 0]]);
  expect(screen.getByText(/writes CTRL\/STAT 0x50000000/)).toBeTruthy();
  click('Read AP IDR');
  expect(last().map((r) => [r.ap, r.read, r.addr, r.data])).toEqual(
    [[false, true, 0, 0], [false, false, 8, 0xf0], [true, true, 0xc, 0], [false, true, 0xc, 0]]);
  expect(screen.getByText(/AP reads are posted/)).toBeTruthy();
});

it('stops adding at the limit and shows a longer list as refused', () => {
  const { unmount } = render(<Harness initial={[{}, {}]} limit={2} />);
  expect(screen.getByTestId('swd-count').textContent).toBe('2 of 2 requests fit one burst');
  expect(screen.getByRole('button', { name: 'Add request' }).hasAttribute('disabled')).toBe(true);
  expect(screen.queryByText(/do not fit/)).toBeNull();
  unmount();
  render(<Harness initial={[{}, {}, {}]} limit={2} />);
  expect(screen.getByText(/3 requests do not fit the generator: it holds 2/)).toBeTruthy();
  cleanup();
  render(<Harness initial={[]} limit={4} discovery />);
  expect(screen.getByTestId('swd-count').textContent).toBe('1 of 5 requests fit one burst (IDCODE discovery included)');
});

it('keeps invalid JSON while it is typed and applies only valid requests', () => {
  onChange.mockClear();
  render(<Harness initial={[{ addr: 4 }]} />);
  const box = () => screen.getByLabelText('SWD requests (JSON)') as HTMLTextAreaElement;
  fireEvent.change(box(), { target: { value: '[{"addr":' } });
  expect(box().value).toBe('[{"addr":');
  expect(screen.getByText(/Not valid JSON/)).toBeTruthy();
  expect(onProblem).toHaveBeenLastCalledWith(expect.stringContaining('Not valid JSON'));
  fireEvent.blur(box());
  expect(box().value).toBe('[{"addr":');
  fireEvent.change(box(), { target: { value: '[{"addr":5}]' } });
  expect(screen.getByText(/addr must be/)).toBeTruthy();
  expect(onChange).not.toHaveBeenCalled();
  click('Discard the edit');
  expect(box().value).toContain('"addr": 4');
  expect(onProblem).toHaveBeenLastCalledWith(null);
  fireEvent.change(box(), { target: { value: '[{"read":false,"addr":8}]' } });
  expect(last()).toEqual([{ read: false, addr: 8 }]);
  expect(box().value).toBe('[{"read":false,"addr":8}]');
  expect(control('Request 1 register').value).toBe('8');
  fireEvent.blur(box());
  expect(box().value).toContain('\n');
  // another edit replaces a JSON edit that was never applied
  fireEvent.change(box(), { target: { value: 'junk' } });
  click('Read DPIDR');
  expect(box().value).toContain('"data": 0');
  expect(onProblem).toHaveBeenLastCalledWith(null);
});

it('shows what it can of a list that is not usable', () => {
  const { unmount } = render(<Harness initial={[{ addr: 5 }]} />);
  expect(control('Request 1 register').selectedOptions[0].textContent).toBe('5 is not a register');
  expect(screen.getByText('?')).toBeTruthy();
  unmount();
  for (const initial of ['text', [1]]) {
    render(<Harness initial={initial} />);
    expect(screen.queryByLabelText('Request 1 port')).toBeNull();
    expect(screen.getByRole('button', { name: 'Add request' }).hasAttribute('disabled')).toBe(true);
    cleanup();
  }
});

const row = (patch: Partial<SwdReportRow>): SwdReportRow => ({
  ap: false, read: true, addr: 0, register: 'DPIDR', request_byte: 0xa5, data: null, status: 'ok', ack: 1,
  value: 1, parity_ok: true, complete: true, dpidr: null, ...patch,
});
const report = (rows: SwdReportRow[], simulated = false): SwdReport =>
  ({ simulated, requests: rows.length, decoded: rows.length, rows });
const lines = () => screen.getAllByRole('listitem').map((item) => item.textContent);

it('shows one line per request, with the DPIDR fields and the simulation mark', () => {
  render(<SwdResults passed detail="PASS - x" report={report([
    row({ value: 0x2ba01477, dpidr: { designer: 0x23b, designer_name: 'Arm', part: 0xba, version: 1, revision: 2 } }),
    row({ read: false, addr: 4, register: 'CTRL/STAT', data: 0x50000000, value: null, parity_ok: null }),
  ], true)} />);
  expect(screen.getByRole('status').textContent).toContain('SIMULATED · All 2 requests were acknowledged OK.');
  expect(screen.getByRole('status').className).toContain('info');
  expect(lines()[0]).toContain('Read DP 0x0 DPIDR: OK, value 0x2BA01477, parity OK');
  expect(lines()[0]).toContain('Designer 0x23B (Arm), part 0xBA, version 1, revision 2');
  expect(lines()[1]).toBe('Write DP 0x4 CTRL/STAT = 0x50000000: OK');
});

it('says WAIT, FAULT, no answer, bad parity and short captures plainly', () => {
  const none = { value: null, parity_ok: null };
  render(<SwdResults passed detail="d" report={report([
    row({ status: 'wait', ack: 2, ...none }),
    row({ status: 'fault', ack: 4, ...none }),
    row({ status: 'no_answer', ack: 7, ...none }),
    row({ status: 'no_answer', ack: 7, read: false, addr: 0xc, register: 'TARGETSEL', data: 0, ...none }),
    row({ status: 'bad_ack', ack: 3, ap: true, ...none }),
    row({ value: 0x12, parity_ok: false,
      dpidr: { designer: 1, designer_name: null, part: 0, version: 0, revision: 0 } }),
    row({ complete: false, ...none }),
    row({ status: 'not_decoded', complete: false, ...none }),
  ])} />);
  const got = lines();
  expect(got[0]).toContain(': WAIT');
  expect(got[1]).toContain(': FAULT');
  expect(got[2]).toBe('Read DP 0x0 DPIDR: no target answered');
  expect(got[3]).toContain('TARGETSEL write is never acknowledged');
  expect(got[4]).toContain('Read AP 0x0 DPIDR: invalid ACK 0x3');
  expect(got[5]).toContain('value 0x00000012, parity ERROR');
  expect(got[5]).toContain('Designer 0x001, part 0x00');
  expect(got[6]).toContain('the capture ended before the data did');
  expect(got[7]).toContain('not in the capture');
  const panel = screen.getByRole('status').textContent!;
  expect(panel).toContain('0 of 8 requests were acknowledged OK.');
  expect(panel).toContain('1 of 8 requests are not in the capture');
  expect(panel).not.toContain('FFFFFFFF');
  expect(screen.getByRole('status').className).toContain('warning');
});

it('leads with no target when nothing answered, and marks a failed run', () => {
  render(<SwdResults passed={false} detail="FAIL - y"
    report={report([row({ status: 'no_answer', ack: 7, value: null, parity_ok: null })])} />);
  expect(screen.getByText('No target answered.')).toBeTruthy();
  expect(screen.getByRole('status').className).toContain('error');
});

it('says plainly that SWDIO stays low', () => {
  const low = 'SWDIO stays low: pull-up missing or line held';
  render(<SwdResults passed={false} detail="FAIL - z"
    report={report([row({ status: 'stuck_low', value: null, parity_ok: null })])} />);
  expect(screen.getByText(`${low}.`)).toBeTruthy();
  expect(lines()[0]).toBe(`Read DP 0x0 DPIDR: ${low}`);
});

it('checks the swd route pins and clock, and captures fast enough for it', () => {
  expect(SWD_DEFAULT_CLOCK_HZ).toBe(100_000);
  expect(routeProblem(3, 1, 100_000)).toBeNull();
  expect(routeProblem(3, 3, 100_000)).toBe('SWDIO and SWCLK need two different pins.');
  for (const clock of [0, 762, 10_000_001, Number.NaN]) {
    expect(routeProblem(3, 1, clock)).toBe('SWCLK must be 763 Hz to 10 MHz.');
  }
  expect(routeProblem(3, 1, 763)).toBeNull();
  expect(routeProblem(3, 1, 10_000_000)).toBeNull();
  expect(swdCaptureRate(100_000)).toBe(2_000_000);
  expect(swdCaptureRate(1_000_000)).toBe(20_000_000);
});
