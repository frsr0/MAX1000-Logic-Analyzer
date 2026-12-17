import { expect, it, vi } from 'vitest';
import { describePulse, measurePulse, needsEdges, refinePulse, scanPulse } from './pulse';
import type { WaveformPayload } from '../api/binary';
import type { ChannelInfo } from '../api/types';

const ch = (id: string, type: ChannelInfo['type'] = 'digital') => ({ id, type }) as ChannelInfo;
const raw = (values: number[], start = 0, name = 'digital'): WaveformPayload => ({
  header: { mode: 'raw', start, samples_per_bin: 1 } as never,
  arrays: new Map([[name, Uint16Array.from(values)]]),
});
const lod = (and: number[], or: number[], spb: number, binStart = 0, prefix = 'digital'): WaveformPayload => ({
  header: { mode: 'lod', start: binStart, bin_start: binStart, samples_per_bin: spb } as never,
  arrays: new Map([[`${prefix}_and`, Uint16Array.from(and)], [`${prefix}_or`, Uint16Array.from(or)]]),
});
// 1 kHz sample rate: one sample is one millisecond.
const say = (payload: WaveformPayload | null, p: number, n: number, id = 'd0', type: ChannelInfo['type'] = 'digital') =>
  describePulse(id, measurePulse(scanPulse(payload, ch(id, type), p, n)), 1000);
const noLevel = async (): Promise<0 | 1> => { throw new Error('level not needed'); };
const square = [1, 1, 1, 1, 0, 0, 0, 0, 1, 1, 1, 1, 0, 0, 0, 0];

it('measures width, period, frequency and duty of a pulse bounded on both sides', () => {
  expect(say(raw(square), 5, 16)).toBe('d0 low 4.000 ms · period 8.000 ms · 125 Hz · duty 50%');
  // a high pulse in a 1-of-4 duty wave, taking the period from the next cycle
  const wave = [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0];
  expect(say(raw(wave), 4, 12)).toBe('d0 high 1.000 ms · period 4.000 ms · 250 Hz · duty 25%');
  expect(say(raw(wave), 6, 12)).toBe('d0 low 3.000 ms · period 4.000 ms · 250 Hz · duty 25%');
});

it('takes the period from the earlier cycle when the pulse is last in the capture', () => {
  // pulse 8..12 is closed on the right by the edge at 12 but there is no second edge after it
  expect(say(raw(square.slice(0, 13)), 9, 13)).toBe('d0 high 4.000 ms · period 8.000 ms · 125 Hz · duty 50%');
  expect(say(raw([1, 0, 0, 1, 1, 1, 0, 0, 0, 0, 1, 1, 1, 1, 0]), 12, 15))
    .toBe('d0 high 4.000 ms · period 8.000 ms · 125 Hz · duty 50%');
});

it('reports a fractional duty cycle to one decimal', () => {
  expect(say(raw([0, 1, 1, 0, 0, 0, 1]), 1, 7)).toBe('d0 high 2.000 ms · period 5.000 ms · 200 Hz · duty 40%');
  expect(say(raw([0, 1, 0, 0, 1, 0, 0, 1]), 1, 8)).toBe('d0 high 1.000 ms · period 3.000 ms · 333.3 Hz · duty 33.3%');
});

it('says a pulse is at least as long as seen when it runs into either end of the capture', () => {
  expect(say(raw(square), 1, 16)).toBe('d0 high for ≥ 4.000 ms');
  expect(say(raw(square), 14, 16)).toBe('d0 low for ≥ 4.000 ms');
  const single = [0, 0, 0, 1, 1, 1];
  expect(say(raw(single), 1, 6)).toBe('d0 low for ≥ 3.000 ms');
  expect(say(raw(single), 4, 6)).toBe('d0 high for ≥ 3.000 ms');
});

it('reports a line with no edges at all', () => {
  expect(say(raw([1, 1, 1, 1]), 2, 4)).toBe('d0 high, no edges in capture');
  expect(say(raw([0, 0, 0, 0]), 0, 4)).toBe('d0 low, no edges in capture');
});

