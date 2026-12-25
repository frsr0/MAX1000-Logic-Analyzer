// A computed analysis shown full size in the main area of the Capture page.
import { useCallback, useEffect, useRef, useState, type PointerEvent } from 'react';
import { useApp } from '../state/appStore';
import { useAnalysisViews, WAVEFORM_TAB, type AnalysisView as View, type SampleRange } from '../state/analysisViews';
import { persistCursor, setCursor } from '../state/cursors';
import { computeView, currentSelection, sameRange, usesRange } from '../state/analysisCompute';
import { waveformView } from '../state/waveformStore';
import { autoMaxFrequency, autoMaxFrequencySpectrogram, frequencyChoices, nyquistOf } from './charts/drawAnalog';
import { drawView } from './charts/drawView';
import { formatHz, formatSecondsRange } from './charts/common';
import { peakEntry, PEAKS_PREFIX, SAMPLES_PREFIX, samplesText } from './charts/analogViews';
import { drawPeakMarker, pixelToData, type ChartGeometry } from './charts/geometry';
import { readoutAt } from './charts/probe';
import { useChartCanvas } from './charts/useChartCanvas';
import { describeZoom, dragZoom, MIN_DRAG_PX, wheelZoom } from './charts/zoom';

const AUTO = 'auto';
const NYQUIST = 'nyquist';

