import { expect, it } from 'vitest';
import { LEGEND_STEPS } from './common';
import { autoMaxFrequency, autoMaxFrequencySpectrogram, drawEnvelope, drawEventCorrelation, drawSpectrogram, drawSpectrum, drawXY,
  frequencyChoices, nyquistOf } from './drawAnalog';

function recorder() {
  const calls: [string, ...unknown[]][] = [];
  const ctx = new Proxy({} as Record<string, unknown>, {
    get(object, property) { return object[property as string] ?? ((...args: unknown[]) => calls.push([String(property), ...args])); },
    set(object, property, value) { object[property as string] = value; return true; },
  }) as unknown as CanvasRenderingContext2D;
  return { ctx, calls };
}
const texts = (calls: [string, ...unknown[]][]) => calls.filter(([m]) => m === 'fillText').map(([, t]) => t);
const count = (calls: [string, ...unknown[]][], method: string) => calls.filter(([m]) => m === method).length;
/** fillRects of the spectrogram's colour key: its box and bar steps. */
const LEGEND = LEGEND_STEPS + 1;
const freqs = Array.from({ length: 101 }, (_, i) => i * 1000); // 0..100 kHz

it('finds Nyquist and the fixed limits below it', () => {
  expect([nyquistOf({ freqs }), nyquistOf({ freqs: [] })]).toEqual([100_000, 1]);
  expect(frequencyChoices(100_000)).toEqual([1e3, 2e3, 5e3, 1e4, 2e4, 5e4]);
  expect(frequencyChoices(500)).toEqual([]);
});

it('auto range shows four times the highest peak, within 1/100 of Nyquist and Nyquist', () => {
  const magnitude = freqs.map(() => 0);
  const peaks = (...hz: number[]) => hz.map((frequency_hz) => ({ frequency_hz, magnitude: 1 }));
  expect(autoMaxFrequency({ freqs, magnitude })).toBe(100_000);
  expect(autoMaxFrequency({ freqs, magnitude, peaks: [] })).toBe(100_000);
  expect(autoMaxFrequency({ freqs, magnitude, peaks: peaks(4800, 2000) })).toBe(19_200);
  expect(autoMaxFrequency({ freqs, magnitude, peaks: peaks(100) })).toBe(1000);
  expect(autoMaxFrequency({ freqs, magnitude, peaks: peaks(60_000) })).toBe(100_000);
  expect(autoMaxFrequency({ freqs, magnitude, peaks: peaks(0) })).toBe(100_000);
});

it('draws the spectrum over the chosen frequency range with unit labels and peak markers', () => {
  const { ctx, calls } = recorder();
  const magnitude = freqs.map((f) => (f === 5000 ? 2 : 0.1));
  drawSpectrum(ctx, { freqs, magnitude, peaks: [{ frequency_hz: 5000, magnitude: 2 }, { frequency_hz: 90_000, magnitude: 1 }] }, 800, 400, 20_000);
  expect(texts(calls)).toEqual(expect.arrayContaining(['0 Hz', '10 kHz', '20 kHz', 'frequency', 'magnitude', '5 kHz']));
  expect(texts(calls)).not.toContain('90 kHz');
  expect(count(calls, 'clip')).toBe(1);
  // stops after the first point beyond the range
  expect(count(calls, 'lineTo')).toBeLessThan(freqs.length);
});

it('defaults the spectrum to its whole range, numbers the peaks, and handles no data', () => {
  const a = recorder();
  drawSpectrum(a.ctx, { freqs, magnitude: freqs.map(() => 1), peaks: [{ frequency_hz: 99_000, magnitude: 1 }] }, 800, 400);
  expect(texts(a.calls)).toContain('1');
  const b = recorder();
  drawSpectrum(b.ctx, { freqs: [], magnitude: [] }, 800, 400);
  expect(texts(b.calls)).toContain('magnitude');
});

