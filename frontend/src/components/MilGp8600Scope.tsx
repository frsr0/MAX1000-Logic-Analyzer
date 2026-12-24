import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { Gp8600ScopeRequest, Gp8600Trace } from '../api/types';
import { useApp } from '../state/appStore';

/** Seconds across the chart. Up to 1 s is one capture; longer is a history. */
const SPANS = [
  [0.01, '10 ms'], [0.1, '100 ms'], [1, '1 s'], [10, '10 s'], [60, '60 s'],
] as const;
const HISTORY_FROM = 10;
/** One history point: the average of this much capture. */
const POINT_WINDOW_S = 0.005;
const PAUSE_MS = 100;

interface Props {
  route: Omit<Gp8600ScopeRequest, 'window_s'>;
  /** Board pin name of the divider input. */
  analog: string;
  full: number;
  unit: 'V' | 'mA';
  ready: boolean;
  /** Whether the view is sampling, for the launchpad badge. */
  onLive: (live: boolean) => void;
}

export function MilGp8600Scope({ route, analog, full, unit, ready, onLive }: Props) {
  const { toast, capabilities } = useApp();
  const [on, setOn] = useState(false);
  const [span, setSpan] = useState(10);
  const [trace, setTrace] = useState<Gp8600Trace | null>(null);
  const [points, setPoints] = useState<[number, number][]>([]);   // [seconds ago, value]
  // Without frame decimation (image feature fast_adc) AIN4 and AIN6 only come
  // with the four-input capture, about 20 ms long.
  const short = route.adc_channel > 2 && !capabilities?.image_features?.fast_adc;
  const spans = SPANS.filter(([s]) => !short || s === 0.01 || s >= HISTORY_FROM);
  const shown = spans.some(([s]) => s === span) ? span : 10;
  const history = shown >= HISTORY_FROM;
  const key = JSON.stringify({ ...route, window_s: history ? POINT_WINDOW_S : shown });
  const sampling = on && ready;
  useEffect(() => { onLive(sampling); }, [sampling, onLive]);

  useEffect(() => {
    setTrace(null);
    setPoints([]);
    if (!on || !ready) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    let seen: [number, number][] = [];     // [when, value]
    const read = () => api.milGp8600Scope(JSON.parse(key)).then((next) => {
      if (!live) return;
      setTrace(next);
      if (history) {
        const now = performance.now() / 1000;
        const mean = next.values.reduce((sum, v) => sum + v, 0) / next.values.length;
        seen = [...seen, [now, mean] as [number, number]].filter(([t]) => now - t <= shown);
        setPoints(seen.map(([t, v]) => [now - t, v]));
      }
      timer = setTimeout(read, PAUSE_MS);
    }).catch((error: Error) => {
      if (!live) return;
      toast('error', error.message);
      setOn(false);
    });
    read();
    return () => { live = false; clearTimeout(timer); };
  }, [on, ready, key, history, shown, toast]);

  const last = trace?.values.length ?? 0;
  const drawn: [number, number][] = history
    ? points.map(([ago, v]) => [1 - ago / shown, v])
    : (trace?.values ?? []).map((v, i) => [last > 1 ? i / (last - 1) : 0, v]);
  const path = drawn.map(([x, v], i) => {
    const y = 118 - 116 * Math.min(Math.max(v / full, 0), 1);
    return `${i ? 'L' : 'M'}${(300 * x).toFixed(1)},${y.toFixed(1)}`;
  }).join(' ');
  const values = drawn.map(([, v]) => v);

  return (
    <fieldset>
      <legend>Live waveform on {analog}</legend>
      <p className="hint">
        The output as measured through the divider. It does not disturb a running loop.
      </p>
      <div className="mil-layout">
        <label className="field"><span>Time across</span>
          <select value={shown} onChange={(event) => setSpan(Number(event.target.value))}>
            {spans.map(([s, label]) => <option key={s} value={s}>{label}</option>)}
          </select>
        </label>
      </div>
      <div className="button-row wrap">
        <button disabled={!ready && !on} aria-pressed={on} onClick={() => setOn(!on)}>
          {on ? 'Stop live view' : 'Start live view'}
        </button>
      </div>
      <svg role="img" aria-label="Live waveform" viewBox="0 0 300 120" width="100%" height="160"
        preserveAspectRatio="none">
        {[2, 60, 118].map((y) => (
          <line key={y} x1="0" x2="300" y1={y} y2={y} stroke="currentColor" strokeOpacity="0.2"
            vectorEffect="non-scaling-stroke" />
        ))}
        <path d={path} fill="none" stroke="currentColor" strokeWidth="1.5"
          vectorEffect="non-scaling-stroke" />
      </svg>
      <small className="hint">Scale: bottom 0, top {full} {unit}.</small>
      {values.length > 0 && (
        <div className="finding info" role="status">
          <strong>{trace!.mock ? 'SIMULATED' : 'MEASURED'}</strong>
          {' · now '}{values[values.length - 1].toFixed(2)} {unit}
          {' · min '}{Math.min(...values).toFixed(2)}
          {' · max '}{Math.max(...values).toFixed(2)} {unit}
        </div>
      )}
      {trace && !trace.input_confirmed && (
        <div className="finding warning">
          Nothing has confirmed yet that the divider is on {analog}, so these readings may mean
          nothing. Run Sweep and check to confirm it.
        </div>
      )}
      {trace?.warning && <div className="finding warning">{trace.warning}</div>}
    </fieldset>
  );
}
