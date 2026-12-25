// Main capture view: waveform center, collapsible side panel with tabs,
// packet table bottom panel.
import { useEffect, useRef, useState } from 'react';
import { useApp } from '../state/appStore';
import { api } from '../api/client';
import type { Session } from '../api/types';
import { waveformView } from '../state/waveformStore';
import { WAVEFORM_TAB, useAnalysisViews } from '../state/analysisViews';
import { AnalysisView } from '../panels/AnalysisView';
import { ConnectBoard } from '../layout/ConnectBoard';
import { modeLabel } from '../state/captureModes';
import { buildLabel, buildTitle } from '../state/buildLabel';
import { DecoderTable } from '../decoders/DecoderTable';
import { AnalogPanel } from '../panels/AnalogPanel';
import { CaptureControls } from '../panels/CaptureControls';
import { ChannelPanel } from '../panels/ChannelPanel';
import { ChecksPanel } from '../panels/ChecksPanel';
import { DecoderPanel } from '../panels/DecoderPanel';
import { ExportPanel } from '../panels/ExportPanel';
import { MarkerPanel } from '../panels/MarkerPanel';
import { MeasurementPanel } from '../panels/MeasurementPanel';
import { RawInspector } from '../panels/RawInspector';
import { ReplayPanel } from '../panels/ReplayPanel';
import { TriggerPanel } from '../panels/TriggerPanel';
import { DashboardPanel } from '../panels/DashboardPanel';
import { EyePanel } from '../panels/EyePanel';
import { PersistencePanel } from '../panels/PersistencePanel';
import { PersistenceView } from '../panels/PersistenceView';
import { WaveformCanvas } from '../waveform/WaveformCanvas';
import { plural } from '../format/plural';
import { decoderLabelMap } from '../decoders/decoderName';
import { SuggestionBanner } from '../panels/SuggestionBanner';
import { useLoadSuggestions } from '../state/decoderSuggestions';

type Tab = 'capture' | 'channels' | 'trigger' | 'decoders' | 'measure'
  | 'markers' | 'export' | 'replay' | 'raw' | 'analog' | 'dashboard' | 'eye' | 'persistence' | 'checks';

function sessionRateLabel(rate: number) {
  if (rate >= 1e6) return `${(rate / 1e6).toFixed(1)} MHz`;
  if (rate >= 1e3) return `${(rate / 1e3).toFixed(1)} kHz`;
  return `${rate.toFixed(1)} Hz`;
}

function sessionChannelsLabel(channels: {
  type: string; board_label?: string | null; adc_channel?: number | null; derive?: unknown;
}[]) {
  const digital = channels.filter((channel) => channel.type === 'digital').length;
  const analog = channels
    // Filtered and math channels are not inputs.
    .filter((channel) => channel.type === 'analog' && !channel.derive)
    .map((channel) => channel.adc_channel !== null && channel.adc_channel !== undefined
      ? `ADC${channel.adc_channel}/${channel.board_label ?? `a${channel.adc_channel}`}`
      : channel.board_label ?? 'analog')
    .join(', ');
  return [digital ? `${digital} digital` : '', analog ? `${analog}` : '']
    .filter(Boolean).join(' · ') || 'No channel metadata';
}

const TAB_GROUPS: { label: string; tabs: { id: Tab; label: string }[] }[] = [
  {
    label: 'Set up',
    tabs: [
      { id: 'capture', label: 'Capture setup' },
      { id: 'channels', label: 'Inputs' },
      { id: 'trigger', label: 'Trigger' },
      { id: 'analog', label: 'Analog' },
    ],
  },
  {
    label: 'Analyze',
    tabs: [
      { id: 'decoders', label: 'Decoders' },
      { id: 'measure', label: 'Measure' },
      { id: 'dashboard', label: 'Dashboard' },
      { id: 'checks', label: 'Checks' },
      { id: 'eye', label: 'Eye diagram' },
      { id: 'persistence', label: 'Persistence' },
      { id: 'markers', label: 'Markers' },
      { id: 'export', label: 'Export' },
      { id: 'replay', label: 'Replay' },
      { id: 'raw', label: 'Raw data' },
    ],
  },
];

