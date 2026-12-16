import { expect, it } from 'vitest';
import { drawEye } from './drawEye';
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
const texts = (calls: [string, ...unknown[]][]) => calls.filter(([m]) => m === 'fillText').map(([, t]) => t);

it('fills one cell per grid bin and labels the unit-interval axis', () => {
  const { ctx, calls } = recorder();
  drawEye(ctx, eye({ ui_width: 3 }), 800, 400);
  expect(calls.filter(([m]) => m === 'fillRect')).toHaveLength(4);
  expect(calls).toContainEqual(['fillRect', 400, 200, 400, 200]);
  expect(texts(calls)).toEqual(['−1.5 UI', '−0.75 UI', '0 UI', '+0.75 UI', '+1.5 UI']);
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
  expect(zoomed.calls.filter(([m]) => m === 'fillRect')).toHaveLength(4); // columns 2 and 3, two rows
  expect(texts(zoomed.calls)).toEqual(['0 UI', '+0.25 UI', '+0.5 UI', '+0.75 UI', '+1 UI']);
  const narrow = recorder();
  drawEye(narrow.ctx, eye({ grid }), 800, 400, { x: { lo: 0.1, hi: 0.2 } });
  expect(texts(narrow.calls)).toEqual(['+0.1 UI', '+0.125 UI', '+0.15 UI', '+0.175 UI', '+0.2 UI']);
});
