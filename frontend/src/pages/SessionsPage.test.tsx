// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api, ApiError } from '../api/client';
import type { SessionSummary } from '../api/types';
import { useApp } from '../state/appStore';
import { useAnalysisViews, type AnalysisView } from '../state/analysisViews';
import { viewMeta } from '../test/viewMeta';
import { SessionsPage } from './SessionsPage';

const summary = (id: string, extra: Partial<SessionSummary> = {}): SessionSummary => ({
  id, name: `Session ${id}`, created_at: 1_700_000_000, num_samples: 2048,
  sample_rate: 2_000_000, duration_s: 2.5, decoder_count: 2, tags: ['lab'],
  device: 'MAX1000', mock: false, has_analog: false, modified_at: 1_700_000_001,
  channel_count: 16, marker_count: 0, notes: '', ...extra,
});
const HIDDEN = { hide_tests: true, hide_mock: true };
const listing = (sessions: SessionSummary[], total = sessions.length) => ({ sessions, total, offset: 0, limit: 100 });

beforeEach(() => {
  localStorage.clear();
  useApp.setState(useApp.getInitialState(), true);
  vi.spyOn(api, 'sessions').mockResolvedValue(listing([]));
  useAnalysisViews.getState().clear();
});
const withTabs = (...ids: string[]) => {
  for (const id of ids) {
    useAnalysisViews.getState().switchSession(id);
    useAnalysisViews.getState().show({ id: `eye:${id}`, kind: 'eye', title: `Eye: ${id}`, sessionId: id, ...viewMeta,
      data: { channel: 'd0', baud: 1, unit_samples: 1, traces: 1, grid: [] } } as AnalysisView);
  }
};
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it('keeps the library usable when initial and reload list requests fail', async () => {
  vi.mocked(api.sessions).mockRejectedValueOnce(new Error('offline'));
  const first = render(<SessionsPage />);
  await waitFor(() => expect(api.sessions).toHaveBeenCalledOnce());
  first.unmount();

  vi.mocked(api.sessions).mockResolvedValueOnce(listing([summary('a')]));
  vi.spyOn(api, 'duplicateSession').mockResolvedValue(summary('a') as never);
  render(<SessionsPage />);
  const duplicate = await screen.findByRole('button', { name: 'Dup' });
  vi.mocked(api.sessions).mockRejectedValueOnce(new Error('reload failed'));
  fireEvent.click(duplicate);
  await waitFor(() => expect(api.sessions).toHaveBeenCalledTimes(3));
});

