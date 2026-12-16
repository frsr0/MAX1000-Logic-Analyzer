import { NoSession } from './NoSession';
import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';

const ACRONYMS: Record<string, string> = {
  uart: 'UART', rs485: 'RS-485', spi: 'SPI', i2c: 'I²C', can: 'CAN', lin: 'LIN', usb: 'USB', swd: 'SWD', jtag: 'JTAG',
};

/** `uart_byte` -> "UART byte", `decoder_error` -> "Decoder error". */
export function eventTypeLabel(type: string): string {
  const words = String(type).split('_').filter(Boolean).map((word) => word.toLowerCase());
  if (!words.length) return String(type);
  return words.map((word, i) => ACRONYMS[word] ?? (i === 0 ? word.charAt(0).toUpperCase() + word.slice(1) : word)).join(' ');
}

export function plural(count: number, noun: string): string {
  return `${count === 1 ? noun : `${noun}s`}`;
}

function formatDuration(seconds: number): string {
  if (seconds <= 0) return '0 s';
  if (seconds >= 1) return `${seconds.toFixed(2)} s`;
  if (seconds >= 1e-3) return `${(seconds * 1e3).toFixed(2)} ms`;
  return `${(seconds * 1e6).toFixed(1)} µs`;
}

export function DashboardPanel() {
  const { activeSession } = useApp();
  const [data, setData] = useState<any>(null);
  const [suspects, setSuspects] = useState<any[]>([]);
  const [channel, setChannel] = useState('');
  const [refresh, setRefresh] = useState(0);
  const dashboardRequest = useRef(0);
  const suspectsRequest = useRef(0);
  const timingChannels = (activeSession?.channels ?? []).filter((c) => c.type === 'digital' || c.type === 'derived');
  const sessionId = activeSession?.id;
  // Adding, rerunning or finishing a decoder changes these; the dashboard must follow.
  const decoderKey = (activeSession?.decoders ?? []).map((d) => `${d.id}:${d.status}:${d.event_count}`).join('|');

  useEffect(() => {
    setData(null);
    setSuspects([]);
  }, [sessionId]);

  useEffect(() => {
    if (!sessionId) return;
    const current = ++dashboardRequest.current;
    api.sessionDashboard(sessionId)
      .then((result) => { if (current === dashboardRequest.current) setData(result); })
      .catch(() => { if (current === dashboardRequest.current) setData(null); });
  }, [sessionId, decoderKey, refresh]);

  const activeChannel = timingChannels.some((c) => c.id === channel) ? channel : timingChannels[0]?.id ?? '';
  useEffect(() => {
    if (!sessionId) return;
    const current = ++suspectsRequest.current;
    if (!activeChannel) { setSuspects([]); return; }
    api.timingSuspects(sessionId, activeChannel)
      .then((result) => { if (current === suspectsRequest.current) setSuspects(result.suspects); })
      .catch(() => { if (current === suspectsRequest.current) setSuspects([]); });
  }, [sessionId, activeChannel, decoderKey, refresh]);

  if (!activeSession) return <NoSession />;
  if (!data) return <div className="panel-body hint">Loading protocol dashboard…</div>;
  const byType = Object.entries(data.by_type as Record<string, number>);
  const max = Math.max(1, ...byType.map(([, count]) => Number(count)));
  const timeMax = Math.max(1, ...data.timeline);
  const duration = activeSession.num_samples / (activeSession.sample_rate || Infinity);
  const events: any[] = data.events ?? [];
  const hasEvents = Number(data.event_count) > 0 || byType.length > 0;
  return <div className="panel-body">
    <div className="button-row">
      <button type="button" onClick={() => setRefresh((n) => n + 1)}>Refresh</button>
    </div>
    <div className="dashboard-stats">
      <div className="finding info"><strong>{data.event_count}</strong> {plural(data.event_count, 'event')}</div>
      <div className={`finding ${data.error_count ? 'error' : 'success'}`}><strong>{data.error_count}</strong> {plural(data.error_count, 'error')}</div>
      <div className="finding warning"><strong>{data.events_per_second.toFixed(2)}</strong> events/s</div>
    </div>
    {hasEvents ? <>
      <h4>Events by type</h4>
      {byType.map(([name, count]) =>
        <div key={name} className="dashboard-bar"><span>{eventTypeLabel(name)}</span><div><i style={{ width: `${(Number(count) / max) * 100}%` }} /></div><b>{count}</b></div>)}
    </> : <div className="hint">No decoded events yet. Add a decoder on the Decoders tab.</div>}
    <h4>Activity heatmap</h4>
    <div className="dashboard-heatmap" title="event activity over capture time">
      {data.timeline.map((count: number, i: number) => <i key={i}
        style={{ opacity: Math.max(0.08, count / timeMax), background: data.error_timeline[i] ? '#ef5350' : '#4fc3f7' }} />)}
    </div>
    <div className="dashboard-heatmap-axis mono"><span>0 s</span><span>{formatDuration(duration)}</span></div>
    <div className="dashboard-bus-health" role="region" aria-label="CAN and LIN bus health summaries">
      {(['can', 'lin'] as const).map((protocol) => {
        const health = data.bus_health?.[protocol];
        if (!health || !health.frames) return null;
        return <div key={protocol} className="finding info">
          <strong>{protocol.toUpperCase()} health</strong>{' '}
          {health.frames} frame(s), {health.error_frames} error(s), {Number(health.load_pct).toFixed(1)}% bus load
          {protocol === 'can' && ` · ${health.crc_errors} CRC · ${health.ack_errors} ACK error(s)`}
          {protocol === 'lin' && ` · ${health.checksum_errors} checksum error(s)`}
        </div>;
      })}
    </div>
    <h4>Bus transaction timeline</h4>
    <div className="dashboard-timeline">
      {events.map((event: any) => (
        <button key={`${event.id}-${event.start_sample}`} className={`timeline-event severity-${event.severity ?? 'normal'}`}
          title={`${event.start_time.toFixed(6)} s · ${event.label || eventTypeLabel(event.type)}`}
          onClick={() => waveformView.jumpTo(Number(event.start_sample))}>
          <span className="mono">{(Number(event.start_time) * 1e3).toFixed(3)} ms</span>
          <strong>{eventTypeLabel(event.type)}</strong>
          <span>{event.label || 'event'}</span>
        </button>
      ))}
      {!events.length && <span className="hint">No decoded transactions available.</span>}
    </div>
    <h4>Suspect timing annotations{activeChannel ? ` (${activeChannel})` : ''}</h4>
    {timingChannels.length > 0 && <label className="field">
      <span>Channel</span>
      <select value={activeChannel} onChange={(e) => setChannel(e.target.value)}>
        {timingChannels.map((c) => <option key={c.id} value={c.id}>{c.id} ({c.name})</option>)}
      </select>
    </label>}
    {suspects.length ? <div className="dashboard-suspects">
      {suspects.slice(0, 12).map((item: any) => <button key={`${item.start_sample}-${item.end_sample}`}
        className="timing-suspect" onClick={() => waveformView.jumpTo(Number(item.start_sample))}>
        <span className="mono">{item.duration_samples} samples</span>
        <span>{item.kind}</span>
        <span className="hint">expected ~{Number(item.median_samples).toFixed(1)}</span>
      </button>)}
    </div> : <span className="hint">No out-of-family pulse widths detected.</span>}
  </div>;
}