it('marks each of up to eight peaks with its number at its height, in the order given, and reports the markers', () => {
  const { ctx, calls } = recorder();
  const magnitude = freqs.map((f) => (f === 0 ? 3.3 : f <= 8000 ? 0.2 : 0.01));
  // strongest first, as the backend lists them; a ninth peak has no marker
  const peaks = [3000, 1000, 2000, 4000, 5000, 6000, 7000, 8000, 9000].map((frequency_hz, i) => ({ frequency_hz, magnitude: 0.2 - i * 0.01 }));
  const g = drawSpectrum(ctx, { freqs, magnitude, peaks }, 800, 400, 100_000);
  expect(g.markers!.map((m) => m.n)).toEqual([1, 2, 3, 4, 5, 6, 7, 8]);
  expect(g.markers![0].x).toBeGreaterThan(g.markers![1].x - 1); // 3 kHz is marker 1, right of marker 2 at 1 kHz
  expect(g.markers![0].y).toBeLessThan(g.markers![7].y); // a stronger peak sits higher
  expect(count(calls, 'arc')).toBe(8);
  expect(texts(calls)).toEqual(expect.arrayContaining(['1', '2', '3', '4', '5', '6', '7', '8']));
  expect(texts(calls)).not.toContain('9');
  expect(texts(calls)).toContain('0 Hz (DC) 3.3, off scale');
  // the y axis follows the 0.2 peaks, not the 3.3 DC bin
  expect(g.y).toEqual({ lo: 0, hi: 0.2 });
  // only a DC bin: falls back to it for the scale, and says nothing about "off scale"
  const only = recorder();
  drawSpectrum(only.ctx, { freqs: [0], magnitude: [2] }, 800, 400, 1000);
  expect(texts(only.calls).some((t) => String(t).includes('off scale'))).toBe(false);
});

it('keeps a peak marker inside the plot even when its magnitude is above the scale', () => {
  const { ctx } = recorder();
  const g = drawSpectrum(ctx, { freqs, magnitude: freqs.map(() => 1), peaks: [{ frequency_hz: 5000, magnitude: 50 }] }, 800, 400, 20_000);
  expect(g.markers![0].y).toBe(g.plot.top + g.markers![0].radius);
});

it('draws a spectrogram with time and frequency axes', () => {
  const { ctx, calls } = recorder();
  drawSpectrogram(ctx, { freqs: [0, 2000], times: [0, 0.002], magnitude: [[0, 2], [1, 4]] }, 800, 400);
  expect(texts(calls)).toEqual(expect.arrayContaining(['0 s', '2 ms', '0 Hz', '2 kHz', 'time', 'frequency']));
  expect(count(calls, 'fillRect')).toBe(1 + 4 + LEGEND);
  expect(texts(calls)).toEqual(expect.arrayContaining(['0 dB', '−60 dB']));
});

it('draws an empty spectrogram without cells', () => {
  const { ctx, calls } = recorder();
  drawSpectrogram(ctx, { freqs: [], times: [], magnitude: [] }, 800, 400);
  expect(count(calls, 'fillRect')).toBe(1);
});

it('draws an envelope band with volt and time labels, and falls back to a unit range when empty or flat', () => {
  const a = recorder();
  drawEnvelope(a.ctx, { min: [-2, -1, -3], max: [1, 3, 2], duration_s: 0.002 }, 800, 400);
  expect(texts(a.calls)).toEqual(expect.arrayContaining(['-3 V', '3 V', '2 ms', 'voltage']));
  expect(count(a.calls, 'fill')).toBe(1);
  const b = recorder();
  drawEnvelope(b.ctx, { min: [], max: [], duration_s: 1 }, 800, 400);
  expect(texts(b.calls)).toContain('1 V');
  const c = recorder();
  drawEnvelope(c.ctx, { min: [1], max: [1], duration_s: 1 }, 800, 400);
  expect(texts(c.calls)).toContain('2 V');
  const d = recorder();
  drawEnvelope(d.ctx, { min: [1], max: [], duration_s: 1 }, 800, 400);
  expect(texts(d.calls)).toContain('2 V');
});

it('draws XY points on volt axes named after the channels, tolerating flat and empty data', () => {
  const a = recorder();
  drawXY(a.ctx, { x: new Float32Array([2, -1, 3]), y: new Float32Array([0, 2, -2]), xName: 'a0', yName: 'a1' }, 800, 400);
  expect(texts(a.calls)).toEqual(expect.arrayContaining(['a0 (X)', 'a1 (Y)', '3 V', '-2 V']));
  expect(count(a.calls, 'lineTo')).toBeGreaterThanOrEqual(2);
  const b = recorder();
  drawXY(b.ctx, { x: new Float32Array([1]), y: new Float32Array([1]), xName: 'a0', yName: 'a1' }, 800, 400);
  expect(texts(b.calls)).toContain('2 V');
  const c = recorder();
  drawXY(c.ctx, { x: new Float32Array(), y: new Float32Array(), xName: 'a0', yName: 'a1' }, 800, 400);
  expect(texts(c.calls)).toContain('1 V');
});

