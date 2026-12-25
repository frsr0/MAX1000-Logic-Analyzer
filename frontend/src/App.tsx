// Root component: wires WebSockets to the stores, loads catalogs, renders shell.
import { useEffect, useRef } from 'react';
import { ReconnectingSocket } from './api/websocket';
import { api } from './api/client';
import { CONTROL_LOST_EVENT } from './api/pairing';
import { handleUiCommand, type UiCommand } from './api/uiControl';
import type { AgentActivity } from './api/types';
import { AppShell } from './layout/AppShell';
import { findMilApp } from './mil/apps';
import { PairingRequired, useUnpaired } from './layout/PairingRequired';
import { PAGES, useApp, type Page } from './state/appStore';
import { waveformView } from './state/waveformStore';
import { throttle } from './state/throttle';
import { applyAppearance, systemScheme } from './state/themes';
import { plural } from './format/plural';

// Refreshes that a Live stream would otherwise trigger once per chunk run at
// most this often (see state/throttle.ts).
export const LIVE_REFRESH_MS = 1000;

// Sockets the backend refused (too many live connections). The status bar
// warns while any of this page's sockets is refused; a socket that opens, or
// is closed for good, leaves the set. Retries stay quiet.
const refusedSockets = new Set<ReconnectingSocket>();
function syncRefused() {
  const refused = refusedSockets.size > 0;
  if (useApp.getState().wsRefused !== refused) useApp.getState().setWsRefused(refused);
}
function watchRefusal(ws: ReconnectingSocket, onOpen?: (ok: boolean) => void) {
  ws.onRefused = () => { refusedSockets.add(ws); syncRefused(); };
  ws.onStateChange = (ok) => {
    if (ok) { refusedSockets.delete(ws); syncRefused(); }
    onOpen?.(ok);
  };
  return () => { refusedSockets.delete(ws); syncRefused(); };
}

