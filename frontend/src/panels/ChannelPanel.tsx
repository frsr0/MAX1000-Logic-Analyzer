// Channel management: show/hide, rename, colour, reorder, solo, bus grouping,
// derived (filtered/threshold) and analog math channels. Rows are grouped by
// type; the order array stays global.
import { NoSession } from './NoSession';
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { ChannelInfo } from '../api/types';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';

const PALETTE = ['#4fc3f7', '#81c784', '#ffb74d', '#e57373', '#ba68c8',
  '#4db6ac', '#fff176', '#90a4ae', '#f06292', '#aed581'];

const VOLTS_PER_DIV = [0.1, 0.2, 0.5, 1, 2];

const LAYOUTS_KEY = 'msa_channel_layouts';

interface SavedLayout {
  channels: { id: string; enabled: boolean; color?: string | null; name: string }[];
  buses: { name: string; members: string[]; display_base: ChannelInfo['display_base'] }[];
}

/** Saved layouts by name. Layouts saved before buses were included are a bare channel array. */
function readLayouts(): Record<string, SavedLayout> {
  const raw = JSON.parse(localStorage.getItem(LAYOUTS_KEY) ?? '{}') as Record<string, SavedLayout | SavedLayout['channels']>;
  const out: Record<string, SavedLayout> = {};
  for (const [name, saved] of Object.entries(raw)) {
    out[name] = Array.isArray(saved) ? { channels: saved, buses: [] } : saved;
  }
  return out;
}

function writeLayouts(layouts: Record<string, SavedLayout>) {
  localStorage.setItem(LAYOUTS_KEY, JSON.stringify(layouts));
}

/** Ids of digital lines the open capture never changes, kept current as data loads. */
function useIdleIds(channels: ChannelInfo[] | undefined): ReadonlySet<string> {
  const compute = () => (channels ?? []).filter((c) => waveformView.isIdle(c)).map((c) => c.id).join(',');
  const [key, setKey] = useState(compute);
  useEffect(() => {
    setKey(compute());
    return waveformView.subscribe(() => setKey(compute()));
  }, [channels]);
  return new Set(key ? key.split(',') : []);
}

