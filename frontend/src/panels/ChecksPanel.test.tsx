// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ChecksPanel } from './ChecksPanel';
import { buildSpec, emptyForm, loadForm, saveForm } from './checkSpec';
import { api } from '../api/client';
import type { CheckResult } from '../api/types';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { session } from '../test/session';

const decoder = (id: string, name: string, status = 'done') => ({ id, decoder_id: 'uart', name, enabled: true,
  channels: {}, settings: {}, status: status as never, event_count: 2, warning_count: 0 });
const answer = (extra: Partial<CheckResult> = {}): CheckResult => ({ passed: true, verdict: 'passed',
  event_count: 1, error_count: 0, failures: [], problems: [], warnings: [], rules: [], junit_xml: '<testsuite/>', ...extra });

beforeEach(async () => {
  localStorage.clear();
  useApp.setState(useApp.getInitialState(), true);
  await waveformView.load('', 1000, 1000, null);
  waveformView.setView(0, 100);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

const open = (decoders = [decoder('u', 'Console'), decoder('v', '', 'running')]) => {
  useApp.setState({ activeSession: session('s', { name: 'My run', decoders }),
    decoderTypes: [{ id: 'uart', name: 'UART' } as never] });
  return render(<ChecksPanel />);
};
const set = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } });
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }));

it('needs a session', () => {
  render(<ChecksPanel />);
  expect(screen.getByText('No session open.')).toBeTruthy();
});

it('builds rules, runs them on one decoder and jumps to the offending event', async () => {
  const run = vi.spyOn(api, 'validateSession').mockResolvedValue(answer({ passed: false, verdict: 'failed',
    error_count: 2, event_count: 3, problems: ['a problem'], warnings: ['a warning'], rules: [
      { rule: 'expected_events', index: 0, label: 'Expect a uart_byte event', status: 'passed', reason: 'Found', sample: null },
      { rule: 'max_errors', index: 0, label: 'At most 0 error events', status: 'failed', reason: '2 error events', sample: 500 },
      { rule: 'duration_bounds', index: 0, label: 'Every spi_word lasts at least 1 s', status: 'not_checked', reason: 'No events', sample: null },
    ] }));
  open();
  set('Most error events', '0');
  set('Fewest events', '2');
  press('Add expected event');
  set('Event type of expected event 1', 'uart_byte');
  set('Fields of expected event 1', 'byte=0x55, ok=TRUE, name="7", word=ACK,');
  press('Add duration rule');
  set('Event type of duration rule 1', 'spi_word');
  set('Shortest of duration rule 1', '1');
  set('Longest of duration rule 1', '2000');
  set('Decoder to check', 'u');
  press('Run checks');
  await screen.findByText('Failed');
  expect(run).toHaveBeenCalledWith('s', { decoder_instance: 'u', junit: true, spec: { max_errors: 0, min_events: 2,
    expected_events: [{ type: 'uart_byte', fields: { byte: 85, ok: true, name: '7', word: 'ACK' } }],
    duration_bounds: [{ type: 'spi_word', min_s: 1e-6, max_s: 0.002 }] } });
  const items = screen.getByRole('list', { name: 'Rule results' }).children;
  expect([...items].map((li) => li.querySelector('strong')!.textContent)).toEqual(['PASS', 'FAIL', 'NOT CHECKED']);
  expect(items[0].textContent).toContain('Expect a UART byte event');
  expect(screen.getByText('a problem')).toBeTruthy();
  expect(screen.getByText('a warning')).toBeTruthy();
  press('Go to the event of: At most 0 error events');
  expect([waveformView.start, waveformView.end]).toEqual([450, 550]);

  const urls: string[] = [];
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: (u: string) => urls.push(u) }));
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    expect(this.download).toBe('My_run-checks.xml');
  });
  press('Download JUnit XML');
  expect(click).toHaveBeenCalled();
  expect(urls).toEqual(['blob:x']);

  // a changed rule makes the answer stale
  set('Fewest events', '3');
  expect(screen.queryByText('Failed')).toBeNull();
});

