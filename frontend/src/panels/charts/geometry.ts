// What a chart drew, as numbers: lets pointer positions be turned back into data values.

export interface Range { lo: number; hi: number }

export interface ChartGeometry {
  /** The plot rectangle in CSS pixels. */
  plot: { left: number; top: number; width: number; height: number };
  /** Data range at the left and right edge of the plot. */
  x: Range;
  /** Data range at the bottom (`lo`) and top (`hi`) edge of the plot. */
  y: Range;
  /** The range with nothing zoomed. */
  full: { x: Range; y: Range };
  /** Colour reference of a spectrogram: the magnitude drawn as 0 dB. */
  reference?: number;
  /** Numbered markers of a spectrum's peaks, in pixels. */
  markers?: PeakMarker[];
}

export interface PeakMarker { n: number; x: number; y: number; radius: number; font: number }

/** Peaks beyond this many are listed in the summary but have no marker. */
export const MAX_PEAK_MARKERS = 8;

/** A numbered disc; `highlighted` adds a ring. Used by the chart and by its overlay. */
export function drawPeakMarker(ctx: CanvasRenderingContext2D, marker: PeakMarker, highlighted: boolean): void {
  ctx.beginPath(); ctx.arc(marker.x, marker.y, marker.radius, 0, Math.PI * 2);
  ctx.fillStyle = '#ffd54f'; ctx.fill();
  if (highlighted) {
    ctx.beginPath(); ctx.arc(marker.x, marker.y, marker.radius + 3, 0, Math.PI * 2);
    ctx.strokeStyle = '#ffffff'; ctx.lineWidth = 2; ctx.stroke();
  }
  ctx.font = `bold ${Math.round(marker.font * 0.85)}px monospace`;
  ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillStyle = '#10131a';
  ctx.fillText(String(marker.n), marker.x, marker.y + 0.5);
}

/** A zoomed view: the x range to show, and for charts that zoom both ways the y range. */
export interface ChartZoom { x: Range; y?: Range }

export interface DataPoint { x: number; y: number }

/** Data values under a pixel inside the plot; null outside it. */
export function pixelToData(g: ChartGeometry, px: number, py: number): DataPoint | null {
  const { left, top, width, height } = g.plot;
  if (px < left || px > left + width || py < top || py > top + height) return null;
  return {
    x: g.x.lo + ((px - left) / width) * (g.x.hi - g.x.lo),
    y: g.y.lo + ((top + height - py) / height) * (g.y.hi - g.y.lo),
  };
}

/** Index of the entry of an ascending list closest to `value` (0 for an empty list). */
export function nearestIndex(values: ArrayLike<number>, value: number): number {
  let lo = 0, hi = values.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (values[mid] < value) lo = mid + 1; else hi = mid;
  }
  return lo > 0 && value - values[lo - 1] < values[lo] - value ? lo - 1 : lo;
}

/** Geometry of a chart; `full` is the range with nothing zoomed (the shown range when omitted). */
export function geometryOf(plot: ChartGeometry['plot'], x: Range, y: Range, reference?: number,
  full: ChartGeometry['full'] = { x, y }): ChartGeometry {
  return { plot: { left: plot.left, top: plot.top, width: plot.width, height: plot.height }, x, y, full, reference };
}

/** The range to draw: `zoom` limited to `full`, or `full` itself without a zoom or when the zoom lies outside it. */
export function zoomedRange(full: Range, zoom?: Range): Range {
  if (!zoom) return full;
  const lo = Math.max(full.lo, zoom.lo), hi = Math.min(full.hi, zoom.hi);
  return hi > lo ? { lo, hi } : full;
}

/**
 * Where position `u` (0 at the start of the full range, 1 at its end) falls in
 * the shown range, as a fraction of the plot. Degenerate ranges count as one unit wide.
 */
export function shownFraction(u: number, full: Range, shown: Range): number {
  const fullSpan = full.hi - full.lo || 1;
  return (full.lo + u * fullSpan - shown.lo) / (shown.hi - shown.lo || fullSpan);
}

/** How many times wider the shown range makes things than the full range does (1 when not zoomed). */
export function zoomScale(full: Range, shown: Range): number {
  const fullSpan = full.hi - full.lo || 1;
  return fullSpan / (shown.hi - shown.lo || fullSpan);
}
