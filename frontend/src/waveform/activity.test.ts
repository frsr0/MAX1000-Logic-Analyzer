import { expect, it } from 'vitest';
import { toggledBits } from './activity';
import type { WaveformPayload } from '../api/binary';

const payload = (arrays: Record<string, Uint16Array>): WaveformPayload => ({
  header: { session_id: 's', start: 0, end: 8, num_samples: 8, sample_rate: 1000,
    mode: 'raw', samples_per_bin: 1, arrays: [] },
  arrays: new Map(Object.entries(arrays)),
});

it('finds the lines that change between raw samples', () => {
  // d0 toggles, d1 stays high, d2 stays low, d4 toggles once
  const raw = Uint16Array.from([0b00010, 0b00011, 0b00010, 0b10010]);
  expect(toggledBits(payload({ digital: raw }))).toBe(0b10001);
});

it('finds a line that never changes in raw data as idle, including a single sample', () => {
  expect(toggledBits(payload({ digital: Uint16Array.from([0b110, 0b110, 0b110]) }))).toBe(0);
  expect(toggledBits(payload({ digital: Uint16Array.from([0xffff]) }))).toBe(0);
});

it('finds toggling inside a reduced bin (and differs from or)', () => {
  const and = Uint16Array.from([0b000, 0b000]);
  const or = Uint16Array.from([0b001, 0b000]);
  expect(toggledBits(payload({ digital_and: and, digital_or: or }))).toBe(0b001);
});

it('finds a level change that falls between two reduced bins', () => {
  // every bin is internally steady, but d1 is low in bin 0 and high in bin 2
  const and = Uint16Array.from([0b101, 0b101, 0b111]);
  const or = Uint16Array.from([0b101, 0b101, 0b111]);
  expect(toggledBits(payload({ digital_and: and, digital_or: or }))).toBe(0b010);
});

it('reports no activity for reduced bins that are all steady and equal', () => {
  const steady = Uint16Array.from([0b1010, 0b1010, 0b1010]);
  expect(toggledBits(payload({ digital_and: steady, digital_or: steady }))).toBe(0);
});

it('gives 0 for a payload with no digital data', () => {
  expect(toggledBits(payload({}))).toBe(0);
});
