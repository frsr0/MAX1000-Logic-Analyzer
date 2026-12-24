// Waveform replay: play a captured digital channel (or two) back out of a pin.
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { ReplayLane, ReplayReport, ReplayRequest } from '../api/types';
import { PIN_OPTIONS } from '../components/milPins';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { NoSession } from './NoSession';

const scaled = (value: number, units: [number, string][]) => {
  const [scale, unit] = units.find(([size]) => Math.abs(value) >= size)
    ?? units[units.length - 1];
  return `${Number((value / scale).toPrecision(4))} ${unit}`;
};
const time = (seconds: number) => scaled(seconds, [[1, 's'], [1e-3, 'ms'], [1e-6, 'µs'], [1e-9, 'ns']]);
const rate = (hz: number) => scaled(hz, [[1e6, 'MHz'], [1e3, 'kHz'], [1, 'Hz']]);

const WIDTH = 600;
const ROW = 22;

/** One logic line as an SVG path, high at the top of its row. */
function trace(initial: number, edges: number[], duration: number, top: number) {
  const y = (level: number) => top + (level ? 3 : ROW - 5);
  let level = initial;
  let path = `M0 ${y(level)}`;
  for (const edge of edges) {
    const x = Math.min(WIDTH, Math.max(0, (edge / duration) * WIDTH));
    level = 1 - level;
    path += ` H${x.toFixed(1)} V${y(level)}`;
  }
  return `${path} H${WIDTH}`;
}

function ReplayPlot({ lanes, duration }: { lanes: ReplayLane[]; duration: number }) {
  return (
    <figure className="replay-plot">
      {lanes.map((lane) => (
        <svg key={lane.channel} viewBox={`0 0 ${WIDTH} ${ROW * 2}`} preserveAspectRatio="none"
          role="img" aria-label={`${lane.channel}: captured and replayed waveform`}>
          <path className="replay-source" d={trace(lane.initial, lane.source_edges_s, duration, 0)} />
          <path className="replay-played" d={trace(lane.initial, lane.replay_edges_s, duration, ROW)} />
        </svg>
      ))}
      <figcaption className="hint">
        For each channel: the capture on top, the replay below, over {time(duration)}.
      </figcaption>
    </figure>
  );
}

function Report({ report }: { report: ReplayReport }) {
  return (
    <>
      <ul className="replay-report">
        <li>{report.symbol_count} of 1,024 symbols at {rate(report.symbol_rate_hz)} (divider {report.divider}).</li>
        <li>Lasts {time(report.duration_played_s)}; the range is {time(report.duration_asked_s)}.</li>
        <li>Edges in the range: {report.edges_in.join(' and ')}; in the replay: {report.edges_out.join(' and ')}.</li>
        <li>
          Worst edge is {time(report.worst_error_ns * 1e-9)} out ({report.worst_error_pct.toFixed(1)}%
          of the shortest pulse, {time(report.shortest_pulse_s)}); typically {time(report.rms_error_ns * 1e-9)} (rms).
        </li>
        <li>The whole pattern is moved by {time(report.start_shift_ns * 1e-9)} to sit on the symbol times.</li>
        {report.loop && (
          <li>
            Each repeat is {time(Math.abs(report.period_difference_ns!) * 1e-9)}{' '}
            {report.period_difference_ns! < 0 ? 'shorter' : 'longer'} than the range, and the wrap joins{' '}
            {report.wrap_levels_equal ? 'equal' : 'different'} levels.
          </li>
        )}
      </ul>
      {report.warnings.map((warning) => <div key={warning} className="finding warning">{warning}</div>)}
    </>
  );
}