it('draws the lag of each edge pair around a zero line and ignores bad lags when scaling', () => {
  const a = recorder();
  drawEventCorrelation(a.ctx, { analogName: 'a0', digitalName: 'd1',
    pairs: [{ lag_samples: 2 }, { lag_samples: -3 }, { lag_samples: 1 }, { lag_samples: 'bad' }] }, 800, 400);
  expect(texts(a.calls)).toEqual(expect.arrayContaining(['lag (samples)', 'edge pair (a0 ↔ d1)', '-2', '2']));
  expect(count(a.calls, 'lineTo')).toBeGreaterThanOrEqual(3);
  const b = recorder();
  drawEventCorrelation(b.ctx, { analogName: 'a0', digitalName: 'd1', pairs: [] }, 800, 400);
  expect(texts(b.calls)).toContain('lag (samples)');
  const many = recorder();
  drawEventCorrelation(many.ctx, { analogName: 'a0', digitalName: 'd1',
    pairs: Array.from({ length: 600 }, (_, i) => ({ lag_samples: i % 7 })) }, 800, 400);
  // only the first 500 pairs are drawn and labelled
  expect(texts(many.calls)).toContain('500');
  expect(texts(many.calls)).not.toContain('600');
});

it('spectrogram Auto range ends where 99% of the energy above 0 Hz does, within Nyquist/100 and Nyquist', () => {
  const magnitude = [0, 1].map(() => freqs.map((f) => (f === 0 ? 50 : f <= 4000 ? 1 : 0)));
  expect(autoMaxFrequencySpectrogram({ freqs, times: [0, 1], magnitude })).toBe(6000);
  // only DC: the whole range
  expect(autoMaxFrequencySpectrogram({ freqs, times: [0], magnitude: [freqs.map((f) => (f === 0 ? 1 : 0))] })).toBe(100_000);
  // energy at the very bottom: never below Nyquist/100
  expect(autoMaxFrequencySpectrogram({ freqs, times: [0], magnitude: [freqs.map((f) => (f === 1000 ? 1 : 0))] })).toBe(1500);
  const low = Array.from({ length: 1001 }, (_, i) => i * 100); // 0..100 kHz in 100 Hz bins
  expect(autoMaxFrequencySpectrogram({ freqs: low, times: [0], magnitude: [low.map((f) => (f === 100 ? 1 : 0))] })).toBe(1000);
  // a missing cell counts as zero
  expect(autoMaxFrequencySpectrogram({ freqs: [0, 1000], times: [0], magnitude: [[1]] })).toBe(1000);
});

it('spectrogram draws only bins up to the limit, in dB, with 0 Hz left out of the colour scale', () => {
  const { ctx, calls } = recorder();
  const data = { freqs: [0, 1000, 2000, 3000], times: [0, 0.001], magnitude: [[100, 1, 0.001, 5], [100, 0.5, 0, 5]] };
  drawSpectrogram(ctx, data, 800, 400, 2000);
  expect(texts(calls)).toContain('2 kHz');
  expect(count(calls, 'fillRect')).toBe(1 + 2 * 3 + LEGEND); // background + 3 bins x 2 slices + colour key
  const fills = calls.filter(([m]) => m === 'fillRect').length;
  expect(fills).toBe(7 + LEGEND);
  // only a DC row: falls back to it for the scale
  const dc = recorder();
  drawSpectrogram(dc.ctx, { freqs: [0, 1000], times: [0], magnitude: [[3, 0]] }, 800, 400);
  expect(count(dc.calls, 'fillRect')).toBe(1 + 2 + LEGEND);
  // all zero: still draws
  const zero = recorder();
  drawSpectrogram(zero.ctx, { freqs: [0, 1000], times: [0], magnitude: [[0, 0]] }, 800, 400);
  expect(count(zero.calls, 'fillRect')).toBe(1 + 2 + LEGEND);
});

