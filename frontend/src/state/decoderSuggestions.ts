// Decoder suggestions for the open session: the backend test-decodes the capture and
// says which protocol it looks like. One fetch per session (and per finished capture),
// shared by the banner above the waveform and the Decoders panel. Never polled.
import { useEffect } from 'react';
import { create } from 'zustand';
import { api } from '../api/client';
import type { DecoderSuggestion, Session } from '../api/types';
import { waveformView } from './waveformStore';
import { useApp } from './appStore';

const DISMISSED_KEY = 'msa_dismissed_suggestions';

function readDismissed(): Record<string, true> {
  try {
    const stored = JSON.parse(sessionStorage.getItem(DISMISSED_KEY) ?? '[]');
    return Object.fromEntries((Array.isArray(stored) ? stored : []).map((id) => [String(id), true]));
  } catch {
    return {};
  }
}

interface SuggestionState {
  bySession: Record<string, DecoderSuggestion[]>;
  /** Sessions whose banner the user closed (kept for this browser tab). */
  dismissed: Record<string, true>;
  load: (sessionId: string) => Promise<void>;
  dismiss: (sessionId: string) => void;
}

// The session most recently asked about: an answer for any other one is stale.
let wanted: string | null = null;

export const useSuggestions = create<SuggestionState>((set, get) => ({
  bySession: {},
  dismissed: readDismissed(),
  load: async (sessionId) => {
    wanted = sessionId;
    let suggestions: DecoderSuggestion[] = [];
    try {
      suggestions = (await api.decoderSuggestions(sessionId)).suggestions;
    } catch {
      // A suggestion is a nicety: no answer means none shown.
    }
    if (wanted !== sessionId) return;
    set({ bySession: { ...get().bySession, [sessionId]: suggestions } });
  },
  dismiss: (sessionId) => {
    const dismissed = { ...get().dismissed, [sessionId]: true as const };
    sessionStorage.setItem(DISMISSED_KEY, JSON.stringify(Object.keys(dismissed)));
    set({ dismissed });
  },
}));

/** A capture is running or armed (a Live session is still being written). */
export function captureBusy(status: { capture_state?: string; run_active?: boolean } | null): boolean {
  return status?.capture_state === 'capturing' || status?.capture_state === 'armed' || !!status?.run_active;
}

/** Fetch suggestions when the open session changes or a capture finishes; not while one runs. */
export function useLoadSuggestions() {
  const session = useApp((s) => s.activeSession);
  const busy = captureBusy(useApp((s) => s.status));
  const id = session && session.num_samples > 0 ? session.id : null;
  const decoderCount = session?.decoders.length ?? 0;
  const load = useSuggestions((s) => s.load);
  useEffect(() => {
    if (id && !busy) void load(id);
  }, [id, busy, decoderCount]);
}

/** What is left to offer: suggestions for decoders the session does not already have. */
export function pendingSuggestions(session: Pick<Session, 'id' | 'decoders'> | null,
                                   all: Record<string, DecoderSuggestion[]>): DecoderSuggestion[] {
  if (!session) return [];
  return (all[session.id] ?? []).filter((s) => !session.decoders.some((d) =>
    d.decoder_id === s.decoder_id
      && [...new Set(Object.values(d.channels))].sort().join() === [...new Set(Object.values(s.channels))].sort().join()));
}

/** "UART at 9600 Bd on d3": a one-phrase description of a suggestion. */
export function describeSuggestion(s: DecoderSuggestion): string {
  const baud = s.settings.baud;
  const bitRate = s.settings.bit_rate;
  const rate = typeof baud === 'number' ? ` at ${baud} Bd`
    : typeof bitRate === 'number' ? ` at ${bitRate / 1000} kbit/s` : '';
  return `${s.name}${rate} on ${[...new Set(Object.values(s.channels))].join(', ')}`;
}

let pollTimer: ReturnType<typeof setInterval> | null = null;

/** Add a suggested decoder to the session (the backend runs it) and follow it until it is done. */
export async function addSuggestedDecoder(sessionId: string, suggestion: DecoderSuggestion): Promise<void> {
  try {
    await api.addDecoder(sessionId, {
      decoder_id: suggestion.decoder_id, channels: suggestion.channels, settings: suggestion.settings,
    });
    await useApp.getState().refreshActiveSession();
  } catch (e: any) {
    useApp.getState().toast('error', e.message);
    return;
  }
  if (pollTimer) clearInterval(pollTimer);
  let polls = 0;
  const timer = setInterval(async () => {
    await useApp.getState().refreshActiveSession();
    waveformView.decodersVersion++;
    waveformView.requestAnnotations(0);
    const open = useApp.getState().activeSession;
    if (!open || !open.decoders.some((d) => d.status === 'running') || ++polls > 60) {
      clearInterval(timer);
      pollTimer = null;
    }
  }, 700);
  pollTimer = timer;
}
