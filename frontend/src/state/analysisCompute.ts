// Computes an analysis from its request, so the panel that first asked for it and an open
// tab that wants it again (on another range) go through the same code.
import { api } from '../api/client';
import { WaveformClient } from '../workers/waveformClient';
import { envelopeView, eventCorrelationView, eyeView, spectrogramView, spectrumView, xyView } from '../panels/charts/analogViews';
import type { AnalysisRequest, AnalysisView, SampleRange, ViewKind } from './analysisViews';
import { waveformView } from './waveformStore';

/** Points requested for an XY plot (the backend's raw-sample limit). */
const XY_POINTS = 8192;

export interface ComputeSession {
  id: string; num_samples: number; sample_rate: number; channels?: { id: string; units?: string }[];
}
type ViewOf<K extends ViewKind> = Extract<AnalysisView, { kind: K }>;

/** The range marked on the waveform: a selection, else cursors A and B; null when there is none. */
export function currentSelection(): [number, number] | null {
  const { selectionStart, selectionEnd, cursorA, cursorB } = waveformView;
  if (selectionStart !== null && selectionEnd !== null) {
    return [Math.floor(Math.min(selectionStart, selectionEnd)),
            Math.ceil(Math.max(selectionStart, selectionEnd))];
  }
  if (cursorA !== null && cursorB !== null) {
    return [Math.min(cursorA, cursorB), Math.max(cursorA, cursorB)];
  }
  return null;
}

export const sameRange = (a: SampleRange, b: SampleRange) =>
  a === b || (a !== null && b !== null && a[0] === b[0] && a[1] === b[1]);

/** Kinds that can be computed on part of the capture; the others always use all of it. */
export const usesRange = (kind: ViewKind) => kind === 'spectrum' || kind === 'spectrogram' || kind === 'xy';

/**
 * Runs the request on `range` (null: the whole capture) and returns the finished view.
 * `client` fetches the samples of an XY plot; without one a short-lived client is used.
 */
export async function computeView<R extends AnalysisRequest>(
  session: ComputeSession, request: R, range: SampleRange, client?: WaveformClient,
): Promise<ViewOf<R['kind']>> {
  const start = range?.[0] ?? 0;
  const end = range?.[1] ?? -1;
  const view = await (async (): Promise<AnalysisView> => {
    switch (request.kind) {
      case 'eye':
        return eyeView(session, request, await api.eyeDiagram(session.id, request.channel, request.baud, request.options));
      case 'spectrum':
        return spectrumView(session, request.channel, await api.spectrum(session.id, request.channel, start, end), range);
      case 'spectrogram':
        return spectrogramView(session, request.channel, await api.spectrogram(session.id, request.channel, start, end), range);
      case 'envelope':
        return envelopeView(session, request.channel, {
          ...await api.envelope(session.id, request.channel), duration_s: session.num_samples / session.sample_rate });
      case 'xy':
        return xyView(session, await fetchXY(session, request.x, request.y, range, client), range);
      case 'event-correlation': {
        const data = await api.eventCorrelation(session.id, request.analog, request.digital);
        return eventCorrelationView(session, { pairs: data.pairs ?? [], threshold: data.threshold,
          units: data.units, analogName: request.analog, digitalName: request.digital });
      }
    }
  })();
  return view as ViewOf<R['kind']>;
}

async function fetchXY(session: ComputeSession, xName: string, yName: string, range: SampleRange, client?: WaveformClient) {
  const own = client ?? new WaveformClient();
  try {
    const p = await own.fetchWindow(session.id, range?.[0] ?? 0, range?.[1] ?? session.num_samples, XY_POINTS, [xName, yName]);
    // A window longer than the point budget comes back as per-bucket min/max
    // pairs instead of samples: plot each bucket's midpoint then.
    const samples = (ch: string) => {
      const raw = p.arrays.get(`analog:${ch}`) as Float32Array | undefined;
      if (raw?.length) return raw;
      const lo = p.arrays.get(`analog_min:${ch}`) as Float32Array | undefined;
      const hi = p.arrays.get(`analog_max:${ch}`) as Float32Array | undefined;
      if (!lo || !hi) return raw;
      const mid = new Float32Array(Math.min(lo.length, hi.length));
      for (let i = 0; i < mid.length; i++) mid[i] = (lo[i] + hi[i]) / 2;
      return mid;
    };
    const x = samples(xName);
    const y = samples(yName);
    if (!x || !y || !x.length || !y.length) {
      throw new Error('No analog samples for the selected channels/range');
    }
    const units = (id: string) => session.channels?.find((c) => c.id === id)?.units || 'V';
    return { x, y, xName, yName, xUnits: units(xName), yUnits: units(yName) };
  } finally {
    if (!client) own.dispose();
  }
}
