// A computed analysis shown full size in the main area of the Capture page.
import { useCallback, useRef } from 'react';
import type { AnalysisView as View } from '../state/analysisViews';
import { drawEye } from './charts/drawEye';
import { useChartCanvas } from './charts/useChartCanvas';

export function AnalysisView({ view }: { view: View }) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const paint = useCallback((ctx: CanvasRenderingContext2D, width: number, height: number) => {
    drawEye(ctx, view.data, width, height);
  }, [view]);
  useChartCanvas(wrapRef, canvasRef, paint);

  return (
    <section className="analysis-view" aria-label={view.title}>
      <div className="analysis-view-head">
        <h3>{view.title}</h3>
        {view.summary?.map((line) => <div key={line} className="hint">{line}</div>)}
      </div>
      <div ref={wrapRef} className="analysis-view-chart">
        <canvas ref={canvasRef} aria-label={`${view.title} chart`} />
      </div>
    </section>
  );
}
