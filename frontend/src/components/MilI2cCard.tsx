import { useState } from 'react';
import { api } from '../api/client';
import type { I2cClearResult, I2cScanResult, I2cTransferResult } from '../api/types';
import { useApp } from '../state/appStore';
import { PIN_OPTIONS } from './milPins';

const SPEEDS = [10_000, 50_000, 100_000, 200_000, 400_000];
// Data bytes one message holds, by register size (0: no register).
const MAX_READ = [27, 25, 24];
const MAX_WRITE = [27, 26, 25];
const GRID = Array.from({ length: 112 }, (_, i) => 0x08 + i);

const hex = (value: number) => value.toString(16).toUpperCase().padStart(2, '0');
const hexBytes = (values: number[]) => values.map(hex).join(' ');

/** A hex number of at most *digits* digits, with or without 0x; else null. */
function parseHex(text: string, digits: number): number | null {
  const match = /^\s*(?:0x)?([0-9a-f]+)\s*$/i.exec(text);
  return match && match[1].length <= digits ? parseInt(match[1], 16) : null;
}

/** "0A FF" or "0aff" as bytes; null when it is not whole hex bytes. */
function parseData(text: string): number[] | null {
  const digits = text.replace(/\s+/g, '');
  if (!/^(?:[0-9a-f]{2})+$/i.test(digits)) return null;
  return digits.match(/../g)!.map((pair) => parseInt(pair, 16));
}

type Outcome =
  | { kind: 'read' | 'write'; reply: I2cTransferResult }
  | { kind: 'clear'; reply: I2cClearResult }
  | { kind: 'error'; message: string };

