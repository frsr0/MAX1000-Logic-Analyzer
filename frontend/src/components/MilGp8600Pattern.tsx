import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { Gp8600Mode, Gp8600PatternRequest, Gp8600PatternStatus, Gp8600Preset } from '../api/types';
import { useMilAppBadge } from '../mil/useMilAppBadge';
import { useApp } from '../state/appStore';

const PRESET_LABELS: Record<Gp8600Preset, string> = {
  sine: 'Sine', triangle: 'Triangle', sawtooth: 'Sawtooth', square: 'Square', pulse: 'Pulse',
};

/** Steps scaled to their own peak, so a small pattern still has a shape. */
function Plot({ label, values }: { label: string; values: number[] }) {
  const width = 300 / values.length;
  const peak = Math.max(...values) || 1;
  const path = values.map((value, index) => {
    const y = (62 - 60 * Math.min(Math.max(value / peak, 0), 1)).toFixed(1);
    return `${index ? 'L' : 'M'}${(index * width).toFixed(1)},${y} h${width.toFixed(2)}`;
  }).join(' ');
  return (
    <svg role="img" aria-label={label} viewBox="0 0 300 64" width="100%" height="64"
      preserveAspectRatio="none">
      <path d={path} fill="none" stroke="currentColor" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

interface Props {
  route: Omit<Gp8600PatternRequest, 'values' | 'frequency_hz'>;
  full: number;
  unit: 'V' | 'mA';
  ready: boolean;
  /** Changes when the card above has done something that may stop the loop. */
  refresh: number;
  /** A loop is running in this range, whoever started it. */
  onLooping: (mode: Gp8600Mode) => void;
}

export function MilGp8600Pattern({ route, full, unit, ready, refresh, onLooping }: Props) {
  const { toast } = useApp();
  const [status, setStatus] = useState<Gp8600PatternStatus | null>(null);
  const [values, setValues] = useState([0, 0.25, 0.75, 1, 0.75, 0.25]);
  const [preset, setPreset] = useState<Gp8600Preset>('sine');
  const [low, setLow] = useState(0);
  const [high, setHigh] = useState(1);
  const [frequency, setFrequency] = useState(1);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    const read = () => api.milGp8600Status().then((next) => { if (live) setStatus(next); });
    read().catch((error: Error) => toast('error', error.message));
    // A loop can also be started or stopped from MCP or another window.
    const timer = setInterval(() => { read().catch(() => {}); }, 2000);
    return () => { live = false; clearInterval(timer); };
  }, [refresh, toast]);

  // Show what is looping, whoever started it.
  const looping = status?.running
    ? JSON.stringify([status.values, status.frequency_hz, status.mode]) : '';
  useEffect(() => {
    if (!looping) return;
    const [nextValues, nextFrequency, nextMode] = JSON.parse(looping);
    setValues(nextValues);
    setFrequency(nextFrequency);
    onLooping(nextMode);
  }, [looping, onLooping]);

  const running = status?.running === true;
  // The board is reserved while a pattern loops, so say so on the launchpad.
  useMilAppBadge('gp8600', running ? 'looping' : null);
  const maxHz = status?.max_frequency_hz ?? 396;
  const minHz = status?.min_frequency_hz ?? 0.1;
  const valuesValid = values.every((value) => value >= 0 && value <= full);
  const frequencyValid = frequency >= minHz && frequency <= maxHz;
  const shuntValid = route.shunt_fitted === (unit === 'mA');

  const fill = () => setValues(status!.presets[preset]
    .map((part) => Math.round((low + part * (high - low)) * 1000) / 1000));

  const act = async (action: () => Promise<void>) => {
    setBusy(true);
    try {
      await action();
    } catch (error: any) {
      toast('error', error.message);
      // A failed start or stop can still have ended the loop.
      try {
        setStatus(await api.milGp8600Status());
      } catch {
        // keep the last known state
      }
    } finally {
      setBusy(false);
    }
  };
  const start = () => act(async () => {
    setStatus(await api.milGp8600PatternStart({ ...route, values, frequency_hz: frequency }));
    toast('success', 'Pattern is looping');
  });
  const stop = () => act(async () => {
    setStatus(await api.milGp8600PatternStop());
    toast('success', 'Pattern stopped, output at zero');
  });

  const number = (label: string, value: number, set: (next: number) => void,
    min: number, max: number) => (
    <label className="field"><span>{label}</span>
      <input type="number" min={min} max={max} step="any" value={value}
        onChange={(event) => set(Number(event.target.value))} />
    </label>
  );

  return (
    <fieldset>
      <legend>Looping pattern</legend>
      <p className="hint">
        Six values played over and over by the board itself, in the range chosen above.
        No ACKs are read back while it runs: watch the output in the live waveform. If the output stays at
        zero, unplug the module's power for 10 seconds.
      </p>
      <div className="mil-layout">
        <label className="field"><span>Preset</span>
          <select value={preset} onChange={(event) => setPreset(event.target.value as Gp8600Preset)}>
            {Object.entries(PRESET_LABELS).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select>
        </label>
        {number(`Preset low (${unit})`, low, setLow, 0, full)}
        {number(`Preset high (${unit})`, high, setHigh, 0, full)}
      </div>
      <div className="button-row wrap">
        <button disabled={!status} onClick={fill}>Fill the six values</button>
      </div>
      <div className="mil-layout">
        {values.map((value, index) => (
          <div key={index}>
            {number(`Value ${index + 1} (${unit})`, value,
              (next) => setValues(values.map((old, i) => (i === index ? next : old))), 0, full)}
          </div>
        ))}
        {number('Pattern frequency (Hz)', frequency, setFrequency, minHz, maxHz)}
      </div>
      <Plot label="Pattern preview" values={values} />
      {!valuesValid && <div className="finding warning">Every value must be 0 to {full} {unit}.</div>}
      {!frequencyValid && <div className="finding warning">Frequency must be {minHz} to {maxHz} Hz.</div>}
      <div className="button-row wrap">
        <button className="primary" disabled={!ready || busy || !valuesValid || !frequencyValid || !shuntValid}
          onClick={start}>{running ? 'Restart loop' : 'Start loop'}</button>
        <button disabled={!ready || busy || !running} onClick={stop}>Stop loop</button>
      </div>
      {running && (
        <div className="finding info" role="status">
          <strong>{status.mock ? 'SIMULATED' : 'HARDWARE'} LOOPING</strong>
          {' · '}{status.values!.join(', ')} {status.unit} at {status.actual_frequency_hz} Hz
        </div>
      )}
    </fieldset>
  );
}
