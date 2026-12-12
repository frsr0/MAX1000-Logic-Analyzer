import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { Rs485Trace as Trace } from '../api/types';
import { formatWords } from './rs485Show';
import type { ShowKind } from './rs485Show';

const POLL_MS = 500;
const WIDTH = 960;
const LEFT = 48;
const RIGHT = WIDTH - 12;

/** The RO line as a path: a step at every change. */
export function roPath(trace: Trace, high: number, low: number): string {
  const x = (ms: number) => LEFT + (ms / trace.length_ms) * (RIGHT - LEFT);
  const y = (level: number) => (level ? high : low);
  let path = `M${LEFT} ${y(trace.level)}`;
  for (const [ms, level] of trace.edges) path += `H${x(ms).toFixed(1)}V${y(level)}`;
  return `${path}H${RIGHT}`;
}

/**
 * The latest burst on RO while the bus is open (monitor or COM bridge,
 * whether the app or an MCP agent opened it). Polls only while *active*, and
 * keeps showing the last burst afterwards.
 */
export function Rs485Trace({ active, kind, onLines }: {
  active: boolean; kind: ShowKind; onLines?: (lines: NonNullable<Trace['lines']>) => void;
}) {
  const [trace, setTrace] = useState<Trace | null>(null);

  useEffect(() => {
    let alive = true;
    let reading = false;
    const read = () => {
      if (reading) return;
      reading = true;
      api.milRs485Trace()
        .then((next) => {
          // An unchanged waveform is not redrawn.
          if (alive) setTrace((old) => (old && old.version === next.version && old.source === next.source ? old : next));
        })
        .catch(() => {})
        .finally(() => { reading = false; });
    };
    read();
    if (!active) return () => { alive = false; };
    const timer = window.setInterval(read, POLL_MS);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [active]);

  useEffect(() => {
    if (trace?.lines?.length) onLines?.(trace.lines);
  }, [trace, onLines]);

  if (!trace?.edges.length) {
    return active ? <p className="hint">The RO waveform appears here with the first traffic.</p> : null;
  }
  const x = (ms: number) => LEFT + (ms / trace.length_ms) * (RIGHT - LEFT);
  return (
    <div>
      <h4>Latest traffic on RO</h4>
      <svg className="rs485-scope" viewBox={`0 0 ${WIDTH} 108`} role="img" aria-label="RS-485 live RO waveform">
        <text x="4" y="34">RO</text>
        <path d={roPath(trace, 14, 46)} fill="none" stroke="#ba68c8" strokeWidth="1.5" />
        {trace.bytes.map((byte, index) => {
          const left = Math.max(LEFT, x(byte.start_ms));
          const width = Math.min(RIGHT, x(byte.end_ms)) - left;
          if (width < 2) return null;
          const label = formatWords([byte.byte], kind, trace.data_bits);
          return (
            <g key={index}>
              <rect x={left} y={56} width={width} height={16} fill="none"
                stroke={byte.error ? '#e57373' : 'currentColor'} opacity="0.6" />
              {width >= Math.max(18, label.length * 7) && (
                <text className={byte.error ? 'rs485-byte-error' : 'rs485-byte'} x={left + width / 2} y={68}
                  textAnchor="middle">{label}</text>
              )}
              {byte.sent && <rect x={left} y={75} width={width} height={3} fill="#ffd54f" />}
            </g>
          );
        })}
        <text x={LEFT} y={98}>0 ms</text>
        <text x={RIGHT} y={98} textAnchor="end">{trace.length_ms.toFixed(2)} ms</text>
      </svg>
      <small className="hint">
        {trace.baud} baud. A yellow bar marks what was sent from here. The open bus streams RO only: scope the bus
        to see the A and B voltages.
      </small>
    </div>
  );
}