export function MilI2cCard() {
  const { controlMode, toast } = useApp();
  const [sdaPin, setSdaPin] = useState(15);
  const [sclPin, setSclPin] = useState(16);
  const [speed, setSpeed] = useState(100_000);
  const [addressText, setAddressText] = useState('50');
  const [registerText, setRegisterText] = useState('00');
  const [registerSize, setRegisterSize] = useState<1 | 2>(1);
  const [allowReserved, setAllowReserved] = useState(false);
  const [length, setLength] = useState(16);
  const [dataText, setDataText] = useState('');
  const [busy, setBusy] = useState(false);
  const [scan, setScan] = useState<I2cScanResult | null>(null);
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  const route = { sda_pin: sdaPin, scl_pin: sclPin, speed_hz: speed };
  const routeValid = sdaPin !== sclPin;
  const ready = !busy && controlMode && routeValid;

  const address = parseHex(addressText, 2);
  const addressValid = address !== null && address <= 0x7f;
  const reserved = addressValid && (address < 0x08 || address > 0x77);
  const hasRegister = registerText.trim() !== '';
  const register = hasRegister ? parseHex(registerText, registerSize * 2) : null;
  const registerValid = !hasRegister || register !== null;
  const registerCount = hasRegister ? registerSize : 0;
  const targetValid = addressValid && registerValid && (!reserved || allowReserved);
  const maxRead = MAX_READ[registerCount];
  const lengthValid = Number.isInteger(length) && length >= 1 && length <= maxRead;
  const data = parseData(dataText);
  const maxWrite = MAX_WRITE[registerCount];
  const dataValid = data !== null && data.length <= maxWrite;

  const target = {
    ...route, address: address ?? 0, register_address: register,
    register_bytes: registerSize, allow_reserved: allowReserved,
  };

  const attempt = async (action: () => Promise<void>) => {
    setBusy(true);
    setOutcome(null);
    try {
      await action();
    } catch (error: any) {
      setOutcome({ kind: 'error', message: error.message });
      toast('error', error.message);
    } finally {
      setBusy(false);
    }
  };

  const runScan = () => attempt(async () => {
    setScan(null);
    setScan(await api.milI2cScan(route));
  });
  const runClear = () => attempt(async () => {
    setOutcome({ kind: 'clear', reply: await api.milI2cClear(route) });
  });
  const runRead = () => attempt(async () => {
    setOutcome({ kind: 'read', reply: await api.milI2cRead({ ...target, length }) });
  });
  const runWrite = () => attempt(async () => {
    setOutcome({
      kind: 'write',
      reply: await api.milI2cWrite({ ...target, data_hex: data!.map(hex).join('') }),
    });
  });

  const select = (label: string, current: number, set: (next: number) => void,
    options: { value: number; label: string }[]) => (
    <label className="field"><span>{label}</span>
      <select value={current} onChange={(event) => set(Number(event.target.value))}>
        {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
      </select>
    </label>
  );
  const pins = PIN_OPTIONS.map((option) => ({ value: option.pin, label: option.label }));
  const source = (mock: boolean) => (mock ? 'SIMULATED' : 'HARDWARE');

  // The bytes exactly as they go on the wire.
  const preview = targetValid && dataValid
    ? [
      `${hex(address * 2)} (address 0x${hex(address)}, write)`,
      ...(register === null ? [] : [`${hexBytes(registerSize === 2
        ? [register >> 8, register & 0xff] : [register])} (register)`]),
      `${hexBytes(data)} (data)`,
    ].join(', then ')
    : null;

  const readRows = (reply: I2cTransferResult) => {
    const bytes = parseData(reply.data_hex!)!;
    const start = reply.register_address ?? 0;
    return Array.from({ length: Math.ceil(bytes.length / 8) }, (_, row) => {
      const part = bytes.slice(row * 8, row * 8 + 8);
      return (
        <tr key={row}>
          <td>{hex(start + row * 8)}</td>
          <td><code>{hexBytes(part)}</code></td>
          <td><code>{part.map((b) => (b >= 32 && b < 127 ? String.fromCharCode(b) : '.')).join('')}</code></td>
        </tr>
      );
    });
  };

  return (
    <section className="card" aria-labelledby="i2c-title">
      <h3 id="i2c-title">I2C bus tool</h3>
      <p className="hint">
        SDA and SCL need pull-up resistors to 3.3 V, never higher. Share a ground with the device.
      </p>
      <div className="mil-layout">
        {select('SDA pin', sdaPin, setSdaPin, pins)}
        {select('SCL pin', sclPin, setSclPin, pins)}
        {select('Clock speed', speed, setSpeed,
          SPEEDS.map((value) => ({ value, label: `${value / 1000} kHz` })))}
      </div>
      {!routeValid && <div className="finding warning">SDA and SCL must use different pins.</div>}
      <div className="button-row wrap">
        <button className="primary" disabled={!ready} onClick={runScan}>Scan bus</button>
        <button disabled={!ready} onClick={runClear}>Bus clear</button>
      </div>
      <p className="hint">
        A scan only sends addresses. Bus clear sends nine clock pulses to free a device that holds SDA low.
      </p>

      {scan && (
        <>
          <div className="finding info" role="status">
            <strong>{source(scan.mock)}</strong>
            {' · '}{scan.found.length === 0 ? 'No device answered'
              : `${scan.found.length} found: ${scan.found.map((a) => `0x${hex(a)}`).join(', ')}`}
            {' · '}SDA {scan.sda}, SCL {scan.scl}
          </div>
          <div className="i2c-grid" aria-label="Scanned addresses">
            {GRID.map((cell) => (scan.found.includes(cell)
              ? (
                <button key={cell} className="i2c-cell primary" aria-label={`Select address 0x${hex(cell)}`}
                  aria-pressed={address === cell} onClick={() => setAddressText(hex(cell))}>{hex(cell)}</button>
              )
              : <span key={cell} className="i2c-cell">{hex(cell)}</span>))}
          </div>
        </>
      )}

      <h4>Read and write</h4>
      <div className="mil-layout">
        <label className="field"><span>Address (hex)</span>
          <input type="text" value={addressText} onChange={(event) => setAddressText(event.target.value)} />
        </label>
        <label className="field"><span>Register (hex, empty for none)</span>
          <input type="text" value={registerText} onChange={(event) => setRegisterText(event.target.value)} />
        </label>
        {select('Register size', registerSize, (next) => setRegisterSize(next as 1 | 2),
          [{ value: 1, label: '1 byte' }, { value: 2, label: '2 bytes' }])}
      </div>
      {reserved && (
        <label className="field checkbox">
          <input type="checkbox" checked={allowReserved}
            onChange={(event) => setAllowReserved(event.target.checked)} />
          <span>This address is reserved by I2C. Use it anyway.</span>
        </label>
      )}
      {!addressValid && <div className="finding warning">The address is a hex number from 00 to 7F.</div>}
      {!registerValid && <div className="finding warning">
        The register is a hex number of at most {registerSize * 2} digits.
      </div>}

      <div className="mil-layout">
        <label className="field"><span>Bytes to read (1–{maxRead})</span>
          <input type="number" min={1} max={maxRead} value={length}
            onChange={(event) => setLength(Number(event.target.value))} />
        </label>
      </div>
      <div className="button-row wrap">
        <button disabled={!ready || !targetValid || !lengthValid} onClick={runRead}>Read</button>
      </div>

      <div className="mil-layout">
        <label className="field"><span>Data to write (hex, up to {maxWrite} bytes)</span>
          <input type="text" value={dataText} placeholder="0A FF"
            onChange={(event) => setDataText(event.target.value)} />
        </label>
      </div>
      {dataText.trim() !== '' && !dataValid && <div className="finding warning">
        Give 1 to {maxWrite} bytes as pairs of hex digits.
      </div>}
      <p className="hint i2c-preview">
        {preview ? <>Write sends: <code>{preview}</code>. This can change the device.</>
          : 'Enter data to see exactly what a write sends.'}
      </p>
      <div className="button-row wrap">
        <button className="danger" disabled={!ready || !targetValid || !dataValid}
          onClick={runWrite}>Write</button>
      </div>

      {busy && <p className="hint" role="status">Working…</p>}
      {outcome?.kind === 'error' && <div className="finding error" role="alert">{outcome.message}</div>}
      {outcome?.kind === 'clear' && (
        <div className={`finding ${outcome.reply.ok ? 'info' : 'warning'}`} role="status">
          <strong>{source(outcome.reply.mock)}</strong>
          {' · '}{outcome.reply.ok ? 'Both lines are free.'
            : `${[!outcome.reply.sda_high && 'SDA', !outcome.reply.scl_high && 'SCL']
              .filter(Boolean).join(' and ')} still low: check the wiring and pull-ups.`}
        </div>
      )}
      {(outcome?.kind === 'read' || outcome?.kind === 'write') && (
        <div className={`finding ${outcome.reply.ok ? 'info' : 'warning'}`} role="status">
          <strong>{source(outcome.reply.mock)}</strong>
          {' · '}0x{hex(outcome.reply.address)}
          {' · '}{outcome.reply.error ?? (outcome.kind === 'write'
            ? `${outcome.reply.data_hex!.length / 2} bytes written, all acknowledged.`
            : `${outcome.reply.data_hex!.length / 2} bytes read.`)}
          {outcome.kind === 'read' && outcome.reply.ok && (
            <div className="table-scroll">
              <table className="data-table">
                <thead><tr><th>Offset</th><th>Hex</th><th>ASCII</th></tr></thead>
                <tbody>{readRows(outcome.reply)}</tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
