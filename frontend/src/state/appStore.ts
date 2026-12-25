// App-level state (zustand). Waveform sample data intentionally lives in
// waveformStore (outside React) — only small metadata objects belong here.
import { create } from 'zustand';
import { api } from '../api/client';
import type {
  AgentActivity, BackendStatus, CaptureSettings, DecoderDescription, DeviceCapabilities,
  LogEntry, MeasurementType, Session, SessionSummary,
} from '../api/types';
import { defaultCaptureSettings } from '../api/types';
import { waveformView } from './waveformStore';
import { applyAppearance, sanitizeViewerSettings, type ViewerSettings } from './themes';

const MIL_APP_KEY = 'msa_mil_app';
const AGENT_LOG_LIMIT = 100;

import type { SweepStatus } from '../api/types';
import type { SweepForm } from '../components/sweepGrid';
export const PAGES = ['capture', 'sessions', 'device', 'generator', 'mil',
  'diagnostics', 'settings'] as const;
export type Page = typeof PAGES[number];

export interface Toast {
  id: number;
  level: 'info' | 'warning' | 'error' | 'success';
  message: string;
}

interface AppState {
  page: Page;
  setPage: (p: Page) => void;

  // Hardware lab launchpad: id of the open app, null = the launchpad grid.
  // The id is only validated against the registry (mil/apps.tsx) by the
  // page, so a stale persisted id simply shows the launchpad.
  milApp: string | null;
  setMilApp: (id: string | null) => void;
  // Short status labels ("logging") the always-mounted apps publish for
  // their launchpad tiles; an absent id means no badge.
  milBadges: Record<string, string>;
  setMilBadge: (id: string, label: string | null) => void;

  // The MCP agent's current or last action, and its latest RS-485 scope.
  agent: AgentActivity | null;
  setAgent: (agent: AgentActivity | null) => void;
  // Every action seen this visit, oldest first.
  agentLog: (AgentActivity & { at: number })[];
  agentCapture: string | null;

  // The generator's timing-margin sweep, and the axes chosen per protocol.
  sweep: SweepStatus | null;
  setSweep: (sweep: SweepStatus) => void;
  /** Merge a progress message; false when it belongs to a sweep not held. */
  applySweepProgress: (progress: SweepStatus) => boolean;
  sweepForms: Record<string, SweepForm>;
  setSweepForm: (protocol: string, form: SweepForm) => void;

  wsConnected: boolean;
  setWsConnected: (v: boolean) => void;
  // The backend refused this page's live sockets (too many open windows).
  wsRefused: boolean;
  setWsRefused: (v: boolean) => void;

  status: BackendStatus | null;
  refreshStatus: () => Promise<BackendStatus | null>;

  capabilities: DeviceCapabilities | null;
  refreshCapabilities: () => Promise<void>;

  sessions: SessionSummary[];
  refreshSessions: () => Promise<void>;

  activeSession: Session | null;
  openSession: (id: string) => Promise<void>;
  refreshActiveSession: () => Promise<void>;

  captureSettings: CaptureSettings;
  setCaptureSettings: (s: Partial<CaptureSettings>) => void;

  decoderTypes: DecoderDescription[];
  measurementTypes: MeasurementType[];
  loadCatalogs: () => Promise<void>;

  logs: LogEntry[];
  pushLog: (e: LogEntry) => void;

  toasts: Toast[];
  toast: (level: Toast['level'], message: string) => void;
  dismissToast: (id: number) => void;

  controlMode: boolean;            // false = read-only viewer
  setControlMode: (v: boolean) => void;

  viewerSettings: ViewerSettings;
  setViewerSettings: (s: Partial<ViewerSettings>) => void;
  resetViewerSettings: () => void;
}

let toastSeq = 1;
let sessionRequest = 0;

const initialViewerSettings = loadViewerSettings();

