import { expect, it } from 'vitest';
import { drawView } from './drawView';
import type { AnalysisView } from '../../state/analysisViews';
import { viewMeta } from '../../test/viewMeta';

function texts(view: AnalysisView, options?: { maxFrequency?: number }) {
  const calls: unknown[][] = [];
  const ctx = new Proxy({} as Record<string, unknown>, {
    get(object, property) { return object[property as string] ?? ((...args: unknown[]) => calls.push([String(property), ...args])); },
    set(object, property, value) { object[property as string] = value; return true; },
  }) as unknown as CanvasRenderingContext2D;
  drawView(ctx, view, 800, 400, options);
  return calls.filter(([m]) => m === 'fillText').map(([, t]) => t);
}
const base = { sessionId: 's', title: 't', ...viewMeta };

it('dispatches each view kind to its own drawing', () => {
  expect(texts({ ...base, id: 'e', kind: 'eye', data: { channel: 'd0', baud: 1, unit_samples: 1, traces: 1, grid: [[1]] } })).toContain('0 UI');
  expect(texts({ ...base, id: 'p', kind: 'spectrum', data: { freqs: [0, 100], magnitude: [0, 1] } }, { maxFrequency: 50 })).toContain('50 Hz');
  expect(texts({ ...base, id: 'p', kind: 'spectrum', data: { freqs: [0, 100], magnitude: [0, 1] } })).toContain('100 Hz');
  expect(texts({ ...base, id: 'g', kind: 'spectrogram', data: { freqs: [0, 100], times: [0, 1], magnitude: [[1, 1]] } })).toContain('time');
  expect(texts({ ...base, id: 'v', kind: 'envelope', data: { min: [0], max: [1], duration_s: 1 } })).toContain('voltage');
  expect(texts({ ...base, id: 'x', kind: 'xy', data: { x: new Float32Array([0, 1]), y: new Float32Array([0, 1]), xName: 'a', yName: 'b' } })).toContain('a (X)');
  expect(texts({ ...base, id: 'c', kind: 'event-correlation', data: { pairs: [], analogName: 'a', digitalName: 'd' } })).toContain('lag (samples)');
});

it('returns the geometry of every kind but event correlation', () => {
  const ctx = new Proxy({} as Record<string, unknown>, { get: (o, k) => o[k as string] ?? (() => undefined), set: () => true }) as unknown as CanvasRenderingContext2D;
  expect(drawView(ctx, { ...base, id: 'p', kind: 'spectrum', data: { freqs: [0, 100], magnitude: [0, 1] } }, 800, 400)?.x).toEqual({ lo: 0, hi: 100 });
  expect(drawView(ctx, { ...base, id: 'c', kind: 'event-correlation', data: { pairs: [], analogName: 'a', digitalName: 'd' } }, 800, 400)).toBeUndefined();
});
