import { expect, it } from 'vitest';
import { addAnswer, buildQuery, cleared, grownRange, rescaled, typedWindow, type Picture, type PersistenceSettings } from './persistenceData';
import { drawPersistence, formatOffset, persistenceReadout } from './drawPersistence';
import type { Persistence } from '../../api/client';
import { answer, settings } from '../../test/persistence';

const first = (extra: Partial<Persistence> = {}) => addAnswer(null, 'k', answer(extra), undefined, '5', 1000);
const sum = (picture: Picture) => picture.grid.reduce((a, b) => a + b, 0);

it('reads the typed window in seconds and ignores an unusable one', () => {
  expect(typedWindow(settings())).toBeNull();
  expect(typedWindow(settings({ afterMs: '2' }))).toEqual({ before: 0, after: 0.002 });
  expect(typedWindow(settings({ beforeMs: '1', afterMs: '3' }))).toEqual({ before: 0.001, after: 0.003 });
  for (const bad of [['0', '0'], ['-1', '5'], ['5', '-1'], ['x', '1'], ['1e999', '1']]) {
    expect(typedWindow(settings({ beforeMs: bad[0], afterMs: bad[1] }))).toBeNull();
  }
});

it('leaves window, scale and hysteresis to the backend until a pass is counted', () => {
  expect(buildQuery(settings(), null)).toEqual({ channel: 'a0', trigger: 'a0', edge: 'rising' });
  expect(buildQuery(settings({ trigger: 'd1', level: '0.5', edge: 'falling', beforeMs: '1' }), first({ passes: 0, next: 7 })))
    .toEqual({ channel: 'a0', trigger: 'd1', edge: 'falling', before: 0.001, after: 0, level: 0.5, since: 7,
      armed: false });
});

it('echoes the locked window, scale and place in the stream', () => {
  expect(buildQuery(settings(), first({ armed: true }))).toEqual({ channel: 'a0', trigger: 'a0', edge: 'rising',
    since: 50, armed: true, before: 0.001, after: 0.002, hysteresis: 0.1, vMin: -1, vMax: 1 });
  // Without fading nothing is accumulated, and a digital channel has no scale to keep.
  const digital = first({ kind: 'digital', next: null });
  expect(buildQuery(settings({ fade: 'off' }), first())).not.toHaveProperty('since');
  expect(buildQuery(settings(), digital)).not.toHaveProperty('since');
  expect(buildQuery(settings(), digital)).not.toHaveProperty('vMin');
});

it('adds new passes and fades the old ones by the time that went by', () => {
  const old = first();
  const next = addAnswer(old, 'k', answer({ passes: 3, skipped: 1, next: 90 }), 50, '5', 6000);
  const keep = Math.exp(-1);
  expect(next.grid[0]).toBeCloseTo(2 * keep + 2);
  expect(next).toMatchObject({ total: 5, skipped: 1, since: 90, at: 6000, locked: true, missed: false });
  const forever = addAnswer(old, 'k', answer(), 50, 'inf', 1e9);
  expect(forever.grid[0]).toBe(4);
  const fast = addAnswer(old, 'k', answer(), 50, '1', 2000);
  expect(fast.grid[0]).toBeCloseTo(2 * keep + 2);
});

it('replaces the picture when the answer is not only new passes', () => {
  const old = first();
  for (const [extra, since] of [[{}, undefined], [{ restarted: true }, 50], [{ tracked: false }, 50]] as const) {
    const next = addAnswer(old, 'k', answer(extra), since, 'inf', 2000);
    expect(next.grid[0]).toBe(2);
    expect(next.total).toBe(2);
  }
  // Nothing was counted yet: there is nothing to add to.
  expect(addAnswer(first({ passes: 0 }), 'k', answer(), 50, 'inf', 2000).grid[0]).toBe(2);
});

it('remembers missed passes, and a gap means nothing on a first request', () => {
  expect(first({ gap: true }).missed).toBe(false);
  const gap = addAnswer(first(), 'k', answer({ gap: true }), 50, 'inf', 0);
  expect(gap.missed).toBe(true);
  expect(addAnswer(gap, 'k', answer(), 60, 'inf', 0).missed).toBe(true);
  expect(addAnswer(first(), 'k', answer({ restarted: true }), 50, 'inf', 0).missed).toBe(true);
  expect(first({ grid: [] }).cols).toBe(0);
});

