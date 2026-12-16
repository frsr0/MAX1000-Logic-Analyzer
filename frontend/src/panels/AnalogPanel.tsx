// Analog-only views: FFT spectrum of one channel, and XY scope plot of two
// channels against each other. Reuses the existing /spectrum endpoint and the
// waveform worker's window fetch (already used by the main canvas renderer).
import { NoSession } from './NoSession';
import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { WaveformClient } from '../workers/waveformClient';
import { useAnalysisViews, type AnalysisView } from '../state/analysisViews';
import { envelopeView, eventCorrelationView, spectrogramView, spectrumView, xyView } from './charts/analogViews';

type Mode = 'spectrum' | 'xy' | 'spectrogram' | 'correlation' | 'envelope' | 'threshold' | 'event-correlation';
type ChartMode = Extract<Mode, AnalysisView['kind']>;

const SHOW_LABEL: Record<ChartMode, string> = {
  spectrum: 'spectrum', spectrogram: 'spectrogram', envelope: 'envelope',
  xy: 'XY plot', 'event-correlation': 'event correlation',
};

function currentSelection(): [number, number] | null {
  const { selectionStart, selectionEnd, cursorA, cursorB } = waveformView;
  if (selectionStart !== null && selectionEnd !== null) {
    return [Math.floor(Math.min(selectionStart, selectionEnd)),
            Math.ceil(Math.max(selectionStart, selectionEnd))];
  }
  if (cursorA !== null && cursorB !== null) {
    return [Math.min(cursorA, cursorB), Math.max(cursorA, cursorB)];
  }
  return null;
}

/** Points requested for an XY plot (the backend's raw-sample limit). */
const XY_POINTS = 8192;

