// Which digital lines ever change level. A bit is "active" when it toggles
// anywhere in the data a payload covers; the view ORs these masks together so
// a line that toggled once is never reported idle again.

import type { WaveformPayload } from '../api/binary';

/**
 * Bit mask (bit n = line dn) of lines that change level inside `payload`.
 *
 * Reduced (LOD / overview) payloads carry per-bin and/or masks. A line toggles
 * inside a bin where and != or, and between bins when the settled level
 * differs from bin 0, so the mask is exact for any bin size. Raw payloads are
 * compared sample to sample. Payloads without digital data give 0.
 */
export function toggledBits(payload: WaveformPayload): number {
  const and = payload.arrays.get('digital_and') as Uint16Array | undefined;
  const or = payload.arrays.get('digital_or') as Uint16Array | undefined;
  let mask = 0;
  if (and && or) {
    for (let i = 0; i < and.length; i++) mask |= (and[i] ^ or[i]) | (and[i] ^ and[0]);
    return mask;
  }
  const raw = payload.arrays.get('digital') as Uint16Array | undefined;
  if (raw) {
    for (let i = 1; i < raw.length; i++) mask |= raw[i] ^ raw[i - 1];
  }
  return mask;
}