it('grows the scale only on the side that was clipped, and only once locked', () => {
  const picture = first();
  expect(grownRange(picture, answer())).toBeNull();
  expect(grownRange(picture, answer({ clipped_high: 1, data_min: -0.5, data_max: 3 }))).toEqual({ vMin: -1, vMax: 3.35 });
  expect(grownRange(picture, answer({ clipped_low: 1, data_min: -3, data_max: -3 }))).toEqual({ vMin: -3.5, vMax: 1 });
  expect(grownRange(picture, answer({ clipped_low: 1, data_min: 0, data_max: 0.5 }))).toBeNull();
  for (const extra of [{ kind: 'digital' }, { data_min: null }, { data_max: null }] as const) {
    expect(grownRange(picture, answer({ clipped_high: 1, data_max: 9, ...extra }))).toBeNull();
  }
  expect(grownRange(first({ passes: 0 }), answer({ clipped_high: 1, data_max: 9 }))).toBeNull();
});

it('moves each row to the row of its level on a new scale, and empties on request', () => {
  const picture = first({ grid: [[1, 0], [0, 0], [0, 5]], v_min: -1, v_max: 1 });
  const wider = rescaled(picture, -3, 1);
  expect(wider.vMin).toBe(-3);
  expect(Array.from(wider.grid)).toEqual([1, 0, 0, 5, 0, 0]);
  expect(sum(wider)).toBe(sum(picture));
  const empty = cleared(addAnswer(picture, 'k', answer({ skipped: 2, gap: true }), 50, 'inf', 0));
  expect(sum(empty)).toBe(0);
  expect(empty).toMatchObject({ total: 0, skipped: 0, missed: false, locked: false, since: 50 });
});

function recorder() {
  const calls: [string, ...unknown[]][] = [];
  const ctx = new Proxy({} as Record<string, unknown>, {
    get(object, property) { return object[property as string] ?? ((...args: unknown[]) => calls.push([String(property), ...args])); },
    set(object, property, value) { object[property as string] = value; return true; },
  }) as unknown as CanvasRenderingContext2D;
  return { ctx, calls };
}
const texts = (calls: [string, ...unknown[]][]) => calls.filter(([m]) => m === 'fillText').map(([, t]) => t);
const dashes = (calls: [string, ...unknown[]][]) => calls.filter(([m, v]) => m === 'setLineDash' && (v as number[]).length).length;

it('writes times from the trigger with their sign', () => {
  expect([formatOffset(-0.002), formatOffset(0), formatOffset(3e-6)]).toEqual(['−2 ms', '0 s', '+3 µs']);
});

it('draws nothing but the background without a picture', () => {
  const { ctx, calls } = recorder();
  expect(drawPersistence(ctx, null, 400, 200)).toBeUndefined();
  expect(calls).toHaveLength(1);
});

it('draws the cells, the axes in time and channel units, the trigger and its level', () => {
  const { ctx, calls } = recorder();
  const picture = first({ units: 'mA', level: 0, grid: [[0, 4], [0.01, 2]] });
  const g = drawPersistence(ctx, picture, 800, 400)!;
  expect(g.x).toEqual({ lo: -0.001, hi: 0.002 });
  expect(g.y).toEqual({ lo: -1, hi: 1 });
  expect(texts(calls)).toEqual(expect.arrayContaining(['−1 ms', '0 s', '+1 ms', '-1 mA', '1 mA', 'Time from trigger', 'a0', '4 passes']));
  expect(dashes(calls)).toBe(2);
  const readout = persistenceReadout(picture, g, g.plot.left + g.plot.width * 0.9, g.plot.top + 1)!;
  expect(readout).toContain('t +1.7 ms');
  expect(readout).toContain('mA · 4 passes');
  expect(persistenceReadout(picture, g, g.plot.left + g.plot.width, g.plot.top + g.plot.height)).toContain('2 passes');
  expect(persistenceReadout(picture, g, 0, 0)).toBeNull();
});

it('labels a digital channel 0 and 1 and draws no level for another trigger', () => {
  const { ctx, calls } = recorder();
  const picture = first({ kind: 'digital', channel: 'd0', trigger: 'd0', level: null, v_min: -0.2, v_max: 1.2, passes: 0, grid: [[0]] });
  const g = drawPersistence(ctx, picture, 800, 400)!;
  expect(texts(calls)).toEqual(expect.arrayContaining(['0', '1', 'd0']));
  expect(texts(calls).some((t) => String(t).includes('passes'))).toBe(false);
  expect(dashes(calls)).toBe(1);
  expect(persistenceReadout(picture, g, g.plot.left, g.plot.top)).toBe('t −1 ms · 0 passes');
  for (const extra of [{ trigger: 'd1', level: 0 }, { level: -5 }, { level: 5 }]) {
    const other = recorder();
    drawPersistence(other.ctx, first(extra), 800, 400);
    expect(dashes(other.calls)).toBe(1);
  }
});
