// Shared empty state for side-panel tabs that need an open session.
import { useApp } from '../state/appStore';

export function NoSession() {
  const setPage = useApp((s) => s.setPage);
  return (
    <div className="panel-body no-session">
      <p className="no-session-title">No session open.</p>
      <p className="hint">Run a capture, or open a saved session.</p>
      <div className="button-row">
        <button onClick={() => setPage('sessions')}>Open Sessions</button>
      </div>
    </div>
  );
}
