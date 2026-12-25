// Analysis results that open as tabs in the main area of the Capture page,
// next to the waveform. They belong to the session they were computed from: switching
// sessions sets the open session's tabs aside and brings the other session's back.
// Memory only, and for the few sessions used last.
import { create } from 'zustand';
import type { EyeDiagram, EyeOptions } from '../api/client';
import type { ChartZoom } from '../panels/charts/geometry';
import type { PersistenceSettings, Picture } from '../panels/charts/persistenceData';

export const WAVEFORM_TAB = 'waveform';

export interface SpectrumData {
  freqs: number[]; magnitude: number[]; peaks?: { frequency_hz: number; magnitude: number }[];
}
export interface SpectrogramData { freqs: number[]; times: number[]; magnitude: number[][] }
/** Min/max envelope of the whole capture; `duration_s` spans its x axis. */
export interface EnvelopeData { min: number[]; max: number[]; duration_s: number; units?: string }
export interface XYData {
  x: Float32Array; y: Float32Array; xName: string; yName: string; xUnits?: string; yUnits?: string;
}
export interface EventCorrelationData {
  pairs: { lag_samples?: unknown }[]; threshold?: number; analogName: string; digitalName: string;
  units?: string;
}

/** The samples an analysis was computed on, `[start, end]`; null is the whole capture. */
export type SampleRange = [number, number] | null;

/** What was asked for, so a tab can recompute itself (on another range) without its panel. */
export type AnalysisRequest =
  | { kind: 'eye'; channel: string; baud: number; options: EyeOptions }
  | { kind: 'spectrum' | 'spectrogram' | 'envelope'; channel: string }
  | { kind: 'xy'; x: string; y: string }
  | { kind: 'event-correlation'; analog: string; digital: string };

type ViewBody =
  | { kind: 'eye'; data: EyeDiagram }
  | { kind: 'spectrum'; data: SpectrumData }
  | { kind: 'spectrogram'; data: SpectrogramData }
  | { kind: 'envelope'; data: EnvelopeData }
  | { kind: 'xy'; data: XYData }
  | { kind: 'event-correlation'; data: EventCorrelationData };

/** An analysis computed once from a request and drawn as a chart. */
export type AnalysisView = {
  /** One view per analysis kind and channel set, e.g. `eye:a3-a1`; recomputing replaces it. */
  id: string;
  title: string;
  sessionId: string;
  /** Sample rate of that session, to show the range in time. */
  sampleRate: number;
  /** The range the data was computed on; null for the whole capture (and for kinds that only do that). */
  range: SampleRange;
  request: AnalysisRequest;
  /** The key result lines as text, so the numbers are not only pixels on a canvas. */
  summary?: string[];
} & ViewBody;
/** The persistence display: it asks for its own data, over and over while Live. */
export interface PersistenceTab {
  id: 'persistence';
  kind: 'persistence';
  title: string;
  sessionId: string;
  sampleRate: number;
  settings: PersistenceSettings;
  /** What was on screen when the tab was last left. */
  picture?: Picture;
  // It has no computed result of the other tabs' sort.
  data?: undefined;
  summary?: undefined;
  request?: undefined;
  range?: undefined;
}
/** A tab next to the waveform. */
export type MainTab = AnalysisView | PersistenceTab;
export type ViewKind = AnalysisView['kind'];

/** Sessions (the open one included) whose tabs are kept; the least recently used go first. */
export const MAX_SESSIONS = 5;

/** The tabs of a session that is not open, as they were left. */
interface ParkedViews { sessionId: string; views: MainTab[]; active: string; zooms: Record<string, ChartZoom> }

