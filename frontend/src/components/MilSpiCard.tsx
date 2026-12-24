import { useState } from 'react';
import { api } from '../api/client';
import type { SpiTransferRequest, SpiTransferResult } from '../api/types';
import { useApp } from '../state/appStore';
import { PIN_OPTIONS } from './milPins';

const CLOCKS = [10_000, 50_000, 100_000, 250_000, 500_000, 1_000_000, 2_000_000];
// Bytes one burst holds, sent and read together.
const MAX_BYTES = 63;
const MODES = [
  'SCLK idles low; data is sampled on the rising edge.',
  'SCLK idles low; data is sampled on the falling edge.',
  'SCLK idles high; data is sampled on the falling edge.',
  'SCLK idles high; data is sampled on the rising edge.',
];
const NONE = -1;

const hex = (value: number) => value.toString(16).toUpperCase().padStart(2, '0');
const hexBytes = (values: number[]) => values.map(hex).join(' ');
const ascii = (value: number) => (value >= 32 && value < 127 ? String.fromCharCode(value) : '.');

/** "9F 00" or "9f00" as bytes, empty for none; null when not whole hex bytes. */
function parseData(text: string): number[] | null {
  const digits = text.replace(/\s+/g, '');
  if (!/^(?:[0-9a-f]{2})*$/i.test(digits)) return null;
  return (digits.match(/../g) ?? []).map((pair) => parseInt(pair, 16));
}

