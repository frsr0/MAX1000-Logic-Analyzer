// Analog-only views: FFT spectrum of one channel, and XY scope plot of two
// channels against each other. Reuses the existing /spectrum endpoint and the
// waveform worker's window fetch (already used by the main canvas renderer).
import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { WaveformClient } from '../workers/waveformClient';
import { canvasContentWidth } from './canvasSize';

type Mode = 'spectrum' | 'xy' | 'spectrogram' | 'correlation' | 'envelope' | 'threshold' | 'event-correlation';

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
  const [spectrumData, setSpectrumData] = useState<{ freqs: number[]; magnitude: number[]; peaks?: { frequency_hz: number; magnitude: number }[] } | null>(null);
  const [xyData, setXyData] = useState<{ x: Float32Array; y: Float32Array } | null>(null);
  const [spectrogramData, setSpectrogramData] = useState<{ freqs: number[]; times: number[]; magnitude: number[][] } | null>(null);
  const [correlationData, setCorrelationData] = useState<{ delay_s: number | null; correlation?: number } | null>(null);
  const [envelopeData, setEnvelopeData] = useState<{ min: number[]; max: number[] } | null>(null);
  const [thresholdData, setThresholdData] = useState<{ level: number; rising_edges: number; frequency_hz: number }[] | null>(null);
  const [eventCorrelationData, setEventCorrelationData] = useState<any>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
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
    setSpectrumData(null);
    setXyData(null);
    setSpectrogramData(null);
    setCorrelationData(null);
    setEnvelopeData(null);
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

  const runSpectrum = async () => {
    if (!chA) return;
    const sel = rangeUsed;
    await runAnalysis(
      () => api.spectrum(activeSession!.id, chA, sel?.[0] ?? 0, sel?.[1] ?? -1),
      setSpectrumData,
    );
  };

  const runXY = async () => {
    if (!chA || !chB) return;
    const sel = rangeUsed;
    await runAnalysis(async () => {
      const start = sel?.[0] ?? 0;
      const end = sel?.[1] ?? activeSession!.num_samples;
      const p = await clientRef.current!.fetchWindow(activeSession!.id, start, end, 2000, [chA, chB]);
      const x = p.arrays.get(`analog:${chA}`) as Float32Array | undefined;
      const y = p.arrays.get(`analog:${chB}`) as Float32Array | undefined;
      if (!x || !y || !x.length || !y.length) {
        throw new Error('No analog samples for the selected channels/range');
      }
      return { x, y };
    }, setXyData);
  };

  const runSpectrogram = async () => {
    if (!chA) return;
    const sel = rangeUsed;
    await runAnalysis(
      () => api.spectrogram(activeSession!.id, chA, sel?.[0] ?? 0, sel?.[1] ?? -1),
      setSpectrogramData,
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
    await runAnalysis(() => api.envelope(activeSession!.id, chA), setEnvelopeData);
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
      setEventCorrelationData,
    );
  };

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const el = canvas;
    const ro = new ResizeObserver(() => draw());
    ro.observe(el);
    draw();
    return () => ro.disconnect();

    function draw() {
    const dpr = window.devicePixelRatio || 1;
    const w = canvasContentWidth(el);
    const h = 260;
    el.width = w * dpr;
    el.height = h * dpr;
    el.style.height = `${h}px`;
    const ctx = el.getContext('2d')!;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = '#10131a';
    ctx.fillRect(0, 0, w, h);

    if (mode === 'spectrum' && spectrumData) {
      const { freqs, magnitude } = spectrumData;
      if (!freqs.length) return;
      let maxMag = 1e-9;
      for (const m of magnitude) if (m > maxMag) maxMag = m;
      const maxFreq = freqs[freqs.length - 1] || 1;
      ctx.strokeStyle = '#7fa3c8';
      ctx.beginPath();
      for (let i = 0; i < freqs.length; i++) {
        const px = (freqs[i] / maxFreq) * w;
        const py = h - (magnitude[i] / maxMag) * (h - 8) - 4;
        if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      }
      ctx.stroke();
      ctx.fillStyle = '#9aa7b8';
      ctx.font = '11px monospace';
      ctx.fillText('0 Hz', 4, h - 4);
      ctx.fillText(`${(maxFreq / 1e3).toFixed(1)} kHz`, w - 70, h - 4);
    } else if (mode === 'spectrogram' && spectrogramData) {
      const rows = spectrogramData.magnitude;
      let maxMag = 1e-9;
      for (const row of rows) for (const value of row) maxMag = Math.max(maxMag, value);
      const cellW = w / Math.max(1, rows.length);
      const cellH = h / Math.max(1, spectrogramData.freqs.length);
      for (let x = 0; x < rows.length; x++) {
        for (let y = 0; y < rows[x].length; y++) {
          const level = Math.min(1, rows[x][y] / maxMag);
          ctx.fillStyle = `hsl(${240 - level * 240} 80% ${20 + level * 55}%)`;
          ctx.fillRect(x * cellW, h - (y + 1) * cellH, Math.ceil(cellW), Math.ceil(cellH) + 1);
        }
      }
      ctx.fillStyle = '#d5dbe3'; ctx.font = '11px monospace';
      ctx.fillText('time →', 4, h - 4);
      const lastFreq = spectrogramData.freqs.length
        ? spectrogramData.freqs[spectrogramData.freqs.length - 1] : 0;
      ctx.fillText(`${(lastFreq / 1e3).toFixed(1)} kHz`, 4, 12);
    } else if (mode === 'envelope' && envelopeData) {
      // Reduce instead of spreading: a large envelope would overflow the
      // argument list and throw RangeError.
      let lo = Infinity, hi = -Infinity;
      for (const v of envelopeData.min) if (v < lo) lo = v;
      for (const v of envelopeData.max) if (v > hi) hi = v;
      if (!Number.isFinite(lo)) lo = 0;
      if (!Number.isFinite(hi)) hi = 0;
      const range = hi - lo || 1;
      ctx.fillStyle = 'rgba(79,195,247,0.28)'; ctx.beginPath();
      envelopeData.max.forEach((v, i) => {
        const x = i * w / Math.max(1, envelopeData.max.length - 1);
        const y = h - ((v - lo) / range) * (h - 12) - 6;
        if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y);
      });
      for (let i = envelopeData.min.length - 1; i >= 0; i--) {
        const x = i * w / Math.max(1, envelopeData.min.length - 1);
        const y = h - ((envelopeData.min[i] - lo) / range) * (h - 12) - 6;
        ctx.lineTo(x, y);
      }
      ctx.closePath(); ctx.fill();
    } else if (mode === 'xy' && xyData) {
      const { x, y } = xyData;
      let xlo = Infinity, xhi = -Infinity, ylo = Infinity, yhi = -Infinity;
      for (let i = 0; i < x.length; i++) {
        if (x[i] < xlo) xlo = x[i];
        if (x[i] > xhi) xhi = x[i];
        if (y[i] < ylo) ylo = y[i];
        if (y[i] > yhi) yhi = y[i];
      }
      const xrng = xhi - xlo || 1;
      const yrng = yhi - ylo || 1;
      ctx.strokeStyle = 'rgba(255,213,79,0.6)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let i = 0; i < x.length; i++) {
        const px = ((x[i] - xlo) / xrng) * (w - 16) + 8;
        const py = h - (((y[i] - ylo) / yrng) * (h - 16) + 8);
        if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      }
      ctx.stroke();
    } else if (mode === 'event-correlation' && eventCorrelationData) {
      const pairs = eventCorrelationData.pairs ?? [];
      // Reduce instead of spreading: pairing many edges would overflow the
      // argument list and throw RangeError.
      let maxAbs = 1;
      for (const p of pairs) {
        const v = Math.abs(Number((p as { lag_samples?: unknown }).lag_samples));
        if (Number.isFinite(v) && v > maxAbs) maxAbs = v;
      }
      ctx.fillStyle = '#d5dbe3'; ctx.font = '13px monospace';
      ctx.strokeStyle = '#7fa3c8'; ctx.beginPath();
      pairs.slice(0, 500).forEach((pair: any, i: number) => {
        const x = (i / Math.max(1, Math.min(499, pairs.length - 1))) * (w - 20) + 10;
        const y = h / 2 - (Number(pair.lag_samples) / maxAbs) * (h / 2 - 20);
        if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y);
      });
      ctx.stroke();
      ctx.fillText('lag samples (analog ↔ digital)', 12, h - 10);
    } else {
      ctx.fillStyle = '#5a6472';
      ctx.font = '12px sans-serif';
      ctx.fillText('Run to plot', 10, h / 2);
    }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, spectrumData, xyData, spectrogramData, envelopeData, eventCorrelationData]);

  if (!activeSession) return <div className="panel-body hint">No session open.</div>;
  if (!analogChannels.length) {
    return <div className="panel-body hint">No analog channels in this capture.</div>;
  }

  const modeButton = (value: Mode, label: string) => (
    <button key={value} type="button" className={`seg${mode === value ? ' active' : ''}`}
      aria-pressed={mode === value} onClick={() => setMode(value)}>{label}</button>
  );
  const usesRange = mode === 'spectrum' || mode === 'spectrogram' || mode === 'xy' || mode === 'correlation';
  const twoChannel = mode === 'xy' || mode === 'correlation';
  let envelopeStats: [number, number] | null = null;
  if (envelopeData && envelopeData.min.length && envelopeData.max.length) {
    let lo = Infinity, hi = -Infinity;
    for (const v of envelopeData.min) if (v < lo) lo = v;
    for (const v of envelopeData.max) if (v > hi) hi = v;
    envelopeStats = [lo, hi];
  }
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
      {mode === 'spectrum' && spectrumData?.peaks?.length ? (
        <div className="hint">Peaks: {spectrumData.peaks.map((p) => `${(p.frequency_hz / 1e3).toFixed(2)} kHz`).join(' · ')}</div>
      ) : null}
      {twoChannel && chA === chB && (
        <div className="hint">{mode === 'xy' ? 'Pick two different channels for an XY plot.' : 'Pick two different channels to correlate.'}</div>
      )}
      {mode === 'spectrogram' && spectrogramData && (
        <div className="hint">{spectrogramData.magnitude.length} time slices × {spectrogramData.freqs.length} frequency bins
          {spectrogramData.freqs.length ? `, up to ${(spectrogramData.freqs[spectrogramData.freqs.length - 1] / 1e3).toFixed(1)} kHz` : ''}</div>
      )}
      {mode === 'envelope' && envelopeData && (
        <div className="hint">{envelopeData.max.length} envelope points{envelopeStats ? `, ${envelopeStats[0].toPrecision(4)} V to ${envelopeStats[1].toPrecision(4)} V` : ''}</div>
      )}
      {mode === 'xy' && xyData && (
        <div className="hint">{xyData.x.length.toLocaleString()} XY points plotted</div>
      )}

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

      {mode !== 'correlation' && mode !== 'threshold' && <canvas ref={canvasRef} className="analog-canvas" aria-label="Analysis plot" />}
    </div>
  );
}
