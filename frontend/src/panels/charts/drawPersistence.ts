// Persistence density chart: time from the trigger across, level up. Pure; draws
// into a context whose transform maps one unit to one CSS pixel.
import { clearChart, drawFrame, drawLegend, formatSeconds, formatVolts, niceTicks, plotArea, toTicks } from './common';
import { eyeColour } from './drawEye';
import { geometryOf, pixelToData, type ChartGeometry } from './geometry';
import { FAINT, type Picture } from './persistenceData';

/** A time from the trigger with its sign. */
export function formatOffset(seconds: number): string {
  return `${seconds > 0 ? '+' : seconds < 0 ? '−' : ''}${formatSeconds(Math.abs(seconds))}`;
}

export function drawPersistence(ctx: CanvasRenderingContext2D, picture: Picture | null, width: number,
  height: number): ChartGeometry | undefined {
  clearChart(ctx, width, height);
  if (!picture) return undefined;
  const { grid, rows, cols, vMin, vMax, info } = picture;
  const plot = plotArea(width, height);
  const x = { lo: -info.before_s, hi: info.after_s };
  const y = { lo: vMin, hi: vMax };
  let max = 1;
  for (const value of grid) if (value > max) max = value;
  const cellW = plot.width / cols, cellH = plot.height / rows;
  ctx.fillStyle = eyeColour(0);
  ctx.fillRect(plot.left, plot.top, plot.width, plot.height);
  for (let row = 0; row < rows; row++) for (let col = 0; col < cols; col++) {
    const value = grid[row * cols + col];
    if (value < FAINT) continue;
    ctx.fillStyle = eyeColour(value / max);
    ctx.fillRect(plot.left + col * cellW, plot.top + row * cellH, Math.ceil(cellW), Math.ceil(cellH));
  }

  const digital = info.kind === 'digital';
  drawFrame(ctx, plot,
    toTicks(niceTicks(x.lo, x.hi), x.lo, x.hi, formatOffset),
    toTicks(digital ? [0, 1] : niceTicks(y.lo, y.hi), y.lo, y.hi, (v) => (digital ? String(v) : formatVolts(v, info.units))),
    'Time from trigger', info.channel);
  // The trigger's moment, and its level when it is read off the shown channel.
  const dashed = (x0: number, y0: number, x1: number, y1: number) => {
    ctx.strokeStyle = 'rgba(255,255,255,0.6)'; ctx.lineWidth = 1; ctx.setLineDash([6, 4]);
    ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.stroke();
    ctx.setLineDash([]);
  };
  const zero = plot.left + (info.before_s / (x.hi - x.lo)) * plot.width;
  dashed(zero, plot.top, zero, plot.top + plot.height);
  if (info.level !== null && info.trigger === info.channel && info.level > vMin && info.level < vMax) {
    const at = plot.top + (vMax - info.level) / (vMax - vMin) * plot.height;
    dashed(plot.left, at, plot.left + plot.width, at);
  }
  if (picture.total > 0) {
    drawLegend(ctx, plot.left + plot.width - 2, plot.top + 2, plot.font, eyeColour, '0', `${Math.round(max)} passes`);
  }
  return geometryOf(plot, x, y);
}

/** The cell under the pointer as text; null outside the plot. */
export function persistenceReadout(picture: Picture, g: ChartGeometry, px: number, py: number): string | null {
  const at = pixelToData(g, px, py);
  if (!at) return null;
  const { rows, cols, grid, info } = picture;
  const col = Math.min(cols - 1, Math.floor((px - g.plot.left) / g.plot.width * cols));
  const row = Math.min(rows - 1, Math.floor((py - g.plot.top) / g.plot.height * rows));
  const hits = Number(grid[row * cols + col].toFixed(1));
  const level = info.kind === 'analog' ? ` · ${formatVolts(at.y, info.units)}` : '';
  return `t ${formatOffset(at.x)}${level} · ${hits} passes`;
}
