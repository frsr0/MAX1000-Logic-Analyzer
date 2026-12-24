import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api/client';
import type { ModbusRequest, Rs485Byte, Rs485Config, Rs485Result, Rs485Trace } from '../api/types';
import { useApp } from '../state/appStore';
import { useMilAppBadge } from '../mil/useMilAppBadge';
import { ModbusRequestForm, RepeatWriteChoice } from './ModbusRequestForm';
import { isModbusWrite } from './modbus';
import { PIN_OPTIONS } from './milPins';
import { Rs485Bridge } from './Rs485Bridge';
import { Rs485Monitor } from './Rs485Monitor';
import { Rs485Trace as Rs485TraceView } from './Rs485Trace';
import { Rs485Transcript, putLines, transcriptLines } from './Rs485Transcript';
import type { Rs485Line } from './Rs485Transcript';
import { SHOW_KINDS, formatWords, loadShow, saveShow, toggleShow } from './rs485Show';
import type { ShowKind } from './rs485Show';
import {
  DEFAULT_CONFIG, MAX_BAUD, MIN_BAUD, SCOPE, clampView, configProblem, firstByteView, hexBytes, hexWords, range, textToHex, toHex, tracePath, uartFormat, xAt, numberFrom, numberText, requestConfig, restoreConfig,
} from './rs485Scope';
import type { ScopeView } from './rs485Scope';
import { plural } from '../format/plural';

const CONFIG_KEY = 'msa_rs485_config';
const REPEAT_PAUSE_MS = 250;
const DECODE_PAUSE_MS = 400;     // for a setting being typed
const BAUD_CHOICES = [50, 110, 300, 600, 1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200, 230400, 250000, 460800, 500000];
const ADC_OPTIONS = [
  { channel: 1, label: 'AIN3 (J1/5)' },
  { channel: 2, label: 'AIN1 (J1/3)' },
  { channel: 3, label: 'AIN4 (J1/6)' },
  { channel: 4, label: 'AIN6 (J1/8)' },
];

function loadConfig(): Rs485Config {
  try {
    return restoreConfig(JSON.parse(window.localStorage.getItem(CONFIG_KEY) ?? 'null'));
  } catch {
    return DEFAULT_CONFIG;
  }
}

/** The settings a capture can be decoded again with. */
function decodeKey(config: Rs485Config): string {
  return JSON.stringify([config.baud, config.data_bits, config.start_bits, config.parity, config.stop_bits,
    config.bit_order, config.invert, config.threshold_v, config.polarity, config.modbus]);
}

function hasSavedConfig(): boolean {
  try {
    return window.localStorage.getItem(CONFIG_KEY) !== null;
  } catch {
    return false;
  }
}

function pinName(pin: number | null): string {
  return PIN_OPTIONS.find((option) => option.pin === pin)?.label ?? 'not connected';
}

/** Whether what this config sends is a Modbus write. */
function sendsWrite(config: Rs485Config): boolean {
  return config.action !== 'listen' && config.data_bits === 8 && isModbusWrite(hexBytes(config.data_hex));
}

function PinSelect({ label, value, onChange, maxPin = 22 }: {
  label: string; value: number | null; onChange: (pin: number | null) => void; maxPin?: number;
}) {
  return (
    <label className="field"><span>{label}</span>
      <select value={value ?? ''}
        onChange={(event) => onChange(event.target.value === '' ? null : Number(event.target.value))}>
        <option value="">Not connected</option>
        {PIN_OPTIONS.filter((option) => option.pin <= maxPin).map((option) => (
          <option key={option.pin} value={option.pin}>{option.label}</option>
        ))}
      </select>
    </label>
  );
}

