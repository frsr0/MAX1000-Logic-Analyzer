// Eye-density heatmap with axis labels. Pure: draws into a context whose
// transform already maps one unit to one CSS pixel.
import type { EyeDiagram } from '../../api/client';
import { drawLegend, labelFontPx } from './common';
import { geometryOf, shownFraction, zoomedRange, zoomScale, type ChartGeometry, type ChartZoom } from './geometry';

/** A unit-interval position with its sign, to two decimals (three when zoomed in far). */
export function formatUI(value: number, digits = 2): string {
  const rounded = Number(Math.abs(value).toFixed(digits));
  return `${rounded === 0 ? '' : value < 0 ? '−' : '+'}${rounded} UI`;
}

/** Cell colour for a hit density from 0 (no hits) to 1 (the busiest cell). */
export const eyeColour = (level: number) => `hsl(${240 - level * 240} 80% ${18 + level * 58}%)`;

/**
 * Fewest (not counting empty cells) and most hits in one cell; 0 and 0 for an empty grid.
 * The backend sends each cell as hits per trace, so `traces` turns it back into a count.
 */
export function eyeHitRange(grid: number[][], traces: number): { min: number; max: number } {
  let min = Infinity, max = 0;
  for (const row of grid) for (const value of row) {
    if (value > max) max = value;
    if (value > 0 && value < min) min = value;
  }
  return { min: Number.isFinite(min) ? min * traces : 0, max: max * traces };
}

export function drawEye(ctx: CanvasRenderingContext2D, data: EyeDiagram, width: number, height: number, zoom?: ChartZoom): ChartGeometry {
  const rows = data.grid.length;
  const cols = data.grid[0]?.length ?? 0;
  const half = (data.ui_width ?? 2) / 2;
  const fullX = { lo: -half, hi: half };
  const x = zoomedRange(fullX, zoom?.x);
  let max = 1e-9;
  for (const row of data.grid) for (const value of row) max = Math.max(max, value);
  const cellW = width / cols * zoomScale(fullX, x);
  const startPx = shownFraction(0, fullX, x) * width;
  for (let y = 0; y < rows; y++) for (let col = 0; col < cols; col++) {
    const left = startPx + col * cellW;
    if (left + cellW <= 0 || left >= width) continue;
    ctx.fillStyle = eyeColour(data.grid[y][col] / max);
    ctx.fillRect(left, y * height / rows, Math.ceil(cellW), Math.ceil(height / rows));
  }

  const font = labelFontPx(width, height);
  const pad = Math.round(font / 3) + 2;

  // Unit-interval grid: the centre line and quarter lines.
  ctx.lineWidth = 1;
  for (const fraction of [0.25, 0.5, 0.75]) {
    ctx.strokeStyle = fraction === 0.5 ? 'rgba(255,255,255,0.35)' : 'rgba(255,255,255,0.15)';
    ctx.setLineDash([4, 4]);
    ctx.beginPath(); ctx.moveTo(width * fraction, 0); ctx.lineTo(width * fraction, height); ctx.stroke();
  }
  ctx.setLineDash([]);

  // Labels carry a dark outline so they stay readable over the heatmap.
  ctx.font = `${font}px monospace`;
  const label = (text: string, x: number, y: number, align: CanvasTextAlign) => {
    ctx.textAlign = align;
    ctx.lineWidth = 3; ctx.strokeStyle = 'rgba(10,12,18,0.85)'; ctx.strokeText(text, x, y);
    ctx.fillStyle = '#e6ebf2'; ctx.fillText(text, x, y);
  };

  if (data.kind === 'analog' && data.v_min !== undefined && data.v_max !== undefined) {
    const span = data.v_max - data.v_min || 1;
    if (data.threshold !== undefined) {
      const y = (data.v_max - data.threshold) / span * height;
      ctx.lineWidth = 1;
      ctx.strokeStyle = 'rgba(255,255,255,0.6)';
      ctx.setLineDash([6, 4]);
      ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(width, y); ctx.stroke();
      ctx.setLineDash([]);
      label(`threshold ${data.threshold.toFixed(2)} ${data.units ?? 'V'}`, width - pad, y - pad, 'right');
    }
    ctx.textBaseline = 'top';
    label(`${data.v_max.toFixed(2)} ${data.units ?? 'V'}`, pad, pad, 'left');
    ctx.textBaseline = 'bottom';
    label(`${data.v_min.toFixed(2)} ${data.units ?? 'V'}`, pad, height - font - pad * 2, 'left');
  }

  ctx.textBaseline = 'bottom';
  const digits = x.hi - x.lo < 0.5 ? 3 : 2;
  label(formatUI(x.lo, digits), pad, height - pad, 'left');
  label(formatUI(x.lo + (x.hi - x.lo) / 4, digits), width / 4, height - pad, 'center');
  label(formatUI(x.lo + (x.hi - x.lo) / 2, digits), width / 2, height - pad, 'center');
  label(formatUI(x.lo + (x.hi - x.lo) * 3 / 4, digits), width * 3 / 4, height - pad, 'center');
  label(formatUI(x.hi, digits), width - pad, height - pad, 'right');
  // Colour key in the top right corner, away from the eye opening in the middle.
  const hits = eyeHitRange(data.grid, data.traces);
  const lowest = hits.min / (hits.max || 1);
  if (hits.max > 0) {
    drawLegend(ctx, width - pad, pad, font, (t) => eyeColour(lowest + (1 - lowest) * t),
      String(Math.round(hits.min)), `${Math.round(hits.max)} hits`);
  }
  const analog = data.kind === 'analog' && data.v_min !== undefined && data.v_max !== undefined;
  const y = analog ? { lo: data.v_min!, hi: data.v_max! } : { lo: 0, hi: 1 };
  return geometryOf({ left: 0, top: 0, width, height }, x, y, undefined, { x: fullX, y });
}