export const useApp = create<AppState>((set, getState) => ({
  page: initialViewerSettings.startPage,
  setPage: (p) => set({ page: p }),

  milApp: loadMilApp(),
  setMilApp: (id) => {
    try {
      if (id === null) localStorage.removeItem(MIL_APP_KEY);
      else localStorage.setItem(MIL_APP_KEY, id);
    } catch {
      // Storage may be blocked: the app still opens, it is just not remembered.
    }
    set({ milApp: id });
  },
  sweep: null,
  // A late answer to a poll must not undo newer progress.
  setSweep: (sweep) => set((st) => (
    st.sweep?.id === sweep.id && sweep.seq < st.sweep.seq ? st : { sweep })),
  applySweepProgress: (progress) => {
    const held = getState().sweep;
    if (held?.id !== progress.id) return false;
    if (progress.seq >= held.seq) {
      const cells = [...held.cells];
      for (const cell of progress.cells) cells[cell.index] = cell;
      set({ sweep: { ...progress, cells } });
    }
    return true;
  },
  sweepForms: {},
  setSweepForm: (protocol, form) => set((st) => ({ sweepForms: { ...st.sweepForms, [protocol]: form } })),
  milBadges: {},
  agent: null,
  agentCapture: null,
  agentLog: [],
  setAgent: (agent) => set((st) => {
    if (!agent) return { agent };
    const before = st.agentLog.find((entry) => entry.id === agent.id && entry.tool === agent.tool);
    const entry = { ...agent, at: before?.at ?? Date.now() };
    return {
      agent,
      agentLog: (before ? st.agentLog.map((old) => (old === before ? entry : old))
        : [...st.agentLog, entry]).slice(-AGENT_LOG_LIMIT),
      ...(agent.capture_id ? { agentCapture: agent.capture_id } : {}),
    };
  }),
  setMilBadge: (id, label) => set((st) => {
    if (label === null) {
      if (!(id in st.milBadges)) return st;
      const { [id]: _removed, ...rest } = st.milBadges;
      return { milBadges: rest };
    }
    return st.milBadges[id] === label ? st : { milBadges: { ...st.milBadges, [id]: label } };
  }),

  wsConnected: false,
  setWsConnected: (v) => set({ wsConnected: v }),
  wsRefused: false,
  setWsRefused: (v) => set({ wsRefused: v }),

  status: null,
  refreshStatus: async () => {
    try {
      const status = await api.status();
      set({ status });
      return status;
    } catch {
      /* backend down; ws reconnect will retry */
      return null;
    }
  },

  capabilities: null,
  refreshCapabilities: async () => {
    try {
      set({ capabilities: await api.capabilities() });
    } catch {
      set({ capabilities: null });
    }
  },

  sessions: [],
  refreshSessions: async () => {
    try {
      const r = await api.sessions();
      set({ sessions: r.sessions });
    } catch { /* ignore */ }
  },

  activeSession: null,
  openSession: async (id) => {
    const request = ++sessionRequest;
    const s = await api.session(id);
    if (request !== sessionRequest) return;
    set({ activeSession: s });
    await waveformView.load(s.id, s.num_samples, s.sample_rate,
      s.trigger_sample ?? null, s.channels,
      s.num_samples === 0 && s.tags.includes('accelerometer')
        && s.settings.mode === 'rolling');
    if (request !== sessionRequest) return;
    waveformView.markers = s.markers;
    const a = s.markers.find((m) => m.kind === 'cursor_a');
    const b = s.markers.find((m) => m.kind === 'cursor_b');
    waveformView.cursorA = a?.sample ?? null;
    waveformView.cursorB = b?.sample ?? null;
    waveformView.notify();
  },
  refreshActiveSession: async () => {
    const cur = getState().activeSession;
    if (!cur) return;
    const request = sessionRequest;
    try {
      const s = await api.session(cur.id);
      if (request !== sessionRequest) return;
      set({ activeSession: s });
    } catch { /* deleted? */ }
  },

  captureSettings: loadSavedSettings(),
  setCaptureSettings: (s) => {
    const next = { ...getState().captureSettings, ...s };
    if (next.readback_compression === 'delta') {
      next.readback_compression = 'delta_rle';
    }
    localStorage.setItem('msa_capture_settings', JSON.stringify(next));
    set({ captureSettings: next });
  },

  decoderTypes: [],
  measurementTypes: [],
  loadCatalogs: async () => {
    try {
      const [d, m] = await Promise.all([api.decoderTypes(), api.measurementTypes()]);
      set({ decoderTypes: d.decoders, measurementTypes: m.types });
    } catch { /* retry on next mount */ }
  },

  logs: [],
  pushLog: (e) => set((st) => ({ logs: [...st.logs.slice(-499), e] })),

  toasts: [],
  toast: (level, message) => {
    if (getState().toasts.some((toast) => toast.level === level && toast.message === message)) return;
    const id = toastSeq++;
    set((st) => ({ toasts: [...st.toasts, { id, level, message }] }));
    // 0 seconds means the toast stays until it is clicked.
    const seconds = getState().viewerSettings.toastSeconds;
    if (seconds > 0) {
      setTimeout(() => getState().dismissToast(id),
        seconds * 1000 * (level === 'error' ? 2 : 1));
    }
  },
  dismissToast: (id) => set((st) => ({ toasts: st.toasts.filter((t) => t.id !== id) })),

  controlMode: true,
  setControlMode: (v) => set({ controlMode: v }),

  viewerSettings: initialViewerSettings,
  setViewerSettings: (s) => {
    const next = sanitizeViewerSettings({ ...getState().viewerSettings, ...s });
    localStorage.setItem('msa_viewer_settings', JSON.stringify(next));
    set({ viewerSettings: next });
    applyAppearance(next);
  },
  resetViewerSettings: () => {
    localStorage.removeItem('msa_viewer_settings');
    const next = sanitizeViewerSettings(null);
    set({ viewerSettings: next });
    applyAppearance(next);
  },
}));

function loadMilApp(): string | null {
  try {
    return localStorage.getItem(MIL_APP_KEY) || null;
  } catch { /* storage unavailable */ }
  return null;
}

function loadSavedSettings(): CaptureSettings {
  try {
    const raw = localStorage.getItem('msa_capture_settings');
    if (raw) {
      const next = { ...defaultCaptureSettings(), ...JSON.parse(raw) };
      if (next.readback_compression === 'delta') {
        next.readback_compression = 'delta_rle';
      }
      return next;
    }
  } catch { /* fall through */ }
  return defaultCaptureSettings();
}

function loadViewerSettings(): ViewerSettings {
  try {
    const raw = localStorage.getItem('msa_viewer_settings');
    if (raw) return sanitizeViewerSettings(JSON.parse(raw));
  } catch { /* fall through */ }
  return sanitizeViewerSettings(null);
}
