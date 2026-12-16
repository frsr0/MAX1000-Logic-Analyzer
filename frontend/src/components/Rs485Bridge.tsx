import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { Rs485BridgeStatus, Rs485Config } from '../api/types';
import { useApp } from '../state/appStore';
import { uartFormat } from './rs485Scope';
import { plural } from '../format/plural';

const PORT_KEY = 'msa_rs485_bridge_port';

function savedPort(): string {
  try {
    return window.localStorage.getItem(PORT_KEY) ?? 'COM20';
  } catch {
    return 'COM20';
  }
}

/** Connects a Windows COM port to the bus, so another program can send and receive. */
export function Rs485Bridge({ config, onRunning }: {
  config: Rs485Config; onRunning?: (running: boolean) => void;
}) {
  const controlMode = useApp((s) => s.controlMode);
  const toast = useApp((s) => s.toast);
  const [port, setPort] = useState(savedPort);
  const [echo, setEcho] = useState(false);
  const [status, setStatus] = useState<Rs485BridgeStatus | null>(null);
  const running = status?.running ?? false;
  useEffect(() => onRunning?.(running), [running, onRunning]);

  useEffect(() => {
    let alive = true;
    const read = () => {
      api.milRs485Bridge().then((next) => { if (alive) setStatus(next); }).catch(() => {});
    };
    read();
    // Slower when stopped: only to notice a bridge opened over MCP.
    const timer = window.setInterval(read, running ? 1000 : 3000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [running]);

  const wired = config.di_pin !== null && config.ro_pin !== null;
  const tooWide = config.data_bits > 8;

  const toggle = async () => {
    try {
      if (running) {
        setStatus(await api.milRs485BridgeStop());
        return;
      }
      try { window.localStorage.setItem(PORT_KEY, port); } catch { /* kept until reload */ }
      setStatus(await api.milRs485BridgeStart({
        port, echo, di_pin: config.di_pin!, de_pin: config.de_pin, re_pin: config.re_pin,
        ro_pin: config.ro_pin!, ...uartFormat(config),
      }));
    } catch (error: any) {
      toast('error', error.message);
    }
  };

  return (
    <div>
      <h4>COM port bridge</h4>
      <p className="hint">
        Lets another program send and receive on the bus. It needs a virtual COM pair (com0com; create one
        under Settings): the bridge opens one end below and your program opens the other. The bus runs at the
        serial format set above, whatever your program asks for. Put 10 kΩ from DE and
        from RE to GND, since the pins float for a moment around each send.
      </p>
      <div className="mil-layout">
        <label className="field"><span>Bridge opens</span>
          <input value={port} disabled={running} spellCheck={false}
            onChange={(event) => setPort(event.target.value)} />
        </label>
        <label className="field checkbox">
          <input type="checkbox" checked={echo} disabled={running} onChange={(event) => setEcho(event.target.checked)} />
          <span>Echo my own bytes back</span>
        </label>
      </div>
      <div className="button-row wrap">
        <button disabled={!controlMode || (!running && (!wired || tooWide))} onClick={() => void toggle()}>
          {running ? 'Stop bridge' : 'Start bridge'}
        </button>
      </div>
      {!wired && <p className="hint">The bridge needs DI and RO connected.</p>}
      {tooWide && (
        <p className="hint">
          A Windows COM port carries 8 data bits at most. For more, use the monitor, the scope or the MCP tools.
        </p>
      )}
      {status && (running || status.error || status.tx_bytes + status.rx_bytes > 0) && (
        <p className="hint" role="status">
          {running ? `Bridging ${status.port} at ${status.baud} baud` : 'Bridge stopped'}
          {status.mock ? ' (simulated, no bus)' : ''} · sent {plural(status.tx_bytes, 'byte')} · received {plural(status.rx_bytes, 'byte')}
          {status.rx_errors > 0 && ` · ${plural(status.rx_errors, 'framing error')}`}
          {status.dropped > 0 && ` · ${plural(status.dropped, 'byte')} dropped because nothing is reading the other end`}
          {status.last_rx_hex && ` · last received ${status.last_rx_hex.toUpperCase()}`}
          {status.error && ` · ${status.error}`}
        </p>
      )}
    </div>
  );
}
