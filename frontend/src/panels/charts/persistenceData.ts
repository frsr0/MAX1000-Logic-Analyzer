// The accumulated persistence picture: what to ask the backend next, adding an
// answer to what is shown, fading old passes, and growing the scale.
import type { Persistence, PersistenceQuery, TriggerEdge } from '../../api/client';

export type Fade = 'off' | '1' | '5' | 'inf';
export interface PersistenceSettings {
  channel: string;
  /** '' is the shown channel. */
  trigger: string;
  edge: TriggerEdge;
  /** Text of the window fields, in milliseconds; both blank is automatic. */
  beforeMs: string;
  afterMs: string;
  /** Text of the trigger level field; blank is the channel's threshold. */
  level: string;
  fade: Fade;
}

export interface Picture {
  /** Settings it was made with; other settings start a new one. */
  key: string;
  /** Passes per cell (faded), row by row from the top. */
  grid: Float64Array;
  rows: number;
  cols: number;
  vMin: number;
  vMax: number;
  /** Passes counted since the start or Clear. */
  total: number;
  skipped: number;
  missed: boolean;
  /** `next` of the last answer, and the trigger's state there. */
  since: number | null;
  armed: boolean;
  /** When the last answer was added (ms). */
  at: number;
  /** True once it holds a pass: window, scale and hysteresis then stay. */
  locked: boolean;
  info: Persistence;
}

/** A cell this faded counts as empty. */
export const FAINT = 0.05;

const number = (text: string) => (text.trim() === '' ? NaN : Number(text));

/** The window typed by the user in seconds, or null when it is left to the backend. */
export function typedWindow(settings: PersistenceSettings): { before: number; after: number } | null {
  if (!settings.beforeMs.trim() && !settings.afterMs.trim()) return null;
  const before = Number(settings.beforeMs) / 1000, after = Number(settings.afterMs) / 1000;
  return before >= 0 && after >= 0 && before + after > 0 && Number.isFinite(before + after) ? { before, after } : null;
}

export function buildQuery(settings: PersistenceSettings, picture: Picture | null): PersistenceQuery {
  const query: PersistenceQuery = { channel: settings.channel, trigger: settings.trigger || settings.channel,
    edge: settings.edge };
  const window = typedWindow(settings);
  if (window) Object.assign(query, window);
  const level = number(settings.level);
  if (Number.isFinite(level)) query.level = level;
  if (!picture) return query;
  if (settings.fade !== 'off' && picture.since !== null) Object.assign(query, { since: picture.since, armed: picture.armed });
  if (picture.locked) {
    const { info } = picture;
    Object.assign(query, { before: info.before_s, after: info.after_s, hysteresis: info.hysteresis });
    if (info.kind === 'analog') Object.assign(query, { vMin: picture.vMin, vMax: picture.vMax });
  }
  return query;
}

/** Adds the answer to the picture, or replaces it when its passes are not only new ones. */
export function addAnswer(picture: Picture | null, key: string, answer: Persistence, sentSince: number | undefined,
  fade: Fade, now: number): Picture {
  const rows = answer.grid.length, cols = answer.grid[0]?.length ?? 0;
  const grid = new Float64Array(rows * cols);
  answer.grid.forEach((row, y) => grid.set(row, y * cols));
  const add = picture !== null && picture.locked && sentSince !== undefined && !answer.restarted && answer.tracked;
  if (add) {
    const seconds = Number(fade);
    const keep = Number.isFinite(seconds) ? Math.exp(-(now - picture.at) / 1000 / seconds) : 1;
    for (let i = 0; i < grid.length; i++) grid[i] += picture.grid[i] * keep;
  }
  return {
    key, grid, rows, cols,
    vMin: answer.v_min, vMax: answer.v_max,
    total: (add ? picture.total : 0) + answer.passes,
    skipped: (add ? picture.skipped : 0) + answer.skipped,
    missed: Boolean(picture?.missed) || (sentSince !== undefined && (answer.gap || answer.restarted)),
    since: answer.next,
    armed: answer.armed,
    at: now,
    locked: add || answer.passes > 0,
    info: answer,
  };
}

/** A wider scale when the answer had values outside the picture's; null when it fits. */
export function grownRange(picture: Picture, answer: Persistence): { vMin: number; vMax: number } | null {
  if (!picture.locked || answer.kind !== 'analog' || answer.data_min === null || answer.data_max === null) return null;
  const margin = (answer.data_max - answer.data_min) * 0.1 || 0.5;
  const vMin = answer.clipped_low ? Math.min(picture.vMin, answer.data_min - margin) : picture.vMin;
  const vMax = answer.clipped_high ? Math.max(picture.vMax, answer.data_max + margin) : picture.vMax;
  return vMin < picture.vMin || vMax > picture.vMax ? { vMin, vMax } : null;
}

/** The same picture on another scale: each row's passes move to the row of its level. */
export function rescaled(picture: Picture, vMin: number, vMax: number): Picture {
  const { rows, cols } = picture;
  const grid = new Float64Array(rows * cols);
  for (let row = 0; row < rows; row++) {
    const value = picture.vMax - (row / (rows - 1)) * (picture.vMax - picture.vMin);
    const to = Math.max(0, Math.min(rows - 1, Math.round((vMax - value) / (vMax - vMin) * (rows - 1))));
    for (let col = 0; col < cols; col++) grid[to * cols + col] += picture.grid[row * cols + col];
  }
  return { ...picture, grid, vMin, vMax };
}

/** Empties the picture but keeps its place in the stream. */
export function cleared(picture: Picture): Picture {
  return { ...picture, grid: new Float64Array(picture.grid.length), total: 0, skipped: 0, missed: false, locked: false };
}
