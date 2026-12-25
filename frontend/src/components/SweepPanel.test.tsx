// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { GeneratorConfig, SweepCell, SweepStatus } from '../api/types';
import { useApp } from '../state/appStore';
import { SweepPanel } from './SweepPanel';
import {
  axis, axisFor, axisValues, cellLabel, cellText, defaultForm, planSweep, summaryLines, sweepCsv,
  sweepFields, valueText,
} from './sweepGrid';

const cfg: GeneratorConfig = {
  protocol: 'uart', data_hex: '55', baud: 115200, tx_pin: 0, scl_pin: 1, i2c_address: 25,
  i2c_register: 15, i2c_read_len: 1, freq_hz: 1, duty_pct: 50, repeat: 1, continuous: false,
};

const cell = (x: number, y: number, part: Partial<SweepCell> = {}, nx = 3): SweepCell => ({
  x, y, index: y * nx + x,
  requested: { baud: 115200 * (y + 1), capture_rate: 2_000_000, rx_error_pct: [-5, 0, 5][x] ?? 0, data_len: 1 },
  actual: { baud: 115174.2, capture_rate: 2_000_000, rx_baud: 115200 },
  runs: 5, passes: 5, errors: 0, status: 'ok', detail: '', session_id: null, ...part,
});

const sweep = (part: Partial<SweepStatus> = {}): SweepStatus => ({
  id: 1, state: 'done', reason: '', seq: 3, protocol: 'uart', repeats: 5,
  axes: [{ field: 'rx_error_pct', values: [-5, 0, 5] }, { field: 'baud', values: [115200, 230400] }],
  cells: [
    cell(0, 0, { passes: 0, status: 'fail', detail: 'sent 55, got 54 at byte 0', session_id: 's-fail' }),
    cell(1, 0), cell(2, 0, { passes: 3, status: 'marginal' }),
    cell(0, 1), cell(1, 1, { passes: 0, status: 'error', errors: 5 }),
    cell(2, 1, { runs: 0, passes: 0, status: 'not_possible', actual: { baud: null, capture_rate: null, rx_baud: null } }),
  ],
  runs_done: 25, runs_total: 25, captures_done: 10, captures_total: 10, ...part,
});

beforeEach(() => {
  localStorage.clear(); useApp.setState(useApp.getInitialState(), true);
  useApp.setState({
    status: { device_connected: true, device_kind: 'mock' } as never, controlMode: true, toast: vi.fn(),
    openSession: vi.fn().mockResolvedValue(undefined), setPage: vi.fn(),
  });
  vi.spyOn(api, 'sweepStatus').mockResolvedValue({ id: 0, state: 'idle', reason: '', seq: 0, cells: [] } as never);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers(); });

type Props = Parameters<typeof SweepPanel>[0];
const panel = (props: Partial<Props> = {}) => (
  <SweepPanel cfg={cfg} expected="" writeBlocked={false} problem={null} {...props} />
);
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;
const set = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

it('starts with receiver error against half to four times the baud, and says what it will take', async () => {
  const start = vi.spyOn(api, 'sweepStart').mockResolvedValue(sweep({ state: 'running' }));
  render(panel({ expected: 'aa' }));
  expect(screen.getByText('52 cells, 20 captures')).toBeTruthy();
  await act(async () => { fireEvent.click(button('Start sweep')); });
  expect(start).toHaveBeenCalledWith({
    base: cfg, repeats: 5, keep: 'failures', capture_rate: undefined, expected_hex: 'aa',
    axes: [{ field: 'rx_error_pct', values: [-6, -5, -4, -3, -2, -1, 0, 1, 2, 3, 4, 5, 6] },
      { field: 'baud', values: [57600, 115200, 230400, 460800] }],
  });
  expect(screen.getByRole('table', { name: 'Sweep results' })).toBeTruthy();
  expect(button('Start sweep').disabled).toBe(true);
  expect(button('Stop sweep').disabled).toBe(false);
});

