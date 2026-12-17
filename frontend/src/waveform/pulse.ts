// Pulse measurements under the pointer: width and level of the pulse the
// pointer is on, its period, frequency and duty cycle. The search runs
// outward from the pointer sample and stops after two edges per side, so the
// cost depends on the pulse length, never on the capture length.
//
// An "edge" at sample e means sample e is the first of a new level (the same
// convention as the backend's find_edges). The pulse under the pointer is the
// samples [L1, R1) between the nearest edges either side; L2 and R2 are the
// next edges outward and give the neighbouring opposite pulses.

import type { WaveformPayload } from '../api/binary';
import type { ChannelInfo } from '../api/types';
import { fmtFreq, fmtTime } from './renderer';

export interface PulseSide {
  /** Edge samples found, nearest to the pointer first (at most two). */
  found: number[];
  /**
   * Why the search ended: `done` (two edges found), `capture` (ran into the
   * start or end of the capture), `window` (ran out of loaded data short of
   * the capture, so edges beyond are unknown) or `mixed` (reached a reduced
   * bin that holds a transition at an unknown position).
   */
  end: 'done' | 'capture' | 'window' | 'mixed';
  /** Sample where the search stopped (capture edge or edge of loaded data). */
  bound: number;
}

export interface PulseScan {
  /** Level under the pointer; null when the pointer is inside a mixed bin. */
  level: 0 | 1 | null;
  left: PulseSide;
  right: PulseSide;
}

const MIXED = 2;

/**
 * Scan outward from sample `p` over `state(u)` for units u in [0, n). A unit
 * is `unit` samples wide and unit 0 starts at sample `lo`; state is 0, 1, or
 * MIXED for a reduced bin that holds a transition.
 */
function scanUnits(state: (u: number) => number, n: number, lo: number, unit: number,
                   p: number, numSamples: number): PulseScan | null {
  const u0 = Math.floor((p - lo) / unit);
  if (u0 < 0 || u0 >= n) return null;
  const level = state(u0);
  const at = (u: number) => Math.round(lo + u * unit);
  const hi = Math.min(Math.round(lo + n * unit), numSamples);
  const left: PulseSide = { found: [], end: 'done', bound: lo };
  const right: PulseSide = { found: [], end: 'done', bound: hi };
  if (level === MIXED) {
    left.end = right.end = 'mixed';
    return { level: null, left, right };
  }
  let cur = level;
  let j = u0;
  while (left.found.length < 2) {
    if (j === 0) { left.end = lo <= 0 ? 'capture' : 'window'; break; }
    const prev = state(j - 1);
    if (prev === MIXED) { left.end = 'mixed'; break; }
    if (prev !== cur) { left.found.push(at(j)); cur = prev; }
    j--;
  }
  cur = level;
  j = u0;
  while (right.found.length < 2) {
    if (j === n - 1) { right.end = hi >= numSamples ? 'capture' : 'window'; break; }
    const next = state(j + 1);
    if (next === MIXED) { right.end = 'mixed'; break; }
    if (next !== cur) { right.found.push(at(j + 1)); cur = next; }
    j++;
  }
  return { level: level as 0 | 1, left, right };
}

/**
 * Scan the loaded waveform for the pulse on `ch` at sample `p`. Null when
 * the pointer is outside the loaded data or the line has no digital data.
 */
export function scanPulse(payload: WaveformPayload | null, ch: ChannelInfo, p: number,
                          numSamples: number): PulseScan | null {
  if (!payload) return null;
  const h = payload.header;
  const derived = ch.type === 'derived';
  const bit = derived ? 0 : parseInt(ch.id.slice(1), 10);
  if (h.mode === 'raw') {
    const arr = (derived ? payload.arrays.get(`derived:${ch.id}`)
      : payload.arrays.get('digital')) as Uint8Array | Uint16Array | undefined;
    if (!arr) return null;
    return scanUnits((u) => (arr[u] >> bit) & 1, arr.length, h.start, 1, p, numSamples);
  }
  const and = (derived ? payload.arrays.get(`derived_and:${ch.id}`)
    : payload.arrays.get('digital_and')) as Uint16Array | undefined;
  const or = (derived ? payload.arrays.get(`derived_or:${ch.id}`)
    : payload.arrays.get('digital_or')) as Uint16Array | undefined;
  if (!and || !or) return null;
  return scanUnits((u) => {
    const a = (and[u] >> bit) & 1;
    return a === ((or[u] >> bit) & 1) ? a : MIXED;
  }, and.length, h.bin_start ?? h.start, h.samples_per_bin, p, numSamples);
}

