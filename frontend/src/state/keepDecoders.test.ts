// @vitest-environment jsdom
import { beforeEach, expect, it } from 'vitest';
import { decoderSourceSession, readKeepDecoders, writeKeepDecoders } from './keepDecoders';

beforeEach(() => localStorage.clear());

it('remembers the preference, on by default', () => {
  expect(readKeepDecoders()).toBe(true);
  writeKeepDecoders(false);
  expect(readKeepDecoders()).toBe(false);
  writeKeepDecoders(true);
  expect(readKeepDecoders()).toBe(true);
});

it('names the session to copy decoders from only for single captures that have decoders', () => {
  const withDecoders = { id: 's1', decoders: [{}] };
  expect(decoderSourceSession(withDecoders, 'single')).toBe('s1');
  expect(decoderSourceSession(withDecoders, 'rolling')).toBeUndefined();
  expect(decoderSourceSession({ id: 's1', decoders: [] }, 'single')).toBeUndefined();
  expect(decoderSourceSession(null, 'single')).toBeUndefined();
  expect(decoderSourceSession(withDecoders, 'single', false)).toBeUndefined();
  writeKeepDecoders(false);
  expect(decoderSourceSession(withDecoders, 'single')).toBeUndefined();
});