it('edits the axes and the run, keeps them for next time, and reports refusals', async () => {
  const start = vi.spyOn(api, 'sweepStart').mockRejectedValue(new Error('The hardware is busy'));
  const view = render(panel({ expected: 'aa' }));
  set('X axis field', 'data_hex');
  set('X axis list', '55, A5 a5');
  set('Y axis field', '');
  set('Repeats per cell (1-20)', '3');
  set('Capture rate (Hz)', '4000000');
  set('Keep captures', 'all');
  expect(screen.getByText('2 cells, 6 captures')).toBeTruthy();
  await act(async () => { fireEvent.click(button('Start sweep')); });
  expect(start).toHaveBeenCalledWith({
    base: cfg, repeats: 3, keep: 'all', capture_rate: 4_000_000, expected_hex: undefined,
    axes: [{ field: 'data_hex', values: ['55', 'a5a5'] }],
  });
  expect(useApp.getState().toast).toHaveBeenCalledWith('error', 'The hardware is busy');

  set('Y axis field', 'baud');
  set('Y axis from', '9600'); set('Y axis to', '19200');
  set('Y axis spacing', 'linear');
  set('Y axis steps', '3');
  expect(screen.getByText('6 cells, 18 captures')).toBeTruthy();
  set('Y axis spacing', 'list');
  set('Y axis list', '1200');
  expect(screen.getByText('2 cells, 6 captures')).toBeTruthy();
  view.unmount();
  render(panel());
  expect((screen.getByLabelText('X axis list') as HTMLInputElement).value).toBe('55, A5 a5');
});

it('holds Start while something is wrong', () => {
  const view = render(panel({ writeBlocked: true }));
  expect(screen.getByText('These bytes are a write: allow repeating it above first')).toBeTruthy();
  expect(button('Start sweep').disabled).toBe(true);
  view.rerender(panel({ problem: 'SWCLK is too slow' }));
  expect(screen.getByText('Fix the SWD settings above first')).toBeTruthy();
  view.rerender(panel());
  set('X axis field', 'baud'); set('Y axis field', 'baud');
  expect(screen.getByText('The two axes must differ')).toBeTruthy();
  act(() => useApp.setState({ controlMode: false }));
  expect(button('Start sweep').disabled).toBe(true);
});

it('asks before a pattern that is a Modbus write is repeated', () => {
  render(panel());
  set('X axis field', 'data_hex');
  set('X axis list', '010600010002' + '59cb');
  set('Y axis field', '');
  expect(button('Start sweep').disabled).toBe(true);
  const allow = () => screen.getByRole('checkbox', { name: 'Allow this write to be sent more than once' });
  fireEvent.click(allow());
  expect(button('Start sweep').disabled).toBe(false);
  fireEvent.click(allow());
  expect(button('Start sweep').disabled).toBe(true);
});

it('needs the expected byte for the sensor on hardware, and offers no grid without a decoder', () => {
  useApp.setState({ status: { device_connected: true, device_kind: 'hardware' } as never });
  const view = render(panel({ cfg: { ...cfg, protocol: 'i2c', baud: 400000 } }));
  expect(screen.getByText(/Hardware I2C reads the sensor/)).toBeTruthy();
  expect(screen.queryByRole('option', { name: 'Payload length (bytes)' })).toBeNull();
  view.rerender(panel({ cfg: { ...cfg, protocol: 'i2c', baud: 400000 }, expected: '33' }));
  expect(button('Start sweep').disabled).toBe(false);
  view.rerender(panel({ cfg: { ...cfg, protocol: 'bitbang' } }));
  expect(screen.getByText(/BITBANG has no decoder to judge it/)).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Start sweep' })).toBeNull();
});