function ByteMarks({ bytes, view, rate, y, dataBits, kind }: {
  bytes: Rs485Byte[]; view: ScopeView; rate: number; y: number; dataBits?: number; kind: ShowKind;
}) {
  return (
    <g>
      {bytes.map((byte, index) => {
        const from = byte.start_s * rate;
        const to = byte.end_s * rate;
        if (to < view.start || from > view.start + view.length) return null;
        const left = Math.max(SCOPE.left, xAt(view, from));
        const width = Math.min(SCOPE.width - SCOPE.right, xAt(view, to)) - left;
        if (width < 2) return null;
        const label = formatWords([byte.byte], kind, dataBits);
        return (
          <g key={index}>
            <rect x={left} y={y} width={width} height={16} fill="none"
              stroke={byte.error ? '#e57373' : 'currentColor'} opacity="0.6" />
            {width >= Math.max(18, label.length * 7) && (
              <text className={byte.error ? 'rs485-byte-error' : 'rs485-byte'}
                x={left + width / 2} y={y + 12} textAnchor="middle">{label}</text>
            )}
          </g>
        );
      })}
    </g>
  );
}

function Scope({ result, threshold, view, kind }: {
  result: Rs485Result; threshold: number; view: ScopeView; kind: ShowKind;
}) {
  const rate = result.sample_rate;
  // These walk the whole capture: once per capture, not on every scroll step.
  const { diff, low, high, diffLow, diffHigh } = useMemo(() => {
    const diff = result.a_v.map((a, index) => a - result.b_v[index]);
    const [low, high] = range(result.a_v, result.b_v);
    const [diffLow, diffHigh] = range(diff, diff.map((value) => -value));
    return { diff, low, high, diffLow, diffHigh };
  }, [result]);
  const diffY = (value: number) => 270 - ((value - diffLow) / (diffHigh - diffLow)) * 100;
  const timeText = (sample: number) => `${((sample / rate) * 1000).toFixed(2)} ms`;
  const right = SCOPE.width - SCOPE.right;
  return (
    <svg className="rs485-scope" viewBox={`0 0 ${SCOPE.width} ${result.ro ? SCOPE.height : SCOPE.height - 90}`}
      role="img" aria-label="RS-485 scope: A, B, A minus B and decoded bytes">
      <text x="4" y="22">{high.toFixed(1)} V</text>
      <text x="4" y="140">{low.toFixed(1)} V</text>
      <text x="4" y="82">A, B</text>
      <path d={tracePath(result.a_v, view, low, high, 16, 124)} fill="none" stroke="#ffd54f" strokeWidth="1.5" />
      <path d={tracePath(result.b_v, view, low, high, 16, 124)} fill="none" stroke="#4fc3f7" strokeWidth="1.5" />
      <ByteMarks bytes={result.bytes} view={view} rate={rate} y={146} dataBits={result.data_bits} kind={kind} />
      <text x="4" y="224">A − B</text>
      {[0, threshold, -threshold].map((level, index) => (
        <line key={index} x1={SCOPE.left} x2={right} y1={diffY(level)} y2={diffY(level)}
          stroke="currentColor" opacity={index ? 0.25 : 0.4} strokeDasharray={index ? '3 4' : undefined} />
      ))}
      <path d={tracePath(diff, view, diffLow, diffHigh, 170, 100)} fill="none" stroke="#81c784" strokeWidth="1.5" />
      {result.ro && (
        <>
          <text x="4" y="308">RO</text>
          <path d={tracePath(result.ro, view, 0, 1, 290, 30)} fill="none" stroke="#ba68c8" strokeWidth="1.5" />
          <ByteMarks bytes={result.ro_bytes!} view={view} rate={rate} y={328} dataBits={result.data_bits} kind={kind} />
        </>
      )}
      <text x={SCOPE.left} y={result.ro ? 372 : 282}>{timeText(view.start)}</text>
      <text x={right} y={result.ro ? 372 : 282} textAnchor="end">{timeText(view.start + view.length)}</text>
    </svg>
  );
}

