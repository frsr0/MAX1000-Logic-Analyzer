import { useState } from 'react';
import { api } from '../api/client';
import type { Gp8600Mode, Gp8600Request, Gp8600Result } from '../api/types';
import { useMilAppBadge } from '../mil/useMilAppBadge';
import { useApp } from '../state/appStore';
import { MilGp8600Pattern } from './MilGp8600Pattern';
import { MilGp8600Scope } from './MilGp8600Scope';
import { PIN_OPTIONS } from './milPins';

const ADC_OPTIONS = [
  { channel: 1 as const, label: 'AIN3 (J1/5)' },
  { channel: 2 as const, label: 'AIN1 (J1/3)' },
  { channel: 3 as const, label: 'AIN4 (J1/6)' },
  { channel: 4 as const, label: 'AIN6 (J1/8)' },
];

const MODES: { id: Gp8600Mode; label: string; full: number; unit: 'V' | 'mA' }[] = [
  { id: '5v', label: '0–5 V', full: 5, unit: 'V' },
  { id: '6v', label: '0–6 V', full: 6, unit: 'V' },
  { id: '10v', label: '0–10 V', full: 10, unit: 'V' },
  { id: '12v', label: '0–12 V', full: 12, unit: 'V' },
  { id: '20ma', label: '0–20 mA (and 4–20 mA)', full: 20, unit: 'mA' },
];

function pinLabel(pin: number): string {
  return PIN_OPTIONS.find((option) => option.pin === pin)!.label;
}

