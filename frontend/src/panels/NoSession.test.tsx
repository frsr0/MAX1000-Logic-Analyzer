// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { NoSession } from './NoSession';
import { useApp } from '../state/appStore';

beforeEach(() => useApp.setState(useApp.getInitialState(), true));
afterEach(cleanup);

it('explains the empty state and opens the Sessions page', () => {
  useApp.setState({ page: 'capture' });
  render(<NoSession />);
  expect(screen.getByText('No session open.')).toBeTruthy();
  expect(screen.getByText('Run a capture, or open a saved session.')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Open Sessions' }));
  expect(useApp.getState().page).toBe('sessions');
});