export default function App() {
  const { refreshStatus, refreshSessions, refreshCapabilities, loadCatalogs,
          setWsConnected, pushLog, toast } = useApp();
  const autoConnectInFlight = useRef(false);

  const connectHardwareIfAvailable = async (statusPromise?: ReturnType<typeof refreshStatus>) => {
    // The mock backend remains available for explicit test/demo flows, but it
    // must never win the normal startup path over a real MAX1000 board.
    if (autoConnectInFlight.current) return;
    autoConnectInFlight.current = true;
    try {
      const current = await (statusPromise ?? refreshStatus());
      if (!current || current.device_connected || !useApp.getState().controlMode) return;
      const { devices } = await api.devices();
      const hardware = devices.find((device) => device.id === 'hardware');
      if (!hardware?.available) return;
      await api.connect('hardware');
      await Promise.all([refreshStatus(), refreshCapabilities()]);
      toast('success', 'Connected to the available MAX1000 hardware scope');
    } catch {
      // A board can disappear between discovery and connect, or another
      // browser can own the control lock. Leave the app disconnected rather
      // than silently substituting the mock scope.
    } finally {
      autoConnectInFlight.current = false;
    }
  };

  useEffect(() => {
    void connectHardwareIfAvailable();
    refreshSessions();
    refreshCapabilities();
    loadCatalogs();
    applyAppearance(useApp.getState().viewerSettings);
    // "Follow system" has to react when the OS flips between light and dark.
    const scheme = systemScheme();
    const onScheme = () => {
      const v = useApp.getState().viewerSettings;
      if (v.followSystem) applyAppearance(v);
    };
    scheme?.addEventListener('change', onScheme);
    const onControlLost = () => void refreshStatus();
    window.addEventListener(CONTROL_LOST_EVENT, onControlLost);
    document.title = 'MAX1000 Logic Analyzer';

    const statusWs = new ReconnectingSocket('/ws/status');
    const unwatchStatus = watchRefusal(statusWs, (ok) => {
      setWsConnected(ok);
      if (ok) {
        void connectHardwareIfAvailable(Promise.resolve(refreshStatus()));
        refreshSessions();
      }
    });
    const unsubStatus = statusWs.subscribe((msg) => {
      switch (msg.type) {
        case 'status_snapshot':
          useApp.setState({ status: msg.data });
          break;
        case 'run_changed':
          refreshStatus();
          break;
        case 'sweep_progress':
          // Another screen or an agent started it: fetch it whole.
          if (!useApp.getState().applySweepProgress(msg.data)) {
            api.sweepStatus().then(useApp.getState().setSweep).catch(() => {});
          }
          break;
        case 'device_connected':
        case 'device_disconnected':
          refreshStatus();
          refreshCapabilities();
          break;
        case 'ui_show_page': {
          // An MCP agent asked to bring a page into view (show_app_page).
          const page = msg.data?.page;
          if ((PAGES as readonly unknown[]).includes(page)) {
            useApp.getState().setPage(page as Page);
            // page "mil" may also name a Hardware lab app to open.
            const app = msg.data?.app;
            if (page === 'mil' && findMilApp(app)) {
              useApp.getState().setMilApp(app);
            }
          }
          break;
        }
        case 'ui_command':
          // An MCP agent is using the window's controls (app_ui).
          void handleUiCommand(msg.data as UiCommand);
          break;
        case 'agent_activity': {
          // An MCP agent is acting: show where, and what came of it.
          const activity = msg.data as AgentActivity;
          const { setAgent, setPage, setMilApp, openSession } = useApp.getState();
          setAgent(activity);
          if (activity.state === 'running' && (PAGES as readonly unknown[]).includes(activity.page)) {
            setPage(activity.page as Page);
            if (findMilApp(activity.app)) setMilApp(activity.app);
          }
          if (activity.session_id) {
            setPage('capture');
            void openSession(activity.session_id);
          }
          break;
        }
        case 'session_created':
          refreshSessions();
          refreshStatus();
          // The agent's capture tool returns before the capture is saved.
          if (msg.data?.id && useApp.getState().agent?.tool === 'capture') {
            useApp.getState().setPage('capture');
            void useApp.getState().openSession(msg.data.id);
          }
          // A live accelerometer run creates its rolling session after the
          // Hardware Lab card has mounted. Make that session the active
          // waveform immediately so Capture renders the same direct stream
          // when the user switches views.
          if (msg.data?.id
              && Array.isArray(msg.data.tags)
              && msg.data.tags.includes('accelerometer')) {
            void useApp.getState().openSession(msg.data.id);
          }
          break;
      }
    });

    // A Live stream sends capture_complete for every chunk; the status bar
    // gets its numbers from capture_progress, so the full refresh is
    // throttled. The first call is immediate, so a single capture is not
    // delayed.
    const refreshAfterCapture = throttle(() => {
      refreshStatus();
      refreshSessions();
    }, LIVE_REFRESH_MS);
    const captureWs = new ReconnectingSocket('/ws/capture');
    const unwatchCapture = watchRefusal(captureWs);
    const unsubCapture = captureWs.subscribe((msg) => {
      const st = useApp.getState().status;
      switch (msg.type) {
        case 'capture_progress':
          if (st) {
            const health = msg.data.health;
            useApp.setState({
              status: {
                ...st, capture_state: 'capturing',
                capture_progress: {
                  samples_read: msg.data.samples_read,
                  samples_total: msg.data.samples_total,
                  message: msg.data.phase, repeat: msg.data.repeat,
                },
                ...(health ? { capture_health: health } : {}),
              },
            });
          }
          break;
        case 'capture_armed':
        case 'capture_started':
          refreshStatus();
          break;
        case 'capture_complete':
          refreshAfterCapture();
          break;
        case 'capture_cancelled':
          // Backend publishes this on Stop; without it the status bar keeps
          // the stale "capturing" badge from the last capture_progress event.
          // Also stop the live-follow animation: it is driven by wall-clock
          // shift and would keep scrolling the view past the captured data.
          waveformView.setLiveFollow(false);
          refreshStatus();
          refreshSessions();
          break;
        case 'capture_error':
          toast('error', `Capture failed: ${msg.data.message}`);
          refreshStatus();
          break;
        case 'warning':
          toast('warning', msg.data.message);
          break;
      }
    });

    const logsWs = new ReconnectingSocket('/ws/logs');
    const unwatchLogs = watchRefusal(logsWs);
    const unsubLogs = logsWs.subscribe((msg) => {
      if (msg.type === 'log') pushLog(msg.data);
    });

    return () => {
      unsubStatus(); unsubCapture(); unsubLogs();
      statusWs.close(); captureWs.close(); logsWs.close();
      unwatchStatus(); unwatchCapture(); unwatchLogs();
      refreshAfterCapture.cancel();
      scheme?.removeEventListener('change', onScheme);
      window.removeEventListener(CONTROL_LOST_EVENT, onControlLost);
    };
  }, []);

  // per-session decoder websocket
  const activeId = useApp((s) => s.activeSession?.id);
  const activeIsAccelerometer = useApp((s) =>
    Boolean(s.activeSession?.tags.includes('accelerometer')
      && s.activeSession.settings.mode === 'rolling'));
  useEffect(() => {
    if (!activeId) return;
    // Live decoder progress and rolling waveform_ready arrive once per chunk;
    // the session JSON (decoder counts, packet table) is refreshed at most
    // once a second for them.
    const refreshLiveSession = throttle(() => {
      void useApp.getState().refreshActiveSession();
    }, LIVE_REFRESH_MS);
    const ws = new ReconnectingSocket(`/ws/decoder/${activeId}`);
    const unwatchDecoder = watchRefusal(ws);
    const unsub = ws.subscribe((msg) => {
      if (msg.type === 'decoder_progress') {
        // Rolling captures re-run enabled decoders against each new window.
        // Refresh both the instance counters (used by the packet table) and
        // the annotation layer; live progress is intentionally quiet so a
        // packet stream does not fill the toast queue.
        const s = useApp.getState().activeSession;
        if (s?.id === activeId && msg.data?.live) {
          refreshLiveSession();
          waveformView.decodersVersion++;
          waveformView.requestAnnotations(0);
        }
      } else if (msg.type === 'decoder_complete') {
        useApp.getState().refreshActiveSession();
        waveformView.requestAnnotations(0);
        if (msg.data.error) toast('error', `Decoder failed: ${msg.data.error}`);
        else if (!msg.data.cancelled) {
          toast('success', `Decoder finished: ${plural(msg.data.event_count, 'event')}`);
        }
      }
    });
    const sesWs = new ReconnectingSocket(`/ws/session/${activeId}`);
    const unwatchSession = watchRefusal(sesWs);
    const unsubSes = sesWs.subscribe(async (msg) => {
      if (msg.type === 'measurement_updated') {
        useApp.getState().refreshActiveSession();
      } else if (msg.type === 'trigger_resolved') {
        // Protocol triggers are placed once decoder events exist.
        const trigSample = Number(msg.data?.trigger_sample);
        if (Number.isFinite(trigSample)) {
          waveformView.trigSample = trigSample;
          waveformView.notify();
        }
        void useApp.getState().refreshActiveSession();
      } else if (msg.type === 'waveform_ready') {
        const s = useApp.getState().activeSession;
        if (s?.id === activeId) {
          const rolling = Boolean(msg.data?.rolling);
          await waveformView.updateLive(
            Number(msg.data?.num_samples ?? s.num_samples),
            Number(msg.data?.sample_rate ?? s.sample_rate),
            s.trigger_sample ?? null,
            rolling,
            Number(msg.data?.chunk_samples ?? 0),
          );
          // Rolling decoder runs append events to the same session. Refresh
          // the session metadata so the packet table picks up new counts;
          // ordinary waveform updates do not need this extra request.
          if (rolling) refreshLiveSession();
        }
      }
    });
    return () => {
      unsub(); ws.close(); unsubSes(); sesWs.close();
      unwatchDecoder(); unwatchSession();
      refreshLiveSession.cancel();
    };
  }, [activeId, activeIsAccelerometer]);

  const unpaired = useUnpaired();
  return (
    <>
      <AppShell />
      {unpaired && <PairingRequired />}
    </>
  );
}
