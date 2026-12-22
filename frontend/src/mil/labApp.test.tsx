// @vitest-environment jsdom
import { Suspense } from 'react';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { labApp } from './labApp';

afterEach(cleanup);

it('shows the app once its file has loaded', async () => {
  const App = labApp(async () => () => <p>the app</p>);
  render(<Suspense fallback="loading"><App /></Suspense>);
  expect(screen.getByText('loading')).toBeTruthy();
  expect(await screen.findByText('the app')).toBeTruthy();
});

it('says so inside the app when its file cannot be loaded', async () => {
  const App = labApp(() => Promise.reject(new Error('404')));
  render(<><p>rest of the page</p><Suspense fallback="loading"><App /></Suspense></>);
  expect((await screen.findByRole('alert')).textContent).toContain('could not be loaded');
  expect(screen.getByText('rest of the page')).toBeTruthy();
});
