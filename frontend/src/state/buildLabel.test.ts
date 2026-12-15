import { expect, it } from 'vitest';
import { buildLabel, buildTitle, shortCommit } from './buildLabel';

const HASH = '50ea400175dcd674d8aebf4573b9bf19392dde68';

it('shortens a commit to seven characters, keeping the dirty mark', () => {
  expect(shortCommit(HASH)).toBe('50ea400');
  expect(shortCommit(`${HASH}-dirty`)).toBe('50ea400-dirty');
  expect(shortCommit('')).toBe('');
  expect(shortCommit(undefined)).toBe('');
  expect(shortCommit(null)).toBe('');
});

it('labels a build by version and commit, leaving out what is unknown', () => {
  expect(buildLabel('3.0.0', HASH)).toBe('v3.0.0 · 50ea400');
  expect(buildLabel('3.0.0', `${HASH}-dirty`)).toBe('v3.0.0 · 50ea400-dirty');
  expect(buildLabel('3.0.0', '')).toBe('v3.0.0');
  expect(buildLabel('', HASH)).toBe('50ea400');
  expect(buildLabel(undefined, undefined)).toBe('');
});

it('gives the full commit and build time for a tooltip', () => {
  expect(buildTitle(HASH, '2026-12-15T15:00:00+00:00'))
    .toBe(`Commit ${HASH}, built 2026-12-15T15:00:00+00:00`);
  expect(buildTitle(`${HASH}-dirty`, '')).toBe(`Commit ${HASH}, with uncommitted changes`);
  expect(buildTitle(HASH)).toBe(`Commit ${HASH}`);
  expect(buildTitle('')).toBe('Commit unknown');
  expect(buildTitle(null, null)).toBe('Commit unknown');
});
