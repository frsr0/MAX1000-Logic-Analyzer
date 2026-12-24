import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import type { ModbusBuild, ModbusPath, ModbusReply, ModbusRequest, ModbusTransaction, Rs485Format } from '../api/types';
import { DEFAULT_FIELDS, FUNCTIONS, requestFrom } from './modbus';
import type { ModbusFields } from './modbus';
import { uartFormat } from './rs485Scope';

const PREVIEW_PAUSE_MS = 200;

/** Asked before a write already in a send box may go out more than once. */
export function RepeatWriteChoice({ allowed, onChange, what = 'These bytes are a Modbus write, which changes the device.' }: {
  allowed: boolean; onChange: (allowed: boolean) => void; what?: string;
}) {
  return (
    <div className="finding warning">
      {what} Anything that sends them more than once is off unless you allow it.
      <label className="field checkbox">
        <input type="checkbox" checked={allowed} onChange={(event) => onChange(event.target.checked)} />
        <span>Allow this write to be sent more than once</span>
      </label>
    </div>
  );
}

function Reply({ reply }: { reply: ModbusReply }) {
  return (
    <div role="status">
      <div className={`finding ${reply.ok ? 'info' : 'warning'}`}>
        {reply.simulated && <strong>SIMULATED · </strong>}{reply.message}.
        {reply.reply_hex && <div className="modbus-bytes">Received: <code>{reply.reply_hex}</code></div>}
      </div>
      {reply.values && (
        <div className="modbus-values">
          <table aria-label="Modbus values">
            <thead><tr><th>Address</th><th>Value</th><th>Hex</th></tr></thead>
            <tbody>
              {reply.values.map((row) => (
                <tr key={row.address}>
                  <td>{row.address}</td><td>{row.value}</td>
                  <td><code>0x{row.value.toString(16).toUpperCase().padStart(4, '0')}</code></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/**
 * A Modbus RTU request from boxes. The frame is built by the backend and shown
 * before anything uses it: it can fill a send box, or with *onSend* be sent once.
 */
export function ModbusRequestForm({ path, format, onFill, onSend, disabled = false }: {
  path: ModbusPath;
  format: Rs485Format;
  onFill: (frameHex: string) => void;
  onSend?: (request: ModbusRequest) => Promise<ModbusTransaction>;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [fields, setFields] = useState<ModbusFields>(DEFAULT_FIELDS);
  const [built, setBuilt] = useState<{ key: string; frame?: ModbusBuild; error?: string } | null>(null);
  const [outcome, setOutcome] = useState<{ key: string; reply?: ModbusReply; error?: string } | null>(null);
  const [sending, setSending] = useState(false);
  const sendingNow = useRef(false);
  const request = requestFrom(fields);
  const key = JSON.stringify({ request, path, format: uartFormat(format) });
  const set = (patch: Partial<ModbusFields>) => setFields((old) => ({ ...old, ...patch }));

  useEffect(() => {
    if (!open || typeof request === 'string') return undefined;
    let alive = true;
    const wait = window.setTimeout(() => {
      api.milModbusBuild(JSON.parse(key))
        .then((frame) => { if (alive) setBuilt({ key, frame }); })
        .catch((error: any) => { if (alive) setBuilt({ key, error: error.message.replace(/^request: /, '') }); });
    }, PREVIEW_PAUSE_MS);
    return () => {
      alive = false;
      window.clearTimeout(wait);
    };
    // "key" holds everything the preview depends on.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, key]);

  const current = built?.key === key ? built : null;
  const frame = current?.frame;
  const problem = typeof request === 'string' ? request : current?.error;
  const writes = fields.function > 4;

  const send = async () => {
    if (sendingNow.current) return;   // a double click must not send a write twice
    sendingNow.current = true;
    setSending(true);
    setOutcome(null);
    try {
      const { reply } = await onSend!(request as ModbusRequest);
      setOutcome({ key, reply });
    } catch (error: any) {
      setOutcome({ key, error: error.message });
    } finally {
      sendingNow.current = false;
      setSending(false);
    }
  };

  const box = (label: string, name: 'unit' | 'address' | 'quantity' | 'register' | 'values') => (
    <label className="field"><span>{label}</span>
      <input value={fields[name]} spellCheck={false} onChange={(event) => set({ [name]: event.target.value })} />
    </label>
  );

  return (
    <details className="rs485-fold modbus-form" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Modbus request <span className="hint">build a frame from fields</span></summary>
      {open && (
        <>
          <p className="hint">
            Addresses are the protocol's zero-based ones: holding register 40001 is address 0. Numbers are decimal
            or 0x hex. Modbus RTU needs 8 data bits.
            {path === 'generator' && ' The generator sends 8N1 and only sends: the reply is read only in the RS-485 app.'}
          </p>
          <div className="mil-layout">
            {box('Unit id', 'unit')}
            <label className="field"><span>Function</span>
              <select value={fields.function} onChange={(event) => set({ function: Number(event.target.value) })}>
                {FUNCTIONS.map((item) => <option key={item.code} value={item.code}>{item.label}</option>)}
              </select>
            </label>
            {box('Start address', 'address')}
            {fields.function <= 4 && box('How many', 'quantity')}
            {fields.function === 5 && (
              <label className="field"><span>Coil</span>
                <select value={fields.coil} onChange={(event) => set({ coil: Number(event.target.value) })}>
                  <option value={1}>On</option><option value={0}>Off</option>
                </select>
              </label>
            )}
            {fields.function === 6 && box('Register value', 'register')}
            {fields.function === 15 && box('Coil values (0 or 1)', 'values')}
            {fields.function === 16 && box('Register values', 'values')}
          </div>
          {writes && (
            <div className="finding warning">
              This changes the device. It is sent once for each press of a send button and never repeated by itself.
            </div>
          )}
          {problem && <div className="finding warning">{problem}</div>}
          {frame && (
            <>
              <p className="modbus-bytes">
                Frame ({frame.length} bytes, CRC last): <code>{frame.frame_hex}</code>
              </p>
              <ul className="hint">
                {frame.breakdown.map((row) => (
                  <li key={row.name}>{row.name}: <code>{row.hex}</code> {row.text}</li>
                ))}
              </ul>
              {frame.broadcast && <p className="hint">A broadcast: no unit replies to it.</p>}
            </>
          )}
          <div className="button-row wrap">
            <button type="button" disabled={!frame} onClick={() => onFill(frame!.frame_hex)}>Fill send box</button>
            {onSend && (
              <button type="button" className="primary" disabled={!frame || disabled || sending}
                onClick={() => void send()}>
                {writes ? 'Write once and wait for reply' : 'Send and wait for reply'}
              </button>
            )}
          </div>
          {outcome?.key === key && outcome.error && <div className="finding warning">{outcome.error}</div>}
          {outcome?.key === key && outcome.reply && <Reply reply={outcome.reply} />}
        </>
      )}
    </details>
  );
}