it('remembers the rules, removes them and runs on all decoders', async () => {
  const run = vi.spyOn(api, 'validateSession').mockResolvedValue(answer());
  open();
  press('Add expected event');
  press('Add expected event');
  press('Add duration rule');
  press('Add duration rule');
  press('Remove expected event 2');
  press('Remove duration rule 2');
  cleanup();
  open();
  expect(screen.getAllByRole('button', { name: /^Remove/ })).toHaveLength(2);
  press('Remove duration rule 1');
  press('Run checks');
  await screen.findByText('Passed');
  expect(run).toHaveBeenCalledWith('s', { junit: true, spec: { expected_events: [{ type: 'uart_byte' }] } });
  expect(screen.getByRole('status').textContent).toBe('Passed · 1 event, 0 errors');
});

it('says not checked is no pass, and that there is nothing to check without a decoder', async () => {
  vi.spyOn(api, 'validateSession').mockResolvedValue(answer({ passed: false, verdict: 'not_checked' }));
  open([]);
  expect(screen.getByText(/No decoder yet/)).toBeTruthy();
  press('Run checks');
  expect(await screen.findByText('Not checked (this is not a pass)')).toBeTruthy();
});

it('names a decoder that has no name by its type, or its id', () => {
  open([decoder('u', ''), { ...decoder('z', ''), decoder_id: 'mystery' }]);
  expect([...(screen.getByLabelText('Decoder to check') as HTMLSelectElement).options].map((o) => o.text))
    .toEqual(['All decoders', 'UART (done)', 'mystery (done)']);
});

it('reports a check that could not run', async () => {
  const toast = vi.fn();
  useApp.setState({ toast });
  vi.spyOn(api, 'validateSession').mockRejectedValue(new Error('offline'));
  open();
  useApp.setState({ toast });
  await act(async () => { press('Run checks'); });
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'Check failed to run: offline'));
});

it('copies the spec, or shows it where the clipboard is not available', async () => {
  const writeText = vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('no'));
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
  open();
  set('Most error events', '1');
  await act(async () => { press('Copy spec as JSON'); });
  expect(screen.getByText(/Copied\./)).toBeTruthy();
  expect(writeText).toHaveBeenCalledWith(JSON.stringify({ max_errors: 1 }, null, 2));
  await act(async () => { press('Copy spec as JSON'); });
  const box = screen.getByLabelText('Spec as JSON') as HTMLTextAreaElement;
  expect(JSON.parse(box.value)).toEqual({ max_errors: 1 });
  fireEvent.focus(box);
});

it('shows what is wrong with the form and will not run it', () => {
  open();
  set('Most error events', '-1');
  set('Fewest events', '1.5');
  press('Add expected event');
  set('Event type of expected event 1', ' ');
  set('Fields of expected event 1', 'byte, =3');
  press('Add duration rule');
  set('Event type of duration rule 1', '');
  expect(screen.getAllByRole('alert').map((a) => a.textContent)).toEqual([
    'Most error events must be a whole number, 0 or more', 'Fewest events must be a whole number, 0 or more',
    'Expected event 1 needs an event type', 'Expected event 1: write fields as name=value',
    'Duration rule 1 needs an event type', 'Duration rule 1 needs a shortest or longest time']);
  expect((screen.getByRole('button', { name: 'Run checks' }) as HTMLButtonElement).disabled).toBe(true);
});

it('refuses a time that is not a number and survives bad storage', () => {
  const rows = { ...emptyForm(), durations: [{ type: 'a', min: 'x', max: '' }, { type: 'a', min: '', max: 'y' }] };
  expect(buildSpec(rows).errors).toEqual(['Duration rule 1: times must be numbers', 'Duration rule 2: times must be numbers']);
  localStorage.setItem('msa_checks', '{');
  expect(loadForm()).toEqual(emptyForm());
  localStorage.setItem('msa_checks', '{"expected": 3}');
  expect(loadForm()).toEqual(emptyForm());
  localStorage.setItem('msa_checks', '{"durations": 3}');
  expect(loadForm()).toEqual(emptyForm());
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('full'); });
  expect(() => saveForm(emptyForm())).not.toThrow();
});

it('edits one row of several without touching the others', () => {
  open();
  press('Add expected event');
  press('Add expected event');
  set('Event type of expected event 2', 'spi_word');
  expect(loadForm().expected.map((row) => row.type)).toEqual(['uart_byte', 'spi_word']);
});