export function MilSpiCard() {
  const { controlMode, toast } = useApp();
  // D8 to D11: clear of the GP8600 and I2C pins (15, 16), and D pins have a
  // weak pull-up, which the PMOD pins lack.
  const [sclkPin, setSclkPin] = useState(8);
  const [mosiPin, setMosiPin] = useState(9);
  const [misoPin, setMisoPin] = useState(10);
  const [csPin, setCsPin] = useState(11);
  const [mode, setMode] = useState<SpiTransferRequest['mode']>(0);
  const [clock, setClock] = useState(1_000_000);
  const [dataText, setDataText] = useState('9F');
  const [readLength, setReadLength] = useState(3);
  const [fill, setFill] = useState<SpiTransferRequest['fill']>(255);
  const [order, setOrder] = useState<SpiTransferRequest['bit_order']>('msb');
  const [allowEdge, setAllowEdge] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<SpiTransferResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const used = [sclkPin, mosiPin, misoPin, csPin].filter((pin) => pin !== NONE);
  const pinsValid = new Set(used).size === used.length;
  const data = parseData(dataText);
  const lengthValid = Number.isInteger(readLength) && readLength >= 0;
  const total = (data?.length ?? 0) + (lengthValid ? readLength : 0);
  const sendsWithoutMosi = mosiPin === NONE && !!data?.length;
  const bytesValid = data !== null && lengthValid && total >= 1 && total <= MAX_BYTES
    && !sendsWithoutMosi;
  // The device samples an edge that is none of its bits: in mode 1 before the
  // data (unless CS alone is on the data output), and in mode 0 without a CS
  // pin after it, ahead of the next transfer.
  const extraEdge = csPin === NONE ? mode < 2 : mode === 1 && mosiPin !== NONE;
  // The tick is for this case only: leaving it clears it.
  if (allowEdge && !extraEdge) setAllowEdge(false);
  const ready = !busy && controlMode && pinsValid && bytesValid
    && (!extraEdge || allowEdge);

  const transfer = async () => {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const optional = (pin: number) => (pin === NONE ? null : pin);
      setResult(await api.milSpiTransfer({
        sclk_pin: sclkPin, mosi_pin: optional(mosiPin), miso_pin: optional(misoPin),
        cs_pin: optional(csPin), mode, clock_hz: clock,
        data_hex: data!.map(hex).join(''), read_length: readLength, fill, bit_order: order,
        allow_extra_edge: allowEdge,
      }));
    } catch (failure: any) {
      setError(failure.message);
      toast('error', failure.message);
    } finally {
      setBusy(false);
    }
  };

  const preset = (text: string, read: number) => {
    setDataText(text);
    setReadLength(read);
  };

  const select = (label: string, current: number | string, set: (next: string) => void,
    options: { value: number | string; label: string }[]) => (
    <label className="field"><span>{label}</span>
      <select value={current} onChange={(event) => set(event.target.value)}>
        {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
      </select>
    </label>
  );
  const pins = PIN_OPTIONS.map((option) => ({ value: option.pin, label: option.label }));
  const optionalPins = [{ value: NONE, label: 'Not connected' }, ...pins];
  const pinSelect = (label: string, current: number, set: (next: number) => void, options = optionalPins) =>
    select(label, current, (next) => set(Number(next)), options);

  // The bytes exactly as they go on the wire.
  let preview = null;
  if (bytesValid) {
    const fills = Array<number>(readLength).fill(fill);
    preview = mosiPin === NONE
      ? <>Clocks in {total} bytes. Nothing is sent.</>
      : <>Clocks out {total} bytes: <code>{[
        data!.length ? hexBytes(data!) : '',
        readLength ? `${hexBytes(fills)} (fill, for the read)` : '',
      ].filter(Boolean).join(', then ')}</code></>;
  }

  const rows = (reply: SpiTransferResult) => {
    const sent = parseData(reply.sent_hex)!;
    const received = reply.received_hex === null ? null
      : parseData(reply.received_hex + reply.read_hex)!;
    const filler = parseInt(reply.fill_hex, 16);
    return Array.from({ length: sent.length + reply.read_length }, (_, i) => {
      const out = reply.mosi === null ? null : sent[i] ?? filler;
      return (
        <tr key={i}>
          <td>{i}</td>
          <td>{i < sent.length ? 'send' : 'read'}</td>
          <td><code>{out === null ? '–' : hex(out)}</code></td>
          <td><code>{out === null ? '' : ascii(out)}</code></td>
          <td><code>{received === null ? '–' : hex(received[i])}</code></td>
          <td><code>{received === null ? '' : ascii(received[i])}</code></td>
        </tr>
      );
    });
  };

  return (
    <section className="card" aria-labelledby="spi-title">
      <h3 id="spi-title">SPI bus tool</h3>
      <p className="hint">
        3.3 V signals only, never higher. Share a ground with the device.
        Sending bytes can change a device: check them before you press Transfer.
      </p>
      <div className="mil-layout">
        {pinSelect('SCLK pin', sclkPin, setSclkPin, pins)}
        {pinSelect('MOSI pin', mosiPin, setMosiPin)}
        {pinSelect('MISO pin', misoPin, setMisoPin)}
        {pinSelect('CS pin', csPin, setCsPin)}
        {select('Mode', mode, (next) => setMode(Number(next) as SpiTransferRequest['mode']),
          MODES.map((_, value) => ({ value, label: `Mode ${value}` })))}
        {select('Clock speed', clock, (next) => setClock(Number(next)),
          CLOCKS.map((value) => ({ value, label: value < 1_000_000
            ? `${value / 1000} kHz` : `${value / 1_000_000} MHz` })))}
      </div>
      <p className="hint">{MODES[mode]}</p>
      <p className="hint">
        CS (active low) and SCLK are only driven during a transfer: each needs a pull-up
        to 3.3 V. D0–D14 have a weak one in the FPGA; the PMOD pins have none.
        {csPin === NONE && mode < 2 && ' Without a CS pin, modes 0 and 1 do not stay in step.'}
        {csPin !== NONE && mosiPin !== NONE && mode < 2
          && ' Modes 0 and 1 have an extra SCLK edge after CS falls: a mode 1 device will read wrong.'}
      </p>
      {!pinsValid && <div className="finding warning">The pins must all be different.</div>}
      {extraEdge && (
        <>
          <div className="finding warning">
            {mode === 1
              ? 'In mode 1 the device samples one extra SCLK edge, so what it receives is one bit off'
              : 'Without a CS pin, a mode 0 device samples one extra SCLK edge after each transfer, so later ones are one bit off'}
            {' '}and a write can hit the wrong register. Use another mode if it
            supports one, a CS pin with mode 0, or for a read-only device no MOSI pin
            with a CS pin.
          </div>
          <label className="field checkbox">
            <input type="checkbox" checked={allowEdge}
              onChange={(event) => setAllowEdge(event.target.checked)} />
            <span>Transfer in mode {mode} anyway, with the extra edge.</span>
          </label>
        </>
      )}

      <div className="button-row wrap">
        <button onClick={() => preset('9F', 3)}>JEDEC ID (9F, read 3)</button>
        <button onClick={() => preset('8F', 1)}>Read register (0x80 | reg)</button>
      </div>
      <p className="hint">
        Presets only fill the boxes. For another register, send 0x80 plus its number.
      </p>
      <div className="mil-layout">
        <label className="field"><span>Bytes to send (hex)</span>
          <input type="text" value={dataText} placeholder="9F"
            onChange={(event) => setDataText(event.target.value)} />
        </label>
        <label className="field"><span>Bytes to read</span>
          <input type="number" min={0} max={MAX_BYTES} value={readLength}
            onChange={(event) => setReadLength(Number(event.target.value))} />
        </label>
        {select('Fill byte', fill, (next) => setFill(Number(next) as SpiTransferRequest['fill']),
          [{ value: 255, label: 'FF' }, { value: 0, label: '00' }])}
        {select('Bit order', order, (next) => setOrder(next as SpiTransferRequest['bit_order']),
          [{ value: 'msb', label: 'MSB first' }, { value: 'lsb', label: 'LSB first' }])}
      </div>
      {data === null && <div className="finding warning">Give the bytes as pairs of hex digits.</div>}
      {sendsWithoutMosi && <div className="finding warning">
        There is no MOSI pin: empty the bytes to send.
      </div>}
      {data !== null && !sendsWithoutMosi && (!lengthValid || total < 1 || total > MAX_BYTES) && (
        <div className="finding warning">
          Send and read 1 to {MAX_BYTES} bytes together.
        </div>
      )}
      <p className="hint spi-preview">{preview ?? 'Enter bytes to see exactly what is clocked out.'}</p>
      <div className="button-row wrap">
        <button className="primary" disabled={!ready} onClick={transfer}>Transfer</button>
      </div>

      {busy && <p className="hint" role="status">Working…</p>}
      {error && <div className="finding error" role="alert">{error}</div>}
      {result && (
        <div className={`finding ${result.hint ? 'warning' : 'info'}`} role="status">
          <strong>{result.mock ? 'SIMULATED' : 'HARDWARE'}</strong>
          {' · '}Mode {result.mode}
          {' · '}SCLK {result.sclk}
          {result.hint && <p>{result.hint}</p>}
          {result.warnings.map((warning) => <p key={warning}>{warning}</p>)}
          <div className="table-scroll">
            <table className="data-table spi-table">
              <thead><tr>
                <th>Byte</th><th>Part</th><th>Sent</th><th>ASCII</th><th>Received</th><th>ASCII</th>
              </tr></thead>
              <tbody>{rows(result)}</tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
}
