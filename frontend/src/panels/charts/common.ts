// Shared pieces of the canvas charts: label sizing, number formats, ticks and
// a labelled plot frame. Pure; drawing goes to a context mapped to CSS pixels.

/** Label size grows with the chart, within a readable range. */
export function labelFontPx(width: number, height: number): number {
  return Math.max(11, Math.min(18, Math.round(Math.min(width, height) / 32)));
}

const trim = (value: number, digits = 3) => String(Number(value.toPrecision(digits)));

export function formatHz(hz: number): string {
  const abs = Math.abs(hz);
  if (abs >= 1e6) return `${trim(hz / 1e6)} MHz`;
  if (abs >= 1e3) return `${trim(hz / 1e3)} kHz`;
  return `${trim(hz)} Hz`;
}

export function formatSeconds(s: number): string {
  const abs = Math.abs(s);
  if (abs === 0) return '0 s';
  if (abs >= 1) return `${trim(s)} s`;
  if (abs >= 1e-3) return `${trim(s * 1e3)} ms`;
  if (abs >= 1e-6) return `${trim(s * 1e6)} µs`;
  return `${trim(s * 1e9)} ns`;
}

/** A span of time in one unit, e.g. "12.4–18.75 ms". */
export function formatSecondsRange(from: number, to: number): string {
  const largest = Math.max(Math.abs(from), Math.abs(to));
  const [scale, unit] = largest >= 1 ? [1, 's'] : largest >= 1e-3 ? [1e3, 'ms'] : largest >= 1e-6 ? [1e6, 'µs'] : [1e9, 'ns'];
  return `${trim(from * scale, 4)}–${trim(to * scale, 4)} ${unit}`;
}

/** A level of an analog channel; math channels may be in other units than volts. */
export const formatVolts = (v: number, units = 'V') => `${trim(v)} ${units}`;
export const formatPlain = (v: number) => trim(v);

/** Round values in [low, high], about `target` of them, at 1, 2 or 5 times a power of ten. */
export function niceTicks(low: number, high: number, target = 6): number[] {
  const span = high - low;
  if (!(span > 0)) return [low];
  const raw = span / target;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].find((m) => m * power >= raw)! * power;
  const ticks: number[] = [];
  for (let v = Math.ceil(low / step - 1e-9) * step; v <= high + step * 1e-9; v += step) {
    ticks.push(Number(v.toPrecision(12)));
  }
  return ticks;
}

export interface Plot { left: number; top: number; width: number; height: number; font: number }
export interface Tick { frac: number; label: string }

export function plotArea(width: number, height: number): Plot {
  const font = labelFontPx(width, height);
  const left = Math.round(font * 5.2);
  const top = font;
  return { left, top, font,
    width: Math.max(1, width - left - font * 3), // room for the last x label
    height: Math.max(1, height - top - Math.round(font * 3)) };
}

export function text(ctx: CanvasRenderingContext2D, value: string, x: number, y: number,
  align: CanvasTextAlign, baseline: CanvasTextBaseline = 'alphabetic', color = '#c4cfdd'): void {
  ctx.textAlign = align; ctx.textBaseline = baseline;
  ctx.fillStyle = color;
  ctx.fillText(value, x, y);
}

export function clearChart(ctx: CanvasRenderingContext2D, width: number, height: number): void {
  ctx.fillStyle = '#10131a';
  ctx.fillRect(0, 0, width, height);
}

/** Grid, border, tick labels and axis titles. `frac` runs left to right and bottom to top. */
export function drawFrame(ctx: CanvasRenderingContext2D, plot: Plot, xTicks: Tick[], yTicks: Tick[],
  xTitle: string, yTitle: string): void {
  const { left, top, width, height, font } = plot;
  ctx.font = `${font}px monospace`;
  ctx.lineWidth = 1;
  ctx.strokeStyle = 'rgba(255,255,255,0.10)';
  ctx.beginPath();
  for (const t of xTicks) { const x = left + t.frac * width; ctx.moveTo(x, top); ctx.lineTo(x, top + height); }
  for (const t of yTicks) { const y = top + height - t.frac * height; ctx.moveTo(left, y); ctx.lineTo(left + width, y); }
  ctx.stroke();
  ctx.strokeStyle = 'rgba(255,255,255,0.35)';
  ctx.strokeRect(left, top, width, height);
  for (const t of xTicks) text(ctx, t.label, left + t.frac * width, top + height + 4, 'center', 'top');
  for (const t of yTicks) text(ctx, t.label, left - 6, top + height - t.frac * height, 'right', 'middle');
  // Sits on the bottom of plotArea()'s margin, so that descenders are not cut off.
  text(ctx, xTitle, left + width / 2, top + height + font * 3 - 1, 'center', 'bottom', '#9aa7b8');
  ctx.save();
  ctx.translate(font * 0.2, top + height / 2);
  ctx.rotate(-Math.PI / 2);
  text(ctx, yTitle, 0, 0, 'center', 'top', '#9aa7b8');
  ctx.restore();
}

export const toTicks = (values: number[], low: number, high: number, format: (v: number) => string): Tick[] =>
  values.map((v) => ({ frac: high > low ? (v - low) / (high - low) : 0, label: format(v) }));

/** Number of coloured steps in a legend bar. */
export const LEGEND_STEPS = 32;

/**
 * A small colour bar with a label at each end, in a dark box whose top right corner is at
 * (`right`, `top`). `colourAt` takes 0 (left end) to 1 (right end). Returns the box.
 */
export function drawLegend(ctx: CanvasRenderingContext2D, right: number, top: number, font: number,
  colourAt: (t: number) => string, leftLabel: string, rightLabel: string): { left: number; top: number; width: number; height: number } {
  const small = Math.max(10, Math.round(font * 0.85));
  const pad = 4;
  const barW = Math.max(font * 7, (leftLabel.length + rightLabel.length) * small * 0.62 + 12);
  const barH = Math.max(6, Math.round(font * 0.6));
  const box = { left: right - barW - pad * 2, top, width: barW + pad * 2, height: pad * 2 + barH + 2 + small };
  ctx.fillStyle = 'rgba(10,12,18,0.8)';
  ctx.fillRect(box.left, box.top, box.width, box.height);
  for (let i = 0; i < LEGEND_STEPS; i++) {
    ctx.fillStyle = colourAt(i / (LEGEND_STEPS - 1));
    ctx.fillRect(box.left + pad + (i * barW) / LEGEND_STEPS, box.top + pad, Math.ceil(barW / LEGEND_STEPS), barH);
  }
  ctx.font = `${small}px monospace`;
  text(ctx, leftLabel, box.left + pad, box.top + pad + barH + 2, 'left', 'top', '#c4cfdd');
  text(ctx, rightLabel, box.left + pad + barW, box.top + pad + barH + 2, 'right', 'top', '#c4cfdd');
  return box;
}
