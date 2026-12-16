// A computed analysis shown full size in the main area of the Capture page.
import { useCallback, useRef, useState, type PointerEvent } from 'react';
import type { AnalysisView as View } from '../state/analysisViews';
import { autoMaxFrequency, autoMaxFrequencySpectrogram, frequencyChoices, nyquistOf } from './charts/drawAnalog';
import { drawView } from './charts/drawView';
import { formatHz } from './charts/common';
import type { ChartGeometry } from './charts/geometry';
import { readoutAt } from './charts/probe';
import { useChartCanvas } from './charts/useChartCanvas';

const AUTO = 'auto';
const NYQUIST = 'nyquist';

export function AnalysisView({ view }: { view: View }) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const overlayRef = useRef<HTMLCanvasElement>(null);
  const geometryRef = useRef<ChartGeometry | undefined>(undefined);
  const sizeRef = useRef({ w: 1, h: 1 });
  const pointerRef = useRef<{ x: number; y: number } | null>(null);
  const [readout, setReadout] = useState('');
  const [range, setRange] = useState(AUTO);
  // Spectrum and spectrogram share the frequency-range control.
  const spectrum = view.kind === 'spectrum' || view.kind === 'spectrogram' ? view.data : null;
  const auto = view.kind === 'spectrum' ? autoMaxFrequency(view.data)
    : view.kind === 'spectrogram' ? autoMaxFrequencySpectrogram(view.data) : 0;
  // A fixed limit that no longer fits this spectrum (a different capture rate) falls back to Auto.
  const choices = spectrum ? frequencyChoices(nyquistOf(spectrum)) : [];
  const selected = range === AUTO || range === NYQUIST || choices.includes(Number(range)) ? range : AUTO;
  const maxFrequency = !spectrum ? undefined
    : selected === AUTO ? auto
      : selected === NYQUIST ? nyquistOf(spectrum) : Number(selected);
  // The crosshair lives on its own canvas, so moving the pointer does not redraw the chart.
  const drawOverlay = useCallback(() => {
    const overlay = overlayRef.current!;
    const ctx = overlay.getContext('2d')!;
    const { w, h } = sizeRef.current;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, overlay.width, overlay.height);
    const geometry = geometryRef.current;
    const pointer = pointerRef.current;
    const text = geometry && pointer ? readoutAt(view, geometry, pointer.x, pointer.y) : null;
    if (geometry && pointer && text !== null) {
      const { left, top, width, height } = geometry.plot;
      ctx.setTransform(overlay.width / w, 0, 0, overlay.height / h, 0, 0);
      ctx.strokeStyle = 'rgba(255,255,255,0.55)'; ctx.lineWidth = 1; ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(pointer.x, top); ctx.lineTo(pointer.x, top + height);
      ctx.moveTo(left, pointer.y); ctx.lineTo(left + width, pointer.y);
      ctx.stroke();
    }
    setReadout(text ?? '');
  }, [view]);
  const paint = useCallback((ctx: CanvasRenderingContext2D, width: number, height: number) => {
    geometryRef.current = drawView(ctx, view, width, height, { maxFrequency });
    sizeRef.current = { w: width, h: height };
    drawOverlay();
  }, [view, maxFrequency, drawOverlay]);
  useChartCanvas(wrapRef, canvasRef, overlayRef, paint);
  const pointAt = (e: PointerEvent) => {
    const rect = canvasRef.current!.getBoundingClientRect();
    return { x: e.clientX - rect.left, y: e.clientY - rect.top };
  };
  const track = (e: PointerEvent) => { pointerRef.current = pointAt(e); drawOverlay(); };
  // A finger lifts off the screen, so its readout stays until the next tap.
  const leave = (e: PointerEvent) => {
    if (e.pointerType === 'touch') return;
    pointerRef.current = null;
    drawOverlay();
  };

  return (
    <section className="analysis-view" aria-label={view.title}>
      <div className="analysis-view-head">
        <div className="analysis-view-summary hint">
          {view.summary?.map((line, i) => (
            <span key={i}>
              {i > 0 && <span className="analysis-view-sep" aria-hidden="true"> · </span>}
              <span>{line}</span>
            </span>
          ))}
        </div>
        {spectrum && (
          <label className="analysis-view-control"><span>Max frequency</span>
            <select value={selected} onChange={(e) => setRange(e.target.value)}>
              <option value={AUTO}>Auto ({formatHz(auto)})</option>
              <option value={NYQUIST}>Nyquist ({formatHz(nyquistOf(spectrum))})</option>
              {choices.map((hz) => <option key={hz} value={hz}>{formatHz(hz)}</option>)}
            </select>
          </label>
        )}
        <output className="analysis-view-readout" aria-live="off" aria-label="Cursor readout">{readout || '\u00a0'}</output>
      </div>
      <div ref={wrapRef} className="analysis-view-chart"
        onPointerMove={track} onPointerDown={track} onPointerLeave={leave}>
        <canvas ref={canvasRef} aria-label={`${view.title} chart`} />
        <canvas ref={overlayRef} className="analysis-view-overlay" aria-hidden="true" />
      </div>
    </section>
  );
}
