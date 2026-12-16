// Analysis results that open as tabs in the main area of the Capture page,
// next to the waveform. They belong to the session they were computed from.
import { create } from 'zustand';
import type { EyeDiagram } from '../api/client';

export const WAVEFORM_TAB = 'waveform';

export interface SpectrumData {
  freqs: number[]; magnitude: number[]; peaks?: { frequency_hz: number; magnitude: number }[];
}
export interface SpectrogramData { freqs: number[]; times: number[]; magnitude: number[][] }
/** Min/max envelope of the whole capture; `duration_s` spans its x axis. */
export interface EnvelopeData { min: number[]; max: number[]; duration_s: number }
export interface XYData { x: Float32Array; y: Float32Array; xName: string; yName: string }
export interface EventCorrelationData {
  pairs: { lag_samples?: unknown }[]; threshold?: number; analogName: string; digitalName: string;
}

type ViewBody =
  | { kind: 'eye'; data: EyeDiagram }
  | { kind: 'spectrum'; data: SpectrumData }
  | { kind: 'spectrogram'; data: SpectrogramData }
  | { kind: 'envelope'; data: EnvelopeData }
  | { kind: 'xy'; data: XYData }
  | { kind: 'event-correlation'; data: EventCorrelationData };

export type AnalysisView = {
  /** One view per analysis kind and channel set, e.g. `eye:a3-a1`; recomputing replaces it. */
  id: string;
  title: string;
  sessionId: string;
  /** The key result lines as text, so the numbers are not only pixels on a canvas. */
  summary?: string[];
} & ViewBody;
export type ViewKind = AnalysisView['kind'];

interface AnalysisViewsState {
  views: AnalysisView[];
  /** 'waveform' or the id of a view. */
  active: string;
  /** Counts show() calls, so a recompute that replaces the active view can still be noticed. */
  shownCount: number;
  show: (view: AnalysisView) => void;
  close: (id: string) => void;
  setActive: (id: string) => void;
  clearForSession: (sessionId: string) => void;
  clear: () => void;
}

export const useAnalysisViews = create<AnalysisViewsState>((set) => ({
  views: [],
  active: WAVEFORM_TAB,
  shownCount: 0,
  show: (view) => set((state) => ({
    shownCount: state.shownCount + 1,
    views: state.views.some((v) => v.id === view.id)
      ? state.views.map((v) => (v.id === view.id ? view : v))
      : [...state.views, view],
    active: view.id,
  })),
  close: (id) => set((state) => {
    const index = state.views.findIndex((v) => v.id === id);
    if (index < 0) return state;
    const views = state.views.filter((v) => v.id !== id);
    // The tab to the left takes over (the waveform when it was the first).
    const active = state.active === id ? (views[index - 1]?.id ?? WAVEFORM_TAB) : state.active;
    return { views, active };
  }),
  setActive: (id) => set((state) => (
    id === WAVEFORM_TAB || state.views.some((v) => v.id === id) ? { active: id } : state)),
  clearForSession: (sessionId) => set((state) => {
    const views = state.views.filter((v) => v.sessionId !== sessionId);
    return { views, active: views.some((v) => v.id === state.active) ? state.active : WAVEFORM_TAB };
  }),
  clear: () => set({ views: [], active: WAVEFORM_TAB }),
}));