it('shows the grid by text and class, the summary, and a cell with its capture', async () => {
  vi.mocked(api.sweepStatus).mockResolvedValue(sweep());
  render(panel());
  await screen.findByRole('table', { name: 'Sweep results' });
  const cells = Array.from(document.querySelectorAll('.sweep-cell'));
  expect(cells.map((c) => c.textContent)).toEqual(['0/5', '5/5', '3/5', '5/5', '0/5 !', 'n/a']);
  expect(cells.map((c) => c.className.split(' ')[1])).toEqual(['fail', 'ok', 'marginal', 'ok', 'error', 'not_possible']);
  expect(screen.getByText('115,200 baud: works from 0 % to 0 %')).toBeTruthy();
  expect(screen.getByText('230,400 baud: does not pass every run at 0 %')).toBeTruthy();
  expect(cells[5].getAttribute('title')).toContain('actual not possible');

  const failed = screen.getByRole('button', { name: 'Receiver baud error (%) -5 %, Sender baud 115,200: failed, 0 of 5 passed' });
  fireEvent.click(failed);
  expect(screen.getByText('First failure: sent 55, got 54 at byte 0')).toBeTruthy();
  fireEvent.click(button('Open capture'));
  await waitFor(() => expect(useApp.getState().openSession).toHaveBeenCalledWith('s-fail'));
  await waitFor(() => expect(useApp.getState().setPage).toHaveBeenCalledWith('capture'));
  fireEvent.click(cells[1]);
  expect(screen.queryByRole('button', { name: 'Open capture' })).toBeNull();

  const made: Blob[] = [];
  URL.createObjectURL = vi.fn((blob: Blob) => { made.push(blob); return 'blob:x'; });
  URL.revokeObjectURL = vi.fn();
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  fireEvent.click(button('Export CSV'));
  expect(click).toHaveBeenCalled();
  expect(made[0].size).toBeGreaterThan(100);
});

it('polls while running, stops, and keeps the progress after leaving', async () => {
  vi.useFakeTimers();
  const status = vi.mocked(api.sweepStatus);
  status.mockResolvedValue(sweep({ state: 'running', runs_done: 5, seq: 1 }));
  const stop = vi.spyOn(api, 'sweepStop')
    .mockRejectedValueOnce(new Error('not yours'))
    .mockResolvedValueOnce(sweep({ state: 'stopped', reason: 'stopped', seq: 4 }));
  const view = render(panel());
  await act(async () => { await vi.advanceTimersByTimeAsync(0); });
  expect(screen.getByRole('status').textContent).toContain('UART sweep running · 5/25 runs');
  await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
  expect(status).toHaveBeenCalledTimes(2);
  status.mockRejectedValue(new Error('offline'));
  await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
  view.unmount();
  render(panel());
  expect(screen.getByRole('status').textContent).toContain('5/25 runs');
  await act(async () => { fireEvent.click(button('Stop sweep')); });
  expect(useApp.getState().toast).toHaveBeenCalledWith('error', 'not yours');
  await act(async () => { fireEvent.click(button('Stop sweep')); });
  expect(screen.getByRole('status').textContent).toContain('UART sweep stopped: stopped');
  expect(stop).toHaveBeenCalledTimes(2);
  const calls = status.mock.calls.length;
  await act(async () => { await vi.advanceTimersByTimeAsync(4000); });
  expect(status).toHaveBeenCalledTimes(calls);
});

it('opens and closes, and copes with a failing first fetch', async () => {
  vi.mocked(api.sweepStatus).mockRejectedValue(new Error('old backend'));
  const { container } = render(panel());
  const details = container.querySelector('details')!;
  details.open = true;
  fireEvent(details, new Event('toggle'));
  expect(details.open).toBe(true);
  await act(async () => {});
  expect(screen.queryByRole('table')).toBeNull();
});

