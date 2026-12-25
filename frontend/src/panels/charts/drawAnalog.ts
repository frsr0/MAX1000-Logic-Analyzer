// Canvas drawing for the analog analyses opened in the main view.
import type { EnvelopeData, EventCorrelationData, SpectrogramData, SpectrumData, XYData } from '../../state/analysisViews';
import { drawPeakMarker, geometryOf, MAX_PEAK_MARKERS, shownFraction, zoomedRange, zoomScale, type ChartGeometry, type ChartZoom, type PeakMarker } from './geometry';
import { clearChart, drawFrame, drawLegend, formatHz, formatPlain, formatSeconds, formatVolts, niceTicks, plotArea, text, toTicks } from './common';

/** Frequency limits offered by the "Max frequency" control, below Nyquist. */
const FREQUENCY_STEPS = [1e3, 2e3, 5e3, 1e4, 2e4, 5e4, 1e5, 2e5, 5e5, 1e6, 2e6, 5e6, 1e7, 2e7];

export const nyquistOf = (data: { freqs: number[] }): number => data.freqs[data.freqs.length - 1] || 1;

/** Fixed upper limits worth offering: those below the Nyquist frequency. */
export function frequencyChoices(nyquist: number): number[] {
  return FREQUENCY_STEPS.filter((hz) => hz < nyquist);
}

/**
 * Auto range: four times the highest peak, so a 9600 baud signal fills the
 * chart instead of sitting in its leftmost pixels. Never below 1/100 of
 * Nyquist, never above it; without peaks the whole range.
 */
export function autoMaxFrequency(data: SpectrumData): number {
  const nyquist = nyquistOf(data);
  let highest = 0;
  for (const peak of data.peaks ?? []) highest = Math.max(highest, peak.frequency_hz);
  if (highest <= 0) return nyquist;
  return Math.min(nyquist, Math.max(nyquist / 100, highest * 4));
}

export function drawSpectrum(ctx: CanvasRenderingContext2D, data: SpectrumData, width: number, height: number,
  maxFreq: number = nyquistOf(data), zoom?: ChartZoom): ChartGeometry {
  clearChart(ctx, width, height);
  const { freqs, magnitude } = data;
  const plot = plotArea(width, height);
  const fullX = { lo: 0, hi: maxFreq };
  const x = zoomedRange(fullX, zoom?.x);
  // Scale to the largest bin in view, leaving out 0 Hz: a DC offset (an
  // RS-485 line idling at 2.5 V) would otherwise flatten everything else.
  let maxMag = 1e-9;
  for (let i = 0; i < freqs.length && freqs[i] <= x.hi; i++) {
    if (freqs[i] > 0 && freqs[i] >= x.lo && magnitude[i] > maxMag) maxMag = magnitude[i];
  }
  if (maxMag === 1e-9) for (const m of magnitude) if (m > maxMag) maxMag = m;
  const dcOffScale = freqs[0] === 0 && x.lo <= 0 && magnitude[0] > maxMag * 1.05;
  drawFrame(ctx, plot,
    toTicks(niceTicks(x.lo, x.hi), x.lo, x.hi, formatHz),
    toTicks(niceTicks(0, maxMag, 4), 0, maxMag, formatPlain),
    'frequency', 'magnitude');
  ctx.save();
  ctx.beginPath(); ctx.rect(plot.left, plot.top, plot.width, plot.height); ctx.clip();
  ctx.strokeStyle = '#7fa3c8'; ctx.lineWidth = 1.5;
  ctx.beginPath();
  for (let i = 0; i < freqs.length; i++) {
    const px = plot.left + ((freqs[i] - x.lo) / (x.hi - x.lo)) * plot.width;
    const py = plot.top + plot.height - (magnitude[i] / maxMag) * plot.height;
    if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    if (freqs[i] > x.hi) break;
  }
  ctx.stroke();
  ctx.restore();
  if (dcOffScale) {
    text(ctx, `0 Hz (DC) ${formatPlain(magnitude[0])}, off scale`, plot.left + 6, plot.top + plot.height - 6,
      'left', 'bottom', '#8a96a8');
  }
  // Each peak (the strongest eight) gets a dashed line and a numbered marker at its height; the
  // numbers match the list in the summary above the chart, which has every peak as text.
  const radius = plot.font * 0.7;
  const markers: PeakMarker[] = [];
  (data.peaks ?? []).slice(0, MAX_PEAK_MARKERS).forEach((peak, index) => {
    if (peak.frequency_hz < x.lo || peak.frequency_hz > x.hi) return;
    const px = plot.left + ((peak.frequency_hz - x.lo) / (x.hi - x.lo)) * plot.width;
    ctx.strokeStyle = 'rgba(255,213,79,0.55)'; ctx.lineWidth = 1; ctx.setLineDash([4, 4]);
    ctx.beginPath(); ctx.moveTo(px, plot.top); ctx.lineTo(px, plot.top + plot.height); ctx.stroke();
    ctx.setLineDash([]);
    const py = Math.max(plot.top + radius, plot.top + plot.height - Math.min(1, peak.magnitude / maxMag) * plot.height);
    markers.push({ n: index + 1, x: px, y: py, radius, font: plot.font });
  });
  for (const marker of markers) drawPeakMarker(ctx, marker, false);
  return { ...geometryOf(plot, x, { lo: 0, hi: maxMag }, undefined, { x: fullX, y: { lo: 0, hi: maxMag } }), markers };
}

