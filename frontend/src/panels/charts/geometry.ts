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
}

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

/** Geometry of a chart that is not zoomed. */
export function geometryOf(plot: ChartGeometry['plot'], x: Range, y: Range, reference?: number): ChartGeometry {
  return { plot: { left: plot.left, top: plot.top, width: plot.width, height: plot.height }, x, y, full: { x, y }, reference };
}
