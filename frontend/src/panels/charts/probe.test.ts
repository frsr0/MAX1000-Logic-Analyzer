import { expect, it } from 'vitest';
import { readoutAt } from './probe';
import { geometryOf } from './geometry';
import type { AnalysisView } from '../../state/analysisViews';
import { viewMeta } from '../../test/viewMeta';

const plot = { left: 0, top: 0, width: 100, height: 100 };
const base = { sessionId: 's', title: 't', ...viewMeta };

it('reads the nearest bin of a spectrum', () => {
  const view: AnalysisView = { ...base, id: 'p', kind: 'spectrum', data: { freqs: [0, 1000, 2000, 3000], magnitude: [9, 0.25, 0.5, 0.125] } };
  const g = geometryOf(plot, { lo: 0, hi: 3000 }, { lo: 0, hi: 1 });
  expect(readoutAt(view, g, 70, 50)).toBe('f 2 kHz · 0.5');
  expect(readoutAt(view, g, 200, 50)).toBeNull();
});

it('reads the cell of a spectrogram in dB below its reference, and nothing for an empty one', () => {
  const view: AnalysisView = { ...base, id: 'g', kind: 'spectrogram',
    data: { freqs: [0, 1000, 2000, 3000], times: [0, 0.01, 0.02], magnitude: [[1, 1, 1, 1], [1, 1, 0.1, 1], [1, 1, 1, 1]] } };
  const g = geometryOf(plot, { lo: 0, hi: 0.02 }, { lo: 0, hi: 3000 }, 1);
  // column 1 of 3 (t 0.01 s .. 0.0133 s), bin 2 of 4 bins (1.5 kHz .. 2.25 kHz)
  expect(readoutAt(view, g, 40, 100 - 60)).toBe('t 8 ms · f 2 kHz · −20 dB');
  expect(readoutAt(view, g, 100, 0)).toBe('t 20 ms · f 3 kHz · 0 dB');
  const noReference = geometryOf(plot, { lo: 0, hi: 0.02 }, { lo: 0, hi: 3000 });
  expect(readoutAt(view, noReference, 40, 100 - 60)).toMatch(/dB$/);
  const empty: AnalysisView = { ...base, id: 'g', kind: 'spectrogram', data: { freqs: [], times: [], magnitude: [] } };
  expect(readoutAt(empty, g, 40, 40)).toBeNull();
  const ragged: AnalysisView = { ...base, id: 'g', kind: 'spectrogram', data: { freqs: [0, 1000], times: [], magnitude: [[1]] } };
  expect(readoutAt(ragged, geometryOf(plot, { lo: 0, hi: 0 }, { lo: 0, hi: 1000 }, 1), 50, 0)).toMatch(/−240 dB$/);
});

it('reads the min and max of an envelope at the pointer time', () => {
  const view: AnalysisView = { ...base, id: 'v', kind: 'envelope', data: { min: [1, 1.05, 2], max: [3, 4.81, 5], duration_s: 0.02 } };
  const g = geometryOf(plot, { lo: 0, hi: 0.02 }, { lo: 0, hi: 5 });
  expect(readoutAt(view, g, 50, 50)).toBe('t 10 ms · 1.05–4.81 V');
  expect(readoutAt({ ...view, data: { min: [], max: [], duration_s: 0 } }, g, 50, 50)).toBeNull();
  expect(readoutAt({ ...view, data: { min: [2], max: [3], duration_s: 0 } }, geometryOf(plot, { lo: 0, hi: 0 }, { lo: 0, hi: 5 }), 50, 50))
    .toBe('t 0 s · 2–3 V');
});

it('reads the point of an xy trace nearest to the pointer', () => {
  const view: AnalysisView = { ...base, id: 'x', kind: 'xy',
    data: { x: new Float32Array([0, 2.5, 5]), y: new Float32Array([0, 4.5, 1]), xName: 'a', yName: 'b' } };
  const g = geometryOf(plot, { lo: 0, hi: 5 }, { lo: 0, hi: 5 });
  expect(readoutAt(view, g, 52, 12)).toBe('x 2.5 V · y 4.5 V');
  expect(readoutAt({ ...view, data: { ...view.data, x: new Float32Array(), y: new Float32Array() } }, g, 52, 12)).toBeNull();
});

it('reads the signed UI offset, voltage and hit count of an eye', () => {
  const grid = [[0, 5], [14, 2]];
  const view: AnalysisView = { ...base, id: 'e', kind: 'eye',
    data: { channel: 'a0', baud: 1, unit_samples: 1, traces: 1, grid, kind: 'analog', v_min: 0, v_max: 5 } };
  const g = geometryOf(plot, { lo: -1, hi: 1 }, { lo: 0, hi: 5 });
  expect(readoutAt(view, g, 25, 75)).toBe('−0.50 UI · 1.25 V · 14 hits');
  expect(readoutAt(view, g, 75, 25)).toBe('0.50 UI · 3.75 V · 5 hits');
  const digital: AnalysisView = { ...view, data: { channel: 'd0', baud: 1, unit_samples: 1, traces: 1, grid, ui_width: 4 } };
  expect(readoutAt(digital, geometryOf(plot, { lo: -2, hi: 2 }, { lo: 0, hi: 1 }), 25, 75)).toBe('−1.00 UI · 14 hits');
  const analogNoRange: AnalysisView = { ...view, data: { channel: 'a0', baud: 1, unit_samples: 1, traces: 1, grid, kind: 'analog' } };
  expect(readoutAt(analogNoRange, g, 25, 75)).toBe('−0.50 UI · 14 hits');
  const empty: AnalysisView = { ...view, data: { channel: 'd0', baud: 1, unit_samples: 1, traces: 1, grid: [] } };
  expect(readoutAt(empty, g, 25, 75)).toBe('−0.50 UI · 0 hits');
});

it('has no readout for event correlation', () => {
  const view: AnalysisView = { ...base, id: 'c', kind: 'event-correlation', data: { pairs: [], analogName: 'a', digitalName: 'd' } };
  expect(readoutAt(view, geometryOf(plot, { lo: 0, hi: 1 }, { lo: 0, hi: 1 }), 5, 5)).toBeNull();
});
