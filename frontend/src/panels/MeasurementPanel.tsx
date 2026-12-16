// Measurements: add typed measurements over capture/cursors/selection,
// live recompute when cursors move.
import { NoSession } from './NoSession';
import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { fmtTime } from '../waveform/renderer';

function fmtValue(result: Record<string, any> | null | undefined): string {
  if (!result) return '—';
  const v = result.value;
  if (v === null || v === undefined) return result.note ?? 'n/a';
  const unit = result.unit ?? '';
  if (typeof v !== 'number') return String(v);
  if (unit === 's') return fmtTime(v);
  if (unit === 'Hz') {
    if (v >= 1e6) return `${(v / 1e6).toFixed(4)} MHz`;
    if (v >= 1e3) return `${(v / 1e3).toFixed(4)} kHz`;
    return `${v.toFixed(2)} Hz`;
  }
  const s = Math.abs(v) >= 1000 ? v.toLocaleString(undefined, { maximumFractionDigits: 1 })
    : v.toPrecision(5);
  return `${s} ${unit}`.trim();
}

const SCOPE_LABELS: Record<string, string> = {
  capture: 'Whole capture',
  cursors: 'Between cursors',
  region: 'Selected region',
};

export function MeasurementPanel() {
  const { activeSession, refreshActiveSession, measurementTypes, toast } = useApp();
  const [typeId, setTypeId] = useState('dig_frequency');
  const [channel, setChannel] = useState('d0');
  const [channelB, setChannelB] = useState('d1');
  const [scope, setScope] = useState<'capture' | 'cursors' | 'region'>('capture');
  const lastCursors = useRef<string>('');

  // live recalculation when cursors move
  useEffect(() => {
    if (!activeSession) return;
    const unsub = waveformView.subscribe(() => {
      const a = waveformView.cursorA;
      const b = waveformView.cursorB;
      if (a === null || b === null) return;
      const key = `${a}:${b}`;
      if (key === lastCursors.current) return;
      lastCursors.current = key;
      if (!activeSession.measurements.some((m) => m.scope === 'cursors')) return;
      debounceRecompute(activeSession.id, a, b);
    });
    return unsub;
  }, [activeSession?.id, activeSession?.measurements.length]);

  const recomputeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const debounceRecompute = (sid: string, a: number, b: number) => {
    if (recomputeTimer.current) clearTimeout(recomputeTimer.current);
    recomputeTimer.current = setTimeout(async () => {
      try {
        await api.measurementResults(sid, a, b);
        await refreshActiveSession();
      } catch { /* ignore */ }
    }, 400);
  };
  useEffect(() => () => {
    if (recomputeTimer.current) clearTimeout(recomputeTimer.current);
  }, []);

  if (!activeSession) return <NoSession />;

  const mt = measurementTypes.find((t) => t.id === typeId);
  const channelOptions = activeSession.channels.filter((c) =>
    mt?.category === 'analog' ? c.type === 'analog'
      : mt?.category === 'protocol' ? true
      : c.type === 'digital' || c.type === 'derived');
  // The remembered channel may not exist in this capture or suit this type.
  const noChannel = mt?.category !== 'protocol' && channelOptions.length === 0;
  const pick = (id: string, fallback = 0) => channelOptions.some((c) => c.id === id)
    ? id : channelOptions[Math.min(fallback, channelOptions.length - 1)]?.id ?? id;
  const chA = pick(channel);
  const chB = pick(channelB, 1);

  const selection = waveformView.selectionStart !== null && waveformView.selectionEnd !== null
    ? [Math.floor(Math.min(waveformView.selectionStart, waveformView.selectionEnd)),
       Math.ceil(Math.max(waveformView.selectionStart, waveformView.selectionEnd))]
    : null;

  const add = async () => {
    try {
      await api.addMeasurement(activeSession.id, {
        type: typeId,
        channels: mt?.category === 'protocol' ? [] : [chA, ...(typeId === 'dig_setup_hold' || typeId === 'dig_channel_skew' ? [chB] : [])],
        scope,
        region: scope === 'region' ? selection ?? undefined : undefined,
      });
      await refreshActiveSession();
    } catch (e: any) {
      toast('error', e.message);
    }
  };

  const grouped: Record<string, typeof measurementTypes> = {};
  for (const t of measurementTypes) {
    (grouped[t.category] = grouped[t.category] ?? []).push(t);
  }
  const needsPair = ['dig_setup_hold', 'dig_channel_skew'].includes(typeId);
  const count = activeSession.measurements.length;

  return (
    <div className="panel-body">
      <label className="field">
        <span>Type</span>
        <select value={typeId} onChange={(e) => setTypeId(e.target.value)}>
          {Object.entries(grouped).map(([cat, types]) => (
            <optgroup key={cat} label={cat}>
              {types.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </optgroup>
          ))}
        </select>
      </label>
      <div className="field-pair">
        {mt?.category !== 'protocol' && (
          <label className="field">
            <span>Channel</span>
            <select value={chA} onChange={(e) => setChannel(e.target.value)}>
              {channelOptions.map((c) => <option key={c.id} value={c.id}>{c.id} ({c.name})</option>)}
            </select>
          </label>
        )}
        {needsPair && (
          <label className="field">
            <span>Reference channel</span>
            <select value={chB} onChange={(e) => setChannelB(e.target.value)}>
              {channelOptions.map((c) => <option key={c.id} value={c.id}>{c.id} ({c.name})</option>)}
            </select>
          </label>
        )}
        <label className="field">
          <span>Scope</span>
          <select value={scope} onChange={(e) => setScope(e.target.value as any)}>
            <option value="capture">Whole capture</option>
            <option value="cursors">Between cursors A/B</option>
            <option value="region" disabled={!selection}>Selected region{selection ? '' : ' (none)'}</option>
          </select>
        </label>
      </div>
      {noChannel && (
        <div className="hint">This capture has no {mt?.category === 'analog' ? 'analog' : 'digital'} channel for this measurement.</div>
      )}
      <button className="primary" disabled={noChannel} onClick={add}>Add measurement</button>

      <div className="measure-list-head">
        <h4>{count} measurement{count === 1 ? '' : 's'}</h4>
        <button onClick={async () => {
          const a = waveformView.cursorA;
          const b = waveformView.cursorB;
          await api.measurementResults(activeSession.id,
            a ?? undefined, b ?? undefined);
          await refreshActiveSession();
        }}>↻ Recompute all</button>
      </div>
      {count === 0 && <div className="hint">No measurements yet. Add one above.</div>}
      <div className="measure-list">
        {activeSession.measurements.map((m) => {
          const name = measurementTypes.find((t) => t.id === m.type)?.name ?? m.type;
          const where = m.channels.join(', ') || '—';
          return (
            <div key={m.id} className="measure-row">
              <span className="measure-name">{name}</span>
              <span className="measure-value">{m.error ? '' : fmtValue(m.result)}</span>
              <button className="measure-remove" aria-label={`Remove ${name} on ${where}`}
                onClick={async () => {
                  await api.deleteMeasurement(activeSession.id, m.id);
                  await refreshActiveSession();
                }}>✕</button>
              <span className="measure-sub">{where} · {SCOPE_LABELS[m.scope] ?? m.scope}</span>
              {m.error && <div className="finding error compact">{m.error}</div>}
            </div>
          );
        })}
      </div>
    </div>
  );
}
