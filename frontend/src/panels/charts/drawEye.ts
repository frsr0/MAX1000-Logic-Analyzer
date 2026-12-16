// Eye-density heatmap with axis labels. Pure: draws into a context whose
// transform already maps one unit to one CSS pixel.
import type { EyeDiagram } from '../../api/client';
import { labelFontPx } from './common';
import { geometryOf, type ChartGeometry } from './geometry';

const uiLabel = (value: number) => `${Number(value.toFixed(2))} UI`;

export function drawEye(ctx: CanvasRenderingContext2D, data: EyeDiagram, width: number, height: number): ChartGeometry {
  const rows = data.grid.length;
  const cols = data.grid[0]?.length ?? 0;
  let max = 1e-9;
  for (const row of data.grid) for (const value of row) max = Math.max(max, value);
  for (let y = 0; y < rows; y++) for (let x = 0; x < cols; x++) {
    const level = data.grid[y][x] / max;
    ctx.fillStyle = `hsl(${240 - level * 240} 80% ${18 + level * 58}%)`;
    ctx.fillRect(x * width / cols, y * height / rows, Math.ceil(width / cols), Math.ceil(height / rows));
  }

  const font = labelFontPx(width, height);
  const pad = Math.round(font / 3) + 2;
  const half = (data.ui_width ?? 2) / 2;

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
      label(`threshold ${data.threshold.toFixed(2)} V`, width - pad, y - pad, 'right');
    }
    ctx.textBaseline = 'top';
    label(`${data.v_max.toFixed(2)} V`, pad, pad, 'left');
    ctx.textBaseline = 'bottom';
    label(`${data.v_min.toFixed(2)} V`, pad, height - font - pad * 2, 'left');
  }

  ctx.textBaseline = 'bottom';
  label(`−${uiLabel(half)}`, pad, height - pad, 'left');
  label(`−${uiLabel(half / 2)}`, width / 4, height - pad, 'center');
  label('0 UI', width / 2, height - pad, 'center');
  label(`+${uiLabel(half / 2)}`, width * 3 / 4, height - pad, 'center');
  label(`+${uiLabel(half)}`, width - pad, height - pad, 'right');
  const analog = data.kind === 'analog' && data.v_min !== undefined && data.v_max !== undefined;
  return geometryOf({ left: 0, top: 0, width, height }, { lo: -half, hi: half },
    analog ? { lo: data.v_min!, hi: data.v_max! } : { lo: 0, hi: 1 });
}
