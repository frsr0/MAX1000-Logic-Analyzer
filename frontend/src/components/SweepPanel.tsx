// Timing-margin sweep: choose the axes, run the backend job, read the grid.
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { GeneratorConfig, SweepCell, SweepField, SweepStatus } from '../api/types';
import { useApp } from '../state/appStore';
import { RepeatWriteChoice } from './ModbusRequestForm';
import { isModbusWrite } from './modbus';
import { hexBytes } from './rs485Scope';
import {
  AxisForm, axisFor, cellLabel, cellText, defaultForm, fieldName, planSweep, summaryLines, sweepCsv,
  sweepFields, SweepForm, valueText,
} from './sweepGrid';

const POLL_MS = 2000;

function AxisEditor({ name, form, fields, protocol, none, onChange, onField }: {
  name: string; form: AxisForm; fields: SweepField[]; protocol: string; none: boolean;
  onChange: (form: AxisForm) => void; onField: (field: SweepField | '') => void;
}) {
  const number = (label: string, key: 'from' | 'to' | 'steps') => (
    <label className="field">
      <span>{label}</span>
      <input type="number" aria-label={`${name} ${label.toLowerCase()}`} value={form[key]}
        onChange={(e) => onChange({ ...form, [key]: Number(e.target.value) })} />
    </label>
  );
  return (
    <fieldset className="sweep-axis">
      <legend>{name}</legend>
      <label className="field">
        <span>Vary</span>
        <select aria-label={`${name} field`} value={form.field}
          onChange={(e) => onField(e.target.value as SweepField | '')}>
          {none && <option value="">Nothing</option>}
          {fields.map((field) => <option key={field} value={field}>{fieldName(field, protocol)}</option>)}
        </select>
      </label>
      {form.field && form.field !== 'data_hex' && (
        <label className="field">
          <span>Values</span>
          <select aria-label={`${name} spacing`} value={form.mode}
            onChange={(e) => onChange({ ...form, mode: e.target.value as AxisForm['mode'] })}>
            <option value="linear">From / to, even steps</option>
            <option value="factor2">From / to, factor of two</option>
            <option value="list">Typed list</option>
          </select>
        </label>
      )}
      {form.field && form.field !== 'data_hex' && form.mode !== 'list' && (
        <div className="sweep-range">
          {number('From', 'from')}
          {number('To', 'to')}
          {form.mode === 'linear' && number('Steps', 'steps')}
        </div>
      )}
      {form.field && (form.field === 'data_hex' || form.mode === 'list') && (
        <label className="field">
          <span>List, comma separated</span>
          <input className="mono" aria-label={`${name} list`} value={form.list}
            onChange={(e) => onChange({ ...form, list: e.target.value })} />
        </label>
      )}
    </fieldset>
  );
}

