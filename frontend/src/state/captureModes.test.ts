import { expect, it } from 'vitest';
import { ANALOG_MODES, ANALOG_ONLY_MODES, LIVE_MODES, modeLabel } from './captureModes';

it('derives the live and analog sets from the one table', () => {
  expect([...LIVE_MODES].sort()).toEqual(['analog_all_continuous', 'analog_continuous',
    'analog_pair_continuous', 'continuous', 'digital_narrow', 'mixed_continuous', 'rolling']);
  expect(ANALOG_MODES).toHaveLength(ANALOG_ONLY_MODES.length + 2);
});

it('names a saved mode, marking the continuous ones', () => {
  expect(modeLabel('single')).toBe('Digital capture');
  expect(modeLabel('rolling')).toBe('Digital capture (continuous)');
  expect(modeLabel('digital_narrow')).toBe('High-speed few channels (continuous)');
  expect(modeLabel('digital_narrow_single')).toBe('High-speed few channels');
  expect(LIVE_MODES).not.toContain('digital_narrow_single');
  expect(modeLabel('analog_pair_continuous')).toBe('Analog — two channels (continuous)');
  expect(modeLabel('from-another-tool')).toBe('from-another-tool');
});
