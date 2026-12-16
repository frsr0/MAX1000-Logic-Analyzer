import { expect, it } from 'vitest';
import { LEGEND_STEPS } from './common';
import { drawEye, eyeHitRange } from './drawEye';
import type { EyeDiagram } from '../../api/client';

function recorder() {
  const calls: [string, ...unknown[]][] = [];
  const ctx = new Proxy({} as Record<string, unknown>, {
    get(object, property) { return object[property as string] ?? ((...args: unknown[]) => calls.push([String(property), ...args])); },
    set(object, property, value) { object[property as string] = value; return true; },
  }) as unknown as CanvasRenderingContext2D;
  return { ctx, calls };
}
const eye = (extra: Partial<EyeDiagram> = {}): EyeDiagram => ({ channel: 'a0', baud: 9600, unit_samples: 5, traces: 3, grid: [[0, 2], [1, 0]], ...extra });
/** fillRects of the colour key: its box and bar steps. */
const LEGEND = LEGEND_STEPS + 1;
const texts = (calls: [string, ...unknown[]][]) => calls.filter(([m]) => m === 'fillText').map(([, t]) => t);

it('fills one cell per grid bin and labels the unit-interval axis', () => {
  const { ctx, calls } = recorder();
  drawEye(ctx, eye({ ui_width: 3 }), 800, 400);
  expect(calls.filter(([m]) => m === 'fillRect')).toHaveLength(4 + LEGEND);
  expect(calls).toContainEqual(['fillRect', 400, 200, 400, 200]);
  expect(texts(calls)).toEqual(['−1.5 UI', '−0.75 UI', '0 UI', '+0.75 UI', '+1.5 UI', '3', '6 hits']);
});

it('defaults to a two-UI window and survives an empty grid', () => {
  const { ctx, calls } = recorder();
  drawEye(ctx, eye({ grid: [] }), 400, 200);
  expect(calls.some(([m]) => m === 'fillRect')).toBe(false);
  expect(texts(calls)).toContain('−1 UI');
});

it('labels the voltage range and the threshold line for an analog eye', () => {
  const { ctx, calls } = recorder();
  drawEye(ctx, eye({ kind: 'analog', v_min: -3.5, v_max: 3.5, threshold: 0.5 }), 800, 400);
  expect(texts(calls)).toEqual(expect.arrayContaining(['3.50 V', '-3.50 V', 'threshold 0.50 V']));
  expect(calls).toContainEqual(['moveTo', 0, (3.5 - 0.5) / 7 * 400]);
});

it('draws the voltage range without a threshold line when there is none, and tolerates a flat range', () => {
  const { ctx, calls } = recorder();
  drawEye(ctx, eye({ kind: 'analog', v_min: 1, v_max: 1 }), 800, 400);
  expect(texts(calls)).toContain('1.00 V');
  expect(texts(calls).some((t) => String(t).startsWith('threshold'))).toBe(false);
});

it('skips voltage labels when an analog response has no range', () => {
  const { ctx, calls } = recorder();
  drawEye(ctx, eye({ kind: 'analog' }), 800, 400);
  expect(texts(calls).some((t) => String(t).endsWith(' V'))).toBe(false);
});

it('reports the whole canvas as its plot, in UI and volts', () => {
  const digital = drawEye(recorder().ctx, eye({ ui_width: 3 }), 800, 400);
  expect([digital.plot, digital.x, digital.y]).toEqual([{ left: 0, top: 0, width: 800, height: 400 }, { lo: -1.5, hi: 1.5 }, { lo: 0, hi: 1 }]);
  expect(drawEye(recorder().ctx, eye({ kind: 'analog', v_min: -1, v_max: 4 }), 800, 400).y).toEqual({ lo: -1, hi: 4 });
  expect(drawEye(recorder().ctx, eye({ kind: 'analog' }), 800, 400).y).toEqual({ lo: 0, hi: 1 });
});

it('draws a zoomed eye: only the columns in view, labels for the shown span, more digits when very narrow', () => {
  const grid = [[1, 2, 3, 4], [4, 3, 2, 1]];
  const whole = recorder();
  drawEye(whole.ctx, eye({ grid }), 800, 400);
  const zoomed = recorder();
  const g = drawEye(zoomed.ctx, eye({ grid }), 800, 400, { x: { lo: 0, hi: 1 } });
  expect([g.x, g.full.x]).toEqual([{ lo: 0, hi: 1 }, { lo: -1, hi: 1 }]);
  expect(zoomed.calls.filter(([m]) => m === 'fillRect')).toHaveLength(4 + LEGEND); // columns 2 and 3, two rows
  expect(texts(zoomed.calls).slice(0, 5)).toEqual(['0 UI', '+0.25 UI', '+0.5 UI', '+0.75 UI', '+1 UI']);
  const narrow = recorder();
  drawEye(narrow.ctx, eye({ grid }), 800, 400, { x: { lo: 0.1, hi: 0.2 } });
  expect(texts(narrow.calls).slice(0, 5)).toEqual(['+0.1 UI', '+0.125 UI', '+0.15 UI', '+0.175 UI', '+0.2 UI']);
});

it('finds the fewest and most hits in a cell, ignoring empty cells', () => {
  expect(eyeHitRange([[0, 5], [412, 0], [1, 3]], 1)).toEqual({ min: 1, max: 412 });
  // cells arrive as hits per trace: 36 traces, busiest cell hit by every trace
  expect(eyeHitRange([[0, 1], [1 / 36, 0.5]], 36)).toEqual({ min: 1, max: 36 });
  expect(eyeHitRange([[0, 0]], 36)).toEqual({ min: 0, max: 0 });
  expect(eyeHitRange([], 36)).toEqual({ min: 0, max: 0 });
});

it('draws a colour key with the hit range in the top right corner, away from the middle of the eye, and none for an empty eye', () => {
  const { ctx, calls } = recorder();
  drawEye(ctx, eye({ grid: [[0, 40 / 412], [1, 0]], traces: 412 }), 800, 400);
  expect(texts(calls).slice(-2)).toEqual(['40', '412 hits']);
  const rects = calls.filter(([m]) => m === 'fillRect');
  const box = rects[rects.length - LEGEND];
  expect((box[1] as number) + (box[3] as number)).toBeLessThan(800);
  expect(box[1] as number).toBeGreaterThan(800 * 0.7);
  expect((box[2] as number) + (box[4] as number)).toBeLessThan(400 * 0.3);
  const empty = recorder();
  drawEye(empty.ctx, eye({ grid: [[0, 0]] }), 800, 400);
  expect(empty.calls.filter(([m]) => m === 'fillRect')).toHaveLength(2);
});
