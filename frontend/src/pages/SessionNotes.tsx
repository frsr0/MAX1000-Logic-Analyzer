// A session's notes in the Sessions list: a preview, and an editor on click.
import { useRef, useState } from 'react';
import { api, ApiError } from '../api/client';
import type { SessionSummary } from '../api/types';
import { useApp } from '../state/appStore';

/** The list carries the first 200 characters, so the editor reads the whole
 *  notes first. Saved on leaving the box (or Ctrl+Enter); Escape restores. */
export function SessionNotes({ session, onSaved }: { session: SessionSummary; onSaved: () => void }) {
  const toast = useApp((s) => s.toast);
  // The notes the edit started from; null while not editing.
  const [base, setBase] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  // The notes somebody else saved meanwhile, when a save was refused.
  const [theirs, setTheirs] = useState<string | null>(null);
  const done = useRef(false);

  const read = () => api.session(session.id).then((s) => s.notes);

  const edit = async () => {
    try {
      const notes = await read();
      done.current = false;
      setTheirs(null);
      setDraft(notes);
      setBase(notes);
    } catch (e: any) { toast('error', e.message); }
  };

  const close = () => { done.current = true; setBase(null); };

  const save = async (from: string) => {
    if (draft === from) { close(); return; }
    try {
      await api.patchSession(session.id, { notes: draft, notes_base: from });
      close();
      onSaved();
    } catch (e: any) {
      if (e instanceof ApiError && e.status === 409) {
        const now = await read().catch(() => null);
        if (now !== null && now !== from) { setTheirs(now); return; }
      }
      toast('error', `Notes not saved: ${e.message}`);
    }
  };

  if (base === null) {
    return session.notes ? (
      <button type="button" className="link-button session-notes-preview"
        aria-label={`Edit notes of ${session.name}`} title="Edit the notes" onClick={() => void edit()}>
        {session.notes}{session.notes.length >= 200 ? '…' : ''}
      </button>
    ) : (
      <button type="button" className="slim session-notes-add"
        aria-label={`Add notes to ${session.name}`} onClick={() => void edit()}>Add notes</button>
    );
  }
  return (
    <div className="session-notes-editor">
      <textarea rows={4} autoFocus aria-label={`Notes of ${session.name}`} value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => { if (!done.current && theirs === null) void save(base); }}
        onKeyDown={(e) => {
          if (e.key === 'Escape') close();
          if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) e.currentTarget.blur();
        }} />
      {theirs === null ? (
        <span className="hint">Saved when you leave the box. Escape restores.</span>
      ) : (
        <div role="alert" className="finding warning compact">
          Not saved: these notes were changed elsewhere to “{theirs || '(empty)'}”.
          <div className="button-row wrap">
            <button type="button" className="slim" onClick={() => void save(theirs)}>Save mine over them</button>
            <button type="button" className="slim" onClick={() => { close(); onSaved(); }}>Keep theirs</button>
          </div>
        </div>
      )}
    </div>
  );
}
