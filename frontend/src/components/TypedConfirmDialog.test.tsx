// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { TypedConfirmDialog } from './TypedConfirmDialog';

afterEach(cleanup);

const open = () => {
  const onConfirm = vi.fn();
  const onCancel = vi.fn();
  render(
    <>
      <button>opener</button>
      <TypedConfirmDialog title="Delete 12 sessions?" details={['one', 'two']} phrase="12"
        confirmLabel="Delete 12 sessions" onConfirm={onConfirm} onCancel={onCancel} />
    </>);
  return { onConfirm, onCancel };
};

it('only enables the confirm button once the count or "delete" is typed', () => {
  const { onConfirm } = open();
  const input = screen.getByRole('textbox', { name: /Type 12/ });
  const confirm = screen.getByRole('button', { name: 'Delete 12 sessions' }) as HTMLButtonElement;
  expect(document.activeElement).toBe(input);
  expect(confirm.disabled).toBe(true);
  fireEvent.change(input, { target: { value: '1' } });
  expect(confirm.disabled).toBe(true);
  fireEvent.change(input, { target: { value: ' 12 ' } });
  expect(confirm.disabled).toBe(false);
  fireEvent.change(input, { target: { value: 'DELETE' } });
  expect(confirm.disabled).toBe(false);
  fireEvent.click(confirm);
  expect(onConfirm).toHaveBeenCalledOnce();
});

it('cancels on Escape, on Cancel and on a click outside, but not on a click inside', () => {
  const { onCancel } = open();
  const dialog = screen.getByRole('dialog');
  fireEvent.mouseDown(dialog);
  expect(onCancel).not.toHaveBeenCalled();
  fireEvent.keyDown(dialog, { key: 'a' });
  fireEvent.keyDown(dialog, { key: 'Escape' });
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  fireEvent.mouseDown(dialog.parentElement!);
  expect(onCancel).toHaveBeenCalledTimes(3);
});

it('keeps Tab inside the dialog and gives focus back when it closes', () => {
  const view = render(<button>earlier</button>);
  const earlier = screen.getByRole('button', { name: 'earlier' });
  earlier.focus();
  const dialogView = render(
    <TypedConfirmDialog title="t" details={['x']} phrase="3" confirmLabel="Go" onConfirm={() => {}} onCancel={() => {}} />);
  const input = screen.getByRole('textbox');
  const cancel = screen.getByRole('button', { name: 'Cancel' });
  const dialog = screen.getByRole('dialog');
  // "Go" is disabled, so Cancel is the last stop
  cancel.focus();
  fireEvent.keyDown(dialog, { key: 'Tab' });
  expect(document.activeElement).toBe(input);
  fireEvent.keyDown(dialog, { key: 'Tab', shiftKey: true });
  expect(document.activeElement).toBe(cancel);
  // in the middle Tab is left to the browser
  input.focus();
  fireEvent.keyDown(dialog, { key: 'Tab' });
  expect(document.activeElement).toBe(input);
  dialogView.unmount();
  expect(document.activeElement).toBe(earlier);
  view.unmount();
});