it('lists, searches and paginates sessions with hardware metadata', async () => {
  const sessions = [summary('a'), summary('b', { sample_rate: 20_000, duration_s: 0.01, mock: true, has_analog: true })];
  vi.mocked(api.sessions).mockResolvedValue(listing(sessions, 201));
  useApp.setState({ activeSession: { id: 'a' } as never });
  const { container } = render(<SessionsPage />);
  await waitFor(() => expect(screen.getByText(/Showing 201 of 201 sessions/)).toBeTruthy());
  expect(screen.getByText('2.0 MHz')).toBeTruthy();
  expect(screen.getByText('20.0 kHz')).toBeTruthy();
  expect(screen.getByText('2.50 s')).toBeTruthy();
  expect(screen.getByText('10.0 ms')).toBeTruthy();
  expect(screen.getByText('MAX1000 (mock) ∿')).toBeTruthy();
  expect(container.querySelector('tr.selected .session-name')!.textContent).toBe('Session a');
  expect(api.sessions).toHaveBeenCalledWith('', 0, 100, HIDDEN);
  expect(screen.getByText('Page 1 of 3')).toBeTruthy();
  expect((screen.getByRole('button', { name: 'Previous' }) as HTMLButtonElement).disabled).toBe(true);

  fireEvent.click(screen.getByRole('button', { name: 'Next' }));
  await waitFor(() => expect(api.sessions).toHaveBeenLastCalledWith('', 100, 100, HIDDEN));
  expect(screen.getByText('Page 2 of 3')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Previous' }));
  await waitFor(() => expect(api.sessions).toHaveBeenLastCalledWith('', 0, 100, HIDDEN));
  fireEvent.change(screen.getByLabelText('Search sessions'), { target: { value: 'tagged' } });
  await waitFor(() => expect(api.sessions).toHaveBeenLastCalledWith('tagged', 0, 100, HIDDEN));
});

it('opens, renames, tags, duplicates and conditionally deletes rows', async () => {
  const sessions = [summary('a')];
  vi.mocked(api.sessions).mockResolvedValue({ ...listing(sessions), total: undefined as never });
  const openSession = vi.fn().mockResolvedValue(undefined);
  const setPage = vi.fn();
  const toast = vi.fn();
  useApp.setState({ openSession, setPage, toast });
  vi.spyOn(api, 'patchSession').mockResolvedValue(sessions[0] as never);
  vi.spyOn(api, 'duplicateSession').mockResolvedValue(sessions[0] as never);
  vi.spyOn(api, 'deleteSession').mockResolvedValue({ ok: true } as never);
  const { container } = render(<SessionsPage />);
  await screen.findByRole('button', { name: 'Session a' });
  const row = container.querySelector('tbody tr') as HTMLElement;

  fireEvent.click(within(row).getByRole('button', { name: 'Open' }));
  await waitFor(() => expect(openSession).toHaveBeenCalledWith('a'));
  expect(setPage).toHaveBeenCalledWith('capture');
  // The name is a link that opens the session; Rename swaps it for a field.
  fireEvent.click(within(row).getByRole('button', { name: 'Session a' }));
  await waitFor(() => expect(openSession).toHaveBeenCalledTimes(2));
  fireEvent.click(within(row).getByRole('button', { name: 'Rename Session a' }));
  let name = within(row).getByRole('textbox', { name: 'New name for Session a' });
  fireEvent.blur(name);
  expect(api.patchSession).not.toHaveBeenCalled();
  expect(within(row).getByRole('button', { name: 'Session a' })).toBeTruthy();
  fireEvent.click(within(row).getByRole('button', { name: 'Rename Session a' }));
  name = within(row).getByRole('textbox', { name: 'New name for Session a' });
  fireEvent.change(name, { target: { value: 'Dropped' } });
  fireEvent.keyDown(name, { key: 'Escape' });
  expect(api.patchSession).not.toHaveBeenCalled();
  fireEvent.keyDown(name, { key: 'a' });
  fireEvent.click(within(row).getByRole('button', { name: 'Rename Session a' }));
  name = within(row).getByRole('textbox', { name: 'New name for Session a' });
  fireEvent.change(name, { target: { value: 'Renamed' } });
  fireEvent.keyDown(name, { key: 'Enter' });
  await waitFor(() => expect(api.patchSession).toHaveBeenCalledWith('a', { name: 'Renamed' }));
  const tags = within(row).getByDisplayValue('lab');
  fireEvent.change(tags, { target: { value: ' one, , two ' } });
  fireEvent.blur(tags);
  await waitFor(() => expect(api.patchSession).toHaveBeenCalledWith('a', { tags: ['one', 'two'] }));
  fireEvent.click(within(row).getByRole('button', { name: 'Dup' }));
  await waitFor(() => expect(api.duplicateSession).toHaveBeenCalledWith('a'));
  fireEvent.click(within(row).getByRole('button', { name: 'Del' }));
  expect(within(row).getByRole('group', { name: 'Delete session "Session a"?' })).toBeTruthy();
  fireEvent.click(within(row).getByRole('button', { name: 'Cancel' }));
  expect(api.deleteSession).not.toHaveBeenCalled();
  fireEvent.click(within(row).getByRole('button', { name: 'Del' }));
  fireEvent.click(within(row).getByRole('button', { name: 'Delete' }));
  withTabs('a', 'b');
  fireEvent.click(within(row).getByRole('button', { name: 'Del' }));
  fireEvent.click(within(row).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(api.deleteSession).toHaveBeenCalledWith('a'));
  // the deleted session's analysis tabs go with it, the other's stay
  await waitFor(() => expect(useAnalysisViews.getState().sessionsWithViews()).toEqual(['b']));

  openSession.mockRejectedValueOnce(new Error('cannot open'));
  fireEvent.click(within(row).getByRole('button', { name: 'Open' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'cannot open'));
});

it('compares sessions with automatic and explicit alignment and renders all diff forms', async () => {
  const sessions = [summary('a'), summary('b')];
  vi.mocked(api.sessions).mockResolvedValue(listing(sessions, 2));
  const result = {
    a: { id: 'a', name: 'A' }, b: { id: 'b', name: 'B' }, identical_digital: false,
    sample_count_diff: -3, alignment_offset: 4, first_divergence: { a: 10, b: 14 },
    timing_deltas: [
      { channel: 0, first_edge_delta_samples: null, mean_period_delta_samples: 1.25, median_period_delta_samples: 2 },
      { channel: 1, first_edge_delta_samples: 3, mean_period_delta_samples: 0, median_period_delta_samples: -1 },
    ],
    settings_diff: { rate: { a: 1, b: 2 } },
    channel_diffs: [
      { channel: 0, a: { edges: 3, duty: .5 }, b: null },
      { channel: 1, a: null, b: { edges: 4, duty: .25 } },
    ],
  };
  vi.spyOn(api, 'compareSessions').mockResolvedValue(result as never);
  const toast = vi.fn(); useApp.setState({ toast });
  const { container } = render(<SessionsPage />);
  await screen.findByRole('button', { name: 'Session a' });
  const rows = container.querySelectorAll('tbody tr');
  fireEvent.click(within(rows[0] as HTMLElement).getByRole('button', { name: 'Cmp...' }));
  expect(screen.getByText('Pick the second session to compare with...')).toBeTruthy();
  fireEvent.click(within(rows[0] as HTMLElement).getByRole('button', { name: 'x' }));
  expect(screen.queryByText('Pick the second session to compare with...')).toBeNull();
  fireEvent.click(within(rows[0] as HTMLElement).getByRole('button', { name: 'Cmp...' }));
  fireEvent.click(within(rows[1] as HTMLElement).getByRole('button', { name: 'Cmp!' }));
  await screen.findByText(/Compare: A vs B/);
  expect(api.compareSessions).toHaveBeenCalledWith('a', 'b', undefined);
  expect(screen.getByText(/first divergence A 10 \/ B 14/)).toBeTruthy();
  expect(screen.getAllByText('—')).toHaveLength(3);
  expect(screen.getByText(/3 \/ 50\.0%/)).toBeTruthy();
  expect(screen.getByText(/4 \/ 25\.0%/)).toBeTruthy();

  vi.mocked(api.compareSessions).mockResolvedValueOnce({ ...result, identical_digital: true,
    first_divergence: null, timing_deltas: undefined, settings_diff: {}, channel_diffs: [] } as never);
  fireEvent.change(screen.getByPlaceholderText('auto'), { target: { value: '-2' } });
  fireEvent.click(screen.getByRole('button', { name: 'Recompare' }));
  await waitFor(() => expect(api.compareSessions).toHaveBeenLastCalledWith('a', 'b', -2));
  expect(await screen.findByText('yes')).toBeTruthy();
  expect(screen.getByText(/no digital divergence/)).toBeTruthy();
  vi.mocked(api.compareSessions).mockRejectedValueOnce(new Error('compare failed'));
  fireEvent.click(screen.getByRole('button', { name: 'Recompare' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'compare failed'));
  fireEvent.click(within(screen.getByRole('heading', { name: /Compare: A vs B/ })).getByRole('button', { name: 'x' }));
  expect(screen.queryByText(/Compare: A vs B/)).toBeNull();
});

it('imports JSON, CSV and VCD files and reports import failures', async () => {
  vi.spyOn(api, 'importSession').mockResolvedValue({ name: 'JSON capture' } as never);
  vi.spyOn(api, 'importWaveform').mockImplementation(async (_text, kind) => ({ name: `${kind} capture` }) as never);
  const toast = vi.fn(); useApp.setState({ toast });
  const { container } = render(<SessionsPage />);
  const input = container.querySelector('input[type="file"]') as HTMLInputElement;
  const upload = async (name: string, text = 'data') => {
    const file = new File([text], name);
    Object.defineProperty(file, 'text', { value: vi.fn().mockResolvedValue(text) });
    fireEvent.change(input, { target: { files: [file] } });
    await waitFor(() => expect(toast).toHaveBeenCalledWith('success', expect.stringContaining('Imported')));
  };
  fireEvent.click(screen.getByRole('button', { name: 'Import JSON / CSV / VCD' }));
  await upload('capture.json');
  await upload('capture.CSV');
  await upload('capture.vcd');
  expect(api.importSession).toHaveBeenCalledWith('data');
  expect(api.importWaveform).toHaveBeenCalledWith('data', 'csv');
  expect(api.importWaveform).toHaveBeenCalledWith('data', 'vcd');

  vi.mocked(api.importSession).mockRejectedValueOnce(new Error('bad file'));
  const bad = new File(['bad'], 'bad.json');
  Object.defineProperty(bad, 'text', { value: vi.fn().mockResolvedValue('bad') });
  fireEvent.change(input, { target: { files: [bad] } });
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'Import failed: bad file'));
  fireEvent.change(input, { target: { files: [] } });
});

it('deletes everything the list shows, after the count is typed in a dialog', async () => {
  const row = { id: 'a', name: 'HW validated', created_at: 0, num_samples: 1, sample_rate: 1000,
    duration_s: 1, decoder_count: 0, tags: [], device: 'MAX1000', mock: false, has_analog: false };
  vi.spyOn(api, 'sessions').mockResolvedValue({ sessions: [row], total: 1, offset: 0, limit: 100,
    counts: { all: 1, mock: 0, tests: 0, modes: { single: 1 } } } as never);
  const remove = vi.spyOn(api, 'deleteMatchingSessions').mockResolvedValueOnce({ deleted: 1 });
  const toast = vi.fn();
  useApp.setState({ toast, refreshSessions: vi.fn() });
  render(<SessionsPage />);
  // The default hide switches narrow the list to the real captures: deleting "all matching"
  // would take every one of them, so bulk actions need a search or a mode.
  await screen.findByText(/Showing 1 of/);
  expect(screen.queryByRole('region', { name: 'Bulk actions' })).toBeNull();
  // A mode picks sessions: bulk actions appear, away from the search box.
  fireEvent.change(screen.getByLabelText('Filter by mode'), { target: { value: 'single' } });
  const bulk = await screen.findByRole('region', { name: 'Bulk actions' });
  expect(screen.getByLabelText('Search sessions').closest('div')!.querySelector('button')).toBeNull();
  fireEvent.change(screen.getByLabelText('Filter by mode'), { target: { value: '' } });
  // With every filter off and nothing typed there is no way to delete everything by accident.
  fireEvent.click(screen.getByRole('checkbox', { name: 'Hide test runs' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Hide mock runs' }));
  await waitFor(() => expect(screen.queryByRole('region', { name: 'Bulk actions' })).toBeNull());
  expect(bulk.isConnected).toBe(false);

  fireEvent.change(screen.getByLabelText('Search sessions'), { target: { value: 'HW' } });
  fireEvent.click(await screen.findByRole('button', { name: 'Delete the 1 matching session' }));
  const dialog = screen.getByRole('dialog');
  expect(dialog.getAttribute('aria-modal')).toBe('true');
  expect(within(dialog).getByText('Search: "HW" (in names, ids, tags and notes)')).toBeTruthy();
  expect(within(dialog).getByText('Filters: none')).toBeTruthy();
  const confirm = within(dialog).getByRole('button', { name: 'Delete 1 session' }) as HTMLButtonElement;
  expect(confirm.disabled).toBe(true);
  expect(remove).not.toHaveBeenCalled();
  // Escape cancels
  fireEvent.keyDown(within(dialog).getByRole('textbox'), { key: 'Escape' });
  expect(screen.queryByRole('dialog')).toBeNull();

  // Bulk delete does not say which sessions went: those with tabs that are now gone lose them.
  withTabs('gone', 'kept', 'flaky');
  vi.spyOn(api, 'session').mockImplementation(async (id: string) => {
    if (id === 'gone') throw new ApiError(404, 'not found');
    if (id === 'flaky') throw new Error('offline');
    return {} as never;
  });
  fireEvent.click(screen.getByRole('button', { name: 'Delete the 1 matching session' }));
  fireEvent.change(screen.getByRole('textbox', { name: /Type 1/ }), { target: { value: '2' } });
  expect((screen.getByRole('button', { name: 'Delete 1 session' }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(screen.getByRole('textbox', { name: /Type 1/ }), { target: { value: '1' } });
  fireEvent.click(screen.getByRole('button', { name: 'Delete 1 session' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('success', 'Deleted 1 session'));
  expect(useAnalysisViews.getState().sessionsWithViews()).toEqual(['flaky', 'kept']);
  expect(remove).toHaveBeenCalledWith('HW', 1, {});

  remove.mockRejectedValueOnce(new Error('changed'));
  fireEvent.click(await screen.findByRole('button', { name: 'Delete the 1 matching session' }));
  fireEvent.change(screen.getByRole('textbox', { name: /Type 1/ }), { target: { value: 'Delete' } });
  fireEvent.click(screen.getByRole('button', { name: 'Delete 1 session' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'changed'));
});

it('bulk delete sends the same filters as the list and says what they are', async () => {
  const counts = { all: 5, mock: 1, tests: 1, modes: { analog: 3 } };
  vi.mocked(api.sessions).mockResolvedValue({ ...listing([summary('a')], 3), counts });
  const remove = vi.spyOn(api, 'deleteMatchingSessions').mockResolvedValue({ deleted: 3 });
  useApp.setState({ toast: vi.fn(), refreshSessions: vi.fn() });
  render(<SessionsPage />);
  fireEvent.change(await screen.findByRole('combobox', { name: 'Filter by mode' }), { target: { value: 'analog' } });
  await waitFor(() => expect(api.sessions).toHaveBeenLastCalledWith('', 0, 100, { ...HIDDEN, mode: 'analog' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Delete all 3 matching' }));
  const dialog = screen.getByRole('dialog');
  expect(within(dialog).getByText('Search: none')).toBeTruthy();
  expect(within(dialog).getByText('Filters: hide test runs, hide mock runs, mode Analog — one channel (analog)')).toBeTruthy();
  fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: '3' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Delete 3 sessions' }));
  await waitFor(() => expect(remove).toHaveBeenCalledWith('', 3, { ...HIDDEN, mode: 'analog' }));
});

it('hides test and mock runs by default, remembers the choice and says what is hidden', async () => {
  const counts = { all: 4322, mock: 900, tests: 3100,
    modes: { single: 4000, analog: 300, analog_fast: 20, nope_mode: 2 } };
  vi.mocked(api.sessions).mockResolvedValue({ ...listing([summary('a')], 342), counts });
  render(<SessionsPage />);
  expect(await screen.findByText(/Showing 342 of 4,322 sessions/)).toBeTruthy();
  expect(screen.getByText(/3,980 hidden by filters/)).toBeTruthy();
  expect((screen.getByRole('checkbox', { name: 'Hide test runs' }) as HTMLInputElement).checked).toBe(true);
  expect((screen.getByRole('checkbox', { name: 'Hide mock runs' }) as HTMLInputElement).checked).toBe(true);
  expect(screen.getByText('Hide test runs (3,100)')).toBeTruthy();
  const select = screen.getByRole('combobox', { name: 'Filter by mode' }) as HTMLSelectElement;
  const labels = Array.from(select.options).map((o) => o.text);
  expect(labels).toContain('Digital capture (4,000)');
  expect(labels).toContain('Analog — one channel — analog (300)');
  expect(labels).toContain('Analog — one channel — analog_fast (20)');
  expect(labels).toContain('nope_mode (2)');

  fireEvent.change(select, { target: { value: 'analog' } });
  await waitFor(() => expect(api.sessions).toHaveBeenLastCalledWith('', 0, 100, { ...HIDDEN, mode: 'analog' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Hide mock runs' }));
  await waitFor(() => expect(api.sessions).toHaveBeenLastCalledWith('', 0, 100, { hide_tests: true, mode: 'analog' }));
  expect(JSON.parse(localStorage.getItem('msa_sessions_filters')!)).toEqual({ hideTests: true, hideMock: false });

  // a selected mode the search no longer finds stays selectable, with none in it
  vi.mocked(api.sessions).mockResolvedValue({ ...listing([], 0), counts: { ...counts, modes: { single: 1 } } });
  fireEvent.click(screen.getByRole('checkbox', { name: 'Hide test runs' }));
  await waitFor(() => expect(api.sessions).toHaveBeenLastCalledWith('', 0, 100, { mode: 'analog' }));
  await waitFor(() => expect(Array.from(select.options).map((o) => o.text)).toContain('Analog — one channel (0)'));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Hide test runs' }));
  await waitFor(() => expect(api.sessions).toHaveBeenLastCalledWith('', 0, 100, { hide_tests: true, mode: 'analog' }));
  fireEvent.click(screen.getByRole('button', { name: 'Show all' }));
  await waitFor(() => expect(api.sessions).toHaveBeenLastCalledWith('', 0, 100, {}));
  expect(JSON.parse(localStorage.getItem('msa_sessions_filters')!)).toEqual({ hideTests: false, hideMock: false });
  expect(select.value).toBe('');
});

it('starts from the saved toggles, and from the defaults when they are unreadable', async () => {
  localStorage.setItem('msa_sessions_filters', JSON.stringify({ hideTests: false }));
  const first = render(<SessionsPage />);
  await waitFor(() => expect(api.sessions).toHaveBeenLastCalledWith('', 0, 100, { hide_mock: true }));
  first.unmount();
  localStorage.setItem('msa_sessions_filters', '{broken');
  render(<SessionsPage />);
  await waitFor(() => expect(api.sessions).toHaveBeenLastCalledWith('', 0, 100, HIDDEN));
});
