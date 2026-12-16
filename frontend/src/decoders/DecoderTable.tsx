// Packet table: paginated, searchable, severity filter; row click jumps the
// waveform to the packet (and vice versa via annotation click).
import { useEffect, useRef, useState } from 'react';
import { fieldLabel, kindLabel, rawSearchTerm } from './labels';
import { api } from '../api/client';
import type { DecoderEvent } from '../api/types';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { fmtTime } from '../waveform/renderer';
import { plural } from '../format/plural';

const PAGE = 100;

export function DecoderTable() {
  const { activeSession } = useApp();
  const [decId, setDecId] = useState<string>('');
  const [events, setEvents] = useState<DecoderEvent[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState('');
  const [severity, setSeverity] = useState('');
  const [loadedDec, setLoadedDec] = useState('');
  const [picked, setPicked] = useState(waveformView.highlight);
  const [hoverId, setHoverId] = useState(waveformView.hoverEvent);
  const knownKinds = useRef(new Set<string>());
  const scrollRef = useRef<HTMLDivElement>(null);
  const rowRefs = useRef(new Map<string, HTMLTableRowElement>());
  const located = useRef<unknown>(null);

  const decoders = activeSession?.decoders.filter((d) => d.status === 'done') ?? [];
  const effective = decId || decoders[0]?.id || '';
  const decoderKey = activeSession?.decoders.map((d) => `${d.id}:${d.status}:${d.event_count}`).join(',');

  // Both setters bail out on an unchanged value, so pointer movement over the
  // waveform re-renders this table only when the hovered/picked event changes.
  useEffect(() => waveformView.subscribe(() => {
    setPicked(waveformView.highlight);
    setHoverId(waveformView.hoverEvent);
  }), []);

  useEffect(() => {
    if (!activeSession || !effective) { setEvents([]); setTotal(0); setLoadedDec(''); return; }
    let stale = false;
    api.decoderTable(activeSession.id, effective, offset, PAGE, rawSearchTerm(search, knownKinds.current), severity)
      .then((r) => {
        if (stale) return;
        for (const e of r.events) knownKinds.current.add(String(e.type));
        setEvents(r.events); setTotal(r.total); setLoadedDec(effective);
      })
      .catch(() => { if (!stale) { setEvents([]); setLoadedDec(''); } });
    return () => { stale = true; };
  }, [activeSession?.id, effective, offset, search, severity, decoderKey]);

  // Keep a row visible inside the table's own scroller (never the page).
  const reveal = (id: string | null | undefined) => {
    const row = id ? rowRefs.current.get(id) : undefined;
    const box = scrollRef.current;
    if (!row || !box) return;
    const r = row.getBoundingClientRect();
    const b = box.getBoundingClientRect();
    const head = box.querySelector('thead')!.getBoundingClientRect().height;
    if (r.top < b.top + head) box.scrollTop -= b.top + head - r.top;
    else if (r.bottom > b.bottom) box.scrollTop += r.bottom - b.bottom;
  };
  useEffect(() => reveal(hoverId), [hoverId, events]);
  useEffect(() => reveal(picked?.id), [picked, events]);

  // An event picked in the waveform that is not on this page: find its page
  // (rows are ordered by start sample, so binary-search the first row at or
  // after it), switching decoder first when it belongs to another one.
  useEffect(() => {
    if (!picked || !activeSession || located.current === picked) return;
    if (events.some((e) => e.id === picked.id)) { located.current = picked; return; }
    if (!decoders.some((d) => d.id === picked.decoderId)) return;
    if (picked.decoderId !== effective) { setDecId(picked.decoderId); setOffset(0); return; }
    if (loadedDec !== effective) return;
    located.current = picked;
    (async () => {
      let lo = 0;
      let hi = total;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        const r = await api.decoderTable(activeSession.id, effective, mid, 1,
          rawSearchTerm(search, knownKinds.current), severity);
        if (waveformView.highlight !== picked || !r.events[0]) return;
        if (r.events[0].start_sample < picked.start) lo = mid + 1; else hi = mid;
      }
      setOffset(Math.floor(lo / PAGE) * PAGE);
    })().catch(() => { /* the row simply stays off-page */ });
  }, [picked, events, loadedDec, effective]);

  if (!activeSession || !decoders.length) {
    return <div className="decoder-table empty hint">Run a decoder to see the packet table.</div>;
  }

  const allKeys: string[] = [];
  for (const e of events) {
    for (const k of Object.keys(e.fields)) {
      if (!allKeys.includes(k)) allKeys.push(k);
    }
  }
  // A field with one value on every loaded row is shown once, not per row.
  const constants: { key: string; text: string }[] = [];
  const fieldKeys: string[] = [];
  for (const k of allKeys) {
    const seen = new Set(events.map((e) => formatField(e.fields[k])).filter((t) => t !== ''));
    if (events.length >= 2 && seen.size === 1) constants.push({ key: k, text: [...seen][0] });
    else fieldKeys.push(k);
  }

  return (
    <div className="decoder-table">
      <div className="table-toolbar">
        <select value={effective} onChange={(e) => { setDecId(e.target.value); setOffset(0); }}>
          {decoders.map((d) => (
            <option key={d.id} value={d.id}>{d.name || d.decoder_id} ({d.event_count})</option>
          ))}
        </select>
        <input placeholder="search packets…" value={search}
          onChange={(e) => { setSearch(e.target.value); setOffset(0); }} />
        <select value={severity} onChange={(e) => { setSeverity(e.target.value); setOffset(0); }}>
          <option value="">all</option>
          <option value="normal">normal</option>
          <option value="warning">warnings</option>
          <option value="error">errors</option>
        </select>
        <span className="hint">{plural(total, 'packet')}</span>
        <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>⟨</button>
        <span className="hint">{offset + 1}–{Math.min(offset + PAGE, total)}</span>
        <button disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}>⟩</button>
      </div>
      {constants.length > 0 && (
        <div className="table-constants hint">
          All rows: {constants.map((c, i) => (
            <span key={c.key} title={c.key}>{i > 0 ? ' · ' : ''}{fieldLabel(c.key)} {c.text}</span>
          ))}
        </div>
      )}
      <div className="table-scroll" ref={scrollRef}>
        <table className="data-table">
          <thead>
            <tr>
              <th>#</th><th>time</th><th>type</th><th>label</th>
              {fieldKeys.map((k) => <th key={k} title={k}>{fieldLabel(k)}</th>)}
            </tr>
          </thead>
          <tbody>
            {events.map((e, i) => (
              <tr key={e.id}
                ref={(el) => { if (el) rowRefs.current.set(e.id, el); else rowRefs.current.delete(e.id); }}
                className={`clickable sev-${e.severity} ${picked?.id === e.id ? 'selected' : ''} ${hoverId === e.id ? 'hovered' : ''}`}
                aria-current={picked?.id === e.id ? 'true' : undefined}
                onClick={() => {
                  waveformView.setHighlight(e);
                  waveformView.jumpTo((e.start_sample + e.end_sample) / 2);
                }}>
                <td className="mono">{offset + i + 1}</td>
                <td className="mono">{fmtTime(e.start_time)}</td>
                <td title={e.type}>{kindLabel(e.type)}</td>
                <td className="mono">{e.label}</td>
                {fieldKeys.map((k) => (
                  <td key={k} className="mono">{formatField(e.fields[k])}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function formatField(v: any): string {
  if (v === null || v === undefined) return '';
  if (typeof v === 'boolean') return v ? '✓' : '✗';
  if (typeof v === 'number' && Number.isInteger(v) && v > 9) {
    return `${v} (0x${v.toString(16).toUpperCase()})`;
  }
  if (typeof v === 'number' && !Number.isInteger(v)) return v.toPrecision(5);
  return String(v);
}
