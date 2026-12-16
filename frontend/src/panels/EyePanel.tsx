import { NoSession } from './NoSession';
import { useEffect, useRef, useState } from 'react';
import { api, type EyeDiagram } from '../api/client';
import { useApp } from '../state/appStore';
import { canvasContentWidth } from './canvasSize';

const COMMON_RATES = [9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600, 1000000];

type DecoderLike = { decoder_id: string; settings: Record<string, unknown>; channels: Record<string, string> };
type RateSource = { label: string; baud: number; channel?: string; subtract?: string };

// First UART or RS-485 decoder instance with a usable baud setting, if the session has one.
function rateSource(decoders: DecoderLike[] | undefined, analogIds: string[]): RateSource | null {
  for (const d of decoders ?? []) {
    const baud = Number(d.settings?.baud);
    if (typeof d.settings?.baud !== 'number' || !Number.isFinite(baud) || baud <= 0) continue;
    if (d.decoder_id === 'uart') return { label: 'UART', baud, channel: d.channels?.rx };
    if (d.decoder_id === 'rs485' && analogIds.includes(d.channels?.a) && analogIds.includes(d.channels?.b)) {
      return { label: 'RS-485', baud, channel: d.channels.a, subtract: d.channels.b };
    }
  }
  return null;
}

export function EyePanel() {
  const { activeSession, toast } = useApp();
  const all = activeSession?.channels ?? [];
  const channels = all.filter((c) => c.type === 'digital' || c.type === 'derived');
  const analog = all.filter((c) => c.type === 'analog');
  const [channel, setChannel] = useState('');
  const [subtract, setSubtract] = useState('');
  const [threshold, setThreshold] = useState('');
  const [baud, setBaud] = useState(115200);
  const [data, setData] = useState<EyeDiagram | null>(null);
  const [busy, setBusy] = useState(false);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const requestId = useRef(0);
  const isAnalog = analog.some((c) => c.id === channel);

  useEffect(() => {
    requestId.current++;
    const source = rateSource(activeSession?.decoders, analog.map((c) => c.id));
    if (source) setBaud(source.baud);
    const selectable = [...channels, ...analog];
    setSubtract('');
    if (source?.channel && selectable.some((c) => c.id === source.channel)) {
      setChannel(source.channel);
      setSubtract(source.subtract ?? '');
    } else if (selectable.length && !selectable.some((c) => c.id === channel)) setChannel(selectable[0].id);
    setData(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeSession?.id]);

  const source = rateSource(activeSession?.decoders, analog.map((c) => c.id));

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !data) return;
    const height = 280;
    const draw = () => {
    const width = canvasContentWidth(canvas);
    const dpr = window.devicePixelRatio || 1;
    canvas.width = width * dpr; canvas.height = height * dpr;
    canvas.style.height = `${height}px`;
    const ctx = canvas.getContext('2d')!;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const rows = data.grid.length;
    const cols = data.grid[0]?.length ?? 0;
    let max = 1e-9;
    for (const row of data.grid) for (const value of row) max = Math.max(max, value);
    for (let y = 0; y < rows; y++) for (let x = 0; x < cols; x++) {
      const level = data.grid[y][x] / max;
      ctx.fillStyle = `hsl(${240 - level * 240} 80% ${18 + level * 58}%)`;
      ctx.fillRect(x * width / cols, y * height / rows, Math.ceil(width / cols), Math.ceil(height / rows));
    }
    ctx.strokeStyle = 'rgba(255,255,255,0.35)';
    ctx.setLineDash([4, 4]);
    ctx.beginPath(); ctx.moveTo(width / 2, 0); ctx.lineTo(width / 2, height); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = '#d5dbe3'; ctx.font = '11px monospace';
    if (data.kind === 'analog' && data.v_min !== undefined && data.v_max !== undefined) {
      const span = data.v_max - data.v_min || 1;
      if (data.threshold !== undefined) {
        const y = (data.v_max - data.threshold) / span * height;
        ctx.strokeStyle = 'rgba(255,255,255,0.6)';
        ctx.setLineDash([6, 4]);
        ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(width, y); ctx.stroke();
        ctx.setLineDash([]);
      }
      ctx.fillText(`${data.v_max.toFixed(2)} V`, 4, 12);
      ctx.fillText(`${data.v_min.toFixed(2)} V`, 4, height - 20);
    }
    ctx.fillText('−1 UI', 4, height - 5); ctx.fillText('0 UI', width / 2 - 10, height - 5); ctx.fillText('+1 UI', width - 34, height - 5);
    };
    draw();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(draw);
    ro.observe(canvas);
    return () => ro.disconnect();
  }, [data]);

  if (!activeSession) return <NoSession />;
  if (!channels.length && !analog.length) return <div className="panel-body hint">No digital or analog channels in this capture.</div>;

  const run = async () => {
    if (!channel) return;
    const current = ++requestId.current;
    setBusy(true);
    try {
      const level = threshold.trim() === '' ? NaN : Number(threshold);
      const result = await api.eyeDiagram(activeSession.id, channel, baud, {
        subtract: isAnalog && subtract && subtract !== channel ? subtract : undefined,
        threshold: isAnalog && Number.isFinite(level) ? level : undefined,
      });
      if (current === requestId.current) setData(result);
    } catch (e: any) {
      if (current === requestId.current) toast('error', e.message);
    } finally {
      if (current === requestId.current) setBusy(false);
    }
  };

  return <div className="panel-body">
    <div className="hint">Fold UART, SPI, I²C, or analog (e.g. RS-485 A/B) samples into unit intervals. Baud/clock rate is software analysis only.</div>
    <label className="field"><span>Channel</span>
      <select value={channel} onChange={(e) => setChannel(e.target.value)}>
        {channels.length > 0 && <optgroup label="Digital">
          {channels.map((c) => <option key={c.id} value={c.id}>{c.id} ({c.name})</option>)}
        </optgroup>}
        {analog.length > 0 && <optgroup label="Analog">
          {analog.map((c) => <option key={c.id} value={c.id}>{c.id} ({c.name})</option>)}
        </optgroup>}
      </select>
    </label>
    {isAnalog && <>
      <label className="field"><span>Subtract (differential)</span>
        <select value={subtract} onChange={(e) => setSubtract(e.target.value)}>
          <option value="">None</option>
          {analog.filter((c) => c.id !== channel).map((c) => <option key={c.id} value={c.id}>{c.id} ({c.name})</option>)}
        </select>
      </label>
      <label className="field"><span>Threshold (V)</span>
        <input type="number" step="any" placeholder="auto" value={threshold} onChange={(e) => setThreshold(e.target.value)} />
      </label>
    </>}
    <label className="field"><span>Bit/clock rate (baud)</span>
      <input type="number" min={1} list="eye-common-rates" value={baud} onChange={(e) => setBaud(Math.max(1, Number(e.target.value)))} />
      <datalist id="eye-common-rates">
        {COMMON_RATES.map((rate) => <option key={rate} value={rate} />)}
      </datalist>
    </label>
    {source && baud !== source.baud && (
      <button type="button" className="link-button" onClick={() => setBaud(source.baud)}>
        Use {source.label} decoder rate ({source.baud})
      </button>
    )}
    <button className="primary" disabled={busy} onClick={run}>{busy ? 'Computing…' : 'Compute eye diagram'}</button>
    {data && <div className="hint">{data.traces.toLocaleString()} folded traces · {data.unit_samples.toFixed(2)} samples/UI</div>}
    {data?.kind === 'analog' && <div className="hint">
      Eye height: {data.eye_height_v == null ? 'closed' : `${data.eye_height_v.toFixed(2)} V`} · Eye width: {data.eye_width_ui == null ? 'closed' : `${data.eye_width_ui.toFixed(2)} UI`}
    </div>}
    <canvas ref={canvasRef} className="analog-canvas" aria-label="Eye diagram" />
  </div>;
}
