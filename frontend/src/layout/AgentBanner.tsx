import { useEffect } from 'react';
import { useApp } from '../state/appStore';

const DONE_MS = 5000;
const ERROR_MS = 12000;

/** What an MCP agent is doing with the analyser, while it does it. */
export function AgentBanner() {
  const agent = useApp((s) => s.agent);
  const setAgent = useApp((s) => s.setAgent);

  useEffect(() => {
    if (!agent || agent.state === 'running') return undefined;
    const wait = window.setTimeout(() => setAgent(null), agent.state === 'error' ? ERROR_MS : DONE_MS);
    return () => window.clearTimeout(wait);
  }, [agent, setAgent]);

  if (!agent) return null;
  return (
    <div className={`agent-banner ${agent.state}`} role="status">
      <strong>AI agent (MCP)</strong>
      <span>
        {agent.label}
        {agent.state === 'running' ? '…' : agent.state === 'error' ? `: failed. ${agent.error}` : ': done'}
      </span>
      <button className="link-button" onClick={() => setAgent(null)}>Dismiss</button>
    </div>
  );
}
