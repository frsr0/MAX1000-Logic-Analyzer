// Raw sample inspector: hex/bit dump of a small window around a position.
import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { NoSession } from './NoSession';

const NIBBLES = ['D15–D12', 'D11–D8', 'D7–D4', 'D3–D0'];

function Nibbles({ items }: { items: string[] }) {
  return (
    <>
      {items.map((n, i) => (
        <span key={i}>{i > 0 ? ' ' : ''}<span className="raw-nib">{n}</span></span>
      ))}
    </>
  );
}

export function RawInspector() {
  const { activeSession } = useApp();
  const [start, setStart] = useState(0);
  const [startText, setStartText] = useState('0');
  const [rows, setRows] = useState<{ sample: number; value: number }[]>([]);
  const [, force] = useState(0);
  const count = 64;
  const requestId = useRef(0);

  // Cursor A lives in waveformView (outside React); re-render so its row highlights.
  useEffect(() => waveformView.subscribe(() => force((n) => n + 1)), []);

  const load = async (s: number) => {
    const current = ++requestId.current;
    if (!activeSession) return;
    const clamped = Math.max(0, Math.min(Math.floor(s), waveformView.numSamples - count));
    setStart(clamped);
    setStartText(String(clamped));
    try {
      const r = await api.rawWindow(activeSession.id, clamped, clamped + count);
      if (current !== requestId.current) return;
      const packed: number[] = r.digital_packed ?? [];
      setRows(packed.map((v, i) => ({ sample: clamped + i, value: v })));
    } catch {
      if (current !== requestId.current) return;
      setRows([]);
    }
  };

  useEffect(() => {
    load(waveformView.cursorA ?? Math.floor(waveformView.start));
    return () => { requestId.current++; };
  }, [activeSession?.id]);

  if (!activeSession) return <NoSession />;

  const commitStart = (always: boolean) => {
    const n = Number(startText);
    if (startText.trim() === '' || !Number.isFinite(n)) { setStartText(String(start)); return; }
    if (always || n !== start) void load(n);
  };

  const cursor = waveformView.cursorA === null ? null : Math.round(waveformView.cursorA);

  return (
    <div className="panel-body">
      <div className="button-row wrap raw-controls">
        <button aria-label="Previous 64 samples" onClick={() => load(start - count)}>⟨</button>
        <input type="number" value={startText} className="mono" aria-label="Start sample"
          onChange={(e) => setStartText(e.target.value)}
          onBlur={() => commitStart(false)}
          onKeyDown={(e) => { if (e.key === 'Enter') commitStart(true); }} />
        <button aria-label="Next 64 samples" onClick={() => load(start + count)}>⟩</button>
        <button onClick={() => load(waveformView.cursorA ?? 0)}>Go to cursor A</button>
        <button onClick={() => load(Math.floor(waveformView.start))}>Go to view</button>
      </div>
      {!rows.length && (
        <div className="hint">{activeSession.channels.some((c) => c.type === 'digital')
          ? 'No samples in this range.' : 'No digital channels in this capture: Raw data shows the 16 digital inputs.'}</div>
      )}
      <div className="table-scroll" style={{ maxHeight: 320 }}>
        <table className="data-table mono">
          <thead><tr>
            <th>sample</th><th>hex</th>
            <th title="Bit groups, highest channel first"><Nibbles items={NIBBLES} /></th>
          </tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.sample} className={`clickable${r.sample === cursor ? ' raw-cursor-row' : ''}`}
                aria-current={r.sample === cursor ? 'true' : undefined}
                onClick={() => waveformView.jumpTo(r.sample)}>
                <td>{r.sample}</td>
                <td>0x{r.value.toString(16).toUpperCase().padStart(4, '0')}</td>
                <td className="raw-bits"><Nibbles
                  items={r.value.toString(2).padStart(16, '0').match(/.{1,4}/g)!} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
