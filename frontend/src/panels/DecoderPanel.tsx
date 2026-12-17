// Decoder management: add instance (type → channel roles → settings),
// run / cancel / region decode, status, presets.
import { NoSession } from './NoSession';
import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import type { DecoderInstance, DecoderDescription } from '../api/types';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { plural } from '../format/plural';
import { decoderName } from '../decoders/decoderName';
import { addSuggestedDecoder, describeSuggestion, pendingSuggestions, suggestionChannels, useSuggestions } from '../state/decoderSuggestions';

export function DecoderPanel() {
  const { activeSession, refreshActiveSession, decoderTypes, toast } = useApp();
  const suggestionsBySession = useSuggestions((s) => s.bySession);
  const [adding, setAdding] = useState(false);
  const [typeId, setTypeId] = useState('uart');
  const [channels, setChannels] = useState<Record<string, string>>({});
  const [settings, setSettings] = useState<Record<string, unknown>>({});
  const [, setWaveformVersion] = useState(0);
  const [presetHint, setPresetHint] = useState('');

  // WaveformView is deliberately outside React because it owns large typed
  // arrays. Subscribe here so a rolling/live chunk causes the suggestion to
  // be recomputed from the same payload the user is looking at.
  useEffect(() => waveformView.subscribe(() => setWaveformVersion((v) => v + 1)), []);

  const pollTimer = useRef<ReturnType<typeof setInterval> | null>(null);
  useEffect(() => () => {
    if (pollTimer.current) clearInterval(pollTimer.current);
  }, []);

  if (!activeSession) return <NoSession />;

  const suggestions = pendingSuggestions(activeSession, suggestionsBySession);

  const desc: DecoderDescription | undefined = decoderTypes.find((d) => d.id === typeId);
  const optionsForRole = (types: string[]) => activeSession.channels
    .filter((c) => types.includes(c.type))
    .map((c) => ({
      id: c.id,
      label: `${c.id} (${c.name}${c.type === 'analog' ? ', threshold' : ''})`,
    }));
  const firstRequired = desc?.channels.find((c) => c.required);
  const fallback = firstRequired ? optionsForRole(firstRequired.types)[0]?.id : undefined;
  const effectiveChannels = defaultSingleInputChannel(desc, channels, fallback);

  const selection = waveformView.selectionStart !== null && waveformView.selectionEnd !== null
    ? [Math.floor(Math.min(waveformView.selectionStart, waveformView.selectionEnd)),
       Math.ceil(Math.max(waveformView.selectionStart, waveformView.selectionEnd))]
    : null;

  const add = async (region?: number[]) => {
    if (!desc) return;
    const missing = desc.channels.filter((c) => c.required && !effectiveChannels[c.role]);
    if (missing.length && !desc.consumes) {
      toast('warning', `Assign channels: ${missing.map((m) => m.name).join(', ')}`);
      return;
    }
    try {
      await api.addDecoder(activeSession.id, {
        decoder_id: typeId, channels: effectiveChannels, settings, region,
      });
      await refreshActiveSession();
      setAdding(false);
      setChannels({});
      setSettings({});
      setPresetHint('');
      pollUntilDone();
    } catch (e: any) {
      toast('error', e.message);
    }
  };

  const pollUntilDone = () => {
    // decoder_complete also arrives via WS; poll as a fallback
    if (pollTimer.current) clearInterval(pollTimer.current);
    let n = 0;
    const t = setInterval(async () => {
      await refreshActiveSession();
      waveformView.decodersVersion++;
      waveformView.requestAnnotations(0);
      const s = useApp.getState().activeSession;
      if (!s || !s.decoders.some((d) => d.status === 'running') || ++n > 60) {
        clearInterval(t);
        if (pollTimer.current === t) pollTimer.current = null;
      }
    }, 700);
    pollTimer.current = t;
  };

  const run = async (decId: string, region?: number[]) => {
    try {
      await api.runDecoder(activeSession.id, decId, region);
      pollUntilDone();
    } catch (e: any) { toast('error', e.message); }
  };

  const tryAutoBaud = async (inst: DecoderInstance) => {
    try {
      await api.patchDecoder(activeSession.id, inst.id, { settings: { auto_baud: true } });
      await run(inst.id);
    } catch (e: any) { toast('error', e.message); }
  };

  const savePreset = (decId: string) => {
    const inst = activeSession.decoders.find((d) => d.id === decId);
    if (!inst) return;
    const presets = readPresets();
    presets.push({ name: presetName(inst, decoderTypes),
      decoder_id: inst.decoder_id, channels: inst.channels, settings: inst.settings });
    localStorage.setItem(PRESET_KEY, JSON.stringify(presets));
    toast('success', 'Preset saved \u2014 apply it from Apply preset');
  };

  // Fill the add form from a saved preset. Channels this capture does not have
  // are left empty (the user picks them); the user still presses Add.
  const applyPreset = (preset: DecoderPreset) => {
    const known = new Set(activeSession.channels.map((c) => c.id));
    const kept: Record<string, string> = {};
    const dropped: string[] = [];
    for (const [role, id] of Object.entries(preset.channels ?? {})) {
      if (known.has(id)) kept[role] = id;
      else dropped.push(id);
    }
    setTypeId(preset.decoder_id);
    setChannels(kept);
    setSettings(preset.settings ?? {});
    setPresetHint(dropped.length
      ? `${dropped.map((id) => `Channel ${id}`).join(', ')} ${dropped.length === 1 ? "isn't" : "aren't"} in this capture \u2014 pick ${dropped.length === 1 ? 'one' : 'others'}.`
      : '');
  };
  const presets = adding ? readPresets() : [];

  return (
    <div className="panel-body">
      {suggestions.map((suggestion) => (
        <div key={`${suggestion.decoder_id}:${Object.values(suggestion.channels).join(',')}`}
          className="finding info" role="status">
          <strong>Suggested protocol: {describeSuggestion(suggestion, activeSession.channels)}</strong>
          <span> {suggestion.reason} </span>
          <button className="link-button"
            aria-label={`Add and decode ${suggestion.name} on ${suggestionChannels(suggestion).join(', ')}`}
            onClick={async () => {
            await addSuggestedDecoder(activeSession.id, suggestion);
          }}>Add and decode {suggestion.name}</button>
          {' '}
          <button className="link-button"
            aria-label={`Configure ${suggestion.name} on ${suggestionChannels(suggestion).join(', ')}`}
            onClick={() => {
            setTypeId(suggestion.decoder_id);
            setChannels(suggestion.channels);
            setSettings(suggestion.settings);
            setAdding(true);
          }}>Configure {suggestion.name}</button>
        </div>
      ))}
      {activeSession.decoders.map((d) => {
        const name = decoderName(d, decoderTypes);
        return (
        <div key={d.id} className="decoder-card">
          <div className="decoder-head">
            <input type="checkbox" checked={d.enabled} aria-label={`Enable ${name}`}
              title={`Show ${name} annotations on the waveform`}
              onChange={async (e) => {
                await api.patchDecoder(activeSession.id, d.id, { enabled: e.target.checked });
                await refreshActiveSession();
                waveformView.requestAnnotations(0);
              }} />
            <strong>{name}</strong>
            <span className={`status status-${d.status}`}>{d.status}</span>
            <span className="hint">{plural(d.event_count, 'event')}{d.quality_score != null
              ? ` · quality ${(d.quality_score * 100).toFixed(0)}%` : ''}</span>
          </div>
          <div className="hint decoder-mapping">
            {Object.entries(d.channels).map(([r, c]) => `${r} = ${c}`).join(' · ')}
            {d.region ? ` · samples ${d.region[0]}–${d.region[1]}` : ''}
          </div>
          {d.error && <div className="finding error">{d.error}</div>}
          {wrongBaudLikely(d) && (
            <div className="finding info" role="status">
              <span>{d.event_count ? 'Many of these bytes have errors' : 'Nothing was decoded'}: the baud rate may be wrong. </span>
              <button className="link-button" onClick={() => void tryAutoBaud(d)}>Try Auto-baud</button>
            </div>
          )}
          <div className="button-row">
            <button className="primary" aria-label={`Run decoder ${name}`}
              onClick={() => run(d.id)}>Run</button>
            {selection && (
              <button aria-label={`Run decoder ${name} on selection`}
                onClick={() => run(d.id, selection)}>Run on selection</button>
            )}
            {d.status === 'running' && (
              <button aria-label={`Cancel decoder ${name}`}
                onClick={() => api.cancelDecoder(activeSession.id, d.id)}>Cancel</button>
            )}
            <button aria-label={`Save as preset: ${name}`}
              title="Save this decoder's channels and settings as a preset (listed on the Settings page)"
              onClick={() => savePreset(d.id)}>Save as preset</button>
            <button className="danger" aria-label={`Remove decoder ${name}`}
              onClick={async () => {
                await api.deleteDecoder(activeSession.id, d.id);
                await refreshActiveSession();
                waveformView.requestAnnotations(0);
              }}>Remove</button>
          </div>
        </div>
        );
      })}

      {!adding ? (
        <button className="primary" onClick={() => setAdding(true)}>+ Add decoder</button>
      ) : (
        <div className="decoder-card">
          <h4 className="decoder-add-title">Add decoder</h4>
          {presets.length > 0 && (
            <label className="field">
              <span>Apply preset</span>
              <select value="" onChange={(e) => {
                if (e.target.value !== '') applyPreset(presets[Number(e.target.value)]);
              }}>
                <option value="">Choose a saved preset</option>
                {presets.map((p, i) => <option key={i} value={i}>{p.name}</option>)}
              </select>
            </label>
          )}
          {presetHint && <div className="hint" role="status">{presetHint}</div>}
          <label className="field">
            <span>Decoder</span>
            <select value={typeId} onChange={(e) => { setTypeId(e.target.value); setChannels({}); setSettings({}); setPresetHint(''); }}>
              {decoderTypes.map((d) => (
                <option key={d.id} value={d.id}>{d.name}{d.consumes ? ` (on ${d.consumes})` : ''}</option>
              ))}
            </select>
          </label>
          {desc?.consumes && (
            <div className="hint">Stacked decoder — needs a completed '{desc.consumes}' run on this session.</div>
          )}
          {desc?.channels.filter((c) => !c.role.startsWith('bit') || parseInt(c.role.slice(3)) < 8).map((c) => (
            <label key={c.role} className="field">
              <span>{c.name}{c.required ? ' *' : ''}</span>
              <select value={effectiveChannels[c.role] ?? ''}
                onChange={(e) => setChannels({ ...channels, [c.role]: e.target.value })}>
                <option value="">—</option>
                {optionsForRole(c.types).map((o) => (
                  <option key={o.id} value={o.id}>{o.label}</option>
                ))}
              </select>
            </label>
          ))}
          {desc?.settings.map((s) => (
            <label key={s.key} className="field">
              <span>{s.name}</span>
              {s.type === 'enum' ? (
                <select value={String(settings[s.key] ?? s.default)}
                  onChange={(e) => setSettings({ ...settings, [s.key]: parseEnum(e.target.value, s.options) })}>
                  {s.options?.map((o) => <option key={String(o)} value={String(o)}>{String(o)}</option>)}
                </select>
              ) : s.type === 'bool' ? (
                <input type="checkbox" checked={Boolean(settings[s.key] ?? s.default)}
                  onChange={(e) => setSettings({ ...settings, [s.key]: e.target.checked })} />
              ) : (
                <input type={s.type === 'str' ? 'text' : 'number'}
                  value={String(settings[s.key] ?? s.default ?? '')}
                  onChange={(e) => setSettings({
                    ...settings,
                    [s.key]: s.type === 'str' ? e.target.value : Number(e.target.value),
                  })} />
              )}
            </label>
          ))}
          {typeId === 'uart' && !settings.auto_baud && (
            <div className="hint">Not sure of the baud rate? Tick Auto-baud.</div>
          )}
          <div className="button-row">
            <button className="primary" onClick={() => add()}>Add & run</button>
            {selection && <button onClick={() => add(selection)}>Add & run on selection</button>}
            <button aria-label="Cancel adding decoder" onClick={() => setAdding(false)}>Cancel</button>
          </div>
        </div>
      )}
    </div>
  );
}