interface AnalysisViewsState {
  /** The session `views`, `active` and `zooms` belong to; null before one is open. */
  sessionId: string | null;
  /** Tabs of other sessions, least recently used first. */
  parked: ParkedViews[];
  views: MainTab[];
  /** 'waveform' or the id of a view. */
  active: string;
  /** Counts show() calls, so a recompute that replaces the active view can still be noticed. */
  shownCount: number;
  /** Zoomed range of each view by id; a view without an entry is not zoomed. */
  zooms: Record<string, ChartZoom>;
  setZoom: (id: string, zoom: ChartZoom | null) => void;
  show: (view: MainTab) => void;
  /** Swaps in recomputed data for an open tab (unzoomed), without switching tabs; a closed tab stays closed. */
  replace: (view: MainTab) => void;
  close: (id: string) => void;
  setActive: (id: string) => void;
  /** Makes this the open session: sets the previous one's tabs aside and restores this one's. */
  switchSession: (sessionId: string | null) => void;
  /** Drops every tab of a session (it was deleted). */
  forget: (sessionId: string) => void;
  /** Ids of the sessions that have tabs, the open one first. */
  sessionsWithViews: () => string[];
  clear: () => void;
}

const omit = (zooms: Record<string, ChartZoom>, ids: string[]) =>
  Object.fromEntries(Object.entries(zooms).filter(([id]) => !ids.includes(id)));

/** Drops the least recently used parked sessions until the open one and the parked ones fit. */
const fit = (parked: ParkedViews[], openHasViews: boolean) =>
  parked.slice(Math.max(0, parked.length + (openHasViews ? 1 : 0) - MAX_SESSIONS));

export const useAnalysisViews = create<AnalysisViewsState>((set, get) => ({
  sessionId: null,
  parked: [],
  views: [],
  active: WAVEFORM_TAB,
  shownCount: 0,
  zooms: {},
  setZoom: (id, zoom) => set((state) => {
    if (!zoom) return id in state.zooms ? { zooms: omit(state.zooms, [id]) } : state;
    return { zooms: { ...state.zooms, [id]: zoom } };
  }),
  show: (view) => set((state) => ({
    shownCount: state.shownCount + 1,
    parked: fit(state.parked, true),
    // New data (a recompute) starts unzoomed.
    zooms: omit(state.zooms, [view.id]),
    views: state.views.some((v) => v.id === view.id)
      ? state.views.map((v) => (v.id === view.id ? view : v))
      : [...state.views, view],
    active: view.id,
  })),
  replace: (view) => set((state) => (state.views.some((v) => v.id === view.id) ? {
    zooms: omit(state.zooms, [view.id]),
    views: state.views.map((v) => (v.id === view.id ? view : v)),
  } : state)),
  close: (id) => set((state) => {
    const index = state.views.findIndex((v) => v.id === id);
    if (index < 0) return state;
    const views = state.views.filter((v) => v.id !== id);
    // The tab to the left takes over (the waveform when it was the first).
    const active = state.active === id ? (views[index - 1]?.id ?? WAVEFORM_TAB) : state.active;
    return { views, active, zooms: omit(state.zooms, [id]) };
  }),
  setActive: (id) => set((state) => (
    id === WAVEFORM_TAB || state.views.some((v) => v.id === id) ? { active: id } : state)),
  switchSession: (sessionId) => set((state) => {
    if (sessionId === state.sessionId) return state;
    const parked = state.parked.filter((p) => p.sessionId !== sessionId);
    if (state.sessionId !== null && state.views.length) {
      parked.push({ sessionId: state.sessionId, views: state.views, active: state.active, zooms: state.zooms });
    }
    const back = state.parked.find((p) => p.sessionId === sessionId);
    const views = back?.views ?? [];
    return {
      sessionId, views, active: back?.active ?? WAVEFORM_TAB, zooms: back?.zooms ?? {},
      parked: fit(parked, views.length > 0),
    };
  }),
  forget: (sessionId) => set((state) => ({
    parked: state.parked.filter((p) => p.sessionId !== sessionId),
    ...(state.sessionId === sessionId ? { views: [], active: WAVEFORM_TAB, zooms: {} } : {}),
  })),
  sessionsWithViews: () => {
    const { sessionId, views, parked } = get();
    return [...(sessionId !== null && views.length ? [sessionId] : []), ...parked.map((p) => p.sessionId)];
  },
  clear: () => set({ sessionId: null, parked: [], views: [], active: WAVEFORM_TAB, zooms: {} }),
}));
