// The persistence picture in the main area: it asks for passes once for a
// finished capture, and again and again (one request at a time) while Live.
import { useCallback, useEffect, useRef, useState, type PointerEvent } from 'react';
import { api } from '../api/client';
import { useApp } from '../state/appStore';
import { useAnalysisViews, type PersistenceTab } from '../state/analysisViews';
import { LIVE_MODES, type CaptureMode } from '../state/captureModes';
import { plural } from '../format/plural';
import { formatSeconds } from './charts/common';
import { drawPersistence, formatOffset, persistenceReadout } from './charts/drawPersistence';
import type { ChartGeometry } from './charts/geometry';
import { addAnswer, buildQuery, cleared, grownRange, rescaled, typedWindow, type Picture } from './charts/persistenceData';
import { useChartCanvas } from './charts/useChartCanvas';

/** Pause between Live requests: a quarter of the Live window, so that it is read
 * before it has moved on, within these limits. */
export const POLL_MS = 250;
const MIN_POLL_MS = 20;

export function PersistenceView({ view }: { view: PersistenceTab }) {
  const { activeSession, status } = useApp();
  const live = (status?.capture_state === 'capturing' || status?.capture_state === 'armed')
    && status.last_session_id === view.sessionId && activeSession?.id === view.sessionId
    && LIVE_MODES.includes(activeSession.settings.mode as CaptureMode);
  const { settings } = view;
  const key = JSON.stringify([view.sessionId, settings]);
  const [picture, setPicture] = useState<Picture | null>(view.picture?.key === key ? view.picture : null);
  const latest = useRef(picture);
  const commit = useCallback((next: Picture | null) => { latest.current = next; setPicture(next); }, []);
  const [error, setError] = useState('');

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const abort = new AbortController();
    if (latest.current && latest.current.key !== key) commit(null);
    setError('');
    let pause = POLL_MS;
    const step = async () => {
      const query = buildQuery(settings, latest.current);
      try {
        const answer = await api.persistence(view.sessionId, query, abort.signal);
        if (stopped) return;
        // Read again: Clear may have emptied the picture meanwhile.
        const shown = latest.current;
        const range = shown && grownRange(shown, answer);
        setError('');
        pause = Math.max(MIN_POLL_MS, Math.min(POLL_MS, answer.data_s * 250));
        if (range) {
          // Ask again from the same place on the wider scale, so nothing is drawn clipped.
          commit(rescaled(shown, range.vMin, range.vMax));
          timer = setTimeout(step, 0);
          return;
        }
        commit(addAnswer(shown, key, answer, query.since, settings.fade, Date.now()));
      } catch (e: any) {
        if (stopped) return;
        setError(e.message);
      }
      if (live) timer = setTimeout(step, pause);
    };
    void step();
    return () => { stopped = true; abort.abort(); clearTimeout(timer); };
    // The key stands for the settings.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, live, commit]);

  // Leaving the tab keeps the picture with it (a closed tab is gone).
  useEffect(() => () => {
    const { views, replace } = useAnalysisViews.getState();
    const tab = views.find((v): v is PersistenceTab => v.kind === 'persistence' && v.sessionId === view.sessionId);
    if (tab && latest.current) replace({ ...tab, picture: latest.current });
  }, [view.sessionId]);

  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const overlayRef = useRef<HTMLCanvasElement>(null);
  const geometryRef = useRef<ChartGeometry | undefined>(undefined);
  const [pointer, setPointer] = useState<{ x: number; y: number } | null>(null);
  const paint = useCallback((ctx: CanvasRenderingContext2D, width: number, height: number) => {
    geometryRef.current = drawPersistence(ctx, picture, width, height);
  }, [picture]);
  useChartCanvas(wrapRef, canvasRef, overlayRef, paint);
  const track = (e: PointerEvent) => {
    const rect = canvasRef.current!.getBoundingClientRect();
    setPointer({ x: e.clientX - rect.left, y: e.clientY - rect.top });
  };
  const readout = picture && geometryRef.current && pointer
    ? persistenceReadout(picture, geometryRef.current, pointer.x, pointer.y) : null;

  const info = picture?.info;
  const notes: string[] = [];
  if (error) notes.push(error);
  if (info) {
    if (info.too_short) {
      notes.push(`The ${live ? 'Live window' : 'capture'} (${formatSeconds(info.data_s)}) is shorter than the asked-for window (${formatSeconds(info.before_s + info.after_s)}).`);
    } else if (!picture!.total && !info.triggers) {
      const level = info.level === null ? '' : ` (threshold ${info.level} ${info.trigger_units})`;
      notes.push(`No ${info.edge} edge on ${info.trigger}${level}.`);
    }
    if (picture!.missed) notes.push('Missed passes: the stream moved on before they were read.');
    if (picture!.skipped) notes.push(`${plural(picture!.skipped, 'pass', 'passes')} skipped: more than one request draws.`);
    if (info.stream_gaps) notes.push(`The capture reported ${plural(info.stream_gaps, 'gap')}: a pass across one is distorted.`);
    if (live && !info.tracked) notes.push('This source gives no stream position: only its current window is shown.');
  }

  return (
    <section className="analysis-view" aria-label={view.title}>
      <div className="analysis-view-head">
        <span className="analysis-view-range hint">{live ? 'Live' : 'Whole capture'}</span>
        <div className="analysis-view-summary hint">
          <span>{picture ? plural(picture.total, 'pass', 'passes') : error ? '' : 'Computing…'}</span>
          {info && <span> · {info.edge} edge of {info.trigger}</span>}
          {info && <span> · {formatOffset(-info.before_s)} to {formatOffset(info.after_s)}{typedWindow(settings) ? '' : ' (auto)'}</span>}
        </div>
        {live && picture && <button type="button" onClick={() => commit(cleared(latest.current!))}>Clear</button>}
        <output className="analysis-view-readout" aria-live="off" aria-label="Cursor readout">{readout || '\u00a0'}</output>
        {notes.map((note) => <div key={note} className="hint" role="note">{note}</div>)}
      </div>
      <div ref={wrapRef} className="analysis-view-chart" onPointerMove={track} onPointerDown={track}
        onPointerLeave={(e) => { if (e.pointerType !== 'touch') setPointer(null); }}>
        <canvas ref={canvasRef} aria-label={`${view.title} chart`} />
        <canvas ref={overlayRef} className="analysis-view-overlay" aria-hidden="true" />
      </div>
    </section>
  );
}