const PRESET_KEY = 'msa_decoder_presets';

export type DecoderPreset = {
  name: string; decoder_id: string; channels: Record<string, string>; settings: Record<string, unknown>;
};

function readPresets(): DecoderPreset[] {
  return JSON.parse(localStorage.getItem(PRESET_KEY) ?? '[]');
}

/** "UART \u00b7 rx=d3 \u00b7 9600 Bd": decoder name, its channels, and the baud when it has one. */
export function presetName(inst: DecoderInstance, types: DecoderDescription[]): string {
  const channels = Object.entries(inst.channels).filter(([, id]) => id).map(([r, id]) => `${r}=${id}`);
  const baud = inst.settings.baud;
  return [types.find((t) => t.id === inst.decoder_id)?.name || inst.decoder_id,
    channels.join(', '), baud !== undefined && baud !== null ? `${baud} Bd` : '']
    .filter(Boolean).join(' \u00b7 ');
}

/** A finished UART decode that mostly failed, with a fixed baud rate. */
function wrongBaudLikely(inst: DecoderInstance): boolean {
  return inst.decoder_id === 'uart' && inst.status === 'done' && !inst.settings.auto_baud
    && (inst.event_count === 0 || (inst.quality_score ?? 1) < 0.9);
}

function parseEnum(value: string, options?: any[] | null) {
  const match = options?.find((o) => String(o) === value);
  return match !== undefined ? match : value;
}

function defaultSingleInputChannel(
  desc: DecoderDescription | undefined,
  channels: Record<string, string>,
  fallback?: string,
) {
  if (!desc || desc.consumes || !fallback) return channels;
  const required = desc.channels.filter((c) => c.required);
  if (required.length !== 1 || channels[required[0].role]) return channels;
  return { ...channels, [required[0].role]: fallback };
}
