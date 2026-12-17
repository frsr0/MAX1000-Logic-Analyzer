// App chrome: sidebar, top bar, status bar, toasts, global shortcuts.
import { useEffect, useRef, useState, type ReactElement } from 'react';
import { api, downloadExport } from '../api/client';
import { Page, useApp } from '../state/appStore';
import { AgentBanner } from './AgentBanner';
import { CapturePage } from '../pages/CapturePage';
import { DevicePage } from '../pages/DevicePage';
import { DiagnosticsPage } from '../pages/DiagnosticsPage';
import { GeneratorPage } from '../pages/GeneratorPage';
import { MachineInLoopPage } from '../pages/MachineInLoopPage';
import { SessionsPage } from '../pages/SessionsPage';
import { SettingsPage } from '../pages/SettingsPage';
import { waveformView } from '../state/waveformStore';
import { buildLabel, buildTitle } from '../state/buildLabel';
import { CaptureIcon, DiagnosticsIcon, GeneratorIcon, HardwareIcon, LabIcon, SessionsIcon, SettingsIcon } from './navIcons';
import { ConnectBoard, ControlHere, useHeldElsewhere } from './ConnectBoard';
import { plural } from '../format/plural';
import { carryOverFor } from '../state/carryOver';

const NAV: { id: Page; icon: () => ReactElement; label: string }[] = [
  { id: 'capture', icon: CaptureIcon, label: 'Capture' },
  { id: 'sessions', icon: SessionsIcon, label: 'Sessions' },
  { id: 'device', icon: HardwareIcon, label: 'Hardware' },
  { id: 'generator', icon: GeneratorIcon, label: 'Generator' },
  { id: 'mil', icon: LabIcon, label: 'Hardware lab' },
  { id: 'diagnostics', icon: DiagnosticsIcon, label: 'Diagnostics' },
];

// Pinned to the bottom of the sidebar, apart from the instrument pages.
const SETTINGS_NAV = { id: 'settings' as Page, icon: SettingsIcon, label: 'Settings' };

type Command = { label: string; action: () => void | Promise<void> };

/** Whether Stop has something to end. */
const stoppable = (st: { capture_state?: string; run_active?: boolean } | null) =>
  st?.capture_state === 'capturing' || st?.capture_state === 'armed' || !!st?.run_active;