it('reports the mapping each analog chart used', () => {
  const spectrum = recorder();
  const g1 = drawSpectrum(spectrum.ctx, { freqs, magnitude: freqs.map((f) => (f === 5000 ? 2 : 0.1)) }, 800, 400, 20_000);
  expect([g1.x, g1.y]).toEqual([{ lo: 0, hi: 20_000 }, { lo: 0, hi: 2 }]);
  expect(g1.plot.width).toBeGreaterThan(0);
  const spectrogram = recorder();
  const g2 = drawSpectrogram(spectrogram.ctx, { freqs, times: [0, 0.5, 1], magnitude: [[0, 4], [0, 2], [0, 1]] }, 800, 400, 1000);
  expect([g2.x, g2.y, g2.reference]).toEqual([{ lo: 0, hi: 1 }, { lo: 0, hi: 1000 }, 4]);
  const envelope = recorder();
  const g3 = drawEnvelope(envelope.ctx, { min: [1, 2], max: [3, 4], duration_s: 0.5 }, 800, 400);
  expect([g3.x, g3.y]).toEqual([{ lo: 0, hi: 0.5 }, { lo: 1, hi: 4 }]);
  const xy = recorder();
  const g4 = drawXY(xy.ctx, { x: new Float32Array([0, 2]), y: new Float32Array([1, 3]), xName: 'a', yName: 'b' }, 800, 400);
  expect([g4.x, g4.y]).toEqual([{ lo: 0, hi: 2 }, { lo: 1, hi: 3 }]);
});

it('draws the spectrum zoomed: range labels, scale of the bins in view, peaks in view only, DC off scale only from 0 Hz', () => {
  const magnitude = freqs.map((f) => (f === 0 ? 9 : f === 6000 ? 0.5 : 0.1));
  const peaks = [{ frequency_hz: 6000, magnitude: 0.5 }, { frequency_hz: 30_000, magnitude: 0.1 }];
  const zoomed = recorder();
  const g = drawSpectrum(zoomed.ctx, { freqs, magnitude, peaks }, 800, 400, 50_000, { x: { lo: 4000, hi: 8000 } });
  expect([g.x, g.y, g.full.x]).toEqual([{ lo: 4000, hi: 8000 }, { lo: 0, hi: 0.5 }, { lo: 0, hi: 50_000 }]);
  expect(texts(zoomed.calls)).toEqual(expect.arrayContaining(['4 kHz', '6 kHz', '8 kHz', '6 kHz']));
  expect(texts(zoomed.calls).some((t) => String(t).includes('off scale'))).toBe(false);
  expect(texts(zoomed.calls)).not.toContain('30 kHz');
  const fromZero = recorder();
  drawSpectrum(fromZero.ctx, { freqs, magnitude, peaks }, 800, 400, 50_000, { x: { lo: 0, hi: 8000 } });
  expect(texts(fromZero.calls).some((t) => String(t).includes('off scale'))).toBe(true);
});

it('draws the spectrogram zoomed in time, only the columns in view', () => {
  const times = [0, 1, 2, 3, 4];
  const magnitude = times.map(() => freqs.map(() => 1));
  const whole = recorder();
  drawSpectrogram(whole.ctx, { freqs, times, magnitude }, 800, 400, 10_000);
  const zoomed = recorder();
  const g = drawSpectrogram(zoomed.ctx, { freqs, times, magnitude }, 800, 400, 10_000, { x: { lo: 1, hi: 3 } });
  expect([g.x, g.full.x]).toEqual([{ lo: 1, hi: 3 }, { lo: 0, hi: 4 }]);
  expect(count(zoomed.calls, 'fillRect')).toBeLessThan(count(whole.calls, 'fillRect'));
  expect(texts(zoomed.calls)).toEqual(expect.arrayContaining(['1 s', '2 s', '3 s']));
  expect(count(zoomed.calls, 'clip')).toBe(1);
});

it('draws the envelope and the xy trace zoomed, clipped to the plot', () => {
  const env = recorder();
  const g1 = drawEnvelope(env.ctx, { min: [0, 1, 2, 3, 4], max: [1, 2, 3, 4, 5], duration_s: 4 }, 800, 400, { x: { lo: 1, hi: 2 } });
  expect([g1.x, g1.full.x, g1.y]).toEqual([{ lo: 1, hi: 2 }, { lo: 0, hi: 4 }, { lo: 0, hi: 5 }]);
  expect(count(env.calls, 'clip')).toBe(1);
  const xy = recorder();
  const g2 = drawXY(xy.ctx, { x: new Float32Array([0, 1, 2, 3]), y: new Float32Array([0, 1, 2, 3]), xName: 'a', yName: 'b' }, 800, 400,
    { x: { lo: 1, hi: 2 }, y: { lo: 0.5, hi: 1.5 } });
  expect([g2.x, g2.y, g2.full.x]).toEqual([{ lo: 1, hi: 2 }, { lo: 0.5, hi: 1.5 }, { lo: 0, hi: 3 }]);
  expect(count(xy.calls, 'clip')).toBe(1);
});
