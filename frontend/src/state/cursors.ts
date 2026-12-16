// Placing cursor A or B on the waveform, from the waveform itself or from an analysis chart.
import { api } from '../api/client';
import { waveformView } from './waveformStore';

export type CursorName = 'a' | 'b';

/** Moves the cursor in the view (the waveform and everything that listens redraw). */
export function setCursor(which: CursorName, sample: number) {
  if (which === 'a') waveformView.cursorA = sample;
  else waveformView.cursorB = sample;
  waveformView.notify();
}

/** Saves the cursor with the session as a marker; a failure only warns, the cursor stays. */
export async function persistCursor(sessionId: string, which: CursorName, sample: number,
                                    toast: (level: 'warning', message: string) => void) {
  const kind = which === 'a' ? 'cursor_a' : 'cursor_b';
  try {
    const existing = waveformView.markers.find((m) => m.kind === kind);
    if (existing) await api.patchMarker(sessionId, existing.id, { sample });
    else {
      const m = await api.addMarker(sessionId, { sample, kind, label: which.toUpperCase() });
      waveformView.markers.push(m);
    }
  } catch (e: any) {
    toast('warning', `Cursor not saved: ${e.message}`);
  }
}
