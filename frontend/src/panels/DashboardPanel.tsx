import { NoSession } from './NoSession';
import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { kindLabel } from '../decoders/labels';
import { TimingSuspectsList } from './TimingSuspectsList';

/** `uart_byte` -> "UART byte", `decoder_error` -> "Decoder error". */
export const eventTypeLabel = kindLabel;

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
  // Held with its session, so another session's answer is never on screen.
  const [held, setHeld] = useState<{ id: string; data: any } | null>(null);
  const [refresh, setRefresh] = useState(0);
  const dashboardRequest = useRef(0);
  const sessionId = activeSession?.id;
  // Adding, rerunning or finishing a decoder changes these; the dashboard must follow.
  const decoderKey = (activeSession?.decoders ?? []).map((d) => `${d.id}:${d.status}:${d.event_count}`).join('|');

  useEffect(() => {
    if (!sessionId) return;
    const current = ++dashboardRequest.current;
    api.sessionDashboard(sessionId)
      .then((result) => { if (current === dashboardRequest.current) setHeld({ id: sessionId, data: result }); })
      .catch(() => { if (current === dashboardRequest.current) setHeld(null); });
  }, [sessionId, decoderKey, refresh]);

  if (!activeSession) return <NoSession />;
  const data = held?.id === sessionId ? held!.data : null;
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
    <TimingSuspectsList key={activeSession.id} session={activeSession} refresh={refresh} />
  </div>;
}
