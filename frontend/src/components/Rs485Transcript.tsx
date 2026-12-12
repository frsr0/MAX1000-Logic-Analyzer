import { memo, useEffect, useRef } from 'react';
import type { Rs485Result } from '../api/types';
import { hexWords } from './rs485Scope';
import { SHOW_KINDS, formatWords } from './rs485Show';
import type { ShowKind } from './rs485Show';

export interface Rs485Line {
  id: number;
  time: string;
  dir: 'TX' | 'RX';
  words: number[];
  dataBits: number;
  note: string;
  /** The run or bus message a line came from, so it can be brought up to date. */
  group?: string;
}

const KEPT = 500;

/** What one run put on the bus and heard back, as transcript lines. */
export function transcriptLines(result: Rs485Result, at: Date): Omit<Rs485Line, 'id'>[] {
  const time = `${at.toLocaleTimeString([], { hour12: false })}.${String(at.getMilliseconds()).padStart(3, '0')}`;
  const good = (rows: Rs485Result['bytes']) => rows.filter((row) => !row.error).map((row) => row.byte);
  const line = (dir: 'TX' | 'RX', words: number[], note = '') => (
    { time, dir, words, dataBits: result.data_bits ?? 8, note });
  if (result.action === 'listen') {
    const heard = good(result.bytes);
    return heard.length ? [line('RX', heard)] : [];
  }
  const sent = hexWords(result.sent_hex ?? '', result.data_bits ?? 8) ?? [];
  const lines = [line('TX', sent, result.passed ? '' : 'did not read back on A/B')];
  if (result.action === 'exchange' && result.passed) {
    const reply = good(result.reply ?? []);
    lines.push(line('RX', reply, reply.length ? `after ${result.reply_after_ms} ms` : 'no reply'));
  }
  return lines;
}

export function appendLines(old: Rs485Line[], next: Omit<Rs485Line, 'id'>[]): Rs485Line[] {
  const from = old.reduce((top, line) => Math.max(top, line.id + 1), 0);
  return [...old, ...next.map((line, index) => ({ ...line, id: from + index }))].slice(-KEPT);
}

/** Replace a group's lines where they are, or add them at the end. */
export function putLines(old: Rs485Line[], group: string, next: Omit<Rs485Line, 'id'>[]): Rs485Line[] {
  const at = old.findIndex((line) => line.group === group);
  const marked = next.map((line) => ({ ...line, group }));
  if (at < 0) return appendLines(old, marked);
  const kept = old.filter((line) => line.group !== group);
  const from = old.reduce((top, line) => Math.max(top, line.id), 0) + 1;
  kept.splice(at, 0, ...marked.map((line, index) => ({ ...line, id: old[at + index]?.group === group ? old[at + index].id : from + index })));
  return kept;
}

export const Rs485Transcript = memo(function Rs485Transcript({ lines, show, onClear }: {
  lines: Rs485Line[]; show: ShowKind[]; onClear: () => void;
}) {
  const kinds = SHOW_KINDS.filter((item) => show.includes(item.kind));
  const box = useRef<HTMLDivElement>(null);
  // Follow the newest line.
  useEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [lines]);
  return (
    <div>
      <h4>Transcript</h4>
      {lines.length === 0 ? <p className="hint">Nothing sent or heard yet.</p> : (
        <>
          <div ref={box} className="rs485-log" style={{ maxHeight: 260, overflow: 'auto' }}>
            <table aria-label="RS-485 transcript">
              <thead>
                <tr><th>Time</th><th />{kinds.map((item) => <th key={item.kind}>{item.label}</th>)}<th /></tr>
              </thead>
              <tbody>
                {lines.map((line) => (
                  <tr key={line.id}>
                    <td>{line.time}</td>
                    <td><strong>{line.dir}</strong></td>
                    {kinds.map((item) => (
                      <td key={item.kind}><code>{formatWords(line.words, item.kind, line.dataBits) || '—'}</code></td>
                    ))}
                    <td>{line.note}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="button-row wrap"><button onClick={onClear}>Clear transcript</button></div>
        </>
      )}
    </div>
  );
});
