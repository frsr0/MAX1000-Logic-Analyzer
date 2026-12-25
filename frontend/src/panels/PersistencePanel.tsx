// Settings of the persistence display; the picture itself is a main-view tab.
import { useEffect, useState } from 'react';
import type { TriggerEdge } from '../api/client';
import { useApp } from '../state/appStore';
import { useAnalysisViews, type PersistenceTab } from '../state/analysisViews';
import { NoSession } from './NoSession';
import type { Fade, PersistenceSettings } from './charts/persistenceData';

const DEFAULTS: PersistenceSettings = { channel: '', trigger: '', edge: 'rising', beforeMs: '', afterMs: '',
  level: '', fade: '5' };

export function PersistencePanel() {
  const { activeSession } = useApp();
  const views = useAnalysisViews((state) => state.views);
  const show = useAnalysisViews((state) => state.show);
  const replace = useAnalysisViews((state) => state.replace);
  const [draft, setDraft] = useState(DEFAULTS);
  useEffect(() => { setDraft(DEFAULTS); }, [activeSession?.id]);

  if (!activeSession) return <NoSession />;
  const all = activeSession.channels;
  const digital = all.filter((c) => c.type === 'digital' || c.type === 'derived');
  const analog = all.filter((c) => c.type === 'analog');
  const channels = [...digital, ...analog];
  if (!channels.length) return <div className="panel-body hint">No digital or analog channels in this capture.</div>;

  const open = views.find((v): v is PersistenceTab => v.kind === 'persistence' && v.sessionId === activeSession.id);
  const stored = open?.settings ?? draft;
  const known = (id: string) => channels.some((c) => c.id === id);
  const settings = { ...stored, channel: known(stored.channel) ? stored.channel : channels[0].id,
    trigger: known(stored.trigger) ? stored.trigger : '' };
  const source = analog.find((c) => c.id === (settings.trigger || settings.channel));
  const tab = (next: PersistenceSettings): PersistenceTab => ({ id: 'persistence', kind: 'persistence',
    title: `Persistence: ${next.channel}`, sessionId: activeSession.id, sampleRate: activeSession.sample_rate,
    settings: next });
  // An open picture follows the fields at once.
  const patch = (change: Partial<PersistenceSettings>) => {
    const next = { ...settings, ...change };
    setDraft(next);
    if (open) replace(tab(next));
  };
  const options = <>
    {digital.length > 0 && <optgroup label="Digital">
      {digital.map((c) => <option key={c.id} value={c.id}>{c.id} ({c.name})</option>)}
    </optgroup>}
    {analog.length > 0 && <optgroup label="Analog">
      {analog.map((c) => <option key={c.id} value={c.id}>{c.id} ({c.name})</option>)}
    </optgroup>}
  </>;

  return <div className="panel-body">
    <div className="hint">Overlay every pass of a signal, aligned on a trigger edge, as a density picture. Live keeps adding passes.</div>
    <label className="field"><span>Channel</span>
      <select value={settings.channel} onChange={(e) => patch({ channel: e.target.value })}>{options}</select>
    </label>
    <label className="field"><span>Trigger channel</span>
      <select value={settings.trigger} onChange={(e) => patch({ trigger: e.target.value, level: '' })}>
        <option value="">Same as channel</option>
        {options}
      </select>
    </label>
    <label className="field"><span>Trigger edge</span>
      <select value={settings.edge} onChange={(e) => patch({ edge: e.target.value as TriggerEdge })}>
        <option value="rising">Rising</option>
        <option value="falling">Falling</option>
      </select>
    </label>
    {source && <label className="field"><span>Trigger level ({source.units || 'V'})</span>
      <input type="number" step="any" placeholder={String(source.threshold)} value={settings.level}
        onChange={(e) => patch({ level: e.target.value })} />
    </label>}
    <div className="field-pair">
      <label className="field"><span>Before trigger (ms)</span>
        <input type="number" min={0} step="any" placeholder="auto" value={settings.beforeMs}
          onChange={(e) => patch({ beforeMs: e.target.value })} />
      </label>
      <label className="field"><span>After trigger (ms)</span>
        <input type="number" min={0} step="any" placeholder="auto" value={settings.afterMs}
          onChange={(e) => patch({ afterMs: e.target.value })} />
      </label>
    </div>
    <label className="field"><span>Fade (Live)</span>
      <select value={settings.fade} onChange={(e) => patch({ fade: e.target.value as Fade })}>
        <option value="off">Off (this capture only)</option>
        <option value="1">1 s</option>
        <option value="5">5 s</option>
        <option value="inf">Infinite</option>
      </select>
    </label>
    <button className="primary" onClick={() => show(open ?? tab(settings))}>Show persistence</button>
  </div>;
}