export function ReplayPanel() {
  const { activeSession, controlMode, toast } = useApp();
  const [, force] = useState(0);
  // The selection lives in waveformView, outside React.
  useEffect(() => waveformView.subscribe(() => force((n) => n + 1)), []);
  const [picked, setPicked] = useState('');
  const [picked2, setPicked2] = useState('');
  const [pin, setPin] = useState(8);
  const [pin2, setPin2] = useState(9);
  const [wholeChosen, setWholeChosen] = useState(false);
  const [showLoop, setShowLoop] = useState(false);
  const [busy, setBusy] = useState(false);
  type Outcome = { report: ReplayReport } | { error: string };
  const [preview, setPreview] = useState<{ key: string; once: Outcome; loop: Outcome } | null>(null);
  // What was sent stays true when the choice changes: a loop goes on running.
  const [sent, setSent] = useState<{ session: string; text: string; warnings: string[] } | null>(null);
  const [error, setError] = useState<{ key: string; text: string } | null>(null);

  if (!activeSession) return <NoSession />;
  const channels = activeSession.channels.filter((c) => c.type === 'digital' || c.type === 'derived');
  if (!channels.length) {
    return <div className="panel-body"><div className="hint">This capture has no digital channels to replay.</div></div>;
  }
  const known = (id: string) => channels.some((c) => c.id === id);
  const channel = known(picked) ? picked : channels[0].id;
  const channel2 = picked2 !== channel && known(picked2) ? picked2 : '';

  const total = activeSession.num_samples;
  const clamp = (sample: number) => Math.min(total, Math.max(0, sample));
  const { selectionStart: a, selectionEnd: b } = waveformView;
  const selection = a !== null && b !== null
    ? [clamp(Math.floor(Math.min(a, b))), clamp(Math.ceil(Math.max(a, b)))] : null;
  const whole = wholeChosen || !selection;
  const [start, end] = whole ? [0, total] : selection;

  // Everything a report depends on: one from another choice is not shown.
  const key = [activeSession.id, total, channel, channel2, start, end].join('|');
  const request = (loop: boolean): ReplayRequest => ({
    session_id: activeSession.id, channel, channel2: channel2 || null, start, end, loop,
  });
  const samePins = channel2 !== '' && pin === pin2;
  const pinName = (value: number) => PIN_OPTIONS[value].label;

  const doPreview = async () => {
    setBusy(true);
    setError(null);
    const [once, loop] = await Promise.all([false, true].map(async (looping): Promise<Outcome> => {
      try {
        return { report: await api.replayPreview(request(looping)) };
      } catch (failure: any) {
        return { error: failure.message };
      }
    }));
    setPreview({ key, once, loop });
    setBusy(false);
  };

  const play = async (loop: boolean) => {
    setBusy(true);
    setError(null);
    setSent(null);
    try {
      const reply = await api.replayPlay({
        ...request(loop), pin, pin2: channel2 ? pin2 : null,
      });
      const where = reply.pins.map(pinName).join(' and ');
      setSent({
        session: activeSession.id,
        warnings: reply.warnings,
        text: `${reply.simulated ? 'SIMULATED (mock device, no pin is driven). ' : ''}`
          + (loop ? `Started a loop of samples ${start} to ${end} on ${where}: it runs until you press Stop`
            : `Sent samples ${start} to ${end} once on ${where}; the pins float afterwards`)
          + ` (${reply.symbol_count} symbols at ${rate(reply.symbol_rate_hz)}).`,
      });
    } catch (failure: any) {
      setError({ key, text: failure.message });
      toast('error', failure.message);
    } finally {
      setBusy(false);
    }
  };

  const stop = async () => {
    try {
      await api.generatorStop();
      setSent(null);
      toast('success', 'Generator stopped');
    } catch (failure: any) {
      setError({ key, text: failure.message });
      toast('error', failure.message);
    }
  };

  const select = (label: string, value: string | number, set: (next: string) => void,
    options: { value: string | number; label: string }[]) => (
    <label className="field"><span>{label}</span>
      <select value={value} onChange={(event) => set(event.target.value)}>
        {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
      </select>
    </label>
  );
  const channelOptions = channels.map((c) => ({ value: c.id, label: `${c.name} (${c.id})` }));
  const pins = PIN_OPTIONS.map((option) => ({ value: option.pin, label: option.label }));
  const current = preview?.key === key ? preview : null;
  const shown = current && (showLoop ? current.loop : current.once);
  const canPlay = controlMode && !busy && !samePins;

  return (
    <div className="panel-body">
      <p className="hint">
        Plays the captured levels out of a pin, in at most 1,024 symbols. Outputs are push-pull, never
        above 3.3 V: do not connect 5 V, or a line something else is driving. Replayed bytes can
        change the device on the pin.
      </p>
      <div className="field-pair">
        {select('Channel', channel, setPicked, channelOptions)}
        {select('Output pin', pin, (next) => setPin(Number(next)), pins)}
        {select('Second channel', channel2, setPicked2,
          [{ value: '', label: 'None' }, ...channelOptions.filter((o) => o.value !== channel)])}
        {channel2 && select('Second output pin', pin2, (next) => setPin2(Number(next)), pins)}
      </div>
      {samePins && <div className="finding warning">The two output pins must be different.</div>}
      {select('Range', whole ? 'whole' : 'selection', (next) => setWholeChosen(next === 'whole'), [
        ...(selection ? [{ value: 'selection', label: 'Selection' }] : []),
        { value: 'whole', label: 'Whole capture' },
      ])}
      <div className="hint">
        Samples {start} to {end}, {time((end - start) / activeSession.sample_rate)}.
        {!selection && ' Select a range on the waveform to replay only that.'}
      </div>
      <button disabled={busy} onClick={doPreview}>Preview</button>
      {current && (
        <>
          {select('Preview shows', showLoop ? 'loop' : 'once', (next) => setShowLoop(next === 'loop'),
            [{ value: 'once', label: 'Play once' }, { value: 'loop', label: 'Loop' }])}
          {'error' in shown!
            ? <div className="finding error" role="alert">{shown.error}</div>
            : (
              <>
                {shown!.report.simulated && <div className="hint">SIMULATED: mock device.</div>}
                {shown!.report.clock_assumed
                  && <div className="hint">No device connected: a 100 MHz generator clock is assumed.</div>}
                <ReplayPlot lanes={shown!.report.lanes} duration={shown!.report.duration_asked_s} />
                <Report report={shown!.report} />
              </>
            )}
        </>
      )}
      <h4 className="export-group-title">Drive the pin</h4>
      <button className="primary" disabled={!canPlay} onClick={() => play(false)}>Play once</button>
      <button className="warning" disabled={!canPlay} onClick={() => play(true)}>Loop until stopped</button>
      <button disabled={!controlMode} onClick={stop}>Stop</button>
      {!controlMode && <div className="hint">Read-only mode is on: turn control mode on in Settings to play.</div>}
      {error?.key === key && <div className="finding error" role="alert">{error.text}</div>}
      {sent?.session === activeSession.id && (
        <div role="status">
          <div className="finding">{sent.text}</div>
          {sent.warnings.map((warning) => <div key={warning} className="finding warning">{warning}</div>)}
        </div>
      )}
    </div>
  );
}
