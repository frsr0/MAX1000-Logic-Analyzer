// Link health on the Hardware page: an overall line, then each counter with its
// meaning on demand. It asks again every few seconds while the tab is visible,
// one request at a time.
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import type { HealthItem, LinkHealth } from '../api/types';
import { useApp } from '../state/appStore';
import { buildLabel } from '../state/buildLabel';
import { reportText, valueText } from './healthReport';

export const HEALTH_REFRESH_MS = 5000;

function Item({ item }: { item: HealthItem }) {
  const flagged = item.status === 'warning' || item.status === 'bad';
  return (
    <details className="health-item" data-health={item.id}>
      <summary>
        <span>{item.label}</span>
        <strong className={flagged ? `health-${item.status}` : undefined}>
          {flagged ? `${item.status === 'bad' ? 'Problem' : 'Warning'}: ` : ''}{valueText(item)}
        </strong>
      </summary>
      {flagged && <p className={`health-reason health-${item.status}`}>{item.reason}</p>}
      <p>{item.meaning}</p>
    </details>
  );
}

export function LinkHealthCard({ connectionKey }: { connectionKey: string }) {
  const status = useApp((state) => state.status);
  const [health, setHealth] = useState<LinkHealth | null>(null);
  const [error, setError] = useState('');
  const [report, setReport] = useState<{ text: string; copied: boolean } | null>(null);
  const inFlight = useRef(false);
  const mounted = useRef(true);

  const load = useCallback(async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    try {
      const answer = await api.deviceHealth();
      if (!mounted.current) return;
      // an older backend has no health answer
      if (!answer?.groups) throw new Error('no health answer from this backend');
      setHealth(answer);
      setError('');
    } catch (e: any) {
      if (mounted.current) setError(e.message);
    } finally {
      inFlight.current = false;
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    const whenVisible = () => { if (!document.hidden) void load(); };
    whenVisible();
    const timer = setInterval(whenVisible, HEALTH_REFRESH_MS);
    document.addEventListener('visibilitychange', whenVisible);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', whenVisible);
    };
  }, [load, connectionKey]);

  const copy = async () => {
    const text = reportText(health!, buildLabel(status?.app_version, status?.app_commit));
    try {
      // not available on a plain http LAN address: show the text instead
      await navigator.clipboard.writeText(text);
      setReport({ text, copied: true });
    } catch {
      setReport({ text, copied: false });
    }
  };

  return (
    <section className="card link-health" aria-label="Link health">
      <div className="card-head">
        <h3>Link health</h3>
        <div className="button-row">
          <button onClick={() => void load()}>Refresh</button>
          <button onClick={() => void copy()} disabled={!health}>Copy as text</button>
        </div>
      </div>
      {error && <div className="finding warning">Could not read link health: {error}</div>}
      {health ? (
        <>
          <strong className={`health-overall health-${health.overall.status}`} role="status">
            {health.overall.text}
          </strong>
          <span className="hint">{health.note}</span>
          {report && (report.copied
            ? <span className="hint">Copied to the clipboard.</span>
            : <textarea className="health-report" aria-label="Link health report" readOnly value={report.text}
                onFocus={(e) => e.currentTarget.select()} />)}
          <div className="health-groups">
            {health.groups.map((group) => (
              <div key={group.id}>
                <h4>{group.label}</h4>
                {group.items.map((item) => <Item key={item.id} item={item} />)}
              </div>
            ))}
          </div>
        </>
      ) : !error && <span className="hint">Reading…</span>}
    </section>
  );
}
