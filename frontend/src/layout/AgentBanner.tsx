import { useState } from 'react';
import type { AgentActivity } from '../api/types';
import { useApp } from '../state/appStore';

const outcome = (agent: AgentActivity) => (
  agent.state === 'running' ? '…' : agent.state === 'error' ? `: failed. ${agent.error}` : ': done');

function Exchange({ agent }: { agent: AgentActivity }) {
  return (
    <>
      {agent.detail && <code title="What it asked">{agent.detail}</code>}
      {agent.result && <code title="What came back">→ {agent.result}</code>}
    </>
  );
}

/**
 * What an MCP agent is doing with the analyser: its current or last action,
 * kept until dismissed, and everything it has done since the app opened.
 */
export function AgentBanner() {
  const agent = useApp((s) => s.agent);
  const log = useApp((s) => s.agentLog);
  const setAgent = useApp((s) => s.setAgent);
  const [open, setOpen] = useState(false);

  if (!agent) return null;
  return (
    <div className={`agent-banner ${agent.state}`} role="status">
      <div className="agent-now">
        <strong>AI agent (MCP)</strong>
        <span>{agent.label}{outcome(agent)}</span>
        <button className="link-button" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? 'Hide history' : `History (${log.length})`}
        </button>
        <button className="link-button" onClick={() => setAgent(null)}>Dismiss</button>
      </div>
      {!open && <Exchange agent={agent} />}
      {open && (
        <ol className="agent-history" aria-label="Agent history">
          {[...log].reverse().map((entry) => (
            <li key={`${entry.id}-${entry.tool}`}>
              <span className="hint">{new Date(entry.at).toLocaleTimeString([], { hour12: false })}</span>{' '}
              {entry.label}{outcome(entry)}
              <Exchange agent={entry} />
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