/** Count badge + dimming state for one tab, from the open session. */
function tabInfo(id: Tab, session: Session | null, bookmarkCount: number):
  { count: number; emptyReason?: string } {
  if (!session) return { count: 0 };
  switch (id) {
    case 'decoders':
      return { count: session.decoders.length };
    case 'measure':
      return { count: session.measurements.length };
    case 'markers':
      return { count: bookmarkCount };
    case 'export':
      return { count: session.exports.length };
    case 'analog':
      return { count: 0, emptyReason: session.channels.some((c) => c.type === 'analog')
        ? undefined : 'No analog channels in this capture' };
    case 'eye':
    case 'persistence':
      return { count: 0, emptyReason: session.channels.some((c) => c.type === 'digital' || c.type === 'derived' || c.type === 'analog')
        ? undefined : 'No digital or analog channels in this capture' };
    case 'raw':
      return { count: 0, emptyReason: session.channels.some((c) => c.type === 'digital')
        ? undefined : 'No digital channels in this capture' };
    case 'replay':
      return { count: 0, emptyReason: session.channels.some((c) => c.type === 'digital' || c.type === 'derived')
        ? undefined : 'No digital channels in this capture' };
    case 'checks':
    case 'dashboard':
      return { count: 0, emptyReason: session.decoders.length
        ? undefined : 'No decoders yet: add one on the Decoders tab' };
    default:
      return { count: 0 };
  }
}