export function AnalysisView({ view }: { view: View }) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const overlayRef = useRef<HTMLCanvasElement>(null);
  const geometryRef = useRef<ChartGeometry | undefined>(undefined);
  const sizeRef = useRef({ w: 1, h: 1 });
  const pointerRef = useRef<{ x: number; y: number } | null>(null);
  // A drag in progress: where it started, and whether it has moved far enough to be a zoom.
  const dragRef = useRef<{ x: number; y: number; active: boolean } | null>(null);
  const [readout, setReadout] = useState('');
  // The spectrum peak (marker number) being pointed at, in the chart or in the summary.
  const peakRef = useRef<number | null>(null);
  const [activePeak, setActivePeak] = useState<number | null>(null);
  const zoom = useAnalysisViews((state) => state.zooms[view.id]);
  const setZoom = useAnalysisViews((state) => state.setZoom);
  const setActive = useAnalysisViews((state) => state.setActive);
  const { activeSession, toast } = useApp();
  // Envelope and spectrogram run along the capture's time: a click on them marks that moment on the waveform.
  const timeBased = view.kind === 'envelope' || view.kind === 'spectrogram';
  // An xy chart zooms a rectangle; the others zoom their horizontal axis.
  const both = view.kind === 'xy';
  const [range, setRange] = useState(AUTO);
  // A spectrum's peaks are listed in the summary; pointing at one highlights its marker on the chart.
  const peaks = view.kind === 'spectrum' && view.data.peaks?.length ? view.data.peaks : null;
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
    if (geometry) {
      const { left, top, width, height } = geometry.plot;
      ctx.setTransform(overlay.width / w, 0, 0, overlay.height / h, 0, 0);
      const drag = dragRef.current;
      if (pointer && drag?.active) {
        // The span being selected: the plot's full height for a horizontal zoom.
        const x0 = Math.max(left, Math.min(drag.x, pointer.x)), x1 = Math.min(left + width, Math.max(drag.x, pointer.x));
        const y0 = both ? Math.max(top, Math.min(drag.y, pointer.y)) : top;
        const y1 = both ? Math.min(top + height, Math.max(drag.y, pointer.y)) : top + height;
        ctx.fillStyle = 'rgba(127,163,200,0.22)'; ctx.fillRect(x0, y0, x1 - x0, y1 - y0);
        ctx.strokeStyle = 'rgba(127,163,200,0.9)'; ctx.lineWidth = 1; ctx.strokeRect(x0, y0, x1 - x0, y1 - y0);
      }
      const marker = geometry.markers?.find((m) => m.n === peakRef.current);
      if (marker) drawPeakMarker(ctx, marker, true);
      if (pointer && text !== null) {
        ctx.strokeStyle = 'rgba(255,255,255,0.55)'; ctx.lineWidth = 1; ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(pointer.x, top); ctx.lineTo(pointer.x, top + height);
        ctx.moveTo(left, pointer.y); ctx.lineTo(left + width, pointer.y);
        ctx.stroke();
      }
    }
    setReadout(text === null ? '' : timeBased ? `${text} · click to set cursor A` : text);
  }, [view, both, timeBased]);
  const paint = useCallback((ctx: CanvasRenderingContext2D, width: number, height: number) => {
    geometryRef.current = drawView(ctx, view, width, height, { maxFrequency, zoom });
    sizeRef.current = { w: width, h: height };
    drawOverlay();
  }, [view, maxFrequency, zoom, drawOverlay]);
  useChartCanvas(wrapRef, canvasRef, overlayRef, paint);
  const pointAt = useCallback((e: { clientX: number; clientY: number }) => {
    const rect = canvasRef.current!.getBoundingClientRect();
    return { x: e.clientX - rect.left, y: e.clientY - rect.top };
  }, []);
  const pointAtPeak = (n: number | null) => {
    peakRef.current = n;
    setActivePeak(n);
  };
  const track = (e: PointerEvent) => {
    const point = pointAt(e);
    pointerRef.current = point;
    pointAtPeak(geometryRef.current?.markers?.find((m) => Math.hypot(m.x - point.x, m.y - point.y) <= m.radius + 3)?.n ?? null);
    const drag = dragRef.current;
    if (drag && !drag.active && (Math.abs(point.x - drag.x) >= MIN_DRAG_PX || (both && Math.abs(point.y - drag.y) >= MIN_DRAG_PX))) {
      drag.active = true;
    }
    drawOverlay();
  };
  // Pressing starts a possible drag; it only becomes a zoom once the pointer has moved.
  const press = (e: PointerEvent) => {
    if (e.button !== 0) return;
    const point = pointAt(e);
    dragRef.current = { ...point, active: false };
    track(e);
    // Keeps the drag going when the pointer leaves the chart; a pointer that is already gone cannot be captured.
    try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* the drag simply ends where the pointer does */ }
  };
  const release = (e: PointerEvent) => {
    const drag = dragRef.current;
    dragRef.current = null;
    const geometry = geometryRef.current;
    if (drag?.active && geometry) {
      const next = dragZoom(geometry, both, drag, pointAt(e));
      if (next !== undefined) setZoom(view.id, next);
    } else if (drag && geometry && timeBased) {
      placeCursorAt(geometry, pointAt(e));
    }
    drawOverlay();
  };
  // A click (not a drag) on a time chart puts cursor A at that moment, within the samples the chart covers.
  const placeCursorAt = (geometry: ChartGeometry, point: { x: number; y: number }) => {
    const at = pixelToData(geometry, point.x, point.y);
    if (!at || activeSession?.id !== view.sessionId) return;
    const first = view.range?.[0] ?? 0;
    const last = view.range ? view.range[1] : activeSession.num_samples - 1;
    const sample = Math.max(first, Math.min(last, Math.round(first + at.x * view.sampleRate)));
    setCursor('a', sample);
    void persistCursor(activeSession.id, 'a', sample, toast);
  };
  const cancel = () => { dragRef.current = null; drawOverlay(); };
  // A finger lifts off the screen, so its readout stays until the next tap.
  const leave = (e: PointerEvent) => {
    if (e.pointerType === 'touch') return;
    pointerRef.current = null;
    pointAtPeak(null);
    drawOverlay();
  };
  const hoverPeak = (n: number | null) => { pointAtPeak(n); drawOverlay(); };
  // The wheel zooms around the pointer. Registered by hand: React's wheel listener is passive
  // and could not stop the page from scrolling.
  useEffect(() => {
    const wrap = wrapRef.current!;
    const onWheel = (e: WheelEvent) => {
      const geometry = geometryRef.current;
      const point = pointAt(e);
      const at = geometry && pixelToData(geometry, point.x, point.y);
      if (!geometry || !at) return;
      e.preventDefault();
      const next = wheelZoom(geometry, both, at, e.deltaY < 0);
      if (next !== undefined) setZoom(view.id, next);
    };
    wrap.addEventListener('wheel', onWheel, { passive: false });
    return () => wrap.removeEventListener('wheel', onWheel);
  }, [view.id, both, pointAt, setZoom]);
  const resetZoom = () => setZoom(view.id, null);

  // Recompute on another range, in place. The waveform's cursors live outside React.
  const replaceView = useAnalysisViews((state) => state.replace);
  const [, setMarked] = useState(0);
  useEffect(() => waveformView.subscribe(() => setMarked((n) => n + 1)), []);
  const [busy, setBusy] = useState<'selection' | 'whole' | null>(null);
  const marked = currentSelection();
  const rangeable = usesRange(view.kind);
  const ready = activeSession?.id === view.sessionId && busy === null;
  const recompute = async (which: 'selection' | 'whole', range: SampleRange) => {
    setBusy(which);
    try {
      replaceView(await computeView(activeSession!, view.request, range));
    } catch (e: any) {
      toast('error', e.message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <section className="analysis-view" aria-label={view.title}>
      <div className="analysis-view-head">
        <span className="analysis-view-range hint" title={view.range ? samplesText(view.range) : undefined}>
          {view.range ? formatSecondsRange(view.range[0] / view.sampleRate, view.range[1] / view.sampleRate) : 'Whole capture'}
        </span>
        <div className="analysis-view-summary hint">
          {/* The range is in the head already; the panel keeps the sample line. */}
          {view.summary?.filter((line) => !line.startsWith(SAMPLES_PREFIX)).map((line, i) => (
            <span key={i}>
              {i > 0 && <span className="analysis-view-sep" aria-hidden="true"> · </span>}
              {peaks && line.startsWith(PEAKS_PREFIX) ? (
                <span>{PEAKS_PREFIX}{peaks.map((peak, n) => (
                  <span key={n}>
                    {n > 0 && <span className="analysis-view-sep" aria-hidden="true"> · </span>}
                    <span className={`analysis-view-peak${activePeak === n + 1 ? ' active' : ''}`}
                      onPointerEnter={() => hoverPeak(n + 1)} onPointerLeave={() => hoverPeak(null)}>{peakEntry(peak, n)}</span>
                  </span>
                ))}</span>
              ) : <span>{line}</span>}
            </span>
          ))}
        </div>
        {rangeable && (
          <span className="analysis-view-recompute">
            <button type="button" aria-label="Recompute for current selection" aria-busy={busy === 'selection'}
              disabled={!ready || !marked || sameRange(marked, view.range)} onClick={() => recompute('selection', marked)}>
              {busy === 'selection' ? 'Computing…' : 'Recompute for current selection'}
            </button>
            {view.range && (
              <button type="button" aria-label="Recompute for whole capture" aria-busy={busy === 'whole'}
                disabled={!ready} onClick={() => recompute('whole', null)}>
                {busy === 'whole' ? 'Computing…' : 'Recompute for whole capture'}
              </button>
            )}
          </span>
        )}
        {timeBased && waveformView.cursorA !== null && (
          <button type="button" className="analysis-view-show" title="Centre the waveform on cursor A"
            onClick={() => { waveformView.jumpTo(waveformView.cursorA!); setActive(WAVEFORM_TAB); }}>
            Show in waveform
          </button>
        )}
        {zoom && (
          <span className="analysis-view-zoom">
            <span>{describeZoom(view.kind, zoom,
              view.kind === 'xy' ? { x: view.data.xUnits, y: view.data.yUnits } : {})}</span>
            <button type="button" onClick={resetZoom}>Reset zoom</button>
          </span>
        )}
        {spectrum && (
          <label className="analysis-view-control"><span>Max frequency</span>
            <select value={selected} onChange={(e) => { setRange(e.target.value); resetZoom(); }}>
              <option value={AUTO}>Auto ({formatHz(auto)})</option>
              <option value={NYQUIST}>Nyquist ({formatHz(nyquistOf(spectrum))})</option>
              {choices.map((hz) => <option key={hz} value={hz}>{formatHz(hz)}</option>)}
            </select>
          </label>
        )}
        <output className="analysis-view-readout" aria-live="off" aria-label="Cursor readout">{readout || '\u00a0'}</output>
      </div>
      <div ref={wrapRef} className="analysis-view-chart"
        style={both ? { touchAction: 'none' } : undefined}
        onPointerMove={track} onPointerDown={press} onPointerUp={release} onPointerCancel={cancel}
        onPointerLeave={leave} onDoubleClick={resetZoom}>
        <canvas ref={canvasRef} aria-label={`${view.title} chart`} />
        <canvas ref={overlayRef} className="analysis-view-overlay" aria-hidden="true" />
      </div>
    </section>
  );
}
