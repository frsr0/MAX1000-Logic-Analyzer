// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { DecoderTable } from './DecoderTable';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { session } from '../test/session';

beforeEach(async () => { useApp.setState(useApp.getInitialState(), true); await waveformView.load('', 1000, 1000, null); waveformView.setView(0, 100); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('requires one completed decoder', () => {
  const { rerender } = render(<DecoderTable />);
  expect(screen.getByText('Run a decoder to see the packet table.')).toBeTruthy();
  useApp.setState({ activeSession: session('s', { decoders: [{ status: 'running' }] as never[] }) });
  rerender(<DecoderTable />);
  expect(screen.getByText('Run a decoder to see the packet table.')).toBeTruthy();
});

it('formats fields, filters, paginates and jumps to the selected packet', async () => {
  const events = [{ id: 'e', decoder_id: 'uart', type: 'data', start_sample: 400, end_sample: 420,
    start_time: 0.002, end_time: 0.003, label: 'byte', severity: 'warning',
    fields: { none: null, missing: undefined, yes: true, no: false, byte: 65, fraction: 1.234567, text: 'ok' } },
  { id: 'e2', decoder_id: 'uart', type: 'data', start_sample: 500, end_sample: 510,
    start_time: 0.004, end_time: 0.005, label: 'next', severity: 'normal',
    fields: { none: 0, yes: false, no: true, byte: 1, fraction: 2.5, text: 'no', missing: 'x' } }];
  const fetcher = vi.fn(async (_input: RequestInfo | URL) => Response.json({ events, total: 250 }));
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ activeSession: session('s', { decoders: [
    { id: 'uart', decoder_id: 'uart', name: '', status: 'done', event_count: 250 },
    { id: 'spi', decoder_id: 'spi', name: 'SPI bus', status: 'done', event_count: 1 },
  ] as never[] }) });
  render(<DecoderTable />);
  expect(await screen.findByText('65 (0x41)')).toBeTruthy();
  expect(screen.getAllByText('✓').length).toBe(2); expect(screen.getAllByText('✗').length).toBe(2);
  expect(screen.getByText('1.2346')).toBeTruthy(); expect(screen.getByText('ok')).toBeTruthy();
  expect(screen.getByText('250 packets')).toBeTruthy();
  expect(screen.getByText('Fraction').getAttribute('title')).toBe('fraction');
  expect(screen.getAllByText('Data').length).toBe(2);
  fireEvent.click(screen.getByText('byte'));
  expect([waveformView.start, waveformView.end]).toEqual([360, 460]);
  expect(screen.getByText('byte').closest('tr')?.className).toContain('selected');
  fireEvent.change(screen.getByPlaceholderText('search packets…'), { target: { value: 'AA & BB' } });
  fireEvent.change(screen.getAllByRole('combobox')[1], { target: { value: 'error' } });
  await waitFor(() => expect(String(fetcher.mock.calls[fetcher.mock.calls.length - 1][0])).toContain('search=AA%20%26%20BB&severity=error'));
  fireEvent.click(screen.getByRole('button', { name: '⟩' }));
  await waitFor(() => expect(screen.getByText('101–200')).toBeTruthy());
  fireEvent.click(screen.getByRole('button', { name: '⟨' }));
  await waitFor(() => expect(screen.getByText('1–100')).toBeTruthy());
  fireEvent.change(screen.getAllByRole('combobox')[0], { target: { value: 'spi' } });
  await waitFor(() => expect(String(fetcher.mock.calls[fetcher.mock.calls.length - 1][0])).toContain('/decoders/spi/table?offset=0'));
});

it('shows fields that never change once above the table and searches readable kinds', async () => {
  const ev = (id: string, byte: number) => ({ id, decoder_id: 'rs', type: 'rs485_byte', start_sample: byte, end_sample: byte + 1,
    start_time: 0, end_time: 0, label: `b${byte}`, severity: 'normal',
    fields: { byte, baud: 9600, polarity: 'A>B is 1', threshold_v: 0.2 } });
  const fetcher = vi.fn(async (_input: RequestInfo | URL) => Response.json({ events: [ev('a', 1), ev('b', 2)], total: 2 }));
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ activeSession: session('s', { decoders: [
    { id: 'rs', decoder_id: 'rs485', name: '', status: 'done', event_count: 2 }] as never[] }) });
  render(<DecoderTable />);
  const line = await screen.findByText(/All rows:/);
  expect(line.textContent).toBe('All rows: Baud 9600 (0x2580) · Polarity A>B is 1 · Threshold (V) 0.20000');
  expect(screen.queryByText('Baud')).toBeNull();
  expect(screen.getByText('Byte')).toBeTruthy();
  expect(screen.getAllByText('RS-485 byte').length).toBe(2);
  fireEvent.change(screen.getByPlaceholderText('search packets…'), { target: { value: 'RS-485 byte' } });
  await waitFor(() => expect(String(fetcher.mock.calls[fetcher.mock.calls.length - 1][0])).toContain('search=rs485_byte'));
});

it('does not fold a single row', async () => {
  const events = [{ id: 'a', decoder_id: 'rs', type: 'x', start_sample: 1, end_sample: 2, start_time: 0, end_time: 0,
    label: 'l', severity: 'normal', fields: { baud: 9600 } }];
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({ events, total: 1 })));
  useApp.setState({ activeSession: session('s', { decoders: [
    { id: 'rs', decoder_id: 'rs485', name: '', status: 'done', event_count: 1 }] as never[] }) });
  render(<DecoderTable />);
  expect(await screen.findByText('Baud')).toBeTruthy();
  expect(screen.queryByText(/All rows:/)).toBeNull();
});

it('clears current rows on failures and ignores responses from a replaced session', async () => {
  let finish!: (response: Response) => void;
  let fail!: (error: Error) => void;
  const fetcher = vi.fn()
    .mockRejectedValueOnce(new Error('offline'))
    .mockImplementationOnce(() => new Promise<Response>((resolve) => { finish = resolve; }))
    .mockImplementationOnce(() => new Promise<Response>((_resolve, reject) => { fail = reject; }));
  vi.stubGlobal('fetch', fetcher);
  const done = [{ id: 'uart', decoder_id: 'uart', name: '', status: 'done', event_count: 1 }] as never[];
  useApp.setState({ activeSession: session('old', { decoders: done }) });
  const { rerender } = render(<DecoderTable />);
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(1));
  useApp.setState({ activeSession: session('pending', { decoders: done }) }); rerender(<DecoderTable />);
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
  useApp.setState({ activeSession: session('none') }); rerender(<DecoderTable />);
  finish(Response.json({ events: [{ id: 'old', fields: {} }], total: 1 }));
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(screen.getByText('Run a decoder to see the packet table.')).toBeTruthy();
  useApp.setState({ activeSession: session('rejecting', { decoders: done }) }); rerender(<DecoderTable />);
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(3));
  useApp.setState({ activeSession: session('none') }); rerender(<DecoderTable />);
  fail(new Error('late failure'));
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(screen.getByText('Run a decoder to see the packet table.')).toBeTruthy();
});
