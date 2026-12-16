import { expect, it } from 'vitest';
import { envelopeView, eventCorrelationView, eyeView, spectrogramView, spectrumView, xyView } from './analogViews';

const S = { id: 's', sample_rate: 1000 };

it('builds a spectrum view with peaks and the sample range as text', () => {
  const data = { freqs: [0, 1000], magnitude: [0, 1], peaks: [{ frequency_hz: 1500, magnitude: 2 }, { frequency_hz: 3000, magnitude: 1 }] };
  expect(spectrumView(S, 'a3', data, [10, 2000])).toEqual({ id: 'spectrum:a3', kind: 'spectrum', title: 'Spectrum: a3',
    sessionId: 's', sampleRate: 1000, range: [10, 2000], request: { kind: 'spectrum', channel: 'a3' }, data, summary: ['Samples 10 to 2,000', 'Peaks: 1 1.5 kHz 2 · 2 3 kHz 1'] });
  expect(spectrumView(S, 'a3', { freqs: [], magnitude: [] }, null).summary).toEqual([]);
  expect(spectrumView(S, 'a3', { freqs: [], magnitude: [], peaks: [] }, null).summary).toEqual([]);
});

it('summarises a spectrogram with and without frequency bins', () => {
  const full = spectrogramView(S, 'a0', { freqs: [0, 2000], times: [0, 1], magnitude: [[0, 2], [1, 4]] }, null);
  expect(full.id).toBe('spectrogram:a0');
  expect(full.summary).toEqual(['2 time slices × 2 frequency bins, up to 2.0 kHz', 'Colour: 0 dB (strongest) to −60 dB']);
  expect(spectrogramView(S, 'a0', { freqs: [], times: [], magnitude: [] }, [1, 2]).summary)
    .toEqual(['Samples 1 to 2', '0 time slices × 0 frequency bins', 'Colour: 0 dB (strongest) to −60 dB']);
});

it('summarises an envelope, with or without points', () => {
  const view = envelopeView(S, 'a0', { min: [-2, -1], max: [1, 3], duration_s: 0.5 });
  expect([view.id, view.title, view.summary]).toEqual(['envelope:a0', 'Envelope: a0', ['2 envelope points, -2.000 V to 3.000 V']]);
  expect(envelopeView(S, 'a0', { min: [], max: [], duration_s: 0 }).summary).toEqual(['0 envelope points']);
});

it('names an XY view after both channels', () => {
  const data = { x: new Float32Array(1500), y: new Float32Array(1500), xName: 'a1', yName: 'a3' };
  const view = xyView(S, data, null);
  expect([view.id, view.title, view.summary]).toEqual(['xy:a1-a3', 'XY: a1 vs a3', ['1,500 XY points plotted']]);
});

it('summarises event correlation, with or without a threshold', () => {
  const base = { pairs: [{ lag_samples: 2 }], analogName: 'a0', digitalName: 'd1' };
  const view = eventCorrelationView(S, { ...base, threshold: 0.5 });
  expect([view.id, view.title, view.summary]).toEqual(['event-correlation:a0-d1', 'Event correlation: a0 ↔ d1',
    ['Paired edges: 1', 'Threshold: 0.50000 V']]);
  expect(eventCorrelationView(S, base).summary).toEqual(['Paired edges: 1']);
});

it('records how each view was asked for, so it can be recomputed', () => {
  const xy = xyView(S, { x: new Float32Array(1), y: new Float32Array(1), xName: 'a1', yName: 'a3' }, [1, 5]);
  expect([xy.sessionId, xy.sampleRate, xy.range, xy.request]).toEqual(['s', 1000, [1, 5], { kind: 'xy', x: 'a1', y: 'a3' }]);
  expect(spectrogramView(S, 'a0', { freqs: [], times: [], magnitude: [] }, null).request).toEqual({ kind: 'spectrogram', channel: 'a0' });
  const envelope = envelopeView(S, 'a2', { min: [], max: [], duration_s: 0 });
  expect([envelope.range, envelope.request]).toEqual([null, { kind: 'envelope', channel: 'a2' }]);
  expect(eventCorrelationView(S, { pairs: [], analogName: 'a0', digitalName: 'd1' }).request)
    .toEqual({ kind: 'event-correlation', analog: 'a0', digital: 'd1' });
});

it('names an eye after its channel, or channel pair when differential, and summarises it', () => {
  const data = { channel: 'a0', baud: 9600, unit_samples: 5, traces: 3, grid: [[1]], kind: 'analog' as const,
    edge: 'rising' as const, hysteresis_pct: 10, holdoff_ui: 0.5, eye_height_v: 1.234, eye_width_ui: null };
  const single = eyeView(S, { kind: 'eye', channel: 'a0', baud: 9600, options: {} }, data);
  expect([single.id, single.title, single.range]).toEqual(['eye:a0', 'Eye: a0', null]);
  expect(single.summary).toEqual(['3 folded traces · 5.00 samples/UI', 'hits 3–3', 'Edge: rising · Hysteresis 10% · Holdoff 0.5 UI',
    'Eye height: 1.23 V · Eye width: closed']);
  const diff = eyeView(S, { kind: 'eye', channel: 'a0', baud: 9600, options: { subtract: 'a1' } }, { ...data, eye_height_v: null });
  expect([diff.id, diff.title]).toEqual(['eye:a0-a1', 'Eye: a0 − a1']);
});
