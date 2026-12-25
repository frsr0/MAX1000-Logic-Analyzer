import { Fragment, useState } from 'react';
import { api } from '../api/client';
import type { AccelFifo, AccelRegister, AccelRegisterSnapshot } from '../api/types';
import { useApp } from '../state/appStore';

const hexByte = (value: number) => `0x${value.toString(16).padStart(2, '0').toUpperCase()}`;

/** One byte typed in hex, with or without 0x; null when it is not one. */
function parseByte(text: string): number | null {
  return /^(0x)?[0-9a-f]{1,2}$/i.test(text.trim()) ? parseInt(text.trim().replace(/^0x/i, ''), 16) : null;
}

/** Folded register and FIFO browser for the LIS3DH. Nothing is read until
 * asked for, and writes are off each time the page loads. */
export function AccelerometerRegisters({ running }: { running: boolean }) {
  const { controlMode } = useApp();
  const [snapshot, setSnapshot] = useState<AccelRegisterSnapshot | null>(null);
  const [changed, setChanged] = useState<number[]>([]);
  const [open, setOpen] = useState<number | null>(null);
  const [allow, setAllow] = useState(false);
  const [edit, setEdit] = useState('');
  const [fifo, setFifo] = useState<AccelFifo | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  // The last value seen of each register, to mark what a new read changed.
  const [seen] = useState(() => new Map<number, number>());

  const blocked = busy || running;

  const note = (registers: AccelRegister[]) => {
    const differs: number[] = [];
    for (const { address, value } of registers) {
      if (value === null) continue;
      if (seen.has(address) && seen.get(address) !== value) differs.push(address);
      seen.set(address, value);
    }
    setChanged(differs);
  };

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await action();
    } catch (failure: any) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  };

  const load = async () => {
    const next = await api.milAccelRegisters();
    note(next.registers);
    setSnapshot(next);
  };

  const merge = (register: AccelRegister) => {
    note([register]);
    setSnapshot((previous) => previous && {
      ...previous,
      registers: previous.registers.map((item) => (item.address === register.address ? register : item)),
    });
  };

  const readOne = (register: AccelRegister) => run(async () => {
    merge((await api.milAccelRegister(register.address)).register);
  });

  const write = (register: AccelRegister, value: number) => run(async () => {
    try {
      merge((await api.milAccelRegisterWrite(register.address, value, allow)).register);
    } catch (failure) {
      setSnapshot(null);      // what the sensor holds now is not known
      throw failure;
    }
    setMessage(`${register.name} written and read back.`);
  });

  const restore = () => run(async () => {
    const result = await api.milAccelRestore(allow);
    await load();
    setMessage(`The app's settings are back: ${result.restored} registers written and checked.`);
  });

  const toggle = (register: AccelRegister) => {
    setOpen(open === register.address ? null : register.address);
    setEdit(register.value === null ? '' : hexByte(register.value));
  };

  const value = parseByte(edit);

  return (
    <details className="rs485-fold accel-registers"
      onToggle={(event) => { if (event.currentTarget.open && !snapshot && !blocked) void run(load); }}>
      <summary>Registers and FIFO</summary>
      {running && <div className="hint">Stop tracking to use the registers: tracking owns the sensor bus and relies on its own settings.</div>}
      <div className="button-row wrap">
        <button disabled={blocked} onClick={() => void run(load)}>{busy ? 'Working…' : 'Refresh registers'}</button>
        <button disabled={blocked || !controlMode}
          onClick={() => void run(async () => setFifo(await api.milAccelFifoRead()))}>Read FIFO</button>
        <label className="field checkbox"><input type="checkbox" checked={allow} disabled={!controlMode}
          onChange={(event) => setAllow(event.target.checked)} /><span>Allow writes</span></label>
        <button disabled={blocked || !controlMode || !allow} onClick={() => void restore()}>Restore the app's settings</button>
      </div>
      <div className="hint">A tracking start also writes every setting again. Changed values are highlighted.</div>
      {error && <div className="finding warning" role="alert">{error}</div>}
      {message && <div className="finding info" role="status">{message}</div>}

      {fifo && (
        <div>
          <div className="hint">
            FIFO {fifo.fifo_on ? fifo.mode : 'off'} · {fifo.level} unread{fifo.overrun ? ' (overrun)' : ''}
            {' · '}±{fifo.full_scale_g} g · {fifo.operating_mode.replace('_', ' ')} mode · read {fifo.samples.length}
          </div>
          {fifo.warnings.map((line) => <div key={line} className="finding warning">{line}</div>)}
          {fifo.samples.length > 0 && (
            <div className="table-scroll">
              <table className="data-table">
                <thead><tr><th>#</th><th>X (g)</th><th>Y (g)</th><th>Z (g)</th></tr></thead>
                <tbody>{fifo.samples.map((sample, index) => (
                  <tr key={index}>
                    <td>{index + 1}</td><td>{sample.x_g.toFixed(3)}</td>
                    <td>{sample.y_g.toFixed(3)}</td><td>{sample.z_g.toFixed(3)}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {snapshot && (
        <div className="table-scroll">
          <table className="data-table">
            <thead><tr><th>Name</th><th>Addr</th><th>Hex</th><th>Meaning</th></tr></thead>
            <tbody>{snapshot.registers.map((register) => (
              <Fragment key={register.address}>
                <tr className={changed.includes(register.address) ? 'changed' : undefined}>
                  <td><button type="button" className="register-name" aria-expanded={open === register.address}
                    onClick={() => toggle(register)}>
                    {/* a narrow screen may break the name after an underscore */}
                    {register.name.split('_').map((part, index) => (
                      <Fragment key={index}>{index > 0 && <>_<wbr /></>}{part}</Fragment>
                    ))}
                  </button></td>
                  <td>{hexByte(register.address)}</td>
                  <td>{register.hex ?? 'not read'}</td>
                  <td>{register.skipped ?? register.summary}</td>
                </tr>
                {open === register.address && (
                  <tr>
                    <td colSpan={4}>
                      <div>{register.description} · {register.access === 'rw' ? 'read/write' : 'read only'}
                        {register.binary && ` · ${register.binary}`}</div>
                      {register.side_effect && <div className="hint">{register.side_effect}</div>}
                      {register.fields.map((field) => (
                        <div key={field.bits}>bit {field.bits}: {field.label} = {field.meaning}</div>
                      ))}
                      <div className="button-row wrap register-edit">
                        <button disabled={blocked || (register.side_effect !== null && !controlMode)}
                          onClick={() => void readOne(register)}>Read</button>
                        {register.access === 'rw' && (
                          <>
                            <label className="field"><span>New value (hex)</span>
                              <input value={edit} onChange={(event) => setEdit(event.target.value)} /></label>
                            <button disabled={blocked || !controlMode || !allow || value === null}
                              onClick={() => void write(register, value!)}>Write</button>
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}</tbody>
          </table>
        </div>
      )}
    </details>
  );
}
