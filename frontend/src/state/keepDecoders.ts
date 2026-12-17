import { LIVE_MODES, type CaptureMode } from './captureModes';

export const KEEP_DECODERS_KEY = 'msa_keep_decoders';

/** On by default: the next capture re-creates the open session's decoders. */
export function readKeepDecoders(): boolean {
  return localStorage.getItem(KEEP_DECODERS_KEY) !== 'off';
}

export function writeKeepDecoders(keep: boolean) {
  localStorage.setItem(KEEP_DECODERS_KEY, keep ? 'on' : 'off');
}

/**
 * The session whose decoders the next capture should carry over, or undefined.
 * Live keeps its own session (and decoders), so only single captures carry over.
 * Every start path (button, Space, command palette) uses this.
 */
export function decoderSourceSession(
  session: { id: string; decoders: unknown[] } | null | undefined,
  mode: string,
  keep: boolean = readKeepDecoders(),
): string | undefined {
  if (!keep || !session || session.decoders.length === 0) return undefined;
  if (LIVE_MODES.includes(mode as CaptureMode)) return undefined;
  return session.id;
}
