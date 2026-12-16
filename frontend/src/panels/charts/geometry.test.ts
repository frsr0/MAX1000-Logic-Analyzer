import { expect, it } from 'vitest';
import { geometryOf, nearestIndex, pixelToData } from './geometry';

const g = geometryOf({ left: 10, top: 20, width: 100, height: 50 }, { lo: 0, hi: 10 }, { lo: -1, hi: 1 });

it('turns pixels inside the plot into data values, y growing upwards', () => {
  expect(pixelToData(g, 10, 70)).toEqual({ x: 0, y: -1 });
  expect(pixelToData(g, 110, 20)).toEqual({ x: 10, y: 1 });
  expect(pixelToData(g, 60, 45)).toEqual({ x: 5, y: 0 });
});

it('returns nothing outside the plot', () => {
  expect(pixelToData(g, 9, 40)).toBeNull();
  expect(pixelToData(g, 111, 40)).toBeNull();
  expect(pixelToData(g, 50, 19)).toBeNull();
  expect(pixelToData(g, 50, 71)).toBeNull();
});

it('finds the nearest entry of an ascending list', () => {
  const list = [0, 10, 20, 40];
  expect([-5, 0, 4, 6, 10, 29, 31, 40, 99].map((v) => nearestIndex(list, v))).toEqual([0, 0, 0, 1, 1, 2, 3, 3, 3]);
  expect(nearestIndex([], 3)).toBe(0);
});

it('keeps the full range equal to the drawn range when not zoomed', () => {
  expect(g.full).toEqual({ x: g.x, y: g.y });
});