it('treats a window that stops short of the capture as an open lower bound', () => {
  const window = raw([1, 1, 1, 0, 0, 1, 1, 1, 1], 100);
  const scan = scanPulse(window, ch('d0'), 106, 1000)!;
  expect([scan.left.end, scan.left.bound, scan.right.end, scan.right.bound]).toEqual(['done', 100, 'window', 109]);
  expect(needsEdges(scan)).toBe(true);
  expect(describePulse('d0', measurePulse(scan), 1000)).toBe('d0 high for ≥ 4.000 ms');
  const flat = scanPulse(raw([1, 1, 1], 100), ch('d0'), 101, 1000)!;
  expect([flat.left.end, flat.right.end]).toEqual(['window', 'window']);
  expect(describePulse('d0', measurePulse(flat), 1000)).toBe('d0 high for ≥ 3.000 ms');
});

it('returns nothing when there is no data under the pointer', () => {
  expect(scanPulse(null, ch('d0'), 1, 10)).toBeNull();
  expect(scanPulse(raw([1, 0]), ch('d0'), -1, 10)).toBeNull();
  expect(scanPulse(raw([1, 0]), ch('d0'), 2, 10)).toBeNull();
  expect(scanPulse(raw([1, 0], 0, 'other'), ch('d0'), 0, 10)).toBeNull();
  expect(scanPulse(lod([1], [1], 1), ch('d0'), 0, 10)!.level).toBe(1);
  expect(scanPulse({ header: { mode: 'lod' }, arrays: new Map() } as never, ch('d0'), 0, 10)).toBeNull();
  expect(measurePulse(null)).toBeNull();
  expect(describePulse('d0', null, 1000)).toBe('');
});

it('reads the right bit of the packed word and a derived line from its own arrays', () => {
  const packed = raw([0b100, 0b100, 0b000, 0b000, 0b100, 0b100]);
  expect(say(packed, 2, 6, 'd2')).toBe('d2 low 2.000 ms');
  expect(say(packed, 2, 6, 'd1')).toBe('d1 low, no edges in capture');
  const derived = raw([1, 1, 0, 0, 1, 1, 0, 0], 0, 'derived:f0');
  expect(say(derived, 2, 8, 'f0', 'derived')).toBe('f0 low 2.000 ms · period 4.000 ms · 250 Hz · duty 50%');
  expect(say(raw([1, 0], 0, 'derived:f1'), 0, 2, 'f0', 'derived')).toBe('');
});

it('measures reduced data when the bins around the pointer are steady', () => {
  // 4 samples per bin: high for bins 0-1, low for 2-4, high for 5-6, low for 7
  const and = [1, 1, 0, 0, 0, 1, 1, 0];
  expect(say(lod(and, and, 4), 14, 32)).toBe('d0 low 12.000 ms · period 20.000 ms · 50 Hz · duty 40%');
  expect(say(lod(and, and, 4), 2, 32)).toBe('d0 high for ≥ 8.000 ms');
  // fractional bin sizes round the edge to the nearest sample
  expect(say(lod([0, 0, 1, 1], [0, 0, 1, 1], 2.5, 10), 11, 40)).toBe('d0 low for ≥ 5.000 ms');
  expect(say(lod([1, 0, 0, 1, 1], [1, 0, 0, 1, 1], 2.5, 10), 14, 40)).toBe('d0 low 5.000 ms');
});

it('asks for a zoom when the pulse is narrower than a bin', () => {
  const and = [1, 1, 0, 0, 0, 0];
  const or = [1, 1, 0, 1, 0, 0];
  expect(say(lod(and, or, 4), 13, 24)).toBe('d0 zoom in to measure');
  // pointer on a steady bin but the next bin on the right holds a transition
  expect(say(lod(and, or, 4), 9, 24)).toBe('d0 zoom in to measure');
  // and the same on the left
  expect(say(lod([0, 0, 0, 1], [1, 0, 0, 1], 4), 9, 16)).toBe('d0 zoom in to measure');
  // an edge was found first, then a mixed bin: the width is still known, the period is not
  const bins = [1, 1, 0, 0, 1];
  const orBins = [1, 1, 0, 0, 1];
  orBins[4] = 0;
  const scan = scanPulse(lod(bins, orBins, 4), ch('d0'), 9, 20)!;
  expect([scan.right.found, scan.right.end]).toEqual([[]
    , 'mixed']);
});

