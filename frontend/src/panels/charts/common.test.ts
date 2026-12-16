import { expect, it } from 'vitest';
import { formatHz, formatPlain, formatSeconds, formatSecondsRange, formatVolts, labelFontPx, niceTicks, plotArea, toTicks } from './common';

it('scales label size with the chart within limits', () => {
  expect([labelFontPx(100, 100), labelFontPx(800, 480), labelFontPx(3000, 2000)]).toEqual([11, 15, 18]);
});

it('formats frequencies, times and volts with units', () => {
  expect([0, 440, 1500, 12_000, 2_500_000, -2000].map(formatHz))
    .toEqual(['0 Hz', '440 Hz', '1.5 kHz', '12 kHz', '2.5 MHz', '-2 kHz']);
  expect([0, 2, 0.5, 0.0025, 0.000004, 0.0000005].map(formatSeconds))
    .toEqual(['0 s', '2 s', '500 ms', '2.5 ms', '4 µs', '500 ns']);
  expect([formatVolts(-3.5), formatPlain(0.30000000000000004)]).toEqual(['-3.5 V', '0.3']);
});

it('picks round tick values inside the range', () => {
  expect(niceTicks(0, 62_500)).toEqual([0, 20_000, 40_000, 60_000]);
  expect(niceTicks(-1.2, 3.4, 6)).toEqual([-1, 0, 1, 2, 3]);
  expect(niceTicks(0, 1, 5)).toEqual([0, 0.2, 0.4, 0.6, 0.8, 1]);
  expect(niceTicks(5, 5)).toEqual([5]);
  expect(niceTicks(0, 0)).toEqual([0]);
  expect(niceTicks(0, 9, 1)).toEqual([0, 10].filter((v) => v <= 9));
});

it('turns values into fractions of the axis, tolerating an empty axis', () => {
  expect(toTicks([0, 5, 10], 0, 10, String)).toEqual([
    { frac: 0, label: '0' }, { frac: 0.5, label: '5' }, { frac: 1, label: '10' }]);
  expect(toTicks([3], 3, 3, String)).toEqual([{ frac: 0, label: '3' }]);
});

it('leaves room for axis labels and never returns a non-positive plot', () => {
  const plot = plotArea(800, 400);
  expect(plot.left + plot.width + plot.font * 3).toBe(800);
  expect(plotArea(10, 10).width).toBe(1);
  expect(plotArea(10, 10).height).toBe(1);
});

it('formats a span of time in one unit', () => {
  expect(formatSecondsRange(0.01240, 0.01875)).toBe('12.4–18.75 ms');
  expect(formatSecondsRange(0, 2.5)).toBe('0–2.5 s');
  expect(formatSecondsRange(0.0000025, 0.000004)).toBe('2.5–4 µs');
  expect(formatSecondsRange(0, 0.0000000125)).toBe('0–12.5 ns');
  expect(formatSecondsRange(-0.002, 0.0005)).toBe('-2–0.5 ms');
});
