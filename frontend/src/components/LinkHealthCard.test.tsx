// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { HEALTH_REFRESH_MS, LinkHealthCard } from './LinkHealthCard';
import { reportText, scrub, valueText } from './healthReport';
import { pinRows } from './pinMap';
import type { HealthItem, LinkHealth } from '../api/types';
import { useApp } from '../state/appStore';

const item = (patch: Partial<HealthItem>): HealthItem => ({
  id: 'x', label: 'Item', value: 1, unit: '', meaning: 'What it is.', status: 'ok', reason: '', ...patch,
});
const health: LinkHealth = {
  connected: true, source: 'live', age_s: 0, note: 'Read from the board just now.',
  overall: { status: 'bad', text: '1 problem, 1 warning' },
  groups: [{ id: 'link', label: 'Link', items: [
    item({ id: 'a', label: 'Board answers', value: 'no', status: 'bad', reason: 'No answer.' }),
    item({ id: 'b', label: 'Failed link reads', value: 1234, unit: 'reads', status: 'warning', reason: 'Some failed.' }),
    item({ id: 'c', label: 'Stall cycles', value: null, status: 'info' }),
  ] }],
};

let hidden = false;
beforeEach(() => {
  vi.useFakeTimers();
  hidden = false;
  vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden);
  useApp.setState(useApp.getInitialState(), true);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  Reflect.deleteProperty(navigator, 'clipboard');
});

const tick = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));
const serve = (body: unknown = health) => {
  const fetcher = vi.fn(async () => Response.json(body));
  vi.stubGlobal('fetch', fetcher);
  return fetcher;
};
const press = async (name: string) => {
  fireEvent.click(screen.getByRole('button', { name }));
  await tick();
};

it('shows the overall line, problems with their reason and what is not available', async () => {
  serve();
  render(<LinkHealthCard connectionKey="hardware" />);
  expect(screen.getByText('Reading…')).toBeTruthy();
  expect((screen.getByRole('button', { name: 'Copy as text' }) as HTMLButtonElement).disabled).toBe(true);
  await tick();
  expect(screen.getByRole('status').textContent).toBe('1 problem, 1 warning');
  expect(screen.getByText('Problem: no')).toBeTruthy();
  expect(screen.getByText(`Warning: ${(1234).toLocaleString()} reads`)).toBeTruthy();
  expect(screen.getByText('not available')).toBeTruthy();
  expect(screen.getByText('No answer.')).toBeTruthy();
  expect((document.querySelector('[data-health="c"]') as HTMLDetailsElement).open).toBe(false);
});

it('refreshes while visible only, one request at a time, and stops on unmount', async () => {
  let answer: (r: Response) => void = () => {};
  const fetcher = vi.fn(() => new Promise<Response>((resolve) => { answer = resolve; }));
  vi.stubGlobal('fetch', fetcher);
  const view = render(<LinkHealthCard connectionKey="hardware" />);
  expect(fetcher).toHaveBeenCalledTimes(1);
  await tick(HEALTH_REFRESH_MS * 3);
  await press('Refresh');
  expect(fetcher).toHaveBeenCalledTimes(1);
  await act(async () => answer(Response.json(health)));
  await tick(HEALTH_REFRESH_MS);
  expect(fetcher).toHaveBeenCalledTimes(2);
  await act(async () => answer(Response.json(health)));

  hidden = true;
  await tick(HEALTH_REFRESH_MS * 3);
  document.dispatchEvent(new Event('visibilitychange'));
  expect(fetcher).toHaveBeenCalledTimes(2);
  hidden = false;
  document.dispatchEvent(new Event('visibilitychange'));
  expect(fetcher).toHaveBeenCalledTimes(3);

  view.unmount();
  const errors = vi.spyOn(console, 'error');
  await act(async () => answer(Response.json(health)));
  await tick(HEALTH_REFRESH_MS * 3);
  expect(fetcher).toHaveBeenCalledTimes(3);
  expect(errors).not.toHaveBeenCalled();
});