it('merges progress into the sweep it holds and ignores older news', () => {
  const { setSweep, applySweepProgress } = useApp.getState();
  expect(applySweepProgress(sweep())).toBe(false);
  setSweep(sweep({ state: 'running' }));
  expect(applySweepProgress(sweep({ id: 2 }))).toBe(false);
  expect(applySweepProgress(sweep({ seq: 4, state: 'running', cells: [cell(1, 0, { passes: 4 })] }))).toBe(true);
  expect(useApp.getState().sweep!.cells.map((c) => c.passes)).toEqual([0, 4, 3, 5, 0, 0]);
  expect(applySweepProgress(sweep({ seq: 1, cells: [] }))).toBe(true);
  setSweep(sweep({ seq: 2, reason: 'late' }));
  expect(useApp.getState().sweep!.seq).toBe(4);
  setSweep(sweep({ id: 2, seq: 0 }));
  expect(useApp.getState().sweep!.id).toBe(2);
});

it('makes the values an axis stands for', () => {
  const values = (part: Parameters<typeof axis>[1], field: 'baud' | 'rx_error_pct' | 'data_hex' = 'baud') => (
    axisValues(axis(field, part)));
  expect(values({ from: -1, to: 1, steps: 4 }, 'rx_error_pct').values).toEqual([-1, -0.33, 0.33, 1]);
  expect(values({ from: 100, to: 200, steps: 1 }).values).toEqual([100]);
  expect(values({ steps: 0 }).problem).toBe('Steps: 1 to 256');
  expect(values({ mode: 'factor2', from: 100, to: 400 }).values).toEqual([100, 200, 400]);
  expect(values({ mode: 'factor2', from: 0, to: 400 }).problem).toContain('Factor of two');
  expect(values({ mode: 'factor2', from: 5, to: 1 }).problem).toContain('Factor of two');
  expect(values({ mode: 'list', list: '1; 2 2' }).values).toEqual([1, 2]);
  expect(values({ mode: 'list', list: 'x' }).problem).toContain('numbers');
  expect(values({ mode: 'list', list: '' }).problem).toContain('numbers');
  expect(values({ list: 'zz' }, 'data_hex').problem).toContain('hex');
  expect(values({ list: '' }, 'data_hex').problem).toContain('hex');
});

it('plans within the limits', () => {
  const form = defaultForm(cfg);
  const problem = (part: object) => planSweep({ ...form, ...part }).problem;
  expect(problem({})).toBe('');
  expect(problem({ x: axis(''), y: axis('') })).toBe('Choose an axis');
  expect(problem({ x: axis('baud', { mode: 'list', list: 'x' }) })).toContain('numbers');
  expect(problem({ x: axis('rx_error_pct', { from: 1, to: 100, steps: 100 }) })).toBe('400 cells: the limit is 256');
  expect(problem({ repeats: 0 })).toBe('Repeats: 1 to 20');
  expect(problem({ repeats: 2.5 })).toBe('Repeats: 1 to 20');
  expect(problem({ repeats: 21 })).toBe('Repeats: 1 to 20');
  expect(problem({ x: axis('rx_error_pct', { from: 1, to: 60, steps: 60 }), repeats: 20 })).toBe('4800 runs: the limit is 2000');
  expect(problem({ rate: 'fast' })).toContain('Capture rate');
});

