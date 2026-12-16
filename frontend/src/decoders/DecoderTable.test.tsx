// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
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

const many = Array.from({ length: 250 }, (_, i) => ({ id: `e${i}`, decoder_id: 'uart', type: 'data',
  start_sample: i * 10, end_sample: i * 10 + 5, start_time: i, end_time: i, label: `p${i}`, severity: 'normal' as const, fields: { n: i } }));
const pagedFetch = () => vi.fn(async (input: RequestInfo | URL) => {
  const q = new URL(String(input), 'http://x').searchParams;
  const off = Number(q.get('offset')); const lim = Number(q.get('limit'));
  return Response.json({ events: many.slice(off, off + lim), total: many.length });
});
const twoDecoders = () => useApp.setState({ activeSession: session('s', { decoders: [
  { id: 'uart', decoder_id: 'uart', name: '', status: 'done', event_count: 250 },
  { id: 'spi', decoder_id: 'spi', name: 'SPI bus', status: 'done', event_count: 250 },
] as never[] }) });

it('marks the clicked row selected and highlights it in the waveform', async () => {
  vi.stubGlobal('fetch', pagedFetch()); twoDecoders();
  render(<DecoderTable />);
  const cell = await screen.findByText('p3');
  fireEvent.click(cell);
  const row = cell.closest('tr')!;
  expect(row.getAttribute('aria-current')).toBe('true');
  expect(row.className).toContain('selected');
  expect(waveformView.highlight?.id).toBe('e3');
  expect(screen.getByText('p4').closest('tr')?.getAttribute('aria-current')).toBeNull();
});

it('highlights the row under a hovered waveform box and scrolls it into view only inside the table', async () => {
  vi.stubGlobal('fetch', pagedFetch()); twoDecoders();
  const rect = (top: number, bottom: number) => ({ top, bottom, height: bottom - top }) as DOMRect;
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    if (this.tagName === 'THEAD') return rect(0, 20);
    if (this.classList.contains('table-scroll')) return rect(100, 200);
    return this.textContent?.includes('p10') ? rect(50, 70) : this.textContent?.includes('p20') ? rect(190, 230) : rect(120, 140);
  });
  render(<DecoderTable />);
  await screen.findByText('p3');
  const scroller = document.querySelector('.table-scroll') as HTMLElement;
  scroller.scrollTop = 100;
  act(() => waveformView.setHoverEvent('e10'));
  expect(screen.getByText('p10').closest('tr')?.className).toContain('hovered');
  expect(scroller.scrollTop).toBe(100 - (100 + 20 - 50));
  act(() => waveformView.setHoverEvent('e20'));
  expect(scroller.scrollTop).toBe(30 + 30);
  const before = scroller.scrollTop;
  act(() => waveformView.setHoverEvent('e5'));
  expect(scroller.scrollTop).toBe(before);
  act(() => waveformView.setHoverEvent('e150'));
  expect(document.body.textContent).not.toContain('p150');
  expect(screen.getByText('1–100')).toBeTruthy();
  act(() => waveformView.setHoverEvent(null));
  expect(document.querySelector('tr.hovered')).toBeNull();
});

it('switches to the right page and decoder when a waveform box is clicked', async () => {
  const fetcher = pagedFetch();
  vi.stubGlobal('fetch', fetcher); twoDecoders();
  render(<DecoderTable />);
  await screen.findByText('p3');
  act(() => waveformView.setHighlight(many[7]));
  expect(screen.getByText('p7').closest('tr')?.className).toContain('selected');
  act(() => waveformView.setHighlight(many[205] as never));
  await screen.findByText('p205');
  expect(screen.getByText('201–250')).toBeTruthy();
  expect(screen.getByText('p205').closest('tr')?.getAttribute('aria-current')).toBe('true');
  act(() => waveformView.setHighlight({ ...many[3], decoder_id: 'spi' } as never));
  await waitFor(() => expect((screen.getAllByRole('combobox')[0] as HTMLSelectElement).value).toBe('spi'));
  await screen.findByText('p3');
  expect(screen.getByText('1–100')).toBeTruthy();
  expect(screen.getByText('p3').closest('tr')?.className).toContain('selected');
  act(() => waveformView.setHighlight({ ...many[3], id: 'other', decoder_id: 'gone' } as never));
  act(() => waveformView.setHighlight(null));
  expect(document.querySelector('tr.selected')).toBeNull();
});

it('leaves the page alone when the page search cannot be completed', async () => {
  let emptied = false;
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const off = Number(new URL(String(input), 'http://x').searchParams.get('offset'));
    if (off === 0) return Response.json({ events: many.slice(0, 100), total: 250 });
    if (off === 125 && !emptied) { emptied = true; return Response.json({ events: [], total: 250 }); }
    throw new Error('offline');
  });
  vi.stubGlobal('fetch', fetcher); twoDecoders();
  render(<DecoderTable />);
  await screen.findByText('p3');
  act(() => waveformView.setHighlight(many[205] as never));
  await waitFor(() => expect(fetcher.mock.calls.some((c) => String(c[0]).includes('offset=125'))).toBe(true));
  await new Promise((r) => setTimeout(r, 0));
  expect(screen.getByText('1–100')).toBeTruthy();
  act(() => waveformView.setHighlight(many[206] as never));
  await new Promise((r) => setTimeout(r, 0));
  expect(screen.getByText('1–100')).toBeTruthy();
});

it('abandons a page search when another event is picked meanwhile', async () => {
  const gates: (() => void)[] = [];
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const q = new URL(String(input), 'http://x').searchParams;
    const off = Number(q.get('offset')); const lim = Number(q.get('limit'));
    if (lim === 1) await new Promise<void>((r) => gates.push(r));
    return Response.json({ events: many.slice(off, off + lim), total: many.length });
  });
  vi.stubGlobal('fetch', fetcher); twoDecoders();
  render(<DecoderTable />);
  await screen.findByText('p3');
  act(() => waveformView.setHighlight(many[205] as never));
  await waitFor(() => expect(gates.length).toBe(1));
  act(() => waveformView.setHighlight(many[4] as never));
  gates.shift()!();
  await new Promise((r) => setTimeout(r, 0));
  expect(screen.getByText('1–100')).toBeTruthy();
  act(() => waveformView.setHighlight(many[205] as never));
  await waitFor(() => expect(gates.length).toBe(1));
  gates.shift()!();
  await waitFor(() => expect(gates.length).toBe(1));
  act(() => waveformView.setHighlight(null));
  gates.shift()!();
  await new Promise((r) => setTimeout(r, 0));
  expect(screen.getByText('1–100')).toBeTruthy();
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
