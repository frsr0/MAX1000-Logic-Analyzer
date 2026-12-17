// One line above the waveform: the backend verified a decoder for this capture.
// Hidden (and costing no space) with no suggestion, with decoders already added,
// after Dismiss, and while a capture runs.
import { useState } from 'react';
import { useApp } from '../state/appStore';
import {
  addSuggestedDecoder, captureBusy, describeSuggestion, pendingSuggestions, useSuggestions,
} from '../state/decoderSuggestions';

export function SuggestionBanner({ onMore }: { onMore: () => void }) {
  const session = useApp((s) => s.activeSession);
  const busy = captureBusy(useApp((s) => s.status));
  const suggestions = useSuggestions((s) => s.bySession);
  const dismissed = useSuggestions((s) => s.dismissed);
  const dismiss = useSuggestions((s) => s.dismiss);
  const [adding, setAdding] = useState(false);
  if (!session || session.num_samples === 0 || session.decoders.length > 0 || busy
      || dismissed[session.id]) return null;
  const pending = pendingSuggestions(session, suggestions);
  if (pending.length === 0) return null;
  const first = pending[0];
  return (
    <div className="suggestion-banner" role="status">
      <span className="suggestion-text" title={first.reason}>Looks like {describeSuggestion(first, session.channels)}</span>
      <span className="suggestion-actions">
        <button className="slim primary" disabled={adding} onClick={async () => {
          setAdding(true);
          await addSuggestedDecoder(session.id, first);
          setAdding(false);
        }}>Add and decode</button>
        {pending.length > 1 && (
          <button className="slim" aria-label="More decoder suggestions" onClick={onMore}>More…</button>
        )}
        <button className="slim" aria-label="Dismiss suggestion" onClick={() => dismiss(session.id)}>Dismiss</button>
      </span>
    </div>
  );
}