export function MilGp8600Card() {
  const { controlMode, toast } = useApp();
  const [address, setAddress] = useState(0x58);
  const [sdaPin, setSdaPin] = useState(15);
  const [sclPin, setSclPin] = useState(16);
  const [adcChannel, setAdcChannel] = useState<1 | 2 | 3 | 4>(1);
  const [mode, setMode] = useState<Gp8600Mode>('6v');
  const [value, setValue] = useState(1);
  const [shunt, setShunt] = useState(false);
  const [readBack, setReadBack] = useState(true);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Gp8600Result | null>(null);
  // "Output off" also stops a looping pattern, so its panel has to look again.
  const [runs, setRuns] = useState(0);
  const [looping, setLooping] = useState(false);
  const [scoping, setScoping] = useState(false);
  // Both keep working while the app is closed; a loop also reserves the board,
  // so it wins when both are on.
  useMilAppBadge('gp8600', looping ? 'looping' : scoping ? 'scoping' : null);

  const { full, unit } = MODES.find((entry) => entry.id === mode)!;
  const analog = ADC_OPTIONS.find((option) => option.channel === adcChannel)!.label;
  const routeValid = sdaPin !== sclPin;
  const shuntValid = shunt === (unit === 'mA');
  const valueValid = value >= 0 && value <= full;
  const ready = !busy && controlMode && routeValid;

  const run = async (action: Gp8600Request['action']) => {
    setBusy(true);
    setResult(null);
    // probe and off ignore the range and value; send ones that always pass.
    const drives = action === 'set' || action === 'sweep';
    try {
      const next = await api.milGp8600Run({
        action, address, sda_pin: sdaPin, scl_pin: sclPin, adc_channel: adcChannel, mode,
        value: drives && valueValid ? value : 0, shunt_fitted: shunt, read_back: readBack,
      });
      setResult(next);
      toast(next.passed ? 'success' : 'warning',
        `${next.mock ? 'Mock' : 'GP8600'} ${action} ${next.passed ? 'done' : 'failed'}`);
    } catch (error: any) {
      toast('error', error.message);
    } finally {
      setRuns((count) => count + 1);
      setBusy(false);
    }
  };

  const select = (label: string, current: number, set: (next: number) => void,
    options: { value: number; label: string }[]) => (
    <label className="field"><span>{label}</span>
      <select value={current} onChange={(event) => set(Number(event.target.value))}>
        {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
      </select>
    </label>
  );
  const pins = PIN_OPTIONS.map((option) => ({ value: option.pin, label: option.label }));

  return (
    <section className="card" aria-labelledby="gp8600-title">
      <h3 id="gp8600-title">GP8600 voltage and current DAC</h3>
      <p className="hint">
        Power the module from 3.3 V with common GND, SDA on {pinLabel(sdaPin)}, SCL on {pinLabel(sclPin)},
        and all three address switches at 0. The I²C lines need pull-ups to 3.3 V, never higher.
      </p>
      <p className="hint">
        <strong>Never wire OUT straight to an analog input: it reaches 12 V.</strong> Connect OUT through
        6.8 kΩ to {analog}, and {analog} through 2.32 kΩ (two 3 kΩ in parallel, then 820 Ω) to GND.
        For current mode, also fit 150 Ω from OUT to GND.
      </p>
      <div className="mil-layout">
        {select('I²C address', address, setAddress,
          Array.from({ length: 8 }, (_, i) => ({ value: 0x58 + i, label: `0x${(0x58 + i).toString(16)}` })))}
        {select('SDA pin', sdaPin, setSdaPin, pins)}
        {select('SCL pin', sclPin, setSclPin, pins)}
        {select('Divider analog input', adcChannel, (next) => setAdcChannel(next as 1 | 2 | 3 | 4),
          ADC_OPTIONS.map((option) => ({ value: option.channel, label: option.label })))}
        <label className="field"><span>Output range</span>
          <select value={mode} onChange={(event) => setMode(event.target.value as Gp8600Mode)}>
            {MODES.map((entry) => <option key={entry.id} value={entry.id}>{entry.label}</option>)}
          </select>
        </label>
        <label className="field"><span>Output ({unit}, 0–{full})</span>
          <input type="number" min={0} max={full} step={0.1} value={value}
            onChange={(event) => setValue(Number(event.target.value))} />
        </label>
      </div>
      <label className="field checkbox">
        <input type="checkbox" checked={shunt} onChange={(event) => setShunt(event.target.checked)} />
        <span>150 Ω shunt is fitted across OUT and GND</span>
      </label>
      <label className="field checkbox">
        <input type="checkbox" checked={readBack} onChange={(event) => setReadBack(event.target.checked)} />
        <span>Set output also reads {analog} (turn off to measure with a multimeter)</span>
      </label>
      {!routeValid && <div className="finding warning">SDA and SCL must use different pins.</div>}
      {!shuntValid && <div className="finding warning">
        {unit === 'mA'
          ? 'Current mode needs the 150 Ω shunt. Fit it, then tick the box.'
          : 'Remove the 150 Ω shunt before using a voltage range: at 12 V it draws 80 mA.'}
      </div>}
      <div className="button-row wrap">
        <button disabled={!ready} onClick={() => run('probe')}>Check module</button>
        <button className="primary" disabled={!ready || !shuntValid || !valueValid}
          onClick={() => run('set')}>Set output</button>
        <button disabled={!ready || !shuntValid} onClick={() => run('sweep')}>Sweep and check</button>
        <button disabled={!ready} onClick={() => run('off')}>Output off</button>
      </div>
      {result && (
        <div className={`finding ${result.passed ? 'info' : 'warning'}`} role="status">
          <strong>{result.mock ? 'SIMULATED' : 'HARDWARE'} {result.passed ? 'OK' : 'FAIL'}</strong>
          {' · '}0x{result.address.toString(16)}
          {result.action === 'probe' && ' · module answered'}
          {result.output_on === true && ' · output is ON'}
          {result.output_on === false && ' · output is at zero'}
          {result.steps.length > 0 && (
            <div className="table-scroll">
              <table className="data-table">
                <thead><tr><th>Set</th><th>Expected at input</th><th>Measured</th><th>Output reads</th><th>Result</th></tr></thead>
                <tbody>{result.steps.map((step) => (
                  <tr key={step.code}>
                    <td>{step.value} {result.unit}</td>
                    <td>{step.expected_ain_v.toFixed(3)} V</td>
                    <td>{step.measured_ain_v === null ? 'not read' : `${step.measured_ain_v.toFixed(3)} V`}</td>
                    <td>{step.measured_value === null ? '—' : `${step.measured_value.toFixed(2)} ${result.unit}`}</td>
                    <td>{step.passed === null ? '—' : step.passed ? 'PASS' : 'FAIL'}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          )}
        </div>
      )}
      <MilGp8600Scope
        route={{ address, sda_pin: sdaPin, scl_pin: sclPin, adc_channel: adcChannel, mode, shunt_fitted: shunt }}
        analog={analog} full={full} unit={unit} ready={controlMode && routeValid}
        onLive={setScoping} />
      <MilGp8600Pattern
        onLooping={setMode}
        onRunning={setLooping}
        route={{ address, sda_pin: sdaPin, scl_pin: sclPin, adc_channel: adcChannel, mode, shunt_fitted: shunt }}
        full={full} unit={unit} ready={ready} refresh={runs} />
      <small className="hint">
        A sweep stops at the first wrong reading and ends at zero. Nothing is saved on the module.
      </small>
    </section>
  );
}
