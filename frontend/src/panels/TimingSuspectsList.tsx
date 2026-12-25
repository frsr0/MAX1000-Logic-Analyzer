// Unusual pulse widths of every shown digital channel, one foldable line each.
import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import type { Session, TimingSuspects } from '../api/types';
import { plural } from '../format/plural';
import { waveformView } from '../state/waveformStore';

const PAGE = 10;
const MOST = 2000;   // the backend lists no more than this

/** Asked one channel at a time, again only when the session, its channels or
 *  Refresh say so: not on every Live update or decoder run. */
export function TimingSuspectsList({ session, refresh }: { session: Session; refresh: number }) {
  const channels = session.channels.filter(
    (c) => (c.type === 'digital' || c.type === 'derived') && c.enabled !== false);
  const ids = channels.map((c) => c.id).join(',');
  const [results, setResults] = useState<Record<string, TimingSuspects | null>>({});
  const [shown, setShown] = useState<Record<string, number>>({});
  const run = useRef(new AbortController());

  useEffect(() => {
    const abort = new AbortController();
    run.current = abort;
    setResults({});
    setShown({});
    void (async () => {
      for (const id of ids ? ids.split(',') : []) {
        const found = await api.timingSuspects(session.id, id, undefined, abort.signal).catch(() => null);
        if (abort.signal.aborted) return;
        setResults((old) => ({ ...old, [id]: found }));
      }
    })();
    return () => abort.abort();
  }, [session.id, ids, refresh]);

  const showMore = async (found: TimingSuspects, now: number) => {
    const id = found.channel;
    const next = now * 4;
    setShown((old) => ({ ...old, [id]: next }));
    if (next <= found.suspects.length || found.suspects.length >= Math.min(found.count, MOST)) return;
    const { signal } = run.current;
    const all = await api.timingSuspects(session.id, id, MOST, signal).catch(() => null);
    if (all && !signal.aborted) setResults((old) => ({ ...old, [id]: all }));
  };

  const done = channels.filter((c) => c.id in results);
  const failed = done.filter((c) => !results[c.id]);
  const quiet = done.filter((c) => results[c.id] && !results[c.id]!.suspects.length);

  return (
    <div className="timing-channels">
      <h4>Unusual pulse widths</h4>
      <div className="hint">
        Widths that are rare and far from the ones their line repeats. Unusual, not
        necessarily wrong. Press Refresh after a Live capture.
      </div>
      {!channels.length && <div className="hint">No digital channels are shown.</div>}
      {done.length < channels.length && (
        <div className="hint" role="status">Checked {done.length} of {channels.length} channels…</div>
      )}
      {channels.map((c) => {
        const found = results[c.id];
        if (!found?.suspects.length) return null;
        const count = shown[c.id] ?? PAGE;
        const worst = found.suspects[0];
        return (
          <details key={c.id} className="advanced-options timing-channel">
            <summary>
              <strong>{c.id}</strong> {c.name}: {plural(found.count, 'unusual width')},
              furthest {worst.duration_samples} vs {worst.expected_samples} samples
            </summary>
            <div className="advanced-options-body dashboard-suspects">
              {found.suspects.slice(0, count).map((item) => (
                <button key={item.start_sample} type="button" className="timing-suspect"
                  onClick={() => waveformView.jumpTo(Number(item.start_sample))}>
                  <span className="mono">{item.duration_samples} samples</span>
                  <span>{item.level ? 'high' : 'low'}</span>
                  <span className="hint">usually {item.expected_samples}</span>
                </button>
              ))}
              {count < Math.min(found.count, MOST) && (
                <button type="button" className="slim" aria-label={`Show more of ${c.id}`}
                  onClick={() => void showMore(found, count)}>
                  Show more ({Math.min(found.count, MOST) - count} left)
                </button>
              )}
              {found.count > MOST && count >= MOST && (
                <div className="hint">Only the {MOST} furthest are listed.</div>
              )}
            </div>
          </details>
        );
      })}
      {quiet.length > 0 && <div className="hint">No unusual widths: {quiet.map((c) => c.id).join(', ')}</div>}
      {failed.length > 0 && <div className="hint">Could not be checked: {failed.map((c) => c.id).join(', ')}</div>}
    </div>
  );
}
