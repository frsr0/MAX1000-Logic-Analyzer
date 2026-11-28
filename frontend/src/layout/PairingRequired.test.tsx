// @vitest-environment jsdom
import { act, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { pairingHref, reportUnpaired, UNPAIRED_EVENT } from '../api/pairing';
import { PairingRequired, useUnpaired } from './PairingRequired';

afterEach(() => vi.unstubAllGlobals());

it('builds the pairing link from a pasted token', () => {
  expect(pairingHref('  a b/c ')).toBe('/pair?token=a%20b%2Fc');
  expect(pairingHref('   ')).toBeNull();
});

it('turns unpaired once any request is refused, and unsubscribes', () => {
  const remove = vi.spyOn(window, 'removeEventListener');
  const { result, unmount } = renderHook(() => useUnpaired());
  expect(result.current).toBe(false);
  act(() => reportUnpaired());
  expect(result.current).toBe(true);
  unmount();
  expect(remove).toHaveBeenCalledWith(UNPAIRED_EVENT, expect.any(Function));
});

it('sends a pasted token to the pairing link and ignores an empty one', () => {
  const assign = vi.fn();
  vi.stubGlobal('location', { ...window.location, assign });
  render(<PairingRequired />);
  expect(screen.getByRole('dialog', { name: 'Pair this browser' })).toBeTruthy();
  const button = screen.getByRole('button', { name: 'Pair' }) as HTMLButtonElement;
  expect(button.disabled).toBe(true);
  fireEvent.submit(button.closest('form')!);
  expect(assign).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('Access token'), { target: { value: ' tok ' } });
  expect(button.disabled).toBe(false);
  fireEvent.click(button);
  expect(assign).toHaveBeenCalledWith('/pair?token=tok');
});
