// The form that changes an existing marker: text, colour, kind and position.
import { useState } from 'react';
import type { Marker } from '../api/types';

/** Cursor kinds are left out: cursors are placed on the waveform. */
const KINDS = [
  ['manual', 'Bookmark'], ['trigger', 'Trigger'], ['error', 'Error (drawn red)'], ['glitch', 'Glitch (drawn red)'],
];
const DEFAULT_COLOR = '#ba68c8';   // the waveform's marker colour

export function MarkerEditor({ marker, name, sampleRate, onSave, onCancel }: {
  marker: Marker; name: string; sampleRate: number;
  /** Given only the fields that changed; resolves false when refused. */
  onSave: (changes: Partial<Marker>) => Promise<boolean>; onCancel: () => void;
}) {
  const [label, setLabel] = useState(marker.label);
  const [note, setNote] = useState(marker.note);
  const [color, setColor] = useState(marker.color ?? null);
  const [kind, setKind] = useState(marker.kind);
  const [sample, setSample] = useState(String(marker.sample));
  const [time, setTime] = useState(String(marker.sample / sampleRate));
  const position = Number(sample);
  const valid = sample.trim() !== '' && Number.isInteger(position);

  const save = async () => {
    const changes: Partial<Marker> = {
      ...(label !== marker.label ? { label } : {}),
      ...(note !== marker.note ? { note } : {}),
      ...(color !== (marker.color ?? null) ? { color } : {}),
      ...(kind !== marker.kind ? { kind } : {}),
      ...(position !== marker.sample ? { sample: position } : {}),
    };
    if (!Object.keys(changes).length) onCancel();
    else if (await onSave(changes)) onCancel();
  };

  return (
    <form className="marker-editor" aria-label={`Edit marker ${name}`} noValidate
      onSubmit={(e) => { e.preventDefault(); if (valid) void save(); }}
      onKeyDown={(e) => { if (e.key === 'Escape') onCancel(); }}>
      <label className="field"><span>Label</span>
        <input autoFocus value={label} onChange={(e) => setLabel(e.target.value)} /></label>
      <label className="field"><span>Note</span>
        <textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} /></label>
      <label className="field"><span>Kind</span>
        <select value={kind} onChange={(e) => setKind(e.target.value)}>
          {KINDS.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
          {!KINDS.some(([value]) => value === kind) && <option value={kind}>{kind}</option>}
        </select></label>
      <div className="button-row wrap">
        <label className="field"><span>Colour{color === null ? ' (default)' : ''}</span>
          <input type="color" value={color ?? DEFAULT_COLOR} onChange={(e) => setColor(e.target.value)} /></label>
        <button type="button" className="slim" disabled={color === null}
          onClick={() => setColor(null)}>Default colour</button>
      </div>
      <div className="field-pair">
        <label className="field"><span>Sample</span>
          <input type="number" step={1} value={sample} aria-invalid={!valid}
            onChange={(e) => {
              setSample(e.target.value);
              setTime(e.target.value === '' ? '' : String(Number(e.target.value) / sampleRate));
            }} /></label>
        <label className="field"><span>Time (s)</span>
          <input type="number" step="any" value={time}
            onChange={(e) => {
              setTime(e.target.value);
              setSample(e.target.value === '' ? '' : String(Math.round(Number(e.target.value) * sampleRate)));
            }} /></label>
      </div>
      {!valid && <div role="alert" className="finding error compact">Give a whole sample number or a time.</div>}
      <div className="button-row">
        <button type="submit" className="primary slim" disabled={!valid}>Save marker</button>
        <button type="button" className="slim" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}