export function AppShell() {
  const { page, setPage, setMilApp, status, wsConnected, wsRefused, toasts, dismissToast,
          activeSession, captureSettings, toast, controlMode } = useApp();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [paletteQuery, setPaletteQuery] = useState('');
  const paletteInput = useRef<HTMLInputElement>(null);
  const commands: Command[] = [
    ...[...NAV, SETTINGS_NAV].map((n) => ({ label: `Go to ${n.label}`, action: () => setPage(n.id) })),
    { label: 'Start or stop capture', action: async () => {
      const st = useApp.getState().status;
      if (stoppable(st)) await api.stopCapture();
      else if (st?.device_connected && controlMode) await api.startCapture(captureSettings, '', carryOverFor(activeSession, captureSettings.mode));
      setPage('capture');
    } },
    { label: 'Run first decoder', action: async () => {
      if (!activeSession) throw new Error('Open a session first');
      const decoder = activeSession.decoders.find((item) => item.status !== 'running');
      if (!decoder) throw new Error('No decoder is available');
      await api.runDecoder(activeSession.id, decoder.id);
      setPage('capture');
    } },
    { label: 'Search current trigger', action: async () => {
      if (!activeSession) throw new Error('Open a session first');
      const result = await api.triggerSearch(activeSession.id, captureSettings.trigger);
      if (result.sample == null) throw new Error('No trigger match found');
      waveformView.jumpTo(result.sample);
      setPage('capture');
    } },
    { label: 'Export session JSON', action: async () => {
      if (!activeSession) throw new Error('Open a session first');
      await downloadExport(activeSession.id, 'json', { include_raw: true });
    } },
    { label: 'Export HTML report', action: async () => {
      if (!activeSession) throw new Error('Open a session first');
      await downloadExport(activeSession.id, 'report');
    } },
  ];
  const filteredCommands = commands.filter((c) => c.label.toLowerCase().includes(paletteQuery.toLowerCase()));

  const heldBy = useHeldElsewhere();

  // Global shortcuts: space (start/stop), ctrl+s (save session JSON)
  useEffect(() => {
    const onKey = async (e: KeyboardEvent) => {
      // Something closer to the key already used it (a toast being dismissed).
      if (e.defaultPrevented) return;
      const tag = (e.target as HTMLElement).tagName;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((open) => !open);
        setPaletteQuery('');
        return;
      }
      if (e.key === 'Escape' && paletteOpen) {
        e.preventDefault();
        setPaletteOpen(false);
        return;
      }
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      // Space presses a focused button, link or fold; it must not capture too.
      if (e.key === ' ' && (e.target as HTMLElement).closest?.('button, a, summary, [role="button"]')) return;
      if (e.key === ' ' && controlMode) {
        e.preventDefault();
        const st = useApp.getState().status;
        try {
          if (stoppable(st)) {
            await api.stopCapture();
          } else if (st?.device_connected) {
            await api.startCapture(captureSettings, '',
              carryOverFor(useApp.getState().activeSession, captureSettings.mode));
          }
        } catch (err: any) {
          toast('error', err.message);
        }
      }
      if ((e.ctrlKey || e.metaKey) && e.key === 's') {
        e.preventDefault();
        const ses = useApp.getState().activeSession;
        if (ses) {
          downloadExport(ses.id, 'json', { include_raw: true })
            .then(() => toast('success', 'Session saved (JSON download)'))
            .catch((err) => toast('error', err.message));
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [captureSettings, controlMode, paletteOpen]);

  useEffect(() => {
    if (paletteOpen) paletteInput.current?.focus();
  }, [paletteOpen]);

  const runCommand = async (command: Command) => {
    try {
      await command.action();
      setPaletteOpen(false);
    } catch (err: any) {
      toast('error', err.message);
    }
  };

  const capState = status?.capture_state ?? 'idle';
  const deviceBadge = status?.device_connected
    ? `${status.device?.device_name ?? 'Connected device'}${status.device?.mock ? ' (mock)' : ''}`
    : 'No device';
  const sampleClock = status?.device?.sample_clk_hz
    ? `${(status.device.sample_clk_hz / 1e6).toFixed(1)} MHz sample clock`
    : 'Sample clock unavailable';

  return (
    <div className="app-shell">
      <nav className="sidebar">
        <div className="logo" title="MAX1000 Logic Analyzer">MAX1000</div>
        {NAV.map((n) => (
          <button key={n.id} className={page === n.id ? 'active' : ''}
            aria-label={n.label} title={n.label} onClick={() => {
              // Clicking Hardware lab while already on it returns to the launchpad.
              if (n.id === 'mil' && page === 'mil') setMilApp(null);
              else setPage(n.id);
            }}>
            <span className="nav-icon"><n.icon /></span>
            <span className="nav-label">{n.label}</span>
          </button>
        ))}
        <button className={`sidebar-settings ${page === 'settings' ? 'active' : ''}`}
          aria-label={SETTINGS_NAV.label} title={SETTINGS_NAV.label}
          onClick={() => setPage('settings')}>
          <span className="nav-icon"><SETTINGS_NAV.icon /></span>
          <span className="nav-label">{SETTINGS_NAV.label}</span>
        </button>
      </nav>
      <div className="main-col">
        <header className="topbar">
          <div className="title-block" title="16 digital inputs, mixed-signal scan, 64 Mbit SDRAM capture">
            <span className="app-title">MAX1000 Logic Analyzer</span>
            <span className="visually-hidden">16 digital inputs, mixed-signal scan, 64 Mbit SDRAM capture</span>
          </div>
          <span className={`badge ${status?.device_connected ? 'badge-hw' : 'badge-na'}`}>
            {deviceBadge}
          </span>
          {status && !status.device_connected && controlMode && !heldBy && <ConnectBoard label="Connect" />}
          {heldBy && controlMode && <ControlHere />}
          {status?.device?.sample_clk_hz && (
            <span className="badge badge-soft">{sampleClock}</span>
          )}
          {capState !== 'idle' && capState !== 'done' && (
            <span className={`badge ${capState === 'error' ? 'badge-na' : 'badge-soft'}`}>
              {capState}
            </span>
          )}
          {!controlMode && <span className="badge badge-soft">read-only</span>}
          <span className="spacer" />
          <span className="hint topbar-session" title={activeSession?.name ?? ''}>{activeSession?.name ?? ''}</span>
        </header>
        <AgentBanner />
        <main className="content">
          {page === 'capture' && <CapturePage />}
          {page === 'sessions' && <SessionsPage />}
          {page === 'device' && <DevicePage />}
          {page === 'generator' && <GeneratorPage />}
          {/*
           * The MIL card owns the direct waveform worker. Keep that owner
           * mounted while another page is visible: switching to Capture is
           * a view change, not a request to stop the accelerometer stream.
           * The worker continues to decode the ordered waveform into the
           * shared waveform view, which is what Capture renders.
           */}
          <div
            className={page === 'mil'
              ? 'mil-page-host'
              : 'mil-page-host mil-page-host-hidden'}
            aria-hidden={page !== 'mil'}
          >
            <MachineInLoopPage />
          </div>
          {page === 'diagnostics' && <DiagnosticsPage />}
          {page === 'settings' && <SettingsPage />}
        </main>
        <footer className="statusbar">
          <span className={`ws-dot ${wsConnected ? 'on' : 'off'}`} />
          <span>{wsConnected ? 'backend connected' : 'reconnecting...'}</span>
          <span>·</span>
          <span>{plural(status?.session_count ?? 0, 'session')}</span>
          <span>·</span>
          <span>{plural(status?.ws_windows ?? status?.ws_clients ?? 0, 'window')}</span>
          {wsRefused && (
            <>
              <span>·</span>
              <span className="err" role="alert">
                Live updates refused: too many open windows (limit {status?.ws_limit ?? 64} connections). Close other app tabs.
              </span>
            </>
          )}
          {status?.last_error && (
            <>
              <span>·</span>
              <span className="err">{status.last_error}</span>
            </>
          )}
          <span className="spacer" />
          <span className="hint" aria-label="App build" title={buildTitle(status?.app_commit, status?.app_build?.built_at)}>
            {status ? buildLabel(status.app_version, status.app_commit) : 'v...'}
          </span>
        </footer>
      </div>
      <div className="toasts" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`toast toast-${t.level}`} role="button" tabIndex={0}
            title="Click or press Enter to dismiss"
            onClick={() => dismissToast(t.id)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ' || e.key === 'Escape') {
                e.preventDefault();
                dismissToast(t.id);
              }
            }}>
            {t.message}
          </div>
        ))}
      </div>
      {paletteOpen && (
        <div className="command-palette-backdrop" onClick={() => setPaletteOpen(false)}>
          <div className="command-palette" role="dialog" aria-label="Command palette" onClick={(e) => e.stopPropagation()}>
            <input ref={paletteInput} value={paletteQuery} placeholder="Search commands..."
              aria-label="Command search" onChange={(e) => setPaletteQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && filteredCommands[0]) {
                  void runCommand(filteredCommands[0]);
                }
              }} />
            <div className="command-list">
              {filteredCommands.map((command) => (
                <button key={command.label} onClick={() => void runCommand(command)}>
                  <span>{command.label}</span><kbd>Enter</kbd>
                </button>
              ))}
              {!filteredCommands.length && <span className="hint">No matching commands</span>}
            </div>
            <div className="hint">Ctrl+K to toggle · Esc to close</div>
          </div>
        </div>
      )}
    </div>
  );
}
