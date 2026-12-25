// Markers/bookmarks: list, add at cursor/hover, notes, jump navigation.
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { Marker } from '../api/types';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { fmtTime } from '../waveform/renderer';
import { MarkerEditor } from './MarkerEditor';
import { NoSession } from './NoSession';

/** Bookmarks only: the two cursors are markers on the server but not listed. */
export function bookmarkMarkers(): Marker[] {
  return waveformView.markers
    .filter((m) => m.kind !== 'cursor_a' && m.kind !== 'cursor_b')
    .sort((a, b) => a.sample - b.sample);
}

/** Note field: edits stay local; the server is patched on blur or Enter, and only if the text changed. */
function MarkerNote({ marker, name, onSave }: {
  marker: Marker; name: string; onSave: (note: string) => Promise<void> | void;
}) {
  const [draft, setDraft] = useState(marker.note);
  useEffect(() => setDraft(marker.note), [marker.note]);
  const commit = () => { if (draft !== marker.note) void onSave(draft); };
  return (
    <input className="marker-note" value={draft} placeholder="note…" aria-label={`Note for ${name}`}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => { if (e.key === 'Enter') commit(); }} />
  );
}

export function MarkerPanel() {
  const { activeSession, toast } = useApp();
  const [label, setLabel] = useState('');
  const [editing, setEditing] = useState<string | null>(null);
  const [, force] = useState(0);

  // Cursor A and the marker list live in waveformView, outside React.
  useEffect(() => waveformView.subscribe(() => force((n) => n + 1)), []);

  if (!activeSession) return <NoSession />;

  const refresh = async () => {
    await waveformView.refreshMarkers();
    force((n) => n + 1);
  };

  const addAt = async (sample: number | null) => {
    if (sample === null) { toast('warning', 'Place cursor A or hover the waveform first'); return; }
    try {
      await api.addMarker(activeSession.id, {
        sample: Math.round(sample), label: label || `M${waveformView.markers.length + 1}`,
      });
      setLabel('');
      await refresh();
    } catch (e: any) { toast('error', e.message); }
  };

  const bookmarks = bookmarkMarkers();

  const jumpRelative = (dir: 1 | -1) => {
    const centre = waveformView.start + waveformView.span() / 2;
    const next = dir > 0
      ? bookmarks.find((m) => m.sample > centre + 1)
      : [...bookmarks].reverse().find((m) => m.sample < centre - 1);
    if (next) waveformView.jumpTo(next.sample);
  };

  const saveNote = async (m: Marker, note: string) => {
    try {
      await api.patchMarker(activeSession.id, m.id, { note });
      m.note = note;
      force((n) => n + 1);
    } catch (e: any) { toast('error', e.message); }
  };

  const saveMarker = async (m: Marker, changes: Partial<Marker>) => {
    try {
      await api.patchMarker(activeSession.id, m.id, changes);
      await refresh();
      return true;
    } catch (e: any) {
      toast('error', e.message);
      return false;
    }
  };

  return (
    <div className="panel-body">
      <div className="button-row">
        <input value={label} placeholder="marker label" aria-label="Marker label"
          onChange={(e) => setLabel(e.target.value)} style={{ flex: 1 }} />
      </div>
      <div className="button-row">
        <button disabled={waveformView.cursorA === null}
          title={waveformView.cursorA === null
            ? 'Double-click the waveform to place cursor A first'
            : 'Add a marker at cursor A'}
          onClick={() => addAt(waveformView.cursorA)}>Add at cursor A</button>
        <button title="Add a marker at the last point the mouse was over on the waveform"
          onClick={() => addAt(waveformView.hoverSample)}>Add at last hover point</button>
      </div>
      <div className="button-row">
        <button aria-label="Previous marker" onClick={() => jumpRelative(-1)}><span aria-hidden="true">⟨ </span>Previous</button>
        <button aria-label="Next marker" onClick={() => jumpRelative(1)}>Next<span aria-hidden="true"> ⟩</span></button>
      </div>
      <div className="marker-list">
        {bookmarks.map((m) => {
          const name = m.label || m.kind;
          return (
            <div key={m.id} className="marker-row">
              <div className="marker-line">
                <button className="marker-go" aria-label={`Go to marker ${name}`}
                  onClick={() => waveformView.jumpTo(m.sample)}>
                  <strong className="marker-label">{name}</strong>
                  <span className="mono">{fmtTime(m.sample / waveformView.sampleRate)}</span>
                  <span className="mono hint">#{m.sample}</span>
                </button>
                <button className="slim" aria-label={`Edit marker ${name}`} aria-expanded={editing === m.id}
                  onClick={() => setEditing(editing === m.id ? null : m.id)}>Edit</button>
                <button className="danger marker-remove" aria-label={`Remove marker ${name}`}
                  onClick={async () => {
                    try {
                      await api.deleteMarker(activeSession.id, m.id);
                      await refresh();
                    } catch (e: any) { toast('error', e.message); }
                  }}>Remove</button>
              </div>
              {editing === m.id ? (
                <MarkerEditor marker={m} name={name} sampleRate={waveformView.sampleRate}
                  onSave={(changes) => saveMarker(m, changes)} onCancel={() => setEditing(null)} />
              ) : <MarkerNote marker={m} name={name} onSave={(note) => saveNote(m, note)} />}
            </div>
          );
        })}
      </div>
      {!bookmarks.length && <div className="hint">No markers yet. Double-click the waveform to place cursor A (alt = B); add named markers above.</div>}
    </div>
  );
}
