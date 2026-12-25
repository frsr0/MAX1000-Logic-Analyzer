// Text readout of the data under a pointer on an analysis chart.
import type { AnalysisView } from '../../state/analysisViews';
import { formatHz, formatPlain, formatSeconds, formatVolts } from './common';
import { nearestIndex, pixelToData, type ChartGeometry } from './geometry';

const signed = (text: string) => text.replace('-', '−');

/** The readout for the pointer at (px, py) in CSS pixels; null outside the plot or for a chart without one. */
export function readoutAt(view: AnalysisView, g: ChartGeometry, px: number, py: number): string | null {
  const at = pixelToData(g, px, py);
  if (!at) return null;
  switch (view.kind) {
    case 'spectrum': {
      const i = nearestIndex(view.data.freqs, at.x);
      return `f ${formatHz(view.data.freqs[i])} · ${formatPlain(view.data.magnitude[i])}`;
    }
    case 'spectrogram': {
      const { freqs, times, magnitude } = view.data;
      if (!magnitude.length || !freqs.length) return null;
      const tEnd = times[times.length - 1] ?? 0;
      const column = Math.min(magnitude.length - 1, Math.max(0, Math.floor(at.x / (tEnd > 0 ? tEnd : 1) * magnitude.length)));
      let bins = 0;
      while (bins < freqs.length && freqs[bins] <= g.y.hi) bins++;
      const bin = Math.min(Math.max(bins, 1) - 1, Math.max(0, Math.floor(at.y / g.y.hi * bins)));
      const value = magnitude[column][bin] ?? 0;
      const db = 20 * Math.log10(Math.max(value, 1e-12) / (g.reference ?? 1));
      return `t ${formatSeconds(at.x)} · f ${formatHz(freqs[bin])} · ${signed(db.toFixed(0))} dB`;
    }
    case 'envelope': {
      const { min, max, duration_s } = view.data;
      if (!min.length) return null;
      const i = Math.min(min.length - 1, Math.max(0, Math.round(at.x / (duration_s || 1) * (min.length - 1))));
      return `t ${formatSeconds(at.x)} · ${formatPlain(min[i])}–${formatVolts(max[i], view.data.units)}`;
    }
    case 'xy': {
      const { x, y } = view.data;
      const { left, top, width, height } = g.plot;
      let best = -1, bestDistance = Infinity;
      for (let i = 0; i < x.length; i++) {
        const dx = left + (x[i] - g.x.lo) / (g.x.hi - g.x.lo) * width - px;
        const dy = top + height - (y[i] - g.y.lo) / (g.y.hi - g.y.lo) * height - py;
        const distance = dx * dx + dy * dy;
        if (distance < bestDistance) { best = i; bestDistance = distance; }
      }
      const { xUnits, yUnits } = view.data;
      return best < 0 ? null : `x ${formatVolts(x[best], xUnits)} · y ${formatVolts(y[best], yUnits)}`;
    }
    case 'eye': {
      const { grid, ui_width: uiWidth } = view.data;
      const rows = grid.length, cols = grid[0]?.length ?? 0;
      const half = (uiWidth ?? 2) / 2;
      const col = Math.min(cols - 1, Math.max(0, Math.floor((at.x + half) / (2 * half) * cols)));
      const row = Math.min(rows - 1, Math.max(0, Math.floor(py / g.plot.height * rows)));
      // Cells hold hits per trace; the readout shows the count.
      const hits = (grid[row]?.[col] ?? 0) * view.data.traces;
      const volts = view.data.kind === 'analog' && view.data.v_min !== undefined ? ` · ${formatVolts(at.y, view.data.units)}` : '';
      const ui = `${at.x < 0 ? '−' : ''}${Math.abs(at.x).toFixed(2)} UI`;
      return `${ui}${volts} · ${Math.round(hits)} hits`;
    }
    case 'event-correlation': return null;
  }
}
