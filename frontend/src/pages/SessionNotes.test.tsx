// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api, ApiError } from '../api/client';
import type { SessionSummary } from '../api/types';
import { useApp } from '../state/appStore';
import { session } from '../test/session';
import { SessionNotes } from './SessionNotes';
import { SessionsPage } from './SessionsPage';

const long = `${'x'.repeat(250)}\nthe end`;
const row = (notes: string): SessionSummary => ({
  id: 's', name: 'Run', created_at: 0, modified_at: 0, num_samples: 1, sample_rate: 1000,
  duration_s: 0.001, decoder_count: 0, tags: [], device: 'MAX1000', mock: false,
  has_analog: false, channel_count: 1, marker_count: 0, notes,
});
let server = '';
beforeEach(() => {
  server = long;
  localStorage.clear();
  useApp.setState(useApp.getInitialState(), true);
  vi.spyOn(api, 'session').mockImplementation(async () => session('s', { notes: server }));
  vi.spyOn(api, 'patchSession').mockImplementation(async (_id, body) => {
    if (body.notes_base !== undefined && server !== body.notes_base && server !== body.notes) {
      throw new ApiError(409, 'changed elsewhere');
    }
    server = body.notes!;
    return {} as never;
  });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const box = () => screen.getByRole('textbox', { name: 'Notes of Run' }) as HTMLTextAreaElement;
const open = async (notes = long.slice(0, 200)) => {
  const saved = vi.fn();
  render(<SessionNotes session={row(notes)} onSaved={saved} />);
  fireEvent.click(screen.getByRole('button', { name: notes ? 'Edit notes of Run' : 'Add notes to Run' }));
  await screen.findByRole('textbox');
  return saved;
};

it('edits the whole notes, not the preview, and saves on leaving the box', async () => {
  const saved = await open();
  expect(box().value).toBe(long);
  fireEvent.change(box(), { target: { value: 'two\nlines' } });
  fireEvent.blur(box());
  await waitFor(() => expect(saved).toHaveBeenCalledOnce());
  expect(api.patchSession).toHaveBeenCalledWith('s', { notes: 'two\nlines', notes_base: long });
  expect(screen.queryByRole('textbox')).toBeNull();
});

it('saves with Ctrl+Enter, clears, and keeps a plain Enter as a new line', async () => {
  const saved = await open('short');
  box().focus();
  fireEvent.change(box(), { target: { value: '' } });
  fireEvent.keyDown(box(), { key: 'Enter' });
  expect(api.patchSession).not.toHaveBeenCalled();
  fireEvent.keyDown(box(), { key: 'Enter', metaKey: true });
  await waitFor(() => expect(saved).toHaveBeenCalled());
  expect(server).toBe('');
});

it('restores on Escape and does not write unchanged notes', async () => {
  server = '';
  await open('');
  fireEvent.change(box(), { target: { value: 'never' } });
  fireEvent.keyDown(box(), { key: 'Escape' });
  expect(screen.queryByRole('textbox')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Add notes to Run' }));
  await screen.findByRole('textbox');
  fireEvent.blur(box());
  await waitFor(() => expect(screen.queryByRole('textbox')).toBeNull());
  expect(api.patchSession).not.toHaveBeenCalled();
});

it.each([['Save mine over them', 'mine'], ['Keep theirs', 'theirs']])(
  'does not overwrite notes changed elsewhere until asked: %s', async (choice, kept) => {
    const saved = await open();
    server = 'theirs';
    fireEvent.change(box(), { target: { value: 'mine' } });
    fireEvent.keyDown(box(), { key: 'Enter', ctrlKey: true });
    fireEvent.blur(box());
    await screen.findByRole('alert');
    expect(screen.getByRole('alert').textContent).toContain('“theirs”');
    fireEvent.blur(box());
    expect(server).toBe('theirs');
    fireEvent.click(screen.getByRole('button', { name: choice }));
    await waitFor(() => expect(saved).toHaveBeenCalled());
    expect(server).toBe(kept);
  });

it('shows that the other copy is empty', async () => {
  await open();
  server = '';
  fireEvent.change(box(), { target: { value: 'mine' } });
  fireEvent.blur(box());
  expect((await screen.findByRole('alert')).textContent).toContain('(empty)');
});

it('reports a failed read or save', async () => {
  const toast = vi.fn();
  useApp.setState({ toast });
  vi.mocked(api.session).mockRejectedValueOnce(new Error('gone'));
  render(<SessionNotes session={row('n')} onSaved={() => {}} />);
  const edit = () => fireEvent.click(screen.getByRole('button', { name: 'Edit notes of Run' }));
  edit();
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'gone'));
  server = 'n';
  edit();
  await screen.findByRole('textbox');
  fireEvent.change(box(), { target: { value: 'new' } });
  vi.mocked(api.patchSession).mockRejectedValueOnce(new Error('offline'));
  fireEvent.blur(box());
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'Notes not saved: offline'));
  // a 409 for another reason (the control lock), and one whose re-read fails
  vi.mocked(api.patchSession).mockRejectedValueOnce(new ApiError(409, 'another device'));
  fireEvent.blur(box());
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'Notes not saved: another device'));
  vi.mocked(api.patchSession).mockRejectedValueOnce(new ApiError(409, 'busy'));
  vi.mocked(api.session).mockRejectedValueOnce(new Error('offline'));
  fireEvent.blur(box());
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'Notes not saved: busy'));
  expect(box().value).toBe('new');
});

it('gives the open capture the notes saved in the list, and leaves others alone', async () => {
  server = 'old';
  const refresh = vi.fn(async () => {});
  vi.spyOn(api, 'sessions').mockResolvedValue({ sessions: [row('old')], total: 1, offset: 0, limit: 100 });
  for (const [active, times] of [['s', 1], ['other', 1]] as const) {
    useApp.setState({ activeSession: session(active), refreshActiveSession: refresh });
    render(<SessionsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Edit notes of Run' }));
    await screen.findByRole('textbox', { name: 'Notes of Run' });
    fireEvent.change(box(), { target: { value: `from ${active}` } });
    fireEvent.blur(box());
    await waitFor(() => expect(server).toBe(`from ${active}`));
    await waitFor(() => expect(screen.queryByRole('textbox', { name: 'Notes of Run' })).toBeNull());
    expect(refresh).toHaveBeenCalledTimes(times);
    cleanup();
  }
});
