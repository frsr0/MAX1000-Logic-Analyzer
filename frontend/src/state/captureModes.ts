// Every capture mode, once: which signals it takes and whether it streams. The
// names are stored in saved sessions, so they never change. Mirrors
// backend/app/capture/modes.py.
import type { CaptureSettings } from '../api/types';

export type CaptureMode = CaptureSettings['mode'];
export type CaptureSource = 'digital' | 'mixed' | 'digital_narrow' | 'analog_fast'
  | 'analog_pair' | 'analog_all';

export const MODES: Record<CaptureMode, { source: CaptureSource; live: boolean }> = {
  single: { source: 'digital', live: false },
  triggered: { source: 'digital', live: false },
  continuous: { source: 'digital', live: true },
  rolling: { source: 'digital', live: true },
  digital_narrow: { source: 'digital_narrow', live: true },
  mixed: { source: 'mixed', live: false },
  mixed_continuous: { source: 'mixed', live: true },
  analog: { source: 'analog_fast', live: false },
  analog_fast: { source: 'analog_fast', live: false },
  analog_continuous: { source: 'analog_fast', live: true },
  analog_pair: { source: 'analog_pair', live: false },
  analog_pair_continuous: { source: 'analog_pair', live: true },
  analog_all: { source: 'analog_all', live: false },
  analog_all_continuous: { source: 'analog_all', live: true },
};

export const SOURCE_LABELS: Record<CaptureSource, string> = {
  digital: 'Digital capture',
  mixed: 'Digital + analog',
  digital_narrow: 'High-speed few channels',
  analog_fast: 'Analog — one channel',
  analog_pair: 'Analog — two channels',
  analog_all: 'Analog — four channels',
};

const where = (test: (mode: { source: CaptureSource; live: boolean }) => boolean) =>
  (Object.keys(MODES) as CaptureMode[]).filter((mode) => test(MODES[mode]));

export const LIVE_MODES = where((m) => m.live);
export const ANALOG_ONLY_MODES = where((m) => m.source.startsWith('analog'));
export const ANALOG_MODES = where((m) => m.source.startsWith('analog') || m.source === 'mixed');

/** A saved session's mode in words; an unknown (imported) name is shown as is. */
export function modeLabel(name: string): string {
  const mode = MODES[name as CaptureMode];
  if (!mode) return name;
  // The narrow mode only exists live, so saying so again adds nothing.
  const suffix = mode.live && mode.source !== 'digital_narrow' ? ' (continuous)' : '';
  return SOURCE_LABELS[mode.source] + suffix;
}
