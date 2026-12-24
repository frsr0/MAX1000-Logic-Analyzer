import { useEffect, useState } from 'react';
import {
  ADDRESSES, PRESETS, hex, listProblem, parseData, registerName, requestByte, shapeProblem,
} from './swd';
import type { SwdRequest } from './swd';

const formatted = (data: number | string | undefined) =>
  typeof data === 'string' ? data : hex(data ?? 0, 8);

function jsonProblemOf(text: string): { problem: string } | { requests: SwdRequest[] } {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch (error: any) {
    return { problem: `Not valid JSON: ${error.message}` };
  }
  const problem = shapeProblem(parsed);
  return problem ? { problem } : { requests: parsed as SwdRequest[] };
}

/**
 * The extra.requests list as rows, with presets and the same list as JSON.
 * *onProblem* hears about JSON typed but not applied, so that the page does not
 * send a list the box no longer shows.
 */
export function SwdRequestForm({ requests, limit, discovery = false, onChange, onProblem }: {
  requests: unknown;
  limit: number;
  discovery?: boolean;
  onChange: (requests: SwdRequest[]) => void;
  onProblem: (problem: string | null) => void;
}) {
  const current = JSON.stringify(requests ?? []);
  // Both edits are dropped by anything else that changes the list.
  const [draft, setDraft] = useState<{ text: string; base: string } | null>(null);
  const [typing, setTyping] = useState<{ row: number; text: string } | null>(null);
  const [reset, setReset] = useState<number | null>(null);

  const editing = draft?.base === current ? draft : null;
  const checked = editing ? jsonProblemOf(editing.text) : null;
  const jsonProblem = checked && 'problem' in checked ? checked.problem : null;
  useEffect(() => {
    onProblem(jsonProblem);
    return () => onProblem(null);
    // "onProblem" is a state setter of the page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jsonProblem]);

  const list = (requests ?? []) as SwdRequest[];
  const rows = Array.isArray(list) && list.every((entry) => typeof entry === 'object' && entry !== null)
    ? list : null;
  const problem = listProblem(list, limit, discovery);
  const count = rows ? rows.length + (discovery ? 1 : 0) : 0;
  const room = limit + (discovery ? 1 : 0);

  const apply = (next: SwdRequest[]) => {
    setDraft(null);
    setTyping(null);
    setReset(null);
    onChange(next);
  };
  const patch = (index: number, change: Partial<SwdRequest>) =>
    apply(rows!.map((entry, at) => (at === index ? { ...entry, ...change } : entry)));
  /** A register and its data mean something else after this, so both go back. */
  const retarget = (index: number, change: Partial<SwdRequest>) => {
    patch(index, { ...change, addr: 0, data: 0 });
    setReset(index);
  };
  const move = (from: number, to: number) => {
    const next = [...rows!];
    next.splice(to, 0, ...next.splice(from, 1));
    apply(next);
  };

  const first = rows?.[0];
  const startsWithId = discovery || !first || (!first.ap && (first.read ?? true) && !first.addr);

  return (
    <div className="swd-form" role="group" aria-label="SWD requests">
      <div className="button-row wrap">
        {PRESETS.map((preset) => (
          <button type="button" key={preset.name}
            onClick={() => apply(preset.requests.map((entry) => ({ ...entry })))}>{preset.name}</button>
        ))}
      </div>
      <p className="hint">Presets only fill the list. Nothing is sent until you press a send button.</p>
      {PRESETS.filter((preset) => preset.note && JSON.stringify(preset.requests) === current)
        .map((preset) => <p className="hint" key={preset.name}>{preset.note}</p>)}

      <ol className="swd-rows">
        {(rows ?? []).map((entry, index) => {
          const ap = Boolean(entry.ap);
          const read = Boolean(entry.read ?? true);
          const addr = entry.addr ?? 0;
          const known = ADDRESSES.includes(addr);
          const n = index + 1;
          const text = typing?.row === index ? typing.text : formatted(entry.data);
          return (
            <li key={index} className="swd-row">
              <span className="swd-controls">
                <select aria-label={`Request ${n} port`} value={ap ? 'ap' : 'dp'}
                  onChange={(e) => retarget(index, { ap: e.target.value === 'ap' })}>
                  <option value="dp">DP</option><option value="ap">AP</option>
                </select>
                <select aria-label={`Request ${n} direction`} value={read ? 'read' : 'write'}
                  onChange={(e) => retarget(index, { read: e.target.value === 'read' })}>
                  <option value="read">Read</option><option value="write">Write</option>
                </select>
                <select aria-label={`Request ${n} register`} value={String(addr)}
                  onChange={(e) => patch(index, { addr: Number(e.target.value) })}>
                  {!known && <option value={String(addr)}>{String(addr)} is not a register</option>}
                  {ADDRESSES.map((option) => (
                    <option key={option} value={option}>{hex(option, 1)} {registerName(ap, read, option)}</option>
                  ))}
                </select>
                {!read && (
                  <input className="mono" aria-label={`Request ${n} data (hex)`} value={text} spellCheck={false}
                    size={11} aria-invalid={typeof entry.data === 'string'}
                    onBlur={() => setTyping(null)}
                    onChange={(e) => {
                      const typed = e.target.value;
                      patch(index, { data: parseData(typed) ?? typed });
                      setTyping({ row: index, text: typed });
                    }} />
                )}
              </span>
              <span className="swd-controls">
                <span className="hint">
                  Request byte <code>{known ? hex(requestByte(ap, read, addr), 2) : '?'}</code>
                </span>
                {!read && <span className="badge badge-na">changes the target</span>}
                <button type="button" className="slim" aria-label={`Move request ${n} up`} disabled={index === 0}
                  onClick={() => move(index, index - 1)}>Up</button>
                <button type="button" className="slim" aria-label={`Move request ${n} down`}
                  disabled={index === rows!.length - 1} onClick={() => move(index, index + 1)}>Down</button>
                <button type="button" className="slim" aria-label={`Remove request ${n}`}
                  onClick={() => apply(rows!.filter((_, at) => at !== index))}>Remove</button>
              </span>
              {reset === index && (
                <span className="hint" role="status">
                  Register set back to 0x0 {registerName(ap, read, 0)} and data cleared: choose them again.
                </span>
              )}
            </li>
          );
        })}
      </ol>

      <div className="button-row wrap">
        <button type="button" disabled={!rows || count >= room}
          onClick={() => apply([...rows!, { ap: false, read: true, addr: 0, data: 0 }])}>Add request</button>
        <span className="hint" data-testid="swd-count">
          {count} of {room} requests fit one burst{discovery ? ' (IDCODE discovery included)' : ''}
        </span>
      </div>
      {!startsWithId && (
        <p className="hint">Each send starts with a line reset. A target expects a DP read of DPIDR first.</p>
      )}
      {problem && <div className="finding warning">{problem}</div>}

      <details className="rs485-fold swd-json">
        <summary>Edit as JSON <span className="hint">the same list, to type or paste</span></summary>
        <textarea className="mono" rows={6} aria-label="SWD requests (JSON)" spellCheck={false}
          value={editing ? editing.text : JSON.stringify(requests ?? [], null, 2)}
          onBlur={() => { if (!jsonProblem) setDraft(null); }}
          onChange={(e) => {
            const text = e.target.value;
            const result = jsonProblemOf(text);
            setTyping(null);
            setReset(null);
            if ('requests' in result) {
              setDraft({ text, base: JSON.stringify(result.requests) });
              onChange(result.requests);
            } else {
              setDraft({ text, base: current });
            }
          }} />
        {jsonProblem && (
          <div className="finding warning">
            {jsonProblem} The list above is unchanged and sending is off until this is fixed.
            <button type="button" className="slim" onClick={() => setDraft(null)}>Discard the edit</button>
          </div>
        )}
      </details>
    </div>
  );
}