/**
 * Auto range for a spectrogram, which has no peak list: the frequency below
 * which 99% of the energy above 0 Hz lies, plus half again. Same limits as
 * the spectrum's Auto.
 */
export function autoMaxFrequencySpectrogram(data: SpectrogramData): number {
  const nyquist = nyquistOf(data);
  const energy = data.freqs.map((f, y) => (f > 0 ? data.magnitude.reduce((sum, row) => sum + (row[y] ?? 0) ** 2, 0) : 0));
  const total = energy.reduce((a, b) => a + b, 0);
  if (total <= 0) return nyquist;
  let running = 0;
  let edge = nyquist;
  for (let y = 0; y < energy.length; y++) {
    running += energy[y];
    if (running >= total * 0.99) { edge = data.freqs[y]; break; }
  }
  return Math.min(nyquist, Math.max(nyquist / 100, edge * 1.5));
}

/** Colour range of the spectrogram, in dB below its strongest cell above 0 Hz. */
export const SPECTROGRAM_DB_RANGE = 60;

/** Cell colour for a level from 0 (weakest) to 1 (strongest). */
const spectrogramColour = (level: number) => `hsl(${240 - level * 240} 80% ${20 + level * 55}%)`;

export function drawSpectrogram(ctx: CanvasRenderingContext2D, data: SpectrogramData, width: number, height: number,
  maxFreq: number = nyquistOf(data), zoom?: ChartZoom): ChartGeometry {
  clearChart(ctx, width, height);
  const plot = plotArea(width, height);
  const rows = data.magnitude;
  const tEnd = data.times.length ? data.times[data.times.length - 1] : 0;
  const fullX = { lo: 0, hi: tEnd };
  const x = zoomedRange(fullX, zoom?.x);
  drawFrame(ctx, plot,
    toTicks(niceTicks(x.lo, x.hi), x.lo, x.hi, formatSeconds),
    toTicks(niceTicks(0, maxFreq), 0, maxFreq, formatHz),
    'time', 'frequency');
  // Bins up to the chosen limit; the colour scale leaves out 0 Hz (a DC offset
  // would otherwise be the only bright row) and is in dB, so weak bytes show.
  let bins = 0;
  while (bins < data.freqs.length && data.freqs[bins] <= maxFreq) bins++;
  let maxMag = 0;
  for (const row of rows) for (let y = 0; y < bins; y++) if (data.freqs[y] > 0) maxMag = Math.max(maxMag, row[y]);
  if (maxMag <= 0) for (const row of rows) for (const value of row) maxMag = Math.max(maxMag, value);
  maxMag = Math.max(maxMag, 1e-12);
  const cellH = plot.height / Math.max(1, bins);
  const cellW = plot.width / Math.max(1, rows.length) * zoomScale(fullX, x);
  const startPx = plot.left + shownFraction(0, fullX, x) * plot.width;
  ctx.save();
  ctx.beginPath(); ctx.rect(plot.left, plot.top, plot.width, plot.height); ctx.clip();
  for (let col = 0; col < rows.length; col++) {
    const from = startPx + col * cellW;
    if (from + cellW <= plot.left || from >= plot.left + plot.width) continue;
    for (let y = 0; y < Math.min(bins, rows[col].length); y++) {
      const db = 20 * Math.log10(Math.max(rows[col][y], 1e-12) / maxMag);
      ctx.fillStyle = spectrogramColour(Math.max(0, Math.min(1, 1 + db / SPECTROGRAM_DB_RANGE)));
      ctx.fillRect(from, plot.top + plot.height - (y + 1) * cellH, Math.ceil(cellW), Math.ceil(cellH) + 1);
    }
  }
  ctx.restore();
  // Colour key in the top right corner of the plot: 0 dB (strongest) to the bottom of the range.
  if (rows.length) {
    drawLegend(ctx, plot.left + plot.width - 4, plot.top + 4, plot.font,
      (t) => spectrogramColour(1 - t), '0 dB', `−${SPECTROGRAM_DB_RANGE} dB`);
  }
  return geometryOf(plot, x, { lo: 0, hi: maxFreq }, maxMag, { x: fullX, y: { lo: 0, hi: maxFreq } });
}

