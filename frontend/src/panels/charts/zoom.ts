// Zoom ranges for the analysis charts: from a drag, from the mouse wheel, and as text.
import type { ViewKind } from '../../state/analysisViews';
import { formatHz, formatSeconds, formatVolts } from './common';
import { formatUI } from './drawEye';
import { pixelToData, type ChartGeometry, type ChartZoom, type DataPoint, type Range } from './geometry';

/** A drag shorter than this (in CSS pixels) is a click, not a zoom. */
export const MIN_DRAG_PX = 4;
/** The wheel never zooms in past this fraction of the full range. */
const MIN_SPAN = 1e-4;
const WHEEL_STEP = 0.8;

const clamp = (value: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, value));
const clampTo = (full: Range, r: Range): Range => ({ lo: Math.max(full.lo, r.lo), hi: Math.min(full.hi, r.hi) });
const same = (a: Range, b: Range) => a.lo === b.lo && a.hi === b.hi;

/** The zoom for these ranges, or null when they show everything. */
function build(g: ChartGeometry, x: Range, y?: Range): ChartZoom | null {
  const xr = clampTo(g.full.x, x);
  const yr = y && clampTo(g.full.y, y);
  if (same(xr, g.full.x) && (!yr || same(yr, g.full.y))) return null;
  return yr ? { x: xr, y: yr } : { x: xr };
}

/**
 * Zoom to the rectangle dragged from `a` to `b` (CSS pixels; both ends are
 * held to the plot). Charts that zoom one way use the horizontal extent; with
 * `both`, a direction dragged less than MIN_DRAG_PX keeps its current range.
 * Returns undefined for a drag too short to be one, null when the result shows everything.
 */
export function dragZoom(g: ChartGeometry, both: boolean, a: { x: number; y: number }, b: { x: number; y: number }): ChartZoom | null | undefined {
  const wide = Math.abs(b.x - a.x) >= MIN_DRAG_PX;
  const tall = both && Math.abs(b.y - a.y) >= MIN_DRAG_PX;
  if (!wide && !tall) return undefined;
  const { left, top, width, height } = g.plot;
  const at = (p: { x: number; y: number }) => pixelToData(g, clamp(p.x, left, left + width), clamp(p.y, top, top + height))!;
  const p = at(a), q = at(b);
  const x = wide ? { lo: Math.min(p.x, q.x), hi: Math.max(p.x, q.x) } : g.x;
  const y = both ? (tall ? { lo: Math.min(p.y, q.y), hi: Math.max(p.y, q.y) } : g.y) : undefined;
  return build(g, x, y);
}

function scaled(r: Range, full: Range, centre: number, factor: number): Range {
  const span = Math.min((r.hi - r.lo) * factor, full.hi - full.lo);
  if (span >= full.hi - full.lo) return full;
  // Keep the point under the pointer where it was, then slide back inside the full range.
  const lo = clamp(centre - (centre - r.lo) * factor, full.lo, full.hi - span);
  return { lo, hi: lo + span };
}

/**
 * One wheel notch in or out around `at`. Undefined when already as far in as the wheel goes;
 * null when the result shows everything.
 */
export function wheelZoom(g: ChartGeometry, both: boolean, at: DataPoint, zoomIn: boolean): ChartZoom | null | undefined {
  const factor = zoomIn ? WHEEL_STEP : 1 / WHEEL_STEP;
  if (zoomIn && (g.x.hi - g.x.lo) * factor < (g.full.x.hi - g.full.x.lo) * MIN_SPAN) return undefined;
  return build(g, scaled(g.x, g.full.x, at.x, factor), both ? scaled(g.y, g.full.y, at.y, factor) : undefined);
}

const span = (r: Range, format: (v: number) => string) => `${format(r.lo)}–${format(r.hi)}`;

/** The zoomed range as text, e.g. "Zoom 2 kHz–6.5 kHz". */
export function describeZoom(kind: ViewKind, zoom: ChartZoom, units: { x?: string; y?: string } = {}): string {
  switch (kind) {
    case 'spectrum': return `Zoom ${span(zoom.x, formatHz)}`;
    case 'eye': return `Zoom ${span(zoom.x, (v) => formatUI(v, 3))}`;
    case 'xy': return `Zoom x ${span(zoom.x, (v) => formatVolts(v, units.x))} · y ${span(zoom.y!, (v) => formatVolts(v, units.y))}`;
    default: return `Zoom ${span(zoom.x, formatSeconds)}`;
  }
}