it('reads derived reduced arrays', () => {
  const and = [1, 1, 0, 0];
  expect(say(lod(and, and, 2, 0, 'derived_f0' as never), 0, 8, 'f0', 'derived')).toBe('');
  const withKeys: WaveformPayload = {
    header: { mode: 'lod', start: 0, bin_start: 0, samples_per_bin: 2 } as never,
    arrays: new Map([['derived_and:f0', Uint16Array.from(and)], ['derived_or:f0', Uint16Array.from(and)]]),
  };
  expect(say(withKeys, 1, 8, 'f0', 'derived')).toBe('f0 high for ≥ 4.000 ms');
});

it('keeps reduced-bin geometry when the header has no bin_start', () => {
  const payload = lod([1, 0], [1, 0], 4);
  delete (payload.header as { bin_start?: number }).bin_start;
  payload.header.start = 8;
  expect(say(payload, 9, 100)).toBe('d0 high for ≥ 4.000 ms');
});

it('stops at one found edge when a mixed bin lies beyond it', () => {
  const and = [1, 0, 0, 1];
  const or = [1, 0, 1, 1];
  const scan = scanPulse(lod(and, or, 4), ch('d0'), 1, 16)!;
  expect(scan.right.found).toEqual([4]);
  expect(scan.right.end).toBe('mixed');
  const mixedRight = scanPulse(lod([1, 0, 0], [1, 0, 1], 4), ch('d0'), 5, 12)!;
  expect(mixedRight.right.end).toBe('mixed');
  expect(describePulse('d0', measurePulse(mixedRight), 1000)).toBe('d0 zoom in to measure');
  const closedThenMixed = scanPulse(lod([0, 1, 0, 0], [0, 1, 0, 1], 4), ch('d0'), 5, 16)!;
  expect([closedThenMixed.left.found, closedThenMixed.right.found, closedThenMixed.right.end])
    .toEqual([[4], [8], 'mixed']);
  expect(describePulse('d0', measurePulse(closedThenMixed), 1000)).toBe('d0 high 4.000 ms');
});

it('asks the backend only when the loaded data cannot settle the pulse', () => {
  const closed = scanPulse(raw(square), ch('d0'), 5, 16)!;
  expect(needsEdges(closed)).toBe(false);
  // pointer inside a bin that holds a transition: the level is unknown too
  const mixed = scanPulse(lod([0], [1], 4), ch('d0'), 1, 100)!;
  expect(needsEdges(mixed)).toBe(true);
  // a hidden transition in a neighbouring bin
  const beside = scanPulse(lod([1, 0, 0], [1, 0, 1], 4), ch('d0'), 5, 12)!;
  expect(needsEdges(beside)).toBe(true);
  const left = scanPulse(lod([0, 0, 0, 1], [1, 0, 0, 1], 4), ch('d0'), 9, 16)!;
  expect(needsEdges(left)).toBe(true);
});

it('shows measuring while a lookup is pending and zoom in only when no lookup is coming', () => {
  const scan = scanPulse(lod([1, 0, 0], [1, 0, 1], 4), ch('d0'), 5, 12);
  expect(describePulse('d0', measurePulse(scan), 1000, true)).toBe('d0 measuring…');
  expect(describePulse('d0', measurePulse(scan), 1000)).toBe('d0 zoom in to measure');
  // a measurable pulse keeps its provisional text while the lookup runs
  expect(describePulse('d0', measurePulse(scanPulse(raw(square), ch('d0'), 5, 16)), 1000, true))
    .toBe('d0 low 4.000 ms · period 8.000 ms · 125 Hz · duty 50%');
});

