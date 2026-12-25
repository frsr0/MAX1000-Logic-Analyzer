import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { Mcp4725Eeprom, Mcp4725PowerDown, Mcp4725Value } from '../api/types';
import { TypedConfirmDialog } from './TypedConfirmDialog';

const POWER_DOWN: { value: Mcp4725PowerDown; label: string }[] = [
  { value: 'normal', label: 'Normal (output on)' },
  { value: '1k', label: 'Off, 1 kΩ to ground' },
  { value: '100k', label: 'Off, 100 kΩ to ground' },
  { value: '500k', label: 'Off, 500 kΩ to ground' },
];

const describe = ({ code, power_down, voltage_v }: Mcp4725Value) =>
  power_down === 'normal'
    ? `code ${code}, ${voltage_v.toFixed(3)} V`
    : `code ${code}, output off with ${power_down.replace('k', ' kΩ')} to ground`;

interface Props { address: number; sdaPin: number; sclPin: number; disabled: boolean }

/** The DAC's power-up value. Writing it is one request per typed confirmation. */
export function Mcp4725EepromPanel({ address, sdaPin, sclPin, disabled }: Props) {
  const [code, setCode] = useState(2048);
  const [powerDown, setPowerDown] = useState<Mcp4725PowerDown>('normal');
  const [stored, setStored] = useState<Mcp4725Eeprom | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const route = { address, sda_pin: sdaPin, scl_pin: sclPin };
  const codeValid = Number.isInteger(code) && code >= 0 && code <= 4095;

  // What was read belongs to the device it was read from.
  useEffect(() => { setStored(null); setSaved(false); setError(null); }, [address, sdaPin, sclPin]);

  const run = async (action: () => Promise<Mcp4725Eeprom>, wrote: boolean) => {
    setBusy(true);
    setStored(null);
    setSaved(false);
    setError(null);
    try {
      setStored(await action());
      setSaved(wrote);
    } catch (failure: any) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  };

  const save = () => {
    setConfirming(false);
    void run(() => api.milMcp4725EepromWrite({ ...route, code, power_down: powerDown, confirm: true }), true);
  };

  const wanted: Mcp4725Value = { code, power_down: powerDown, voltage_v: 3.3 * code / 4096 };

  return (
    <div>
      <h4>Power-up value (EEPROM)</h4>
      <p className="hint">The DAC loads this value into its output every time it is powered up.</p>
      <div className="mil-layout">
        <label className="field"><span>Power-up code (0–4095)</span>
          <input type="number" min={0} max={4095} step={1} value={code}
            onChange={(event) => setCode(Number(event.target.value))} />
        </label>
        <label className="field"><span>Power-up output</span>
          <select value={powerDown} onChange={(event) => setPowerDown(event.target.value as Mcp4725PowerDown)}>
            {POWER_DOWN.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
          </select>
        </label>
      </div>
      <div className="button-row wrap">
        <button disabled={disabled || busy}
          onClick={() => void run(() => api.milMcp4725EepromRead(route), false)}>Read stored value</button>
        <button disabled={disabled || busy || !codeValid} onClick={() => setConfirming(true)}>
          {busy ? 'Working…' : 'Save to EEPROM…'}
        </button>
      </div>
      {error && <div className="finding warning" role="alert">{error}</div>}
      {stored && (
        <div className="finding info" role="status">
          <strong>{stored.mock ? 'SIMULATED ' : ''}{saved ? 'Saved' : 'Stored'}</strong>
          {` · at power-up: ${describe(stored.eeprom)} (3.3 V supply) · now: ${describe(stored.dac)}`}
          {!stored.ready && ' · still writing'}
        </div>
      )}
      {confirming && (
        <TypedConfirmDialog
          title="Save the power-up value?"
          details={[
            `Stores ${describe(wanted)} in the EEPROM of the DAC at 0x${address.toString(16)}, and sets the output to it now.`,
            'The output will show this at every power-up from now on, until another value is saved.',
            'The EEPROM wears out: the datasheet rates it for 1 million writes at 25 °C.',
          ]}
          note="The value stored before is overwritten."
          phrase="store"
          confirmLabel="Save to EEPROM"
          onConfirm={save}
          onCancel={() => setConfirming(false)}
        />
      )}
    </div>
  );
}
