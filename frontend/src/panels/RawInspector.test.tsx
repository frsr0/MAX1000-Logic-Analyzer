// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { RawInspector } from './RawInspector';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { session } from '../test/session';

beforeEach(async () => {
  localStorage.clear();
  useApp.setState(useApp.getInitialState(), true);
  await waveformView.load('', 256, 1000, null);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('keeps the latest raw window when responses arrive out of order', async () => {
  let finishOld!: (response: Response) => void;
  const fetcher = vi.fn()
    .mockImplementationOnce(() => new Promise<Response>((resolve) => { finishOld = resolve; }))
    .mockResolvedValueOnce(Response.json({ digital_packed: [0x00ff] }));
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ activeSession: session('s') });
  render(<RawInspector />);
  fireEvent.click(screen.getByRole('button', { name: 'Next 64 samples' }));
  expect(await screen.findByText('0x00FF')).toBeTruthy();
  await act(async () => finishOld(Response.json({ digital_packed: [0xaaaa] })));
  expect(screen.queryByText('0xAAAA')).toBeNull();
  expect(screen.getByText('0x00FF')).toBeTruthy();
  expect(fetcher).toHaveBeenNthCalledWith(2, '/api/sessions/s/raw?start=64&end=128', expect.anything());
});

it('shows empty state without a session and does not make a request', () => {
  const fetcher = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  render(<RawInspector />);
  expect(screen.getByText('No session open.')).toBeTruthy();
  expect(fetcher).not.toHaveBeenCalled();
});

it('displays exact hex and bit values, bounds navigation, and jumps from a row', async () => {
  const fetcher = vi.fn(async () => Response.json({ digital_packed: [0x8001, 0] }));
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ activeSession: session('s') });
  waveformView.cursorA = 10;
  render(<RawInspector />);
  expect(await screen.findByText('0x8001')).toBeTruthy();
  expect(document.querySelector('.raw-bits')!.textContent).toBe('1000 0000 0000 0001');
  expect(screen.getByText('0x0000')).toBeTruthy();
  expect(screen.getByRole('spinbutton').getAttribute('value')).toBe('10');
  fireEvent.click(screen.getByText('0x8001'));
  expect([waveformView.start, waveformView.end]).toEqual([0, 256]);
  fireEvent.click(screen.getByRole('button', { name: 'Previous 64 samples' }));
  await waitFor(() => expect(screen.getByRole('spinbutton').getAttribute('value')).toBe('0'));
  fireEvent.change(screen.getByRole('spinbutton'), { target: { value: '1000' } });
  fireEvent.keyDown(screen.getByRole('spinbutton'), { key: 'Enter' });
  await waitFor(() => expect(screen.getByRole('spinbutton').getAttribute('value')).toBe('192'));
  waveformView.cursorA = null;
  fireEvent.click(screen.getByRole('button', { name: 'Go to cursor A' }));
  await waitFor(() => expect(screen.getByRole('spinbutton').getAttribute('value')).toBe('0'));
  waveformView.cursorA = 42;
  fireEvent.click(screen.getByRole('button', { name: 'Go to cursor A' }));
  await waitFor(() => expect(screen.getByRole('spinbutton').getAttribute('value')).toBe('42'));
  waveformView.setView(100.9, 150.9);
  fireEvent.click(screen.getByRole('button', { name: 'Go to view' }));
  await waitFor(() => expect(screen.getByRole('spinbutton').getAttribute('value')).toBe('100'));
});

it('clears rows for missing digital data and current errors, but ignores obsolete errors', async () => {
  let failOld!: (error: Error) => void;
  const fetcher = vi.fn()
    .mockImplementationOnce(() => new Promise((_resolve, reject) => { failOld = reject; }))
    .mockResolvedValueOnce(Response.json({ digital_packed: [42] }))
    .mockResolvedValueOnce(Response.json({}))
    .mockRejectedValueOnce(new Error('offline'));
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ activeSession: session('s') });
  render(<RawInspector />);
  fireEvent.click(screen.getByRole('button', { name: 'Next 64 samples' }));
  expect(await screen.findByText('0x002A')).toBeTruthy();
  await act(async () => failOld(new Error('obsolete')));
  expect(screen.getByText('0x002A')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Next 64 samples' }));
  await waitFor(() => expect(screen.queryByText('0x002A')).toBeNull());
  fireEvent.click(screen.getByRole('button', { name: 'Next 64 samples' }));
  await act(async () => {});
  expect(screen.getAllByRole('row')).toHaveLength(1);
});

it('names its controls, loads the start sample on Enter or blur only, and marks the cursor A row', async () => {
  const fetcher = vi.fn(async () => Response.json({ digital_packed: [1, 2, 3] }));
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ activeSession: session('s') });
  waveformView.cursorA = 11.2;
  render(<RawInspector />);
  expect(await screen.findByText('0x0002')).toBeTruthy();
  for (const name of ['Previous 64 samples', 'Next 64 samples', 'Go to cursor A', 'Go to view']) {
    expect(screen.getByRole('button', { name })).toBeTruthy();
  }
  // Bit header names the channel behind each nibble.
  expect(screen.getByText('D15–D12')).toBeTruthy();
  expect(screen.getByText('D3–D0')).toBeTruthy();
  // Rows start at sample 11 (cursor A); sample 11 is the highlighted one.
  const rows = screen.getAllByRole('row').slice(1);
  expect(rows[0].className).toContain('raw-cursor-row');
  expect(rows[1].className).not.toContain('raw-cursor-row');
  expect(fetcher).toHaveBeenCalledTimes(1);

  const input = screen.getByRole('spinbutton', { name: 'Start sample' });
  fireEvent.change(input, { target: { value: '5' } });
  fireEvent.keyDown(input, { key: 'a' });
  expect(fetcher).toHaveBeenCalledTimes(1);          // typing alone does not load
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
  fireEvent.change(input, { target: { value: '70' } });
  fireEvent.blur(input);
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(3));
  fireEvent.blur(input);                              // unchanged: no reload
  fireEvent.change(input, { target: { value: '' } });
  fireEvent.blur(input);                              // invalid: restored, no load
  expect((input as HTMLInputElement).value).toBe('70');
  expect(fetcher).toHaveBeenCalledTimes(3);
  waveformView.cursorA = null;
});

it('says why the table is empty: no digital channels, or nothing in this range', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({ digital_packed: [] })));
  useApp.setState({ activeSession: session('s', { channels: [{ id: 'a0', type: 'analog' }] as never[] }) });
  render(<RawInspector />);
  expect(await screen.findByText(/No digital channels in this capture/)).toBeTruthy();
  cleanup();
  useApp.setState({ activeSession: session('s', { channels: [{ id: 'd0', type: 'digital' }] as never[] }) });
  render(<RawInspector />);
  expect(await screen.findByText('No samples in this range.')).toBeTruthy();
});
