import { expect, it } from 'vitest';
import { plural } from './plural';

it('uses the singular only for exactly one', () => {
  expect(plural(1, 'session')).toBe('1 session');
  expect(plural(0, 'session')).toBe('0 sessions');
  expect(plural(2, 'session')).toBe('2 sessions');
  expect(plural(1234, 'packet')).toBe('1,234 packets');
  expect(plural(2, 'entry', 'entries')).toBe('2 entries');
});
