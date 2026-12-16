// A computed analysis shown full size in the main area of the Capture page.
import { useCallback, useRef, useState } from 'react';
import type { AnalysisView as View } from '../state/analysisViews';
import { autoMaxFrequency, autoMaxFrequencySpectrogram, frequencyChoices, nyquistOf } from './charts/drawAnalog';
import { drawView } from './charts/drawView';
import { formatHz } from './charts/common';
import { useChartCanvas } from './charts/useChartCanvas';

const AUTO = 'auto';
const NYQUIST = 'nyquist';

export function AnalysisView({ view }: { view: View }) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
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
  const paint = useCallback((ctx: CanvasRenderingContext2D, width: number, height: number) => {
    drawView(ctx, view, width, height, { maxFrequency });
  }, [view, maxFrequency]);
  useChartCanvas(wrapRef, canvasRef, paint);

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
      </div>
      <div ref={wrapRef} className="analysis-view-chart">
        <canvas ref={canvasRef} aria-label={`${view.title} chart`} />
      </div>
    </section>
  );
}
