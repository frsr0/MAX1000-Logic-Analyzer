import { expect, it } from 'vitest';
import { adoptPageId, pageId, resetPageIdForTests } from './pageId';
import { withQueryParam } from './endpoint';

it('makes one id per page, adopts a handed-over id, and ignores an empty one', () => {
  resetPageIdForTests();
  const first = pageId();
  expect(first.length).toBeGreaterThan(8);
  expect(pageId()).toBe(first);
  adoptPageId(null);
  adoptPageId('');
  expect(pageId()).toBe(first);
  adoptPageId('from-page');
  expect(pageId()).toBe('from-page');
  resetPageIdForTests();
  expect(pageId()).not.toBe('from-page');
});

it('appends a query parameter to paths with and without a query', () => {
  expect(withQueryParam('/ws/a', 'client', 'x y')).toBe('/ws/a?client=x%20y');
  expect(withQueryParam('/ws/a?b=1', 'client', 'z')).toBe('/ws/a?b=1&client=z');
});
