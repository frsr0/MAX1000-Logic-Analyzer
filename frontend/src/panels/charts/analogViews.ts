// Turns analog analysis results into main-view tabs: id, title and the key
// numbers as text lines (shown in the panel and above the chart).
import type { AnalysisView, EnvelopeData, EventCorrelationData, SpectrogramData, SpectrumData, XYData } from '../../state/analysisViews';

type Range = [number, number] | null;
const rangeLine = (range: Range) =>
  range ? [`Samples ${range[0].toLocaleString()} to ${range[1].toLocaleString()}`] : [];

export function spectrumView(sessionId: string, channel: string, data: SpectrumData, range: Range): AnalysisView {
  const summary = [...rangeLine(range)];
  if (data.peaks?.length) summary.push(`Peaks: ${data.peaks.map((p) => `${(p.frequency_hz / 1e3).toFixed(2)} kHz`).join(' · ')}`);
  return { id: `spectrum:${channel}`, kind: 'spectrum', title: `Spectrum: ${channel}`, sessionId, data, summary };
}

export function spectrogramView(sessionId: string, channel: string, data: SpectrogramData, range: Range): AnalysisView {
  const last = data.freqs.length ? data.freqs[data.freqs.length - 1] : null;
  return { id: `spectrogram:${channel}`, kind: 'spectrogram', title: `Spectrogram: ${channel}`, sessionId, data,
    summary: [...rangeLine(range),
      `${data.magnitude.length} time slices × ${data.freqs.length} frequency bins${last === null ? '' : `, up to ${(last / 1e3).toFixed(1)} kHz`}`] };
}

export function envelopeView(sessionId: string, channel: string, data: EnvelopeData): AnalysisView {
  let text = `${data.max.length} envelope points`;
  if (data.min.length && data.max.length) {
    let lo = Infinity, hi = -Infinity;
    for (const v of data.min) if (v < lo) lo = v;
    for (const v of data.max) if (v > hi) hi = v;
    text += `, ${lo.toPrecision(4)} V to ${hi.toPrecision(4)} V`;
  }
  return { id: `envelope:${channel}`, kind: 'envelope', title: `Envelope: ${channel}`, sessionId, data, summary: [text] };
}

export function xyView(sessionId: string, data: XYData, range: Range): AnalysisView {
  return { id: `xy:${data.xName}-${data.yName}`, kind: 'xy', title: `XY: ${data.xName} vs ${data.yName}`, sessionId, data,
    summary: [...rangeLine(range), `${data.x.length.toLocaleString()} XY points plotted`] };
}

export function eventCorrelationView(sessionId: string, data: EventCorrelationData): AnalysisView {
  const summary = [`Paired edges: ${data.pairs.length}`];
  if (data.threshold !== undefined) summary.push(`Threshold: ${Number(data.threshold).toPrecision(5)} V`);
  return { id: `event-correlation:${data.analogName}-${data.digitalName}`, kind: 'event-correlation',
    title: `Event correlation: ${data.analogName} ↔ ${data.digitalName}`, sessionId, data, summary };
}