const unsure = (side: PulseSide) => side.end === 'window' || side.end === 'mixed';

/**
 * True when the loaded data cannot settle the answer: the pointer is in a
 * reduced bin that holds a transition, or a side ran out of loaded data or
 * reached such a bin before two edges were found.
 */
export function needsEdges(scan: PulseScan): boolean {
  return scan.level === null || unsure(scan.left) || unsure(scan.right);
}

/**
 * Replace the sides that ran out of loaded data (or reached a reduced bin
 * with a hidden transition) with the backend's exact answer.
 * `fetchEdges(start, end, limit, last)` has the shape of the /edges endpoint
 * and returns ascending sample indices; `fetchLevel()` returns the level at
 * the pointer and is only called when the loaded data could not tell.
 */
export async function refinePulse(
  scan: PulseScan, p: number, numSamples: number,
  fetchEdges: (start: number, end: number, limit: number, last: boolean) => Promise<number[]>,
  fetchLevel: () => Promise<0 | 1>,
): Promise<PulseScan> {
  const [level, left, right] = await Promise.all([
    scan.level === null ? fetchLevel() : scan.level,
    unsure(scan.left)
      ? fetchEdges(0, p + 1, 2, true).then((e): PulseSide => ({
        found: [...e].reverse(), end: e.length >= 2 ? 'done' : 'capture', bound: 0 }))
      : scan.left,
    unsure(scan.right)
      ? fetchEdges(p + 1, -1, 2, false).then((e): PulseSide => ({
        found: e, end: e.length >= 2 ? 'done' : 'capture', bound: numSamples }))
      : scan.right,
  ]);
  return { level, left, right };
}

export interface PulseMeasure {
  /** `zoom` when the pulse is narrower than a bin of the loaded data. */
  zoom: boolean;
  level: 0 | 1;
  /** Pulse width in samples; a lower bound when `open`. */
  width: number;
  open: boolean;
  /** True when the pulse reaches both ends of the capture (no edges at all). */
  noEdges: boolean;
  /** Period in samples, when a neighbouring pulse is bounded. */
  period: number | null;
  /** Fraction of the period spent high. */
  duty: number | null;
}

/** Resolve a scan into width, period and duty. Null when there is nothing under the pointer. */
export function measurePulse(scan: PulseScan | null): PulseMeasure | null {
  if (!scan) return null;
  const { left, right } = scan;
  if (scan.level === null || (left.found.length === 0 && left.end === 'mixed')
      || (right.found.length === 0 && right.end === 'mixed')) {
    return { zoom: true, level: 0, width: 0, open: false, noEdges: false, period: null, duty: null };
  }
  const level = scan.level;
  const start = left.found.length ? left.found[0] : left.bound;
  const stop = right.found.length ? right.found[0] : right.bound;
  const open = left.found.length === 0 || right.found.length === 0;
  const width = stop - start;
  const noEdges = left.found.length === 0 && right.found.length === 0
    && left.end === 'capture' && right.end === 'capture';
  let period: number | null = null;
  if (!open) {
    if (right.found.length > 1) period = right.found[1] - start;
    else if (left.found.length > 1) period = stop - left.found[1];
  }
  const duty = period === null ? null : (level ? width : period - width) / period;
  return { zoom: false, level, width, open, noEdges, period, duty };
}

/** "d3 high 104.2 µs · period 208.4 µs · 4.8000 kHz · duty 50%". */
export function describePulse(id: string, m: PulseMeasure | null, sampleRate: number,
                              pending = false): string {
  if (!m) return '';
  if (m.zoom) return pending ? `${id} measuring…` : `${id} zoom in to measure`;
  const lvl = m.level ? 'high' : 'low';
  if (m.noEdges) return `${id} ${lvl}, no edges in capture`;
  const parts = [m.open
    ? `${id} ${lvl} for ≥ ${fmtTime(m.width / sampleRate)}`
    : `${id} ${lvl} ${fmtTime(m.width / sampleRate)}`];
  if (m.period !== null) {
    const period = m.period / sampleRate;
    parts.push(`period ${fmtTime(period)}`, fmtFreq(1 / period),
      `duty ${Number((m.duty! * 100).toFixed(1))}%`);
  }
  return parts.join(' · ');
}