it('offers the axes and names that fit each protocol', () => {
  expect(sweepFields('rs485', false)).toEqual(['baud', 'rx_error_pct', 'capture_rate', 'data_len', 'data_hex']);
  expect(sweepFields('spi', false)).toEqual(['baud', 'capture_rate', 'data_len', 'data_hex']);
  expect(sweepFields('i2c', true)).toContain('data_len');
  expect(sweepFields('swd', true)).toEqual(['baud', 'capture_rate']);
  expect(sweepFields('pwm', true)).toEqual([]);
  expect(axisFor('capture_rate', cfg).mode).toBe('factor2');
  expect(axisFor('data_len', cfg).steps).toBe(4);
  expect(axisFor('', cfg).field).toBe('');
  expect(defaultForm({ ...cfg, protocol: 'spi' }).y.field).toBe('');
  expect(valueText('rx_error_pct', 2)).toBe('+2 %');
  expect(valueText('data_len', 4)).toBe('4 B');
  expect(valueText('data_hex', '55')).toBe('55');
  expect(valueText('data_hex', 'a'.repeat(14))).toBe(`${'a'.repeat(12)}…`);
  for (const [protocol, name] of [['spi', 'SPI clock (Hz)'], ['i2c', 'I2C speed (Hz)'], ['swd', 'SWCLK (Hz)']]) {
    expect(cellLabel(sweep({ protocol, axes: [{ field: 'baud', values: [1] }] }),
      cell(0, 0, { runs: 0, status: 'not_run' }))).toBe(`${name} 1: not run`);
  }
  expect(cellText(cell(0, 0, { runs: 0 }))).toBe('–');
});

it('sums up each row', () => {
  const rows = (errors: number[], status: SweepCell['status'][]) => summaryLines(sweep({
    axes: [{ field: 'rx_error_pct', values: errors }],
    cells: errors.map((e, x) => cell(x, 0, {
      status: status[x], requested: { baud: 1, capture_rate: 1, rx_error_pct: e, data_len: 1 },
    }, errors.length)),
  }));
  expect(rows([-6, -4, 0, 4, 6], ['fail', 'ok', 'ok', 'ok', 'fail'])).toEqual(['works from -4 % to +4 %']);
  expect(rows([4, -4, 0], ['ok', 'ok', 'ok'])).toEqual(['works from -4 % to +4 % (no lower or upper limit found)']);
  expect(rows([-4, 0, 4], ['fail', 'ok', 'ok'])).toEqual(['works from 0 % to +4 % (no upper limit found)']);
  expect(rows([-4, 0, 4], ['ok', 'ok', 'fail'])).toEqual(['works from -4 % to 0 % (no lower limit found)']);
  expect(summaryLines(sweep({ cells: [] }))).toEqual([]);
  expect(summaryLines(sweep({ axes: [{ field: 'baud', values: [1, 2] }], cells: [cell(0, 0), cell(1, 0, { status: 'fail' })] })))
    .toEqual(['1 of 2 cells passed every run']);
  // the error on the Y axis, rows named by another field, one row not yet measured
  expect(summaryLines(sweep({
    protocol: 'spi', axes: [{ field: 'baud', values: [1000, 2000] }, { field: 'rx_error_pct', values: [0] }],
    cells: [cell(0, 0), cell(1, 0, { runs: 0 })],
  }))[0]).toMatch(/^1,000 Hz: works/);
  expect(summaryLines(sweep({
    axes: [{ field: 'rx_error_pct', values: [0] }, { field: 'data_len', values: [4] }], cells: [cell(0, 0)],
  }))[0]).toMatch(/^4 B: works/);
});

it('writes the CSV with both axes and quoted details', () => {
  const lines = sweepCsv(sweep({ cells: [cell(0, 1, { detail: 'a "b", c' })] })).trim().split('\n');
  expect(lines[0].startsWith('axis_rx_error_pct,axis_baud,requested_baud,actual_baud')).toBe(true);
  expect(lines[1]).toContain('-5,230400,230400,115174.2');
  expect(lines[1]).toContain('"a ""b"", c",');
});

it('draws one axis as one row of results', async () => {
  vi.mocked(api.sweepStatus).mockResolvedValue(sweep({
    axes: [{ field: 'baud', values: [9600, 19200] }], cells: [cell(0, 0, {}, 2), cell(1, 0, {}, 2)],
  }));
  render(panel());
  expect((await screen.findByRole('rowheader')).textContent).toBe('Result');
  expect(screen.getByRole('columnheader', { name: 'Sender baud →' })).toBeTruthy();
});
