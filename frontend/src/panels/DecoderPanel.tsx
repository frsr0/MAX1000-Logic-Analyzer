// Decoder management: add instance (type → channel roles → settings),
// run / cancel / region decode, status, presets.
import { NoSession } from './NoSession';
import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import type { WaveformPayload } from '../api/binary';
import type { DecoderInstance, DecoderDescription } from '../api/types';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { plural } from '../format/plural';

export function DecoderPanel() {
  const { activeSession, refreshActiveSession, decoderTypes, toast } = useApp();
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

  const suggestions = suggestProtocols(activeSession, waveformView.payload);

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
        <div key={suggestion.id} className="finding info" role="status">
          <strong>Suggested protocol: {suggestion.name}</strong>
          <span> {suggestion.reason}</span>
          {!activeSession.decoders.some((d) => d.decoder_id === suggestion.id) && (
            <button className="link-button" onClick={() => {
              setTypeId(suggestion.id);
              setChannels(suggestion.channels);
              setSettings(suggestion.settings ?? {});
              setAdding(true);
            }}>Configure {suggestion.name}</button>
          )}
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

/** Display name: the instance's own name, else its decoder type's name. */
function decoderName(inst: DecoderInstance, types: DecoderDescription[]): string {
  return inst.name || types.find((t) => t.id === inst.decoder_id)?.name || inst.decoder_id;
}

/** A finished UART decode that mostly failed, with a fixed baud rate. */
function wrongBaudLikely(inst: DecoderInstance): boolean {
  return inst.decoder_id === 'uart' && inst.status === 'done' && !inst.settings.auto_baud
    && (inst.event_count === 0 || (inst.quality_score ?? 1) < 0.9);
}

export type ProtocolSuggestion = {
  id: string;
  name: string;
  reason: string;
  channels: Record<string, string>;
  settings?: Record<string, unknown>;
};

/** Infer a useful first decoder from the channels currently shown in Capture.
 * This deliberately stays advisory: the user still chooses the decoder and
 * its settings before a live run starts.
 */
export function suggestProtocol(
  session: { channels: { id: string; name: string; type: string }[]; tags?: string[] },
  payload?: WaveformPayload | null,
): ProtocolSuggestion | null {
  return suggestProtocols(session, payload)[0] ?? null;
}

/** Return all useful candidates, ordered from strongest evidence to weakest. */
export function suggestProtocols(
  session: { channels: { id: string; name: string; type: string }[]; tags?: string[] },
  payload?: WaveformPayload | null,
): ProtocolSuggestion[] {
  // Suggestions must describe what is visible in the current waveform.  In
  // particular, do not use session tags or friendly channel labels as a
  // shortcut: an accelerometer session can be idle, disconnected, or wired
  // differently, and a named channel is not protocol evidence.
  const channels = session.channels.filter((c) => c.type === 'digital');
  const evidence = waveformEvidence(payload);
  if (!evidence || evidence.samples.length < 2 || channels.length === 0) return [];

  const suggestions: ProtocolSuggestion[] = [];
  const i2c = findI2cPair(channels, evidence.samples, evidence.lod)
    ?? (evidence.bounds ? findI2cPair(channels, evidence.bounds, true) : null);
  if (i2c) {
    suggestions.push({
      id: 'i2c', name: 'I²C', channels: { sda: i2c.sda.id, scl: i2c.scl.id },
      reason: `Observed open-drain-like bus activity on ${i2c.sda.id}/${i2c.scl.id}: ${i2c.evidence}.`,
    });
  }

  // Only offer weaker protocol candidates when the stronger two-wire I²C
  // shape was not observed.  This keeps a live sensor bus from also looking
  // like a generic serial/clocked bus in the decoder panel.
  if (!i2c) {
    // Clock pulses are counted on the bounds, which keep both edges of a bin.
    const shape = evidence.bounds ?? evidence.samples;
    const spi = findSpiPair(channels, shape);
    if (spi) {
      suggestions.push({ id: 'spi', name: 'SPI', channels: { sclk: spi.clock.id, mosi: spi.data.id },
        reason: `Observed a regular clock with data transitions on ${spi.clock.id}/${spi.data.id} (${spi.evidence}).` });
    } else {
      const uart = findUartLine(channels, shape);
      if (uart) {
        suggestions.push({ id: 'uart', name: 'UART', channels: { rx: uart.channel.id },
          reason: `Observed idle-high asynchronous transitions on ${uart.channel.id} (${uart.evidence}).` });
      }
    }
  }
  return suggestions;
}

type LineStats = {
  bit: number;
  transitions: number;
  rising: number;
  falling: number;
  highRatio: number;
  startsHigh: boolean;
  endsHigh: boolean;
};

type WaveformEvidence = {
  samples: Uint8Array | Uint16Array | Uint32Array;
  lod: boolean;
  /** LOD only: both bounds of every bin, for when pulses are narrower than one. */
  bounds?: Uint16Array;
};

function waveformEvidence(payload: WaveformPayload | null | undefined): WaveformEvidence | null {
  const digital = payload?.arrays.get('digital');
  if (digital instanceof Uint8Array || digital instanceof Uint16Array || digital instanceof Uint32Array) {
    return { samples: digital, lod: false };
  }

  // The canvas intentionally fetches LOD data for a wide live window.  LOD
  // payloads do not contain a `digital` array, but their and/or masks still
  // describe the observed waveform.  Rebuild one sample per bin, where a line
  // that held keeps its level and one that moved flips once: each line alone,
  // so unrelated lines are not made to move together.  The plain low/high
  // expansion is kept as a second reading.  Both let inference run without
  // treating channel names or session tags as protocol evidence.
  const and = payload?.arrays.get('digital_and');
  const or = payload?.arrays.get('digital_or');
  if (!(and instanceof Uint16Array) || !(or instanceof Uint16Array)
      || and.length !== or.length || and.length === 0) return null;
  const samples = new Uint16Array(and.length + 1);
  const bounds = new Uint16Array(and.length * 2 + 1);
  samples[0] = bounds[0] = or[0];
  for (let i = 0; i < and.length; i++) {
    samples[i + 1] = and[i] | (or[i] & ~and[i] & ~samples[i]);
    bounds[1 + i * 2] = and[i];
    bounds[2 + i * 2] = or[i];
  }
  return { samples, lod: true, bounds };
}

function lineStats(samples: ArrayLike<number>, bit: number): LineStats {
  let high = 0;
  let transitions = 0;
  let rising = 0;
  let falling = 0;
  let previous = (samples[0] >> bit) & 1;
  high += previous;
  for (let i = 1; i < samples.length; i++) {
    const current = (samples[i] >> bit) & 1;
    high += current;
    if (current !== previous) {
      transitions++;
      if (current) rising++;
      else falling++;
    }
    previous = current;
  }
  return { bit, transitions, rising, falling, highRatio: high / samples.length,
    startsHigh: Boolean((samples[0] >> bit) & 1), endsHigh: Boolean((samples[samples.length - 1] >> bit) & 1) };
}

function bitNumber(id: string): number | null {
  const value = Number(id.match(/^d(\d+)$/i)?.[1]);
  return Number.isInteger(value) && value >= 0 && value < 32 ? value : null;
}

function findI2cPair(channels: { id: string; name: string }[], samples: ArrayLike<number>, lod = false) {
  const candidates = channels.map((channel) => {
    const bit = bitNumber(channel.id);
    return bit === null ? null : { channel, stats: lineStats(samples, bit), bit };
  }).filter((value): value is { channel: { id: string; name: string }; stats: LineStats; bit: number } => value !== null);

  // Several pairs can pass by chance; the one that behaves most like I²C wins.
  let best: { sda: { id: string; name: string }; scl: { id: string; name: string }; evidence: string } | null = null;
  let bestRatio = 0;
  for (let i = 0; i < candidates.length; i++) {
    for (let j = i + 1; j < candidates.length; j++) {
      // The clock normally has at least as many edges as SDA.  Test both
      // orientations so channel order does not influence the prediction.
      for (const [a, b] of [[candidates[i], candidates[j]], [candidates[j], candidates[i]]] as const) {
        const sda = a.stats;
        const scl = b.stats;
        if (scl.transitions < 4 || sda.transitions < 1 || scl.transitions < sda.transitions) continue;
        if (sda.highRatio < 0.5 || scl.highRatio < 0.5 || !sda.startsHigh || !scl.startsHigh || !sda.endsHigh || !scl.endsHigh) continue;

        let sdaChangesWhileClockLow = 0;
        let clockRises = 0;
        let stableAtClockRise = 0;
        let previousSda = (samples[0] >> sda.bit) & 1;
        let previousScl = (samples[0] >> scl.bit) & 1;
        for (let n = 1; n < samples.length; n++) {
          const currentSda = (samples[n] >> sda.bit) & 1;
          const currentScl = (samples[n] >> scl.bit) & 1;
          if (currentSda !== previousSda && currentScl === 0) sdaChangesWhileClockLow++;
          if (!previousScl && currentScl) {
            clockRises++;
            if (currentSda === previousSda) stableAtClockRise++;
          }
          previousSda = currentSda;
          previousScl = currentScl;
        }
        if (stableAtClockRise < Math.ceil(clockRises * 0.6)) continue;
        // SDA only moves while SCL is high for a start or stop.  Bins do not
        // keep the order of edges, so LOD evidence under-counts the changes
        // made while SCL is low and gets a lower threshold.
        const dataChangeRatio = lod ? 0.25 : 0.4;
        if (sdaChangesWhileClockLow < Math.max(1, Math.ceil(sda.transitions * dataChangeRatio))) continue;
        const ratio = sdaChangesWhileClockLow / sda.transitions;
        if (ratio <= bestRatio) continue;
        bestRatio = ratio;
        best = { sda: a.channel, scl: b.channel,
          evidence: `${scl.transitions} clock edges, ${sda.transitions} data edges, idle-high lines` };
      }
    }
  }
  return best;
}

function findSpiPair(channels: { id: string; name: string }[], samples: ArrayLike<number>) {
  const candidates = channels.map((channel) => {
    const bit = bitNumber(channel.id);
    return bit === null ? null : { channel, stats: lineStats(samples, bit), bit };
  }).filter((value): value is { channel: { id: string; name: string }; stats: LineStats; bit: number } => value !== null);
  for (const clock of candidates) {
    if (clock.stats.transitions < 6) continue;
    for (const data of candidates) {
      if (clock === data || data.stats.transitions < 1 || data.stats.transitions > clock.stats.transitions * 1.5) continue;
      return { clock: clock.channel, data: data.channel,
        evidence: `${clock.stats.transitions} clock edges and ${data.stats.transitions} data edges` };
    }
  }
  return null;
}

function findUartLine(channels: { id: string; name: string }[], samples: ArrayLike<number>) {
  for (const channel of channels) {
    const bit = bitNumber(channel.id);
    if (bit === null) continue;
    const stats = lineStats(samples, bit);
    if (stats.transitions >= 4 && stats.startsHigh && stats.endsHigh && stats.highRatio >= 0.5 && stats.highRatio < 0.95) {
      return { channel, evidence: `${plural(stats.transitions, 'edge')} with idle-high framing` };
    }
  }
  return null;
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