it('asks again when the connection changes, and ignores a failure after unmount', async () => {
  const fetcher = serve();
  const view = render(<LinkHealthCard connectionKey="none" />);
  await tick();
  view.rerender(<LinkHealthCard connectionKey="hardware" />);
  await tick();
  expect(fetcher).toHaveBeenCalledTimes(2);
  let fail: (e: Error) => void = () => {};
  fetcher.mockImplementation(() => new Promise<Response>((_, reject) => { fail = reject; }));
  await press('Refresh');
  view.unmount();
  await act(async () => fail(new Error('gone')));
});

it('keeps the last answer and says so when the backend cannot be reached', async () => {
  const fetcher = serve();
  render(<LinkHealthCard connectionKey="hardware" />);
  await tick();
  fetcher.mockRejectedValue(new Error('offline'));
  await press('Refresh');
  expect(screen.getByText('Could not read link health: offline')).toBeTruthy();
  expect(screen.getByRole('status')).toBeTruthy();
});

it('says an older backend gave no answer', async () => {
  serve({});
  render(<LinkHealthCard connectionKey="hardware" />);
  await tick();
  expect(screen.getByText(/no health answer from this backend/)).toBeTruthy();
  expect(screen.queryByText('Reading…')).toBeNull();
});

it('copies a report, or shows it to select when the clipboard is not there', async () => {
  serve();
  const writeText = vi.fn(async () => {});
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
  useApp.setState({ status: { app_version: '3', app_commit: 'abcdef123' } as never });
  render(<LinkHealthCard connectionKey="hardware" />);
  await tick();
  await press('Copy as text');
  expect(screen.getByText('Copied to the clipboard.')).toBeTruthy();
  expect(writeText).toHaveBeenCalledWith(reportText(health, 'v3 · abcdef1'));

  Reflect.deleteProperty(navigator, 'clipboard');
  await press('Copy as text');
  const box = screen.getByLabelText('Link health report') as HTMLTextAreaElement;
  const select = vi.spyOn(box, 'select');
  fireEvent.focus(box);
  expect(select).toHaveBeenCalled();
  expect(box.value).toContain('  Board answers: no [bad: No answer.]');
  expect(box.value).toContain('  Stall cycles: not available');
});

it('leaves addresses, paths, tokens and user names out of the report', () => {
  const leaks = [
    "failed: 'C:\\Users\\John Smith\\app\\driver.py'",
    'at D:/work/secret place/x.log',
    '\\\\nas\\home\\jsmith\\trace',
    'open /home/jsmith/My Files/fw.bin failed',
    'no file ~/jsmith/cfg',
    'http://192.168.1.20:8000/?token=abc123',
    'peer 192.168.1.20 and fe80::1ff:fe23:4567:890a and 2001:db8:0:1:2:3:4:5',
    'token=s3cr3t password: hunter2 Authorization Bearer xyz user jsmith username="John Smith"',
    'key A1b2C3d4E5f6G7h8I9j0K1l2M3n4',
  ];
  for (const text of leaks) {
    expect(scrub(text)).not.toMatch(
      /jsmith|John|Smith|secret place|192\.168|fe80|db8|abc123|s3cr3t|hunter2|xyz|A1b2C3/);
  }
  const plain = 'USB/SPI reads at 1,234 S/s took 12:34:56; CH13/CH14';
  expect(scrub(plain)).toBe(plain);
  expect(valueText(item({ value: 'idle' }))).toBe('idle');
});

it('orders captured pins by channel, then the rest, and says what each is for', () => {
  const pins = [25, 24, 23, 16, 0, 15].map((pin_index) => ({ pin_index, board_label: `p${pin_index}` }));
  const rows = pinRows(pins, [0, 15]);
  expect(rows.map((r) => `${r.channelLabel} ${r.pin_index}: ${r.use}`)).toEqual([
    'CH0 0: captured; generator can drive',
    'CH1 15: captured; generator can drive',
    '— 16: generator can drive; not captured directly',
    '— 23: sensor output (input only); not captured directly',
    '— 24: sensor bus; not captured directly',
    '— 25: sensor bus; not captured directly',
  ]);
  expect(pinRows(pins, [24, 23]).slice(0, 2).map((r) => r.use))
    .toEqual(['captured; sensor bus', 'captured; sensor output']);
  expect(pinRows([{ board_label: 'none' }])[0]).toMatchObject({ channelLabel: '—', use: '—' });
  expect(pinRows([{ board_label: 'a' }, { board_label: 'b' }])).toHaveLength(2);
});