export function ChannelPanel() {
  const { activeSession, refreshActiveSession, toast } = useApp();
  const [busName, setBusName] = useState('BUS0');
  const [busMembers, setBusMembers] = useState<string[]>([]);
  const [deriveSource, setDeriveSource] = useState('d0');
  const [deriveKind, setDeriveKind] = useState('min_pulse');
  const [deriveParam, setDeriveParam] = useState(3);
  const [math, setMath] = useState({ a: '', b: '', kind: 'subtract', gain: '1', units: 'V', name: '' });
  const [dragIndex, setDragIndex] = useState<number | null>(null);
  const [layoutName, setLayoutName] = useState('default');
  const [layouts, setLayouts] = useState(readLayouts);
  const [appliedLayout, setAppliedLayout] = useState('');
  const idleIds = useIdleIds(activeSession?.channels);

  if (!activeSession) return <NoSession />;
  const channels = activeSession.channels;

  const patchChannels = async (updates: Partial<ChannelInfo>[]) => {
    try {
      await api.patchSession(activeSession.id, { channels: updates });
      await refreshActiveSession();
      waveformView.requestFetch(0);
      waveformView.notify();
    } catch (e: any) {
      toast('error', e.message);
    }
  };

  // Reordering is global (the order array is the whole channel list), but a
  // move button swaps a channel with its neighbour inside the same group.
  const neighbour = (idx: number, dir: -1 | 1): number => {
    for (let j = idx + dir; j >= 0 && j < channels.length; j += dir) {
      if (channels[j].type === channels[idx].type) return j;
    }
    return -1;
  };
  const swap = (idx: number, j: number) => {
    const order = [...channels];
    [order[idx], order[j]] = [order[j], order[idx]];
    patchChannels(order.map((c) => ({ id: c.id })));
  };

  const solo = (id: string) => {
    patchChannels(channels.map((c) => ({ id: c.id, enabled: c.id === id })));
  };

  const allOn = () => patchChannels(channels.map((c) => ({ id: c.id, enabled: true })));
  const setGroupEnabled = (type: ChannelInfo['type'], enabled: boolean) =>
    patchChannels(channels.filter((c) => c.type === type).map((c) => ({ id: c.id, enabled })));
  const setGroupVisible = (type: ChannelInfo['type'] | 'all') =>
    patchChannels(channels.map((c) => ({ id: c.id, enabled: type === 'all' || c.type === type })));
  const saveLayout = () => {
    const name = layoutName || 'default';
    const next = readLayouts();
    const existed = name in next;
    next[name] = {
      channels: channels.filter((c) => c.type !== 'bus')
        .map((c) => ({ id: c.id, enabled: c.enabled, color: c.color, name: c.name })),
      buses: channels.filter((c) => c.type === 'bus')
        .map((c) => ({ name: c.name, members: c.members, display_base: c.display_base })),
    };
    writeLayouts(next);
    setLayouts(next);
    setAppliedLayout(name);
    toast('success', existed ? `Layout '${name}' updated` : `Channel layout '${name}' saved`);
  };
  const applyLayout = async (name: string) => {
    setAppliedLayout(name);
    const saved = layouts[name];
    if (!saved) return;
    const have = new Set(channels.map((c) => c.id));
    await patchChannels(saved.channels.filter((c) => have.has(c.id))
      .map((c) => ({ id: c.id, enabled: c.enabled, color: c.color, name: c.name })));
    // Buses are re-created when their members exist and no equal bus is there already.
    const usable = new Set(channels.filter((c) => c.type === 'digital' || c.type === 'derived').map((c) => c.id));
    const missing = saved.buses.filter((b) => b.members.every((m) => usable.has(m))
      && !channels.some((c) => c.type === 'bus' && c.name === b.name
        && c.members.join(',') === b.members.join(',')));
    if (missing.length === 0) return;
    try {
      for (const b of missing) await api.addBus(activeSession.id, b.name, b.members, b.display_base);
      await refreshActiveSession();
      waveformView.notify();
    } catch (e: any) {
      toast('error', e.message);
    }
  };
  const deleteLayout = (name: string) => {
    const next = readLayouts();
    delete next[name];
    writeLayouts(next);
    setLayouts(next);
    setAppliedLayout('');
    toast('success', `Layout '${name}' deleted`);
  };
  const dropChannel = (target: number) => {
    if (dragIndex === null || dragIndex === target) return;
    const order = [...channels];
    const [moved] = order.splice(dragIndex, 1);
    order.splice(target, 0, moved);
    setDragIndex(null);
    patchChannels(order.map((c) => ({ id: c.id })));
  };

  const addDerived = async () => {
    const derive: Record<string, unknown> = { kind: deriveKind };
    if (deriveKind === 'debounce') derive.hold = deriveParam;
    if (deriveKind === 'min_pulse') derive.min_width = deriveParam;
    if (deriveKind === 'glitch_suppress') derive.max_glitch = deriveParam;
    if (deriveKind === 'threshold') derive.level = deriveParam;
    if (['moving_average', 'median'].includes(deriveKind)) derive.window = deriveParam;
    if (['lowpass', 'highpass'].includes(deriveKind)) derive.cutoff_hz = deriveParam;
    try {
      await api.addDerivedChannel(activeSession.id, deriveSource, derive);
      await refreshActiveSession();
      waveformView.requestFetch(0);
      toast('success', 'Derived channel added (raw data unchanged)');
    } catch (e: any) {
      toast('error', e.message);
    }
  };

  const addMath = async () => {
    // An empty gain or unit is left to the backend's default (1, V).
    const derive: Record<string, unknown> = { kind: math.kind, source2: mathB };
    if (math.gain.trim()) derive.gain = Number(math.gain);
    if (math.units.trim()) derive.units = math.units.trim();
    try {
      await api.addDerivedChannel(activeSession.id, mathA, derive, math.name.trim() || undefined);
      await refreshActiveSession();
      waveformView.requestFetch(0);
      waveformView.notify();
      setMath({ ...math, name: '' });
      toast('success', 'Math channel added (raw data unchanged)');
    } catch (e: any) {
      toast('error', e.message);
    }
  };

  const createBus = async () => {
    if (busMembers.length < 2) {
      toast('warning', 'Pick 2 or more members (bit 0 first)');
      return;
    }
    try {
      await api.addBus(activeSession.id, busName, busMembers);
      await refreshActiveSession();
      waveformView.notify();
      toast('success', `Bus ${busName} added`);
    } catch (e: any) {
      toast('error', e.message);
    }
  };

  const digitalIds = channels.filter((c) => c.type === 'digital').map((c) => c.id);
  const analogIds = channels.filter((c) => c.type === 'analog').map((c) => c.id);

  // A and B are always two different inputs, whatever was picked before.
  const mathA = analogIds.includes(math.a) ? math.a : analogIds[0];
  const mathBChoices = analogIds.filter((id) => id !== mathA);
  const mathB = mathBChoices.includes(math.b) ? math.b : mathBChoices[0];
  const nameOf = (id: string) => channels.find((c) => c.id === id)!.name;

  const GROUPS: { type: ChannelInfo['type']; title: string; noun: string }[] = [
    { type: 'digital', title: 'Digital', noun: 'digital' },
    { type: 'analog', title: 'Analog', noun: 'analog' },
    { type: 'derived', title: 'Filtered', noun: 'filtered' },
    { type: 'bus', title: 'Bus', noun: 'bus' },
    { type: 'decoder', title: 'Decoder', noun: 'decoder' },
  ];

  const renderRow = (ch: ChannelInfo, idx: number) => {
    const up = neighbour(idx, -1);
    const down = neighbour(idx, 1);
    const pin = [ch.header, ch.fpga_pin].filter(Boolean).join(' · ');
    return (
      <div key={ch.id} draggable onDragStart={() => setDragIndex(idx)}
        onDragOver={(e) => e.preventDefault()} onDrop={() => dropChannel(idx)}
        className={`channel-row ${ch.type === 'analog' ? 'analog' : ''} ${ch.enabled ? '' : 'disabled'} ${dragIndex === idx ? 'dragging' : ''}`}>
        <span className="ch-handle" aria-hidden="true" title="Drag to reorder">⋮⋮</span>
        <input type="checkbox" checked={ch.enabled} aria-label={`Show ${ch.id}`} title="show/hide"
          onChange={(e) => patchChannels([{ id: ch.id, enabled: e.target.checked }])} />
        <input type="color" value={ch.color ?? PALETTE[idx % PALETTE.length]} aria-label={`Colour of ${ch.id}`}
          onChange={(e) => patchChannels([{ id: ch.id, color: e.target.value }])} />
        <input className="ch-name" defaultValue={ch.name} key={`${ch.id}:${ch.name}`} aria-label={`Name of ${ch.id}`}
          onBlur={(e) => e.target.value !== ch.name
            && patchChannels([{ id: ch.id, name: e.target.value }])} />
        {ch.type === 'analog' && <span className="ch-break" aria-hidden="true" />}
        {idleIds.has(ch.id) && (
          <span className="ch-idle" title={`${ch.id} never changes level in this capture`}>idle</span>
        )}
        {pin && <span className="ch-pin hint mono" title={pin}>{pin}</span>}
        {ch.type === 'analog' && (
          <select value={ch.volts_per_div} aria-label={`Volts per division for ${ch.id}`}
            onChange={(e) => patchChannels([{ id: ch.id, volts_per_div: Number(e.target.value) }])}>
            {(VOLTS_PER_DIV.includes(ch.volts_per_div) ? VOLTS_PER_DIV
              : [...VOLTS_PER_DIV, ch.volts_per_div].sort((x, y) => x - y))
              .map((v) => <option key={v} value={v}>{v} {ch.units || 'V'}/div</option>)}
          </select>
        )}
        <button className="ch-btn" aria-label={`Solo ${ch.id}`} title={`Show only ${ch.id}`}
          onClick={() => solo(ch.id)}>S</button>
        <button className="ch-btn" aria-label={`Move ${ch.id} up`} title={`Move ${ch.id} up`}
          disabled={up < 0} onClick={() => swap(idx, up)}>▲</button>
        <button className="ch-btn" aria-label={`Move ${ch.id} down`} title={`Move ${ch.id} down`}
          disabled={down < 0} onClick={() => swap(idx, down)}>▼</button>
      </div>
    );
  };

  return (
    <div className="panel-body channel-panel">
      <details className="advanced-options">
        <summary>Add filtered channel</summary>
        <div className="advanced-options-body">
          <div className="hint">Filters never modify raw data - they create new channels.</div>
          <label className="field">
            <span>Source</span>
            <select value={deriveSource} onChange={(e) => setDeriveSource(e.target.value)}>
              {digitalIds.map((id) => <option key={id} value={id}>{id}</option>)}
              {analogIds.map((id) => <option key={id} value={id}>{id} (analog)</option>)}
            </select>
          </label>
          <label className="field">
            <span>Filter</span>
            <select value={deriveKind} onChange={(e) => setDeriveKind(e.target.value)}>
              <option value="majority3">3-sample majority</option>
              <option value="debounce">Debounce (hold N)</option>
              <option value="min_pulse">Min pulse width</option>
              <option value="glitch_suppress">Glitch suppression</option>
              {analogIds.includes(deriveSource) && <option value="threshold">Analog threshold</option>}
              {analogIds.includes(deriveSource) && <option value="moving_average">Analog moving average</option>}
              {analogIds.includes(deriveSource) && <option value="median">Analog median</option>}
              {analogIds.includes(deriveSource) && <option value="lowpass">Analog low-pass</option>}
              {analogIds.includes(deriveSource) && <option value="highpass">Analog high-pass</option>}
            </select>
          </label>
          {deriveKind !== 'majority3' && (
            <label className="field">
              <span>{deriveKind === 'threshold' ? 'Level (V)' : ['lowpass', 'highpass'].includes(deriveKind) ? 'Cutoff (Hz)' : 'Samples'}</span>
              <input type="number" step={deriveKind === 'threshold' ? 0.05 : 1}
                value={deriveParam} onChange={(e) => setDeriveParam(Number(e.target.value))} />
            </label>
          )}
          <button className="primary" onClick={addDerived}>Add filtered channel</button>
        </div>
      </details>

      <details className="advanced-options">
        <summary>Math</summary>
        <div className="advanced-options-body">
          {analogIds.length < 2 ? <div className="hint">Math needs two analog inputs.</div> : <>
            <label className="field">
              <span>Channel A</span>
              <select value={mathA} onChange={(e) => setMath({ ...math, a: e.target.value })}>
                {analogIds.map((id) => <option key={id} value={id}>{id} ({nameOf(id)})</option>)}
              </select>
            </label>
            <label className="field">
              <span>Operation</span>
              <select value={math.kind} onChange={(e) => setMath({ ...math, kind: e.target.value })}>
                <option value="subtract">A - B</option>
                <option value="add">A + B</option>
              </select>
            </label>
            <label className="field">
              <span>Channel B</span>
              <select value={mathB} onChange={(e) => setMath({ ...math, b: e.target.value })}>
                {mathBChoices.map((id) => <option key={id} value={id}>{id} ({nameOf(id)})</option>)}
              </select>
            </label>
            <div className="field-pair">
              <label className="field">
                <span>Gain</span>
                <input type="number" step="any" placeholder="1" value={math.gain}
                  onChange={(e) => setMath({ ...math, gain: e.target.value })} />
              </label>
              <label className="field">
                <span>Units</span>
                <input maxLength={8} placeholder="V" value={math.units}
                  onChange={(e) => setMath({ ...math, units: e.target.value })} />
              </label>
            </div>
            <label className="field">
              <span>Math channel name</span>
              <input placeholder="automatic" value={math.name}
                onChange={(e) => setMath({ ...math, name: e.target.value })} />
            </label>
            <div className="hint">The ADC reads one input at a time, so A and B are not from the same instant (about 1 to 3 µs apart on FPGA image 7 and later).</div>
            <button className="primary" onClick={addMath}>Add math channel</button>
          </>}
        </div>
      </details>

      <details className="advanced-options">
        <summary>Group channels as a bus</summary>
        <div className="advanced-options-body">
          <label className="field">
            <span>Bus name</span>
            <input value={busName} onChange={(e) => setBusName(e.target.value)} />
          </label>
          <div className="field">
            <span>Members (bit 0 first)</span>
            <div className="bus-members">
              {digitalIds.map((id) => (
                <label key={id} className="chip">
                  <input type="checkbox" checked={busMembers.includes(id)}
                    onChange={(e) => setBusMembers(e.target.checked
                      ? [...busMembers, id] : busMembers.filter((m) => m !== id))} />
                  {id}
                </label>
              ))}
            </div>
          </div>
          <button onClick={createBus}>Create bus</button>
        </div>
      </details>

      <details className="advanced-options">
        <summary>Saved layouts</summary>
        <div className="advanced-options-body">
          <label className="field">
            <span>Layout name</span>
            <input value={layoutName} aria-label="Channel layout name" placeholder="layout name"
              onChange={(e) => setLayoutName(e.target.value)} />
          </label>
          <div className="button-row">
            <button onClick={saveLayout}>Save layout</button>
          </div>
          {Object.keys(layouts).length > 0 && (
            <div className="field">
              <label className="field">
                <span>Apply layout</span>
                <select value={appliedLayout} aria-label="Apply layout"
                  onChange={(e) => applyLayout(e.target.value)}>
                  <option value="">Choose a saved layout</option>
                  {Object.keys(layouts).map((n) => <option key={n} value={n}>{n}</option>)}
                </select>
              </label>
              {appliedLayout && (
                <button aria-label={`Delete layout ${appliedLayout}`}
                  onClick={() => deleteLayout(appliedLayout)}>Delete layout</button>
              )}
            </div>
          )}
        </div>
      </details>

      <div className="channel-show-row" role="group" aria-label="Show channels">
        <span className="hint">Show:</span>
        <button className="ch-filter" aria-label="Show all" onClick={allOn}>All</button>
        <button className="ch-filter" onClick={() => setGroupVisible('digital')}>Digital only</button>
        <button className="ch-filter" onClick={() => setGroupVisible('analog')}>Analog only</button>
      </div>

      {GROUPS.map((g) => {
        const members = channels.map((c, idx) => ({ c, idx })).filter(({ c }) => c.type === g.type);
        if (members.length === 0) return null;
        const allVisible = members.every(({ c }) => c.enabled);
        return (
          <section key={g.type} className="channel-group" aria-label={`${g.title} channels`}>
            <div className="channel-group-head">
              <h4>{g.title} <span className="hint">({members.length})</span></h4>
              <button className="ch-filter" aria-label={`${allVisible ? 'Hide' : 'Show'} all ${g.noun} channels`}
                onClick={() => setGroupEnabled(g.type, !allVisible)}>{allVisible ? 'Hide all' : 'Show all'}</button>
            </div>
            <div className="channel-list">
              {members.map(({ c, idx }) => renderRow(c, idx))}
            </div>
          </section>
        );
      })}
    </div>
  );
}
