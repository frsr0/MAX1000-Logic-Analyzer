import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const worker = vi.hoisted(() => ({ fetchWindow: vi.fn(), dispose: vi.fn() }));
vi.mock('../workers/waveformClient', () => ({
  WaveformClient: class {
    fetchWindow = worker.fetchWindow;
    dispose = worker.dispose;
  },
}));

import { api } from '../api/client';
import { waveformView } from './waveformStore';
import { computeView, currentSelection, sameRange, usesRange } from './analysisCompute';

const session = { id: 's', num_samples: 2000, sample_rate: 1000 };
const reply = (arrays: [string, Float32Array][]) => ({ header: {}, arrays: new Map(arrays) }) as never;

beforeEach(() => {
  worker.fetchWindow.mockReset(); worker.dispose.mockReset();
  waveformView.selectionStart = waveformView.selectionEnd = waveformView.cursorA = waveformView.cursorB = null;
});
afterEach(() => vi.restoreAllMocks());

it('reads the range marked on the waveform: a selection first, else both cursors, else none', () => {
  expect(currentSelection()).toBeNull();
  waveformView.cursorA = 30; waveformView.cursorB = null;
  expect(currentSelection()).toBeNull();
  waveformView.cursorB = 10;
  expect(currentSelection()).toEqual([10, 30]);
  waveformView.selectionStart = 9.2; waveformView.selectionEnd = 2.8;
  expect(currentSelection()).toEqual([2, 10]);
});

it('compares ranges and knows which kinds take one', () => {
  expect(sameRange(null, null)).toBe(true);
  expect(sameRange([1, 2], null)).toBe(false);
  expect(sameRange(null, [1, 2])).toBe(false);
  expect(sameRange([1, 2], [1, 2])).toBe(true);
  expect(sameRange([1, 2], [1, 3])).toBe(false);
  expect(sameRange([1, 2], [0, 2])).toBe(false);
  expect(['spectrum', 'spectrogram', 'xy', 'eye', 'envelope', 'event-correlation'].map((k) => usesRange(k as never)))
    .toEqual([true, true, true, false, false, false]);
});

it('computes spectra and spectrograms on the range, or on the whole capture', async () => {
  const spectrum = vi.spyOn(api, 'spectrum').mockResolvedValue({ freqs: [0], magnitude: [1] });
  const spectrogram = vi.spyOn(api, 'spectrogram').mockResolvedValue({ freqs: [0], times: [0], magnitude: [[1]] });
  const a = await computeView(session, { kind: 'spectrum', channel: 'a0' }, [5, 50]);
  expect(spectrum).toHaveBeenCalledWith('s', 'a0', 5, 50);
  expect([a.id, a.range, a.sampleRate, a.request]).toEqual(['spectrum:a0', [5, 50], 1000, { kind: 'spectrum', channel: 'a0' }]);
  await computeView(session, { kind: 'spectrum', channel: 'a0' }, null);
  expect(spectrum).toHaveBeenLastCalledWith('s', 'a0', 0, -1);
  const g = await computeView(session, { kind: 'spectrogram', channel: 'a1' }, [1, 2]);
  expect(spectrogram).toHaveBeenCalledWith('s', 'a1', 1, 2);
  expect(g.title).toBe('Spectrogram: a1');
});

it('computes the envelope, an eye and event correlation, which always use the whole capture', async () => {
  vi.spyOn(api, 'envelope').mockResolvedValue({ channel: 'a0', min: [0], max: [1] });
  vi.spyOn(api, 'eyeDiagram').mockResolvedValue({ channel: 'd0', baud: 9600, unit_samples: 5, traces: 3, grid: [[1]] });
  vi.spyOn(api, 'eventCorrelation').mockResolvedValue({ threshold: 0.5, pairs: [{ lag_samples: 1 }] } as never);
  const envelope = await computeView(session, { kind: 'envelope', channel: 'a0' }, [1, 2]);
  expect(envelope.data.duration_s).toBe(2);
  expect(envelope.range).toBeNull();
  const eye = await computeView(session, { kind: 'eye', channel: 'd0', baud: 9600, options: { subtract: 'd1' } }, null);
  expect(api.eyeDiagram).toHaveBeenCalledWith('s', 'd0', 9600, { subtract: 'd1' });
  expect(eye.title).toBe('Eye: d0 − d1');
  const events = await computeView(session, { kind: 'event-correlation', analog: 'a0', digital: 'd0' }, null);
  expect(events.id).toBe('event-correlation:a0-d0');
  expect(events.data.pairs).toHaveLength(1);
});

it('plots xy with the given client, or a short-lived one that is always disposed', async () => {
  const request = { kind: 'xy', x: 'a0', y: 'a1' } as const;
  const samples = (n: number) => new Float32Array(n).fill(1);
  worker.fetchWindow.mockResolvedValueOnce(reply([['analog:a0', samples(2)], ['analog:a1', samples(2)]]));
  const own = await computeView(session, request, [10, 20]);
  expect(worker.fetchWindow).toHaveBeenCalledWith('s', 10, 20, 8192, ['a0', 'a1']);
  expect(own.data.x).toHaveLength(2);
  expect(worker.dispose).toHaveBeenCalledOnce();
  // buckets of min/max become midpoints
  worker.fetchWindow.mockResolvedValueOnce(reply([
    ['analog_min:a0', new Float32Array([0, 2])], ['analog_max:a0', new Float32Array([2, 4])],
    ['analog_min:a1', new Float32Array([1])], ['analog_max:a1', new Float32Array([3])]]));
  const buckets = await computeView(session, request, null);
  expect(worker.fetchWindow).toHaveBeenLastCalledWith('s', 0, 2000, 8192, ['a0', 'a1']);
  expect(Array.from(buckets.data.x)).toEqual([1, 3]);
  expect(Array.from(buckets.data.y)).toEqual([2]);
  // a failure still disposes
  worker.fetchWindow.mockResolvedValueOnce(reply([['analog:a0', samples(1)]]));
  await expect(computeView(session, request, null)).rejects.toThrow('No analog samples');
  expect(worker.dispose).toHaveBeenCalledTimes(3);
  // a client handed in stays the caller's
  const client = { fetchWindow: vi.fn().mockResolvedValue(reply([['analog:a0', samples(1)], ['analog:a1', samples(1)]])), dispose: vi.fn() };
  await computeView(session, request, null, client as never);
  expect(client.dispose).not.toHaveBeenCalled();
  expect(worker.dispose).toHaveBeenCalledTimes(3);
});
