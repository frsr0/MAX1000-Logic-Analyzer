// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { ConfirmButton } from './ConfirmButton';

afterEach(cleanup);

const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;

it('asks inside the page and acts only on the confirm button', () => {
  const onConfirm = vi.fn();
  render(<ConfirmButton label="Clear" question="Clear it all?" confirmLabel="Yes, clear" onConfirm={onConfirm} />);
  expect(screen.queryByText('Clear it all?')).toBeNull();

  fireEvent.click(button('Clear'));
  expect(screen.getByRole('group', { name: 'Clear it all?' })).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Clear' })).toBeNull();
  fireEvent.click(button('Cancel'));
  expect(onConfirm).not.toHaveBeenCalled();
  expect(button('Clear')).toBeTruthy();

  fireEvent.click(button('Clear'));
  expect(button('Yes, clear').className).toBe('danger');
  fireEvent.click(button('Yes, clear'));
  expect(onConfirm).toHaveBeenCalledOnce();
  expect(button('Clear')).toBeTruthy();
});

it('passes its class to every button and honours disabled', () => {
  const { rerender } = render(
    <ConfirmButton label="Del" question="Delete?" confirmLabel="Delete" onConfirm={() => {}} className="slim" />);
  expect(button('Del').className).toBe('slim');
  fireEvent.click(button('Del'));
  expect(button('Delete').className).toBe('danger slim');
  expect(button('Cancel').className).toBe('slim');

  rerender(<ConfirmButton label="Del" question="Delete?" confirmLabel="Delete" onConfirm={() => {}} disabled />);
  expect(button('Delete').disabled).toBe(true);
  expect(button('Cancel').hasAttribute('class')).toBe(false);
});