it('measures exactly from the backend when the loaded bins hide the edges', async () => {
  // 4000 samples at 1 kHz, bins of 16: a UART-like pulse train hides inside every bin
  const mixed = scanPulse(lod([0, 0], [1, 1], 16), ch('d0'), 5, 4000)!;
  expect(mixed.level).toBeNull();
  const fetchEdges = vi.fn(async (_s: number, _e: number, _n: number, last: boolean) =>
    last ? [2, 4] : [8, 10]);
  const fetchLevel = vi.fn(async (): Promise<0 | 1> => 1);
  const refined = await refinePulse(mixed, 5, 4000, fetchEdges, fetchLevel);
  expect(fetchLevel).toHaveBeenCalledTimes(1);
  expect(fetchEdges).toHaveBeenCalledWith(0, 6, 2, true);
  expect(fetchEdges).toHaveBeenCalledWith(6, -1, 2, false);
  expect(refined.level).toBe(1);
  expect(refined.left).toEqual({ found: [4, 2], end: 'done', bound: 0 });
  expect(describePulse('d0', measurePulse(refined), 1000)).toBe('d0 high 4.000 ms · period 6.000 ms · 166.7 Hz · duty 66.7%');

  // a level that is already known is not fetched again; a mixed side is refetched
  const beside = scanPulse(lod([1, 0, 0], [1, 0, 1], 4), ch('d0'), 5, 12)!;
  const once = vi.fn(async () => [11]);
  const part = await refinePulse(beside, 5, 12, once, noLevel);
  expect(once).toHaveBeenCalledTimes(1);
  expect(part.right).toEqual({ found: [11], end: 'capture', bound: 12 });
  await expect(refinePulse(mixed, 5, 4000, fetchEdges, async () => { throw new Error('offline'); })).rejects.toThrow('offline');
});

it('completes both sides from the backend and keeps sides that were already complete', async () => {
  const scan = scanPulse(raw([1, 1, 1, 1], 100), ch('d0'), 101, 1000)!;
  const fetchEdges = vi.fn(async (start: number, _end: number, _limit: number, last: boolean) =>
    last ? [40, 90] : [start + 20, start + 60]);
  const refined = await refinePulse(scan, 101, 1000, fetchEdges, noLevel);
  expect(fetchEdges).toHaveBeenCalledWith(0, 102, 2, true);
  expect(fetchEdges).toHaveBeenCalledWith(102, -1, 2, false);
  expect(refined.left).toEqual({ found: [90, 40], end: 'done', bound: 0 });
  expect(refined.right).toEqual({ found: [122, 162], end: 'done', bound: 1000 });
  expect(describePulse('d0', measurePulse(refined), 1000)).toBe('d0 high 32.000 ms · period 72.000 ms · 13.89 Hz · duty 44.4%');

  // fewer edges than asked for means the capture ends there
  const short = await refinePulse(scan, 101, 1000, async (_s, _e, _n, last) => (last ? [] : [130]), noLevel);
  expect(short.left).toEqual({ found: [], end: 'capture', bound: 0 });
  expect(short.right).toEqual({ found: [130], end: 'capture', bound: 1000 });
  expect(describePulse('d0', measurePulse(short), 1000)).toBe('d0 high for ≥ 130.000 ms');

  // a side that was complete is not asked for again
  const half = scanPulse(raw([1, 1, 0, 0, 1, 1, 0, 0, 1], 100), ch('d0'), 107, 1000)!;
  const once = vi.fn(async () => [300]);
  const part = await refinePulse(half, 107, 1000, once, noLevel);
  expect(once).toHaveBeenCalledTimes(1);
  expect(part.left).toBe(half.left);

  // and the other way round: only the left side ran out of loaded data
  const other = scanPulse(raw([1, 1, 0, 0, 1, 1, 0, 0, 1, 1], 100), ch('d0'), 102, 1000)!;
  const leftOnly = vi.fn(async () => [60]);
  const done = await refinePulse(other, 102, 1000, leftOnly, noLevel);
  expect(leftOnly).toHaveBeenCalledWith(0, 103, 2, true);
  expect(done.right).toBe(other.right);
  expect(done.left).toEqual({ found: [60], end: 'capture', bound: 0 });
});