export function CapturePage() {
  const { activeSession, sessions, openSession, status, controlMode, setPage } = useApp();
  const [tab, setTab] = useState<Tab>('capture');
  useLoadSuggestions();
  const decoderTypes = useApp((s) => s.decoderTypes);
  // The waveform names its decoder rows; it lives outside React, so hand it the names.
  useEffect(() => {
    waveformView.setDecoderLabels(decoderLabelMap(activeSession?.decoders ?? [], decoderTypes));
  }, [activeSession?.decoders, decoderTypes]);
  const [, setWaveformVersion] = useState(0);
  // Bookmarks live in waveformView (outside React); re-render when they change.
  useEffect(() => waveformView.subscribe(() => setWaveformVersion((v) => v + 1)), []);
  const bookmarkCount = waveformView.markers
    .filter((m) => m.kind !== 'cursor_a' && m.kind !== 'cursor_b').length;
  const [panelOpen, setPanelOpen] = useState(window.innerWidth > 900);
  const [tableOpen, setTableOpen] = useState(true);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const previousLastSessionId = useRef(status?.last_session_id);
  const { views, active: activeView, shownCount, setActive, close: closeView, switchSession: switchViews } = useAnalysisViews();
  const shownView = views.find((v) => v.id === activeView);
  // Analyses belong to the session they were computed from: each session gets its own tabs back.
  useEffect(() => { switchViews(activeSession?.id ?? null); }, [activeSession?.id]);
  // On a phone the setup panel covers the main area: a result that just opened there should be seen.
  useEffect(() => {
    if (shownCount > 0 && window.innerWidth <= 900) setPanelOpen(false);
  }, [shownCount]);

  useEffect(() => {
    const last = status?.last_session_id;
    const isNewCapture = last !== previousLastSessionId.current;
    previousLastSessionId.current = last;
    if (isNewCapture && last && last !== activeSession?.id
        && (status?.capture_state === 'done' || status?.capture_state === 'capturing')) {
      openSession(last).catch(() => {});
      // On a phone the setup panel covers the waveform that just arrived.
      if (window.innerWidth <= 900) setPanelOpen(false);
    }
  }, [status?.last_session_id, status?.capture_state]);

  useEffect(() => {
    if (!activeSession && sessions.length) {
      openSession(sessions[0].id).catch(() => {});
    }
  }, [sessions.length]);

  const enabledChannels = activeSession?.channels ?? [];
  const deviceName = activeSession?.device.device_name ?? 'No capture loaded';
  const connected = Boolean(status?.device_connected);
  const summary = activeSession
    ? `${plural(activeSession.num_samples, 'sample')} @ ${sessionRateLabel(activeSession.sample_rate)}${activeSession.device.mock ? ' · MOCK' : ''} · ${modeLabel(activeSession.settings.mode)}`
    : '';

  return (
    <div className={`capture-page ${panelOpen ? 'panel-open' : ''}`}>
      <div className="capture-main">
        {activeSession ? (
          <>
            <div className="session-bar">
              <div className="main-tabs" role="tablist" aria-label="Main view">
                <div className={`main-tab${!shownView ? ' selected' : ''}`}>
                  <button role="tab" aria-selected={!shownView} onClick={() => setActive(WAVEFORM_TAB)}>Waveform</button>
                </div>
                {views.map((v) => (
                  <div key={v.id} className={`main-tab${v === shownView ? ' selected' : ''}`}>
                    <button role="tab" aria-selected={v === shownView} onClick={() => setActive(v.id)}>{v.title}</button>
                    <button className="main-tab-close" aria-label={`Close ${v.title}`} onClick={() => closeView(v.id)}>×</button>
                  </div>
                ))}
              </div>
              <span className="session-summary" title={`${summary} · ${deviceName}`}>{summary}</span>
              <span className="badge badge-soft">{deviceName}</span>
              <button className="slim" aria-expanded={detailsOpen} onClick={() => setDetailsOpen(!detailsOpen)}>
                Session details
              </button>
              <button className="slim" onClick={() => setTableOpen(!tableOpen)}>
                {tableOpen ? 'Hide packets' : 'Show packets'}
              </button>
              <button className="slim" aria-expanded={panelOpen} onClick={() => setPanelOpen(!panelOpen)}>
                {panelOpen ? 'Hide setup' : 'Show setup'}
              </button>
            </div>
            {detailsOpen && (
              <div className="loaded-session-context" aria-label="Loaded session metadata">
                <span className="context-label">Loaded session</span>
                <strong>{modeLabel(activeSession.settings.mode)}</strong>
                <span>{sessionRateLabel(activeSession.sample_rate)} · {sessionChannelsLabel(activeSession.channels)}</span>
                {buildLabel(activeSession.app_version, activeSession.app_commit) && (
                  <span className="hint" title={buildTitle(activeSession.app_commit)}>
                    Recorded by {buildLabel(activeSession.app_version, activeSession.app_commit)}
                  </span>
                )}
              </div>
            )}
            {/* Hidden, not unmounted: the waveform keeps its zoom, rows and selection. */}
            <div className="main-view-pane" hidden={Boolean(shownView)}>
              <SuggestionBanner onMore={() => { setPanelOpen(true); setTab('decoders'); }} />
              <WaveformCanvas
                channels={enabledChannels}
                onSelectRegion={() => waveformView.notify()}
              />
              {tableOpen && <DecoderTable />}
            </div>
            {shownView && (shownView.kind === 'persistence'
              ? <PersistenceView key={shownView.sessionId} view={shownView} />
              : <AnalysisView key={shownView.id} view={shownView} />)}
          </>
        ) : (
          <div className="empty-state capture-setup-state">
            <span className="setup-step">Capture setup</span>
            <h2>{!connected ? 'Connect your MAX1000' : !controlMode ? 'Read-only mode is on' : 'Ready for your first capture'}</h2>
            <p>{!connected
              ? 'Plug in its USB cable, then press Connect.'
              : !controlMode
                ? 'Turn control mode on in Settings to capture.'
                : 'Press Capture at the bottom of the setup panel, or press Space.'}</p>
            <div className="button-row setup-actions">
              {!connected && controlMode && <ConnectBoard demo />}
              {!controlMode && <button className="primary" onClick={() => setPage('settings')}>Open Settings</button>}
              {!panelOpen && <button className="primary" onClick={() => { setPanelOpen(true); setTab('capture'); }}>Open capture setup</button>}
              <button onClick={() => setPage('sessions')}>Open saved sessions</button>
            </div>
          </div>
        )}
      </div>
      {panelOpen && (
        <div className="side-panel">
          {/* With no session there is no session row and its Hide setup button: on a phone
              the panel covers the page, so it needs its own way back. */}
          {!activeSession && (
            <button className="slim side-panel-close" aria-expanded={panelOpen} onClick={() => setPanelOpen(false)}>
              Hide setup
            </button>
          )}
          <div className="tab-bar" aria-label="Capture workflow">
            {TAB_GROUPS.map((group) => (
              <div key={group.label} className="tab-group">
                <span className="tab-group-label">{group.label}</span>
                <div className="tab-group-buttons">
                  {group.tabs.map((t) => {
                    const info = tabInfo(t.id, activeSession, bookmarkCount);
                    const title = info.emptyReason
                      ?? (info.count > 0 ? `${t.label}: ${info.count}` : undefined);
                    return (
                      <button key={t.id}
                        className={`${tab === t.id ? 'active' : ''}${info.emptyReason ? ' tab-empty' : ''}`.trim()}
                        aria-pressed={tab === t.id} title={title}
                        onClick={() => setTab(t.id)}>
                        {t.label}
                        {info.count > 0 && <span className="tab-badge" aria-hidden="true">{info.count}</span>}
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
          {tab === 'capture' && <CaptureControls onEditTrigger={() => setTab('trigger')} />}
          {tab === 'channels' && <ChannelPanel />}
          {tab === 'trigger' && <TriggerPanel />}
          {tab === 'decoders' && <DecoderPanel />}
          {tab === 'measure' && <MeasurementPanel />}
          {tab === 'analog' && <AnalogPanel />}
          {tab === 'markers' && <MarkerPanel />}
          {tab === 'export' && <ExportPanel />}
          {tab === 'replay' && <ReplayPanel />}
          {tab === 'raw' && <RawInspector />}
          {tab === 'dashboard' && <DashboardPanel />}
          {tab === 'checks' && <ChecksPanel />}
          {tab === 'eye' && <EyePanel />}
          {tab === 'persistence' && <PersistencePanel />}
        </div>
      )}
    </div>
  );
}
