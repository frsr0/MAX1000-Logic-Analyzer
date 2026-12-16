import type { AnalysisView } from '../../state/analysisViews';
import { drawEnvelope, drawEventCorrelation, drawSpectrogram, drawSpectrum, drawXY } from './drawAnalog';
import { drawEye } from './drawEye';
import type { ChartGeometry, ChartZoom } from './geometry';

export interface DrawOptions { maxFrequency?: number; zoom?: ChartZoom }

/** Draws any analysis view at the given CSS-pixel size and returns how it mapped data to pixels (none for event correlation). */
export function drawView(ctx: CanvasRenderingContext2D, view: AnalysisView, width: number, height: number,
  options: DrawOptions = {}): ChartGeometry | undefined {
  switch (view.kind) {
    case 'eye': return drawEye(ctx, view.data, width, height, options.zoom);
    case 'spectrum': return drawSpectrum(ctx, view.data, width, height, options.maxFrequency, options.zoom);
    case 'spectrogram': return drawSpectrogram(ctx, view.data, width, height, options.maxFrequency, options.zoom);
    case 'envelope': return drawEnvelope(ctx, view.data, width, height, options.zoom);
    case 'xy': return drawXY(ctx, view.data, width, height, options.zoom);
    case 'event-correlation': drawEventCorrelation(ctx, view.data, width, height); return undefined;
  }
}
