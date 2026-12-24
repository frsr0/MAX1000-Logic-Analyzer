import { memo, useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import type { Rs485Config, Rs485Frame, Rs485MonitorStatus } from '../api/types';
import { useApp } from '../state/appStore';
import { ModbusRequestForm } from './ModbusRequestForm';
import { numberFrom, numberText, uartFormat } from './rs485Scope';
import { SHOW_KINDS, formatWords } from './rs485Show';
import type { ShowKind } from './rs485Show';
import { plural } from '../format/plural';

const KEPT = 5000;           // what the backend holds
const IDLE_POLL_MS = 3000;   // to notice a monitor started over MCP
const SHOWN = 1000;

export function framesCsv(frames: Rs485Frame[]): string {
  const quote = (value: string) => `"${value.replace(/"/g, '""')}"`;
  // Text that came off the bus must not be read as a formula by a spreadsheet. The columns the app formats
  // itself (numbers, times, the Modbus label, direction) are left alone, so a negative number stays a number.
  const safe = (value: string) => quote(/^[=+\-@\t\r]/.test(value) ? `'${value}` : value);
  const rows = frames.map((frame) => [
    frame.seq, new Date(frame.time * 1000).toISOString(), frame.t_s, frame.length, frame.errors,
    safe(frame.data_hex), quote(frame.modbus?.label ?? ''), safe(frame.text), frame.sent ? 'sent' : 'received',
  ].join(','));
  return ['seq,time,seconds,length,errors,hex,modbus,text,direction', ...rows].join('\n');
}

const DEFAULT_SHOW: ShowKind[] = ['hex', 'ascii'];

/** A log of every frame on the bus, as it happens, with a line to send from. */
// Memoised, like the transcript: up to 1000 rows that scrolling the scope above must not redraw.
export const Rs485Monitor = memo(function Rs485Monitor({ config, show = DEFAULT_SHOW, onRunning }: {
  config: Rs485Config; show?: ShowKind[]; onRunning?: (running: boolean) => void;
}) {
  const kinds = SHOW_KINDS.filter((item) => show.includes(item.kind));
  const controlMode = useApp((s) => s.controlMode);
  const toast = useApp((s) => s.toast);
  const [modbus, setModbus] = useState(true);
  const [gapChars, setGapChars] = useState(3.5);
  const [status, setStatus] = useState<Rs485MonitorStatus | null>(null);
  const [frames, setFrames] = useState<Rs485Frame[]>([]);
  const [message, setMessage] = useState('');
  const [sending, setSending] = useState(false);
  const sendingNow = useRef(false);
  const since = useRef(0);
  const box = useRef<HTMLDivElement>(null);
  const running = status?.running ?? false;
  useEffect(() => onRunning?.(running), [running, onRunning]);

  useEffect(() => {
    let alive = true;
    let reading = false;
    const read = () => {
      if (reading) return;
      reading = true;
      api.milRs485MonitorLog(since.current)
        .then(({ frames: next, next_since, ...rest }) => {
          if (!alive) return;
          since.current = next_since;
          setStatus(rest);
          if (next.length) setFrames((old) => [...old, ...next].slice(-SHOWN));
        })
        .catch(() => {})
        .finally(() => { reading = false; });
    };
    read();
    const timer = window.setInterval(read, running ? 500 : IDLE_POLL_MS);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [running]);

  // Follow the newest frame.
  useEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [frames]);

  const toggle = async () => {
    try {
      if (running) {
        setStatus(await api.milRs485MonitorStop());
        return;
      }
      setStatus(await api.milRs485MonitorStart({
        di_pin: config.di_pin, de_pin: config.de_pin, re_pin: config.re_pin, ro_pin: config.ro_pin!,
        ...uartFormat(config),
        gap_chars: gapChars, modbus: modbus && config.data_bits === 8,
      }));
    } catch (error: any) {
      toast('error', error.message);
    }
  };

  const send = async () => {
    if (sendingNow.current) return;   // a second submit in the same tick must not send the frame twice
    sendingNow.current = true;
    setSending(true);
    try {
      await api.milRs485MonitorSend(message);
    } catch (error: any) {
      toast('error', error.message);
    } finally {
      sendingNow.current = false;
      setSending(false);
    }
  };

  const clear = async () => {
    try {
      await api.milRs485MonitorClear();
      setFrames([]);
    } catch (error: any) {
      toast('error', error.message);
    }
  };

  // The table shows the newest SHOWN frames; the file gets all that are kept.
  const exportCsv = async () => {
    try {
      const all = await api.milRs485MonitorLog(0, KEPT);
      const url = URL.createObjectURL(new Blob([framesCsv(all.frames)], { type: 'text/csv' }));
      const link = document.createElement('a');
      link.href = url;
      link.download = 'rs485-monitor.csv';
      link.click();
      URL.revokeObjectURL(url);
    } catch (error: any) {
      toast('error', error.message);
    }
  };

  // From the frames themselves: the checkbox may have changed since.
  const checked = frames.some((frame) => frame.modbus);

  return (
    <div>
      <h4>Bus monitor</h4>
      <p className="hint">
        Listens on RO and logs each frame as it happens, with DE and RE held low. A frame ends after a quiet gap.
        It uses the pins and serial format set above; with DI and DE wired you can also send while it runs.
      </p>
      <div className="mil-layout">
        <label className="field"><span>Frame gap (characters)</span>
          <input type="number" min={1} max={1000} step={0.5} value={numberText(gapChars)} disabled={running}
            onChange={(event) => setGapChars(numberFrom(event.target.value))} />
        </label>
        <label className="field checkbox">
          <input type="checkbox" checked={modbus && config.data_bits === 8} disabled={running || config.data_bits !== 8}
            onChange={(event) => setModbus(event.target.checked)} />
          <span>Check frames as Modbus RTU</span>
        </label>
      </div>
      <div className="button-row wrap">
        <button className="primary"
          disabled={!controlMode || (!running && (config.ro_pin === null || !(gapChars >= 1)))}
          onClick={() => void toggle()}>{running ? 'Stop monitoring' : 'Start monitoring'}</button>
        <button disabled={!controlMode || !frames.length} onClick={() => void clear()}>Clear log</button>
        <button disabled={!frames.length} onClick={() => void exportCsv()}>Export CSV</button>
      </div>
      {config.ro_pin === null && <p className="hint">The monitor needs RO connected.</p>}
      {running && status!.can_send && (
        <form className="button-row wrap" onSubmit={(event) => { event.preventDefault(); void send(); }}>
          <label className="field"><span>Send while monitoring (hex)</span>
            <input value={message} spellCheck={false} placeholder="01 03 00 00 00 02 C4 0B"
              onChange={(event) => setMessage(event.target.value)} />
          </label>
          <button type="submit" disabled={!controlMode || !message.trim() || sending}>Send</button>
        </form>
      )}
      {running && status!.can_send && (
        <>
          <ModbusRequestForm path="monitor" format={uartFormat(config)} onFill={setMessage} />
          <p className="hint">The monitor sends the box once and logs the reply below.</p>
        </>
      )}
      {status && (running || status.error || frames.length > 0) && (
        <p className="hint" role="status">
          {running ? `Monitoring at ${status.baud} baud` : 'Monitor stopped'}
          {status.mock ? ' (simulated, no bus)' : ''} · {plural(status.frames_total, 'frame')}
          {status.gaps > 0 && ` · ${status.gaps} gaps in the stream, some bytes may be lost`}
          {status.error && ` · ${status.error}`}
        </p>
      )}
      {frames.length > 0 && (
        <div ref={box} className="rs485-log" style={{ maxHeight: 320, overflow: 'auto' }}>
          <table aria-label="RS-485 frame log">
            <thead>
              <tr>
                <th>Time</th>{kinds.map((item) => <th key={item.kind}>{item.label}</th>)}
                {checked && <th>Modbus</th>}<th />
              </tr>
            </thead>
            <tbody>
              {frames.map((frame) => {
                const bad = !frame.sent && (frame.errors > 0 || frame.modbus?.crc_ok === false);
                return (
                  <tr key={frame.seq} className={bad ? 'rs485-bad' : undefined}>
                    <td>{new Date(frame.time * 1000).toLocaleTimeString([], { hour12: false })}.{String(Math.floor((frame.time % 1) * 1000)).padStart(3, '0')}</td>
                    {kinds.map((item) => (
                      <td key={item.kind}><code>{formatWords(
                        frame.data_hex.split(' ').filter(Boolean).map((hex) => parseInt(hex, 16)),
                        item.kind, frame.data_bits ?? config.data_bits,
                      )}</code></td>
                    ))}
                    {checked && <td>{frame.modbus?.label}</td>}
                    <td>{frame.sent ? 'sent' : frame.errors > 0 && `${frame.errors} framing errors`}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
});