export function drawEnvelope(ctx: CanvasRenderingContext2D, data: EnvelopeData, width: number, height: number,
  zoom?: ChartZoom): ChartGeometry {
  clearChart(ctx, width, height);
  const plot = plotArea(width, height);
  // Reduce instead of spreading: a large envelope would overflow the
  // argument list and throw RangeError.
  let lo = Infinity, hi = -Infinity;
  for (const v of data.min) if (v < lo) lo = v;
  for (const v of data.max) if (v > hi) hi = v;
  if (!Number.isFinite(lo)) lo = 0;
  if (!Number.isFinite(hi)) hi = 0;
  if (hi <= lo) hi = lo + 1;
  const fullX = { lo: 0, hi: data.duration_s };
  const x = zoomedRange(fullX, zoom?.x);
  drawFrame(ctx, plot,
    toTicks(niceTicks(x.lo, x.hi), x.lo, x.hi, formatSeconds),
    toTicks(niceTicks(lo, hi), lo, hi, (v) => formatVolts(v, data.units)),
    'time', (data.units ?? 'V') === 'V' ? 'voltage' : `value (${data.units})`);
  const yOf = (v: number) => plot.top + plot.height - ((v - lo) / (hi - lo)) * plot.height;
  const xOf = (i: number, count: number) => plot.left + shownFraction(i / Math.max(1, count - 1), fullX, x) * plot.width;
  ctx.fillStyle = 'rgba(79,195,247,0.28)'; ctx.strokeStyle = 'rgba(79,195,247,0.9)'; ctx.lineWidth = 1;
  ctx.save();
  ctx.beginPath(); ctx.rect(plot.left, plot.top, plot.width, plot.height); ctx.clip();
  ctx.beginPath();
  data.max.forEach((v, i) => { if (i) ctx.lineTo(xOf(i, data.max.length), yOf(v)); else ctx.moveTo(xOf(i, data.max.length), yOf(v)); });
  for (let i = data.min.length - 1; i >= 0; i--) ctx.lineTo(xOf(i, data.min.length), yOf(data.min[i]));
  ctx.closePath(); ctx.fill(); ctx.stroke();
  ctx.restore();
  return geometryOf(plot, x, { lo, hi }, undefined, { x: fullX, y: { lo, hi } });
}

