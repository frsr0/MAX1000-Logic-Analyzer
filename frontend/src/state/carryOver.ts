import type { ChannelInfo, Session } from '../api/types';
import { LIVE_MODES, type CaptureMode } from './captureModes';

export const KEEP_DECODERS_KEY = 'msa_keep_decoders';
export const KEEP_CHANNELS_KEY = 'msa_keep_channels';

/** On by default: the next capture re-creates the open session's decoders. */
export function readKeepDecoders(): boolean {
  return localStorage.getItem(KEEP_DECODERS_KEY) !== 'off';
}

export function writeKeepDecoders(keep: boolean) {
  localStorage.setItem(KEEP_DECODERS_KEY, keep ? 'on' : 'off');
}

/** On by default: the next capture reuses the open session's channel names, colours and so on. */
export function readKeepChannels(): boolean {
  return localStorage.getItem(KEEP_CHANNELS_KEY) !== 'off';
}

export function writeKeepChannels(keep: boolean) {
  localStorage.setItem(KEEP_CHANNELS_KEY, keep ? 'on' : 'off');
}

/** The sessions the next capture copies from; the ids go to the start request. */
export interface CarryOver {
  decodersFrom?: string;
  channelsFrom?: string;
}

// Mirror backend default_digital_channels / default_analog_channels.
const DIGITAL_COLORS = ['#4fc3f7', '#81c784', '#ffb74d', '#e57373', '#ba68c8',
  '#4db6ac', '#fff176', '#a1887f', '#90a4ae', '#f06292',
  '#7986cb', '#aed581', '#ff8a65', '#9575cd', '#4dd0e1', '#dce775'];
const ANALOG_COLORS = ['#ffd54f', '#4fc3f7', '#81c784', '#e57373',
  '#ba68c8', '#4db6ac', '#ff8a65', '#90a4ae'];

function isCustomised(c: ChannelInfo, position: number, captured: number[], session: Session): boolean {
  if (c.type === 'bus' || c.type === 'derived') return true;
  if (c.type === 'digital') {
    const index = Number(c.id.slice(1));
    if (!c.name.startsWith(`CH${index}`)) return true;
    if (c.color && c.color !== DIGITAL_COLORS[index % DIGITAL_COLORS.length]) return true;
    return !c.enabled && captured.includes(index);
  }
  if (c.type === 'analog') {
    if (c.board_label ? !c.name.startsWith(c.board_label) : false) return true;
    if (c.color && c.color !== ANALOG_COLORS[position % ANALOG_COLORS.length]) return true;
    return !c.enabled;
  }
  return false;
}

/** True when the session's channels differ from what a fresh capture would give them. */
export function hasCustomChannelSetup(session: Session | null | undefined): boolean {
  if (!session) return false;
  const captured = session.settings?.enabled_digital ?? [];
  let analog = 0;
  return session.channels.some((c) => {
    const position = c.type === 'analog' ? analog++ : 0;
    return isCustomised(c, position, captured, session);
  });
}

/**
 * What the next capture should carry over from the open session. Decoders carry
 * over for single captures only (Live keeps its own session and decoders);
 * channel setup carries over for every mode, Live included. Every start path
 * (button, Space, command palette) uses this.
 */
export function carryOverFor(
  session: Pick<Session, 'id' | 'decoders'> | null | undefined,
  mode: string,
  keep: { decoders: boolean; channels: boolean } = {
    decoders: readKeepDecoders(), channels: readKeepChannels(),
  },
): CarryOver {
  if (!session) return {};
  const out: CarryOver = {};
  if (keep.channels) out.channelsFrom = session.id;
  if (keep.decoders && session.decoders.length > 0 && !LIVE_MODES.includes(mode as CaptureMode)) {
    out.decodersFrom = session.id;
  }
  return out;
}