export function AnalogPanel() {
  const { activeSession, toast } = useApp();
  const [mode, setMode] = useState<Mode>('spectrum');
  const analogChannels = (activeSession?.channels ?? []).filter((c) => c.type === 'analog');
  const digitalChannels = (activeSession?.channels ?? []).filter((c) => c.type === 'digital' || c.type === 'derived');
  const [chA, setChA] = useState('');
  const [chB, setChB] = useState('');
  const [digitalCh, setDigitalCh] = useState('');
  const [rangeMode, setRangeMode] = useState<'whole' | 'selection'>('whole');
  const [, setViewVersion] = useState(0);
  const [busy, setBusy] = useState(false);
  // The latest result per chart mode; the chart itself lives in the main view.
  const [shown, setShown] = useState<Partial<Record<ChartMode, AnalysisView>>>({});
  const showView = useAnalysisViews((state) => state.show);
  const [correlationData, setCorrelationData] = useState<{ delay_s: number | null; correlation?: number } | null>(null);
  const [thresholdData, setThresholdData] = useState<{ level: number; rising_edges: number; frequency_hz: number }[] | null>(null);
  const [eventCorrelationData, setEventCorrelationData] = useState<any>(null);
  const clientRef = useRef<WaveformClient | null>(null);
  const requestId = useRef(0);

  useEffect(() => {
    clientRef.current = new WaveformClient();
    return () => clientRef.current?.dispose();
  }, []);

  // Cursors/selection live outside React; re-render so the Range toggle
  // enables as soon as a range exists.
  useEffect(() => waveformView.subscribe(() => setViewVersion((v) => v + 1)), []);
  const available = currentSelection();
  // A range chosen earlier and then cleared falls back to the whole capture,
  // and the toggle says so instead of pressing a disabled button.
  const effectiveRange = available ? rangeMode : 'whole';
  const rangeUsed = effectiveRange === 'selection' ? available : null;

  useEffect(() => {
    requestId.current++;
    setBusy(false);
    setShown({});
    setCorrelationData(null);
    setThresholdData(null);
    setEventCorrelationData(null);
    setChA((current) => analogChannels.some((c) => c.id === current)
      ? current : analogChannels[0]?.id ?? '');
    setChB((current) => analogChannels.some((c) => c.id === current)
      ? current : analogChannels[1]?.id ?? '');
    setDigitalCh((current) => digitalChannels.some((c) => c.id === current)
      ? current : digitalChannels[0]?.id ?? '');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeSession?.id]);

  const runAnalysis = async <T,>(load: () => Promise<T>, commit: (result: T) => void) => {
    const current = ++requestId.current;
    setBusy(true);
    try {
      const result = await load();
      if (current === requestId.current) commit(result);
    } catch (e: any) {
      if (current === requestId.current) toast('error', e.message);
    } finally {
      if (current === requestId.current) setBusy(false);
    }
  };

  // Remember the result for this mode and open it as a tab in the main view.
  const publish = (view: AnalysisView) => {
    setShown((current) => ({ ...current, [view.kind]: view }));
    showView(view);
  };

  const runSpectrum = async () => {
    if (!chA) return;
    const sel = rangeUsed;
    await runAnalysis(
      () => api.spectrum(activeSession!.id, chA, sel?.[0] ?? 0, sel?.[1] ?? -1),
      (data) => publish(spectrumView(activeSession!.id, chA, data, sel)),
    );
  };

  const runXY = async () => {
    if (!chA || !chB) return;
    const sel = rangeUsed;
    await runAnalysis(async () => {
      const start = sel?.[0] ?? 0;
      const end = sel?.[1] ?? activeSession!.num_samples;
      const p = await clientRef.current!.fetchWindow(activeSession!.id, start, end, XY_POINTS, [chA, chB]);
      // A window longer than the point budget comes back as per-bucket min/max
      // pairs instead of samples: plot each bucket's midpoint then.
      const samples = (ch: string) => {
        const raw = p.arrays.get(`analog:${ch}`) as Float32Array | undefined;
        if (raw?.length) return raw;
        const lo = p.arrays.get(`analog_min:${ch}`) as Float32Array | undefined;
        const hi = p.arrays.get(`analog_max:${ch}`) as Float32Array | undefined;
        if (!lo || !hi) return raw;
        const mid = new Float32Array(Math.min(lo.length, hi.length));
        for (let i = 0; i < mid.length; i++) mid[i] = (lo[i] + hi[i]) / 2;
        return mid;
      };
      const x = samples(chA);
      const y = samples(chB);
      if (!x || !y || !x.length || !y.length) {
        throw new Error('No analog samples for the selected channels/range');
      }
      return { x, y, xName: chA, yName: chB };
    }, (data) => publish(xyView(activeSession!.id, data, sel)));
  };

  const runSpectrogram = async () => {
    if (!chA) return;
    const sel = rangeUsed;
    await runAnalysis(
      () => api.spectrogram(activeSession!.id, chA, sel?.[0] ?? 0, sel?.[1] ?? -1),
      (data) => publish(spectrogramView(activeSession!.id, chA, data, sel)),
    );
  };

  const runCorrelation = async () => {
    if (!chA || !chB) return;
    const sel = rangeUsed;
    await runAnalysis(
      () => api.correlation(activeSession!.id, chA, chB, sel?.[0] ?? 0, sel?.[1] ?? -1),
      setCorrelationData,
    );
  };

  const runEnvelope = async () => {
    if (!chA) return;
    await runAnalysis(
      () => api.envelope(activeSession!.id, chA),
      (data) => publish(envelopeView(activeSession!.id, chA,
        { ...data, duration_s: activeSession!.num_samples / activeSession!.sample_rate })),
    );
  };

  const runThresholdSweep = async () => {
    if (!chA) return;
    await runAnalysis(
      () => api.thresholdSweep(activeSession!.id, chA).then((result) => result.levels),
      setThresholdData,
    );
  };

  const runEventCorrelation = async () => {
    await runAnalysis(
      () => api.eventCorrelation(activeSession!.id, chA, digitalCh),
      (data) => {
        setEventCorrelationData(data);
        publish(eventCorrelationView(activeSession!.id,
          { pairs: data.pairs ?? [], threshold: data.threshold, analogName: chA, digitalName: digitalCh }));
      },
    );
  };

  if (!activeSession) return <NoSession />;
  if (!analogChannels.length) {
    return <div className="panel-body hint">No analog channels in this capture.</div>;
  }

  const modeButton = (value: Mode, label: string) => (
    <button key={value} type="button" className={`seg${mode === value ? ' active' : ''}`}
      aria-pressed={mode === value} onClick={() => setMode(value)}>{label}</button>
  );
  const usesRange = mode === 'spectrum' || mode === 'spectrogram' || mode === 'xy' || mode === 'correlation';
  const twoChannel = mode === 'xy' || mode === 'correlation';
  const chartMode = mode === 'correlation' || mode === 'threshold' ? null : mode;
  const eventPairs: unknown[] = eventCorrelationData?.pairs ?? [];

  return (
    <div className="panel-body analog-panel">
      <div className="analog-modes">
        <div className="analog-mode-group" role="group" aria-label="One channel">
          <div className="analog-group-label">One channel</div>
          <div className="analog-mode-grid">
            {modeButton('spectrum', 'Spectrum')}
            {modeButton('spectrogram', 'Spectrogram')}
            {modeButton('envelope', 'Envelope')}
            {modeButton('threshold', 'Threshold sweep')}
          </div>
        </div>
        <div className="analog-mode-group" role="group" aria-label="Two channels">
          <div className="analog-group-label">Two channels</div>
          <div className="analog-mode-grid">
            {modeButton('xy', 'XY scope')}
            {modeButton('correlation', 'Correlation')}
          </div>
        </div>
        <div className="analog-mode-group" role="group" aria-label="Analog + digital">
          <div className="analog-group-label">Analog + digital</div>
          <div className="analog-mode-grid">
            {modeButton('event-correlation', 'Event correlation')}
          </div>
        </div>
      </div>

      <label className="field">
        <span>{twoChannel ? 'X channel' : 'Analog channel'}</span>
        <select value={chA} onChange={(e) => setChA(e.target.value)}>
          {analogChannels.map((c) => <option key={c.id} value={c.id}>{c.id} ({c.name})</option>)}
        </select>
      </label>

      {twoChannel && (
        <label className="field">
          <span>Y channel</span>
          <select value={chB} onChange={(e) => setChB(e.target.value)}>
            {analogChannels.map((c) => <option key={c.id} value={c.id}>{c.id} ({c.name})</option>)}
          </select>
        </label>
      )}
      {mode === 'event-correlation' && (
        <label className="field">
          <span>Digital channel</span>
          <select value={digitalCh} onChange={(e) => setDigitalCh(e.target.value)}>
            {digitalChannels.map((c) => <option key={c.id} value={c.id}>{c.id} ({c.name})</option>)}
          </select>
        </label>
      )}

      {usesRange ? (
        <div className="field">
          <span>Range</span>
          <div className="seg-toggle" role="group" aria-label="Range">
            <button type="button" className={`seg${effectiveRange === 'whole' ? ' active' : ''}`}
              aria-pressed={effectiveRange === 'whole'} onClick={() => setRangeMode('whole')}>Whole capture</button>
            <button type="button" className={`seg${effectiveRange === 'selection' ? ' active' : ''}`}
              aria-pressed={effectiveRange === 'selection'} disabled={!available}
              title={available ? undefined : 'Select a range or place cursors A and B on the waveform first'}
              onClick={() => setRangeMode('selection')}>Cursors or selection</button>
          </div>
          {rangeUsed && <div className="hint">Using samples {rangeUsed[0].toLocaleString()} to {rangeUsed[1].toLocaleString()}.</div>}
          {!available && <div className="hint">Select a range or place cursors A and B to analyse part of the capture.</div>}
        </div>
      ) : <div className="hint">Uses the whole capture.</div>}

      <button className="primary" disabled={busy || (twoChannel && chA === chB) || (mode === 'event-correlation' && (!chA || !digitalCh))}
        onClick={mode === 'spectrum' ? runSpectrum : mode === 'xy' ? runXY : mode === 'spectrogram' ? runSpectrogram : mode === 'correlation' ? runCorrelation : mode === 'envelope' ? runEnvelope : mode === 'threshold' ? runThresholdSweep : runEventCorrelation}>
        {busy ? 'Working…' : mode === 'spectrum' ? 'Compute spectrum' : mode === 'xy' ? 'Plot XY' : mode === 'spectrogram' ? 'Compute spectrogram' : mode === 'correlation' ? 'Correlate channels' : mode === 'envelope' ? 'Compute envelope' : mode === 'threshold' ? 'Sweep thresholds' : 'Correlate events'}
      </button>
      {twoChannel && chA === chB && (
        <div className="hint">{mode === 'xy' ? 'Pick two different channels for an XY plot.' : 'Pick two different channels to correlate.'}</div>
      )}
      {chartMode && shown[chartMode] && <>
        {chartMode !== 'event-correlation' && shown[chartMode]!.summary?.map((line, i) => <div key={i} className="hint">{line}</div>)}
        <button type="button" onClick={() => showView(shown[chartMode]!)}>Show {SHOW_LABEL[chartMode]} in main view</button>
      </>}

      {mode === 'correlation' && correlationData && (
        <table className="data-table kv analog-stats" aria-label="Correlation result">
          <tbody>
            <tr><th scope="row">Delay</th><td className="mono">{correlationData.delay_s == null ? 'n/a' : `${(correlationData.delay_s * 1e6).toFixed(3)} µs`}</td></tr>
            <tr><th scope="row">Correlation coefficient</th><td className="mono">{(correlationData.correlation ?? 0).toFixed(5)}</td></tr>
          </tbody>
        </table>
      )}
      {mode === 'threshold' && thresholdData && (thresholdData.length ? (
        <div className="analog-table-scroll">
          <table className="data-table" aria-label="Threshold sweep results">
            <thead><tr><th>Level (V)</th><th>Rising edges</th><th>Frequency (Hz)</th></tr></thead>
            <tbody>
              {thresholdData.map((row) => (
                <tr key={row.level}>
                  <td className="mono">{row.level.toPrecision(4)}</td>
                  <td className="mono">{row.rising_edges}</td>
                  <td className="mono">{row.frequency_hz.toFixed(2)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <div className="hint">No threshold crossings found.</div>)}
      {mode === 'event-correlation' && eventCorrelationData && (
        <table className="data-table kv analog-stats" aria-label="Event correlation result">
          <tbody>
            <tr><th scope="row">Paired edges</th><td className="mono">{eventPairs.length}</td></tr>
            <tr><th scope="row">Threshold</th><td className="mono">{Number(eventCorrelationData.threshold).toPrecision(5)}</td></tr>
          </tbody>
        </table>
      )}

    </div>
  );
}