function Grid({ sweep, chosen, onChoose }: {
  sweep: SweepStatus; chosen: number | null; onChoose: (index: number) => void;
}) {
  const [x, y] = sweep.axes;
  return (
    <div className="sweep-grid-scroll">
      <table className="sweep-grid" aria-label="Sweep results">
        <thead>
          <tr>
            <th scope="col">
              {y ? `${fieldName(y.field, sweep.protocol)} ↓ ` : ''}{fieldName(x.field, sweep.protocol)} →
            </th>
            {x.values.map((value) => <th key={value} scope="col">{valueText(x.field, value)}</th>)}
          </tr>
        </thead>
        <tbody>
          {(y ? y.values : ['']).map((value, row) => (
            <tr key={value}>
              <th scope="row">{y ? valueText(y.field, value) : 'Result'}</th>
              {sweep.cells.slice(row * x.values.length, (row + 1) * x.values.length).map((cell) => (
                <td key={cell.index}>
                  <button type="button" className={`sweep-cell ${cell.status}`} aria-label={cellLabel(sweep, cell)}
                    aria-pressed={chosen === cell.index} title={rates(cell)} onClick={() => onChoose(cell.index)}>
                    {cellText(cell)}
                  </button>
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Requested and actual rates, for a tooltip and the details. */
function rates(cell: SweepCell): string {
  const hz = (v: number | null) => (v === null ? 'not possible' : Math.round(v).toLocaleString('en-US'));
  const receiver = cell.actual.rx_baud === null ? '' : `\nReceiver baud ${hz(cell.actual.rx_baud)}`;
  return `Rate: asked ${hz(cell.requested.baud)}, actual ${hz(cell.actual.baud)}\n`
    + `Capture: asked ${hz(cell.requested.capture_rate)} Hz, actual ${hz(cell.actual.capture_rate)} Hz${receiver}`;
}

export function SweepPanel({ cfg, expected, writeBlocked, problem }: {
  cfg: GeneratorConfig; expected: string; writeBlocked: boolean; problem: string | null;
}) {
  const { status, controlMode, toast, openSession, setPage, sweep, setSweep, sweepForms, setSweepForm } = useApp();
  const [chosen, setChosen] = useState<number | null>(null);
  const [allowed, setAllowed] = useState('');
  const [open, setOpen] = useState(false);
  const mock = status?.device_kind === 'mock';
  const running = sweep?.state === 'running' || sweep?.state === 'stopping';

  useEffect(() => {
    api.sweepStatus().then(setSweep).catch(() => {});
  }, []);
  useEffect(() => {
    if (!running) return;
    // The socket carries progress; this covers a dropped one.
    const timer = setInterval(() => api.sweepStatus().then(setSweep).catch(() => {}), POLL_MS);
    return () => clearInterval(timer);
  }, [running]);

  const fields = sweepFields(cfg.protocol, mock);
  const form = sweepForms[cfg.protocol] ?? defaultForm(cfg);
  const change = (part: Partial<SweepForm>) => setSweepForm(cfg.protocol, { ...form, ...part });
  const plan = planSweep(form);
  const patterns = plan.axes.find((a) => a.field === 'data_hex')?.values.join(',') ?? '';
  // A payload of the pattern axis is a Modbus write too, however often it is sent.
  const patternWrite = ['uart', 'rs485'].includes(cfg.protocol)
    && patterns.split(',').some((hex) => isModbusWrite(hexBytes(hex)));
  const payloadAxis = plan.axes.some((a) => a.field === 'data_len' || a.field === 'data_hex');
  const i2cSensor = cfg.protocol === 'i2c' && !mock && !expected;
  const blocker = (problem && 'Fix the SWD settings above first') || (plan.problem
    || (writeBlocked ? 'These bytes are a write: allow repeating it above first' : '')
    || (patternWrite && allowed !== patterns ? 'A pattern is a write: allow it below' : '')
    || (i2cSensor ? 'Hardware I2C reads the sensor: set Expected hex for compare (WHO_AM_I is 33)' : ''));

  const start = async () => {
    try {
      setSweep(await api.sweepStart({
        base: cfg, axes: plan.axes, repeats: form.repeats, keep: form.keep,
        capture_rate: form.rate ? Number(form.rate) : undefined,
        expected_hex: !payloadAxis && expected ? expected : undefined,
      }));
      setChosen(null);
    } catch (e: any) { toast('error', e.message); }
  };
  const stop = async () => {
    try { setSweep(await api.sweepStop()); } catch (e: any) { toast('error', e.message); }
  };
  const exportCsv = () => {
    const url = URL.createObjectURL(new Blob([sweepCsv(sweep!)], { type: 'text/csv' }));
    const link = document.createElement('a');
    link.href = url; link.download = `sweep-${sweep!.protocol}.csv`; link.click();
    URL.revokeObjectURL(url);
  };

  const shown = sweep && sweep.state !== 'idle' ? sweep : null;
  const cell = shown && chosen !== null ? shown.cells[chosen] : undefined;

  return (
    <details className="card sweep-panel" open={open || running}
      onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Timing margin sweep</summary>
      {!fields.length ? (
        <div className="hint">
          {cfg.protocol.toUpperCase()} has no decoder to judge it, so there is no pass/fail grid.
          Choose UART, RS-485, I2C, SPI or SWD.
        </div>
      ) : (
        <>
          <p className="hint">
            Sends every cell Repeats times, without retrying, and reports how many passed. It uses the settings
            above. A receiver error is judged on the same captures as its row.
          </p>
          <div className="sweep-axes">
            <AxisEditor name="X axis" form={form.x} fields={fields} protocol={cfg.protocol} none={false}
              onChange={(x) => change({ x })} onField={(field) => change({ x: axisFor(field, cfg) })} />
            <AxisEditor name="Y axis" form={form.y} fields={fields} protocol={cfg.protocol} none
              onChange={(y) => change({ y })} onField={(field) => change({ y: axisFor(field, cfg) })} />
            <fieldset className="sweep-axis">
              <legend>Run</legend>
              <label className="field">
                <span>Repeats per cell (1-20)</span>
                <input type="number" min={1} max={20} value={form.repeats}
                  onChange={(e) => change({ repeats: Number(e.target.value) })} />
              </label>
              <label className="field">
                <span>Capture rate (Hz)</span>
                <input value={form.rate} placeholder="automatic"
                  onChange={(e) => change({ rate: e.target.value })} />
              </label>
              <label className="field">
                <span>Keep captures</span>
                <select value={form.keep} onChange={(e) => change({ keep: e.target.value as SweepForm['keep'] })}>
                  <option value="failures">Failures only</option>
                  <option value="all">One per cell</option>
                  <option value="none">None</option>
                </select>
              </label>
            </fieldset>
          </div>
          {patternWrite && (
            <RepeatWriteChoice allowed={allowed === patterns} onChange={(yes) => setAllowed(yes ? patterns : '')} />
          )}
          {blocker
            ? <div className="finding warning">{blocker}</div>
            : <div className="hint">{plan.cells} cells, {plan.captures} captures</div>}
          <div className="button-row wrap">
            <button className="primary" disabled={!controlMode || running || Boolean(blocker)} onClick={start}>
              Start sweep
            </button>
            <button disabled={!controlMode || !running} onClick={stop}>Stop sweep</button>
          </div>
        </>
      )}
      {shown && (
        <>
          <div role="status" className="sweep-progress">
            <progress max={Math.max(1, shown.runs_total)} value={shown.runs_done} aria-label="Sweep progress" />
            <span>
              {shown.protocol.toUpperCase()} sweep {shown.state}{shown.reason && `: ${shown.reason}`}
              {' · '}{shown.runs_done}/{shown.runs_total} runs
            </span>
          </div>
          {summaryLines(shown).map((line) => <div key={line} className="sweep-summary">{line}</div>)}
          <Grid sweep={shown} chosen={chosen} onChoose={setChosen} />
          <div className="hint">
            Cells show passes/runs; n/a: the rates cannot be made; !: a capture failed. Select a cell for details.
          </div>
          {cell && (
            <div className="finding info" aria-label="Cell details">
              <strong>{cellLabel(shown, cell)}</strong>
              <div className="sweep-rates">{rates(cell)}</div>
              {cell.detail && <div>First failure: {cell.detail}</div>}
              {cell.session_id && (
                <button onClick={async () => {
                  await openSession(cell.session_id!);
                  setPage('capture');
                }}>Open capture</button>
              )}
            </div>
          )}
          <button onClick={exportCsv}>Export CSV</button>
        </>
      )}
    </details>
  );
}
