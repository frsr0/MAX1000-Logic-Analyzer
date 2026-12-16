import { expect, it } from 'vitest';
import { envelopeView, eventCorrelationView, spectrogramView, spectrumView, xyView } from './analogViews';

it('builds a spectrum view with peaks and the sample range as text', () => {
  const data = { freqs: [0, 1000], magnitude: [0, 1], peaks: [{ frequency_hz: 1500, magnitude: 2 }, { frequency_hz: 3000, magnitude: 1 }] };
  expect(spectrumView('s', 'a3', data, [10, 2000])).toEqual({ id: 'spectrum:a3', kind: 'spectrum', title: 'Spectrum: a3',
    sessionId: 's', data, summary: ['Samples 10 to 2,000', 'Peaks: 1 1.5 kHz 2 · 2 3 kHz 1'] });
  expect(spectrumView('s', 'a3', { freqs: [], magnitude: [] }, null).summary).toEqual([]);
  expect(spectrumView('s', 'a3', { freqs: [], magnitude: [], peaks: [] }, null).summary).toEqual([]);
});

it('summarises a spectrogram with and without frequency bins', () => {
  const full = spectrogramView('s', 'a0', { freqs: [0, 2000], times: [0, 1], magnitude: [[0, 2], [1, 4]] }, null);
  expect(full.id).toBe('spectrogram:a0');
  expect(full.summary).toEqual(['2 time slices × 2 frequency bins, up to 2.0 kHz', 'Colour: 0 dB (strongest) to −60 dB']);
  expect(spectrogramView('s', 'a0', { freqs: [], times: [], magnitude: [] }, [1, 2]).summary)
    .toEqual(['Samples 1 to 2', '0 time slices × 0 frequency bins', 'Colour: 0 dB (strongest) to −60 dB']);
});

it('summarises an envelope, with or without points', () => {
  const view = envelopeView('s', 'a0', { min: [-2, -1], max: [1, 3], duration_s: 0.5 });
  expect([view.id, view.title, view.summary]).toEqual(['envelope:a0', 'Envelope: a0', ['2 envelope points, -2.000 V to 3.000 V']]);
  expect(envelopeView('s', 'a0', { min: [], max: [], duration_s: 0 }).summary).toEqual(['0 envelope points']);
});

it('names an XY view after both channels', () => {
  const data = { x: new Float32Array(1500), y: new Float32Array(1500), xName: 'a1', yName: 'a3' };
  const view = xyView('s', data, null);
  expect([view.id, view.title, view.summary]).toEqual(['xy:a1-a3', 'XY: a1 vs a3', ['1,500 XY points plotted']]);
});

it('summarises event correlation, with or without a threshold', () => {
  const base = { pairs: [{ lag_samples: 2 }], analogName: 'a0', digitalName: 'd1' };
  const view = eventCorrelationView('s', { ...base, threshold: 0.5 });
  expect([view.id, view.title, view.summary]).toEqual(['event-correlation:a0-d1', 'Event correlation: a0 ↔ d1',
    ['Paired edges: 1', 'Threshold: 0.50000 V']]);
  expect(eventCorrelationView('s', base).summary).toEqual(['Paired edges: 1']);
});