export function MilRs485Card() {
  const { controlMode, toast, openSession, setPage } = useApp();
  // Set by the server, so a run this page did not start can still be stopped.
  const runActive = useApp((state) => !!state.status?.run_active);
  const agentCapture = useApp((state) => state.agentCapture);
  const agent = useApp((state) => state.agent);
  const agentOnBus = agent?.app === 'rs485';
  const [config, setConfig] = useState<Rs485Config>(loadConfig);
  const [text, setText] = useState('');
  const [result, setResult] = useState<Rs485Result | null>(null);
  // The threshold the shown capture was decoded with; the box may have moved on.
  const [ranThreshold, setRanThreshold] = useState(0);
  const [monitoring, setMonitoring] = useState(false);
  const [bridging, setBridging] = useState(false);
  const [lines, setLines] = useState<Rs485Line[]>([]);
  const [show, setShow] = useState<ShowKind[]>(loadShow);
  // The shown capture's transcript lines, so decoding it again replaces them.
  const mine = useRef<{ at: Date; group: string } | null>(null);
  const runs = useRef(0);
  const clearLines = useCallback(() => { mine.current = null; setLines([]); }, []);
  // What the open bus sent and heard, whether this window or an agent opened it.
  const busSeen = useRef(new Map<number, number>());
  const liveBox = useRef<HTMLDivElement>(null);
  const addBusLines = useCallback((traffic: NonNullable<Rs485Trace['lines']>) => {
    const fresh = traffic.filter((line) => busSeen.current.get(line.seq) !== line.words.length);
    if (!fresh.length) return;
    fresh.forEach((line) => busSeen.current.set(line.seq, line.words.length));
    setLines((old) => fresh.reduce((all, line) => {
      const at = new Date(line.time * 1000);
      const time = `${at.toLocaleTimeString([], { hour12: false })}.${String(at.getMilliseconds()).padStart(3, '0')}`;
      return putLines(all, `bus:${line.seq}`, [{ time, dir: line.dir, words: line.words, dataBits: line.data_bits, note: '' }]);
    }, old));
  }, []);
  // While an agent is on the bus, keep what it says in view. After the rows are
  // drawn, and again when the banner above changes height.
  useEffect(() => {
    if (agentOnBus && lines[lines.length - 1]?.group?.startsWith('bus:')) liveBox.current?.scrollIntoView?.({ block: 'end' });
  }, [lines, agent, agentOnBus]);
  // The format last asked for, and the newest request, so a late answer is dropped.
  const decodedKey = useRef('');
  const asked = useRef(0);
  const [decodeNote, setDecodeNote] = useState('');
  useEffect(() => saveShow(show), [show]);
  const [view, setView] = useState<ScopeView>({ start: 0, length: 1 });
  const [busy, setBusy] = useState(false);
  // Wiring is open until it has been seen once.
  const [firstUse] = useState(() => !hasSavedConfig());
  const stopped = useRef(false);
  const resultBox = useRef<HTMLDivElement>(null);
  const [repeating, setRepeating] = useState(false);
  const timer = useRef<number | null>(null);
  const live = useRef(false);
  const latest = useRef(config);
  const hasView = useRef(false);
  latest.current = config;
  // The write the user has allowed to be sent again; any edit asks anew.
  const [allowedWrite, setAllowedWrite] = useState('');
  const allowed = useRef(allowedWrite);
  allowed.current = allowedWrite;
  const problem = configProblem(config);
  const write = sendsWrite(config);
  const repeatBlocked = write && allowedWrite !== config.data_hex;
  // A fixed window loops the message for as long as it captures.
  const windowLoops = config.action === 'send' && !config.trigger;
  useMilAppBadge('rs485', repeating ? 'scoping' : monitoring ? 'monitoring' : bridging ? 'bridging' : null);

  const update = (patch: Partial<Rs485Config>) => setConfig((current) => ({ ...current, ...patch }));

  useEffect(() => {
    try {
      window.localStorage.setItem(CONFIG_KEY, JSON.stringify(config));
    } catch {
      // Storage may be unavailable; the settings then last until reload.
    }
  }, [config]);

  // Once it is drawn, bring a result into view, but not on every repeat.
  useEffect(() => {
    if (!live.current) resultBox.current?.scrollIntoView?.({ block: 'nearest' });
  }, [result]);

  const stopRepeat = () => {
    live.current = false;
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
    setRepeating(false);
  };

  useEffect(() => () => {
    live.current = false;
    if (timer.current !== null) window.clearTimeout(timer.current);
  }, []);

  const stopRun = async () => {
    stopped.current = true;
    stopRepeat();
    try {
      await api.stopCapture();
    } catch (error: any) {
      toast('error', error.message);
    }
  };

  // A new capture, from this window or from an MCP agent.
  const showCapture = (next: Rs485Result, ran: Rs485Config) => {
    decodedKey.current = decodeKey(ran);
    setDecodeNote('');
    setResult(next);
    setRanThreshold(ran.threshold_v);
    const at = new Date();
    runs.current += 1;
    const group = `run:${runs.current}`;
    mine.current = { at, group };
    setLines((old) => putLines(old, group, transcriptLines(next, at)));
    // A repeating scope keeps the user's zoom; a single run starts at the data.
    setView((current) => (live.current && hasView.current
      ? clampView(next.a_v.length, current.start, current.length)
      : firstByteView(next.bytes, next.sample_rate, next.baud, next.a_v.length)));
    hasView.current = true;
  };

  useEffect(() => {
    if (!agentCapture) return;
    asked.current += 1;
    // The format on screen stands for the agent's, so it is not decoded again
    // with it until a setting is changed.
    api.milRs485Last()
      .then((next) => showCapture(next, latest.current))
      .catch((error: any) => toast('error', error.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [agentCapture]);

  // Runs are not saved as sessions until asked: see decode(true).
  const run = async () => {
    // The send box may have changed to a write since Repeat was pressed.
    if (live.current && sendsWrite(latest.current) && allowed.current !== latest.current.data_hex) {
      stopRepeat();
      toast('error', 'Repeating stopped: the send box now holds a Modbus write.');
      return;
    }
    stopped.current = false;
    asked.current += 1;
    setBusy(true);
    try {
      const ran = latest.current;
      const next = await api.milRs485Run(requestConfig({ ...ran, save: false }));
      showCapture(next, ran);
      if (live.current) {
        timer.current = window.setTimeout(() => {
          // Stopping and closing both clear this timer.
          if (configProblem(latest.current)) stopRepeat();
          else void run();
        }, REPEAT_PAUSE_MS);
      }
    } catch (error: any) {
      stopRepeat();
      // Being stopped is what was asked for, not a failure.
      if (!stopped.current) toast('error', error.message);
    } finally {
      setBusy(false);
    }
  };

  // One Modbus request as one exchange: the backend puts the frame in data_hex.
  const transact = async (request: ModbusRequest) => {
    stopped.current = false;
    asked.current += 1;
    setBusy(true);
    try {
      const ran: Rs485Config = { ...latest.current, action: 'exchange' };
      const next = await api.milModbusTransact({
        request, config: requestConfig({ ...ran, data_hex: '', save: false }),
      });
      showCapture(next.result, ran);
      return next;
    } finally {
      setBusy(false);
    }
  };

  const startRepeat = () => {
    live.current = true;
    setRepeating(true);
    void run();
  };

  // Another format or threshold needs no new capture; saving keeps what is shown.
  const decode = async (save: boolean) => {
    const wanted = latest.current;
    const request = ++asked.current;
    decodedKey.current = decodeKey(wanted);
    try {
      const next = await api.milRs485Decode(result!.capture_id!, requestConfig({ ...wanted, action: 'listen', save }));
      if (request !== asked.current) return;
      setDecodeNote('');
      setResult(next);
      setRanThreshold(wanted.threshold_v);
      setView((current) => clampView(next.a_v.length, current.start, current.length));
      const last = mine.current;
      if (last) setLines((old) => putLines(old, last.group, transcriptLines(next, last.at)));
    } catch (error: any) {
      if (request !== asked.current) return;
      if (save) toast('error', error.message);
      else setDecodeNote(error.message);
    }
  };

  const wantedKey = decodeKey(config);
  const decodeProblem = configProblem({ ...config, action: 'listen' });
  useEffect(() => {
    if (!result?.capture_id || wantedKey === decodedKey.current) return undefined;
    if (busy || repeating || !controlMode || decodeProblem) return undefined;
    const wait = window.setTimeout(() => void decode(false), DECODE_PAUSE_MS);
    return () => window.clearTimeout(wait);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wantedKey, result, busy, repeating, controlMode, decodeProblem]);

  const openScope = async () => {
    try {
      await openSession(result!.session_id!);
      setPage('capture');
    } catch (error: any) {
      toast('error', error.message);
    }
  };

  const total = result?.a_v.length ?? 0;
  const zoom = (factor: number) => setView((current) => clampView(
    total, current.start + (current.length * (1 - factor)) / 2, current.length * factor));
  const good = result?.bytes.filter((byte) => !byte.error).map((byte) => byte.byte) ?? [];
  const errors = (result?.bytes.length ?? 0) - good.length;
  const send = config.action !== 'listen';
  const exchange = config.action === 'exchange';
  const live_capture = config.trigger || exchange;
  const inProgress = busy || runActive;
  const short = (pin: number | null) => pinName(pin).split(' ')[0];
  const wiringSummary = `DI ${short(config.di_pin)} · RO ${short(config.ro_pin)} · `
    + `A ${ADC_OPTIONS[config.a_adc - 1].label.split(' ')[0]} · B ${ADC_OPTIONS[config.b_adc - 1].label.split(' ')[0]}`;
  const formatSummary = `${config.data_bits}${config.parity[0].toUpperCase()}${config.stop_bits}`
    + (config.bit_order === 'msb' ? ' · most significant first' : '') + (config.invert ? ' · inverted' : '');

  return (
    <section className="card" aria-labelledby="rs485-title">
      <h3 id="rs485-title">MAX485 RS-485 module</h3>
      <div className="finding warning">
        The module runs from 5 V, so its RO output swings to 5 V. The MAX1000 pins and analog inputs take
        3.3 V at most: divide RO down (1 kΩ from RO to the pin, 2 kΩ from the pin to GND), and feed A and B
        to the analog inputs only through dividers.
      </div>
      <details className="rs485-fold" open={firstUse}>
        <summary>Wiring <span className="hint">{wiringSummary}</span></summary>
      <p className="hint">
        Wire DI to {pinName(config.di_pin)}, DE to {pinName(config.de_pin)}, RE to {config.re_pin === null
          ? 'DE (or GND to always listen)' : pinName(config.re_pin)}, RO through its divider
        to {pinName(config.ro_pin)}. Connect A through a divider to {ADC_OPTIONS[config.a_adc - 1].label} and B
        through an equal one to {ADC_OPTIONS[config.b_adc - 1].label}; two 10 kΩ resistors each give a ratio of
        2. Share GND. Add 10 kΩ from DE to GND: the pins float between runs.
      </p>

        <div className="mil-layout">
        <PinSelect label="DI (driver input)" value={config.di_pin} onChange={(di_pin) => update({ di_pin })} />
        <PinSelect label="DE (driver enable)" value={config.de_pin} onChange={(de_pin) => update({ de_pin })} />
        <PinSelect label="RE (receiver enable)" value={config.re_pin} onChange={(re_pin) => update({ re_pin })} />
        <PinSelect label="RO (receiver output)" value={config.ro_pin} maxPin={15}
          onChange={(ro_pin) => update({ ro_pin })} />
        <label className="field"><span>A analog input</span>
          <select value={config.a_adc} onChange={(event) => update({ a_adc: Number(event.target.value) as Rs485Config['a_adc'] })}>
            {ADC_OPTIONS.map((option) => <option key={option.channel} value={option.channel}>{option.label}</option>)}
          </select>
        </label>
        <label className="field"><span>B analog input</span>
          <select value={config.b_adc} onChange={(event) => update({ b_adc: Number(event.target.value) as Rs485Config['b_adc'] })}>
            {ADC_OPTIONS.map((option) => <option key={option.channel} value={option.channel}>{option.label}</option>)}
          </select>
        </label>
        <label className="field"><span>A/B divider ratio</span>
          <input type="number" min={1} max={20} step={0.1} value={numberText(config.divider)}
            onChange={(event) => update({ divider: numberFrom(event.target.value) })} />
        </label>
        </div>
      </details>
      <details className="rs485-fold">
        <summary>Serial format <span className="hint">{formatSummary}</span></summary>
        <div className="mil-layout">
        {([
          ['data_bits', 'Data bits', 1, 32, 1],
          ['start_bits', 'Start bits', 1, 16, 1],
          ['stop_bits', 'Stop bits', 0.5, 16, 0.5],
          ['word_gap_bits', 'Gap between words (bits)', 0, 200, 1],
        ] as const).map(([key, label, min, max, step]) => (
          <label className="field" key={key}><span>{label}</span>
            <input type="number" min={min} max={max} step={step} value={numberText(config[key])}
              onChange={(event) => update({ [key]: numberFrom(event.target.value) })} />
          </label>
        ))}
        <label className="field"><span>Parity</span>
          <select value={config.parity} onChange={(event) => update({ parity: event.target.value as Rs485Config['parity'] })}>
            <option value="none">None</option><option value="even">Even</option><option value="odd">Odd</option>
            <option value="mark">Mark (always 1)</option><option value="space">Space (always 0)</option>
          </select>
        </label>
        <label className="field"><span>Bit order</span>
          <select value={config.bit_order}
            onChange={(event) => update({ bit_order: event.target.value as Rs485Config['bit_order'] })}>
            <option value="lsb">Least significant first</option>
            <option value="msb">Most significant first</option>
          </select>
        </label>
        <label className="field"><span>Logic levels</span>
          <select value={config.invert ? 'inverted' : 'normal'}
            onChange={(event) => update({ invert: event.target.value === 'inverted' })}>
            <option value="normal">Idle high (standard)</option>
            <option value="inverted">Idle low (inverted)</option>
          </select>
        </label>
        </div>
      </details>
      <details className="rs485-fold">
        <summary>Capture and decoding <span className="hint">threshold, polarity, trigger, Modbus</span></summary>
        <div className="mil-layout">
        <label className="field"><span>Decode threshold (V)</span>
          <input type="number" min={0} max={5} step={0.05} value={numberText(config.threshold_v)}
            onChange={(event) => update({ threshold_v: numberFrom(event.target.value) })} />
        </label>
        <label className="field"><span>Polarity</span>
          <select value={config.polarity} onChange={(event) => update({ polarity: event.target.value as Rs485Config['polarity'] })}>
            <option value="auto">Auto</option>
            <option value="A>B is 1">A above B is 1 (MAX485)</option>
            <option value="B>A is 1">B above A is 1 (swapped)</option>
          </select>
        </label>
        {([
          ['lead_bits', 'Driver idle before (bits)'],
          ['trail_bits', 'Driver idle after (bits)'],
        ] as const).map(([key, label]) => (
          <label className="field" key={key}><span>{label}</span>
            <input type="number" min={0} max={400} placeholder="automatic" value={config[key] ?? ''}
              onChange={(event) => update({ [key]: event.target.value === '' ? null : Number(event.target.value) })} />
          </label>
        ))}
        <label className="field"><span>Capture</span>
          <select value={live_capture ? 'trigger' : 'window'} disabled={exchange}
            onChange={(event) => update({ trigger: event.target.value === 'trigger' })}>
            <option value="trigger">Wait for a signal (live)</option>
            <option value="window">Fixed window</option>
          </select>
        </label>
        {live_capture && ([
          ['trigger_v', 'Trigger when A − B exceeds (V)', 0.05, 20, 0.05],
          ['quiet_ms', 'Stop after quiet for (ms)', 0.1, 1000, 0.1],
          ['max_ms', 'Longest capture (ms)', 10, 2000, 10],
          ['wait_s', 'Give up after (s)', 1, 60, 1],
        ] as const).map(([key, label, min, max, step]) => (
          <label className="field" key={key}><span>{label}</span>
            <input type="number" min={min} max={max} step={step} value={numberText(config[key])}
              onChange={(event) => update({ [key]: numberFrom(event.target.value) })} />
          </label>
        ))}
        {!send && !live_capture && (
          <label className="field"><span>Listen window (ms)</span>
            <input type="number" min={5} max={1000} step={5} value={numberText(config.window_ms)}
              onChange={(event) => update({ window_ms: numberFrom(event.target.value) })} />
          </label>
        )}
        <label className="field checkbox">
          <input type="checkbox" checked={config.modbus} disabled={config.data_bits !== 8}
            onChange={(event) => update({ modbus: event.target.checked })} />
          <span>Decode Modbus RTU frames</span>
        </label>
        </div>
      </details>

      <div className="mil-layout">
        <label className="field"><span>Action</span>
          <select value={config.action} onChange={(event) => update({ action: event.target.value as Rs485Config['action'] })}>
            <option value="send">Send and scope</option>
            <option value="exchange">Send and wait for a reply</option>
            <option value="listen">Listen only</option>
          </select>
        </label>
        {exchange && (
          <label className="field"><span>Wait for a reply (ms)</span>
            <input type="number" min={1} max={1500} value={numberText(config.reply_ms)}
              onChange={(event) => update({ reply_ms: numberFrom(event.target.value) })} />
          </label>
        )}
        <label className="field"><span>Baud rate</span>
          <input type="number" list="rs485-bauds" min={MIN_BAUD} max={MAX_BAUD} value={config.baud || ''}
            onChange={(event) => update({ baud: Number(event.target.value) })} />
          <datalist id="rs485-bauds">
            {BAUD_CHOICES.map((baud) => <option key={baud} value={baud} />)}
          </datalist>
        </label>
      </div>

      {send && (
        <div className="mil-layout">
          <label className="field"><span>{config.data_bits > 8 ? 'Words' : 'Bytes'} to send (hex)</span>
            <input value={config.data_hex} spellCheck={false}
              onChange={(event) => update({ data_hex: event.target.value })} />
          </label>
          <label className="field"><span>Or type text</span>
            <input value={text} onChange={(event) => {
              setText(event.target.value);
              update({ data_hex: textToHex(event.target.value) });
            }} />
          </label>
        </div>
      )}

      <ModbusRequestForm path="exchange" format={uartFormat(config)}
        disabled={inProgress || repeating || !controlMode} onSend={transact}
        onFill={(data_hex) => {
          setText('');
          update({ data_hex, action: config.action === 'listen' ? 'exchange' : config.action });
        }} />
      {write && <RepeatWriteChoice allowed={!repeatBlocked}
        onChange={(yes) => setAllowedWrite(yes ? config.data_hex : '')} />}
      {repeatBlocked && windowLoops && (
        <p className="hint">A fixed window loops the message: choose "Wait for a signal (live)" to send it once.</p>
      )}

      <div className="button-row wrap" role="group" aria-label="Show decoded data as">
        <span className="hint">Show decoded data as</span>
        {SHOW_KINDS.map((item) => (
          <label className="field checkbox" key={item.kind}>
            <input type="checkbox" checked={show.includes(item.kind)}
              onChange={() => setShow((current) => toggleShow(current, item.kind))} />
            <span>{item.label}</span>
          </label>
        ))}
      </div>

      {problem && <div className="finding warning">{problem}</div>}
      {config.a_adc + config.b_adc !== 3 && !problem && (
        <p className="hint">
          These inputs need FPGA image generation 8.{!live_capture && config.ro_pin !== null
            && ' With RO connected, a fixed window is about 21 ms at most.'}
        </p>
      )}
      <div className="button-row wrap sticky-actions">
        <button className="primary"
          disabled={inProgress || repeating || !controlMode || !!problem || (repeatBlocked && windowLoops)}
          onClick={() => void run()}>
          {exchange ? 'Send and receive' : send ? 'Send and scope' : 'Scope the bus'}
        </button>
        {inProgress && !repeating && (
          <button className="danger" disabled={!controlMode} onClick={() => void stopRun()}>Stop</button>
        )}
        {repeating
          ? <button className="danger" onClick={() => void stopRun()}>Stop repeating</button>
          : (
            <button disabled={inProgress || !controlMode || !!problem || repeatBlocked} onClick={startRepeat}>
              Repeat
            </button>
          )}
        {result?.session_id && !repeating && <button onClick={() => void openScope()}>Open in Capture view</button>}
        {result?.capture_id && !result.session_id && !repeating && (
          <button disabled={inProgress || !controlMode || !!decodeProblem} onClick={() => void decode(true)}>
            Save as session
          </button>
        )}
      </div>

      {inProgress && (
        <p className="hint" role="status">
          {!busy ? 'A run started earlier is still going.'
            : live_capture ? `Waiting for a signal on the bus (gives up after ${config.wait_s || 0} s).` : 'Capturing.'}
        </p>
      )}

      {result && (
        <div role="status" ref={resultBox}>
          <div className={`finding ${result.passed === false || errors ? 'warning' : 'info'}`}>
            <strong>{result.mock ? 'SIMULATED' : 'HARDWARE'}
              {result.passed === null ? '' : result.passed ? ' PASS' : ' FAIL'}</strong>
            {' · '}{plural(good.length, 'byte')} · {errors} with errors · {result.baud} baud
            {' · '}{(result.sample_rate / 1000).toFixed(0)} kS/s · {result.polarity}
            {result.passed === false && <div>The bytes sent ({toHex(hexWords(result.sent_hex ?? '', result.data_bits ?? 8) ?? [], result.data_bits)}) were not read back on A/B.</div>}
          </div>
          {decodeNote && <div className="finding warning">{decodeNote}</div>}
          {result.warnings.map((warning) => <div key={warning} className="finding warning">{warning}</div>)}
          {result.capture_id && (
            <p className="hint">Changing the baud rate, serial format or threshold decodes this capture again.</p>
          )}
          <div className="rs485-view-controls">
            <button onClick={() => zoom(0.5)}>Zoom in</button>
            <button onClick={() => zoom(2)}>Zoom out</button>
            <button onClick={() => setView(clampView(total, 0, total))}>Whole capture</button>
            <button onClick={() => setView(firstByteView(result.bytes, result.sample_rate, result.baud, total))}>First byte</button>
            <input type="range" aria-label="Scroll the scope" min={0} max={Math.max(0, total - view.length)}
              value={view.start} onChange={(event) => setView(clampView(total, Number(event.target.value), view.length))} />
          </div>
          <Scope result={result} threshold={ranThreshold} view={clampView(total, view.start, view.length)}
            kind={show[0]} />
          <small className="hint">A yellow, B blue, A − B green{result.ro && ', RO purple'}. Voltages are at the bus, after the divider ratio.</small>

          {result.ro_bytes && (
            <>
              <h4>Decoded on RO</h4>
              <p className="rs485-decoded">
                {formatWords(result.ro_bytes.filter((byte) => !byte.error).map((byte) => byte.byte), show[0], result.data_bits)
                  || 'No bytes decoded.'}
              </p>
            </>
          )}
          {result.frames && (
            <>
              <h4>Modbus RTU frames</h4>
              {result.frames.length === 0 && <p>No frames found.</p>}
              <ul>{result.frames.map((frame) => (
                <li key={frame.start_s}>{(frame.start_s * 1000).toFixed(2)} ms · {frame.label}</li>
              ))}</ul>
            </>
          )}
        </div>
      )}
      <div ref={liveBox}>
        <Rs485TraceView active={monitoring || bridging || agentOnBus} kind={show[0]} onLines={addBusLines} />
        <Rs485Transcript lines={lines} show={show} onClear={clearLines} />
      </div>
      <Rs485Monitor config={config} show={show} onRunning={setMonitoring} />
      <Rs485Bridge config={config} onRunning={setBridging} />
    </section>
  );
}
