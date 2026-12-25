// Turns analog analysis results into main-view tabs: id, title and the key
// numbers as text lines (shown in the panel and above the chart).
import type { EyeDiagram } from '../../api/client';
import type { AnalysisRequest, AnalysisView, EnvelopeData, EventCorrelationData, SampleRange as Range,
  SpectrogramData, SpectrumData, XYData } from '../../state/analysisViews';

import { formatHz, formatPlain } from './common';
import { SPECTROGRAM_DB_RANGE } from './drawAnalog';
import { eyeHitRange } from './drawEye';

/** What a view needs to know of its session. */
export interface ViewSession { id: string; sample_rate: number }
const origin = (session: ViewSession, request: AnalysisRequest, range: Range) =>
  ({ sessionId: session.id, sampleRate: session.sample_rate, request, range });

/** Start of the summary line that lists a spectrum's peaks. */
export const PEAKS_PREFIX = 'Peaks: ';
/** One peak as text: its marker number, frequency and magnitude, e.g. "1 388 Hz 0.42". */
export const peakEntry = (peak: { frequency_hz: number; magnitude: number }, index: number) =>
  `${index + 1} ${formatHz(peak.frequency_hz)} ${formatPlain(peak.magnitude)}`;
/** Start of the summary line that gives a view's sample range. */
export const SAMPLES_PREFIX = 'Samples ';
/** A sample range as text, e.g. "Samples 1,000 to 5,000". */
export const samplesText = (range: [number, number]) =>
  `${SAMPLES_PREFIX}${range[0].toLocaleString()} to ${range[1].toLocaleString()}`;
const rangeLine = (range: Range) => (range ? [samplesText(range)] : []);

export function spectrumView(session: ViewSession, channel: string, data: SpectrumData, range: Range): AnalysisView {
  const summary = [...rangeLine(range)];
  if (data.peaks?.length) summary.push(`${PEAKS_PREFIX}${data.peaks.map(peakEntry).join(' · ')}`);
  return { id: `spectrum:${channel}`, kind: 'spectrum', title: `Spectrum: ${channel}`, data, summary,
    ...origin(session, { kind: 'spectrum', channel }, range) };
}

export function spectrogramView(session: ViewSession, channel: string, data: SpectrogramData, range: Range): AnalysisView {
  const last = data.freqs.length ? data.freqs[data.freqs.length - 1] : null;
  return { id: `spectrogram:${channel}`, kind: 'spectrogram', title: `Spectrogram: ${channel}`, data,
    ...origin(session, { kind: 'spectrogram', channel }, range),
    summary: [...rangeLine(range),
      `${data.magnitude.length} time slices × ${data.freqs.length} frequency bins${last === null ? '' : `, up to ${(last / 1e3).toFixed(1)} kHz`}`,
      `Colour: 0 dB (strongest) to −${SPECTROGRAM_DB_RANGE} dB`] };
}

export function envelopeView(session: ViewSession, channel: string, data: EnvelopeData): AnalysisView {
  let text = `${data.max.length} envelope points`;
  if (data.min.length && data.max.length) {
    let lo = Infinity, hi = -Infinity;
    for (const v of data.min) if (v < lo) lo = v;
    for (const v of data.max) if (v > hi) hi = v;
    const units = data.units ?? 'V';
    text += `, ${lo.toPrecision(4)} ${units} to ${hi.toPrecision(4)} ${units}`;
  }
  return { id: `envelope:${channel}`, kind: 'envelope', title: `Envelope: ${channel}`, data, summary: [text],
    ...origin(session, { kind: 'envelope', channel }, null) };
}

export function xyView(session: ViewSession, data: XYData, range: Range): AnalysisView {
  return { id: `xy:${data.xName}-${data.yName}`, kind: 'xy', title: `XY: ${data.xName} vs ${data.yName}`, data,
    ...origin(session, { kind: 'xy', x: data.xName, y: data.yName }, range),
    summary: [...rangeLine(range), `${data.x.length.toLocaleString()} XY points plotted`] };
}

export function eventCorrelationView(session: ViewSession, data: EventCorrelationData): AnalysisView {
  const summary = [`Paired edges: ${data.pairs.length}`];
  if (data.threshold !== undefined) {
    summary.push(`Threshold: ${Number(data.threshold).toPrecision(5)} ${data.units ?? 'V'}`);
  }
  return { id: `event-correlation:${data.analogName}-${data.digitalName}`, kind: 'event-correlation',
    title: `Event correlation: ${data.analogName} ↔ ${data.digitalName}`, data, summary,
    ...origin(session, { kind: 'event-correlation', analog: data.analogName, digital: data.digitalName }, null) };
}

/** Result lines of an eye diagram, shown in the panel and in the main view as text. */
export function eyeSummary(data: EyeDiagram): string[] {
  const lines = [`${data.traces.toLocaleString()} folded traces · ${data.unit_samples.toFixed(2)} samples/UI`];
  const hits = eyeHitRange(data.grid, data.traces);
  if (hits.max > 0) lines.push(`hits ${Math.round(hits.min).toLocaleString()}–${Math.round(hits.max).toLocaleString()}`);
  if (data.kind === 'analog' && data.edge && data.hysteresis_pct !== undefined && data.holdoff_ui !== undefined) {
    lines.push(`Edge: ${data.edge} · Hysteresis ${data.hysteresis_pct}% · Holdoff ${data.holdoff_ui} UI`);
  }
  if (data.kind === 'analog') {
    lines.push(`Eye height: ${data.eye_height_v == null ? 'closed' : `${data.eye_height_v.toFixed(2)} ${data.units ?? 'V'}`} · Eye width: ${data.eye_width_ui == null ? 'closed' : `${data.eye_width_ui.toFixed(2)} UI`}`);
  }
  return lines;
}

export function eyeView(session: ViewSession, request: Extract<AnalysisRequest, { kind: 'eye' }>, data: EyeDiagram): AnalysisView {
  const { channel, options } = request;
  const subtract = options.subtract;
  return { id: `eye:${channel}${subtract ? `-${subtract}` : ''}`, kind: 'eye',
    title: subtract ? `Eye: ${channel} − ${subtract}` : `Eye: ${channel}`, data, summary: eyeSummary(data),
    ...origin(session, request, null) };
}