export function drawXY(ctx: CanvasRenderingContext2D, data: XYData, width: number, height: number,
  zoom?: ChartZoom): ChartGeometry {
  clearChart(ctx, width, height);
  const plot = plotArea(width, height);
  const { x, y } = data;
  let xlo = Infinity, xhi = -Infinity, ylo = Infinity, yhi = -Infinity;
  for (let i = 0; i < x.length; i++) {
    if (x[i] < xlo) xlo = x[i];
    if (x[i] > xhi) xhi = x[i];
    if (y[i] < ylo) ylo = y[i];
    if (y[i] > yhi) yhi = y[i];
  }
  if (!(xhi > xlo)) { xlo = Number.isFinite(xlo) ? xlo : 0; xhi = xlo + 1; }
  if (!(yhi > ylo)) { ylo = Number.isFinite(ylo) ? ylo : 0; yhi = ylo + 1; }
  const fullX = { lo: xlo, hi: xhi }, fullY = { lo: ylo, hi: yhi };
  const shownX = zoomedRange(fullX, zoom?.x), shownY = zoomedRange(fullY, zoom?.y);
  drawFrame(ctx, plot,
    toTicks(niceTicks(shownX.lo, shownX.hi), shownX.lo, shownX.hi, (v) => formatVolts(v, data.xUnits)),
    toTicks(niceTicks(shownY.lo, shownY.hi), shownY.lo, shownY.hi, (v) => formatVolts(v, data.yUnits)),
    `${data.xName} (X)`, `${data.yName} (Y)`);
  ctx.save();
  ctx.beginPath(); ctx.rect(plot.left, plot.top, plot.width, plot.height); ctx.clip();
  ctx.strokeStyle = 'rgba(255,213,79,0.6)'; ctx.lineWidth = 1;
  ctx.beginPath();
  for (let i = 0; i < x.length; i++) {
    const px = plot.left + ((x[i] - shownX.lo) / (shownX.hi - shownX.lo)) * plot.width;
    const py = plot.top + plot.height - ((y[i] - shownY.lo) / (shownY.hi - shownY.lo)) * plot.height;
    if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
  }
  ctx.stroke();
  ctx.restore();
  return geometryOf(plot, shownX, shownY, undefined, { x: fullX, y: fullY });
}

export function drawEventCorrelation(ctx: CanvasRenderingContext2D, data: EventCorrelationData, width: number, height: number): void {
  clearChart(ctx, width, height);
  const plot = plotArea(width, height);
  const pairs = data.pairs.slice(0, 500);
  // Reduce instead of spreading: pairing many edges would overflow the
  // argument list and throw RangeError.
  let maxAbs = 1;
  for (const p of pairs) {
    const v = Math.abs(Number(p.lag_samples));
    if (Number.isFinite(v) && v > maxAbs) maxAbs = v;
  }
  drawFrame(ctx, plot,
    toTicks(niceTicks(1, Math.max(2, pairs.length), 5), 1, Math.max(2, pairs.length), formatPlain),
    toTicks(niceTicks(-maxAbs, maxAbs, 4), -maxAbs, maxAbs, formatPlain),
    `edge pair (${data.analogName} ↔ ${data.digitalName})`, 'lag (samples)');
  const zero = plot.top + plot.height / 2;
  ctx.strokeStyle = 'rgba(255,255,255,0.35)'; ctx.setLineDash([5, 4]);
  ctx.beginPath(); ctx.moveTo(plot.left, zero); ctx.lineTo(plot.left + plot.width, zero); ctx.stroke();
  ctx.setLineDash([]);
  ctx.strokeStyle = '#7fa3c8'; ctx.lineWidth = 1.5;
  ctx.beginPath();
  pairs.forEach((pair, i) => {
    const px = plot.left + (i / Math.max(1, pairs.length - 1)) * plot.width;
    const py = zero - (Number(pair.lag_samples) / maxAbs) * (plot.height / 2);
    if (i) ctx.lineTo(px, py); else ctx.moveTo(px, py);
  });
  ctx.stroke();
}
