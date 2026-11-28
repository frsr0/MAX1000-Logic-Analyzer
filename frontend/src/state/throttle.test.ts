import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { throttle } from './throttle';

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

it('runs the first call at once and collapses a burst into one trailing run', () => {
  const fn = vi.fn();
  const t = throttle(fn, 1000);
  t();
  expect(fn).toHaveBeenCalledTimes(1);
  for (let i = 0; i < 20; i += 1) t();     // a Live chunk burst
  expect(fn).toHaveBeenCalledTimes(1);
  vi.advanceTimersByTime(999);
  expect(fn).toHaveBeenCalledTimes(1);
  vi.advanceTimersByTime(1);
  expect(fn).toHaveBeenCalledTimes(2);    // the final state is not missed
  vi.advanceTimersByTime(5000);
  expect(fn).toHaveBeenCalledTimes(2);    // nothing pending, nothing runs
});

it('runs immediately again once the window has passed', () => {
  const fn = vi.fn();
  const t = throttle(fn, 1000);
  t();
  vi.advanceTimersByTime(1500);
  t();
  expect(fn).toHaveBeenCalledTimes(2);
});

it('cancel drops a pending trailing run', () => {
  const fn = vi.fn();
  const t = throttle(fn, 1000);
  t();
  t();
  t.cancel();
  t.cancel();                              // safe with nothing pending
  vi.advanceTimersByTime(2000);
  expect(fn).toHaveBeenCalledTimes(1);
});
