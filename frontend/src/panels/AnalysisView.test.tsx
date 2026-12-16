// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AnalysisView } from './AnalysisView';
import { useAnalysisViews, type AnalysisView as View } from '../state/analysisViews';
import { viewMeta } from '../test/viewMeta';
import { api } from '../api/client';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { session } from '../test/session';

const draw = vi.fn();
const ctx = new Proxy({} as Record<string, unknown>, {
  get(object, property) { return object[property as string] ?? ((...args: unknown[]) => draw(String(property), ...args)); },
  set(object, property, value) { object[property as string] = value; return true; },
}) as unknown as CanvasRenderingContext2D;
const view = (extra: Partial<View> = {}): View => ({ id: 'eye:d0', kind: 'eye', title: 'Eye: d0', sessionId: 's', ...viewMeta,
  data: { channel: 'd0', baud: 9600, unit_samples: 5, traces: 3, grid: [[1]] }, summary: ['3 folded traces'], ...extra } as View);
let size = { w: 800, h: 400 };

beforeEach(() => {
  draw.mockClear(); size = { w: 800, h: 400 };
  useAnalysisViews.getState().clear();
  useApp.setState(useApp.getInitialState(), true);
  waveformView.selectionStart = waveformView.selectionEnd = waveformView.cursorA = waveformView.cursorB = null;
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(ctx);
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => size.w });
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, get: () => size.h });
  Object.defineProperty(window, 'devicePixelRatio', { configurable: true, value: 2 });
});
afterEach(() => {
  cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals();
  Reflect.deleteProperty(HTMLElement.prototype, 'setPointerCapture');
  Reflect.deleteProperty(HTMLElement.prototype, 'clientWidth'); Reflect.deleteProperty(HTMLElement.prototype, 'clientHeight');
});

it('shows the title and summary as text and draws the chart at the wrapper size', () => {
  render(<AnalysisView view={view()} />);
  expect(screen.getByRole('region', { name: 'Eye: d0' })).toBeTruthy();
  expect(screen.getByText('3 folded traces')).toBeTruthy();
  const canvas = screen.getByLabelText('Eye: d0 chart') as HTMLCanvasElement;
  expect([canvas.width, canvas.height]).toEqual([1600, 800]);
  expect(draw.mock.calls.filter(([m]) => m === 'fillRect')).toHaveLength(1 + 33); // the cell and the colour key
  expect(draw.mock.calls).toContainEqual(['setTransform', 2, 0, 0, 2, 0, 0]);
});

it('joins the summary lines on one row, each line intact, with a decorative separator', () => {
  render(<AnalysisView view={view({ summary: ['Range: whole capture', '3 folded traces', 'Eye is open'] })} />);
  expect(screen.getByText('Range: whole capture')).toBeTruthy();
  expect(screen.getByText('3 folded traces')).toBeTruthy();
  expect(screen.getByText('Eye is open')).toBeTruthy();
  const seps = document.querySelectorAll('.analysis-view-sep');
  expect(seps).toHaveLength(2);
  seps.forEach((sep) => expect(sep.getAttribute('aria-hidden')).toBe('true'));
  expect(screen.queryByRole('heading')).toBeNull();
});

it('works without a summary and with a device pixel ratio of zero', () => {
  Object.defineProperty(window, 'devicePixelRatio', { configurable: true, value: 0 });
  render(<AnalysisView view={view({ summary: undefined })} />);
  expect((screen.getByLabelText('Eye: d0 chart') as HTMLCanvasElement).width).toBe(800);
});

it('redraws when resized and skips a wrapper that has no size', () => {
  let resize!: ResizeObserverCallback; let disconnected = false;
  vi.stubGlobal('ResizeObserver', class {
    constructor(callback: ResizeObserverCallback) { resize = callback; }
    observe() {}
    disconnect() { disconnected = true; }
  });
  const { unmount } = render(<AnalysisView view={view()} />);
  const canvas = screen.getByLabelText('Eye: d0 chart') as HTMLCanvasElement;
  size = { w: 300, h: 200 };
  act(() => resize([], {} as ResizeObserver));
  expect([canvas.width, canvas.height]).toEqual([600, 400]);
  size = { w: 0, h: 0 };
  act(() => resize([], {} as ResizeObserver));
  expect(canvas.width).toBe(600);
  unmount();
  expect(disconnected).toBe(true);
});

it('draws once when ResizeObserver is unavailable', () => {
  vi.stubGlobal('ResizeObserver', undefined);
  render(<AnalysisView view={view()} />);
  expect((screen.getByLabelText('Eye: d0 chart') as HTMLCanvasElement).width).toBe(1600);
});

it('does not draw into a wrapper with no size yet', () => {
  size = { w: 0, h: 0 };
  render(<AnalysisView view={view()} />);
  expect(draw).not.toHaveBeenCalled();
});

const spectrumView = (freqs: number[], peaks?: { frequency_hz: number; magnitude: number }[]): View => ({
  id: 'spectrum:a0', kind: 'spectrum', title: 'Spectrum: a0', sessionId: 's', ...viewMeta,
  data: { freqs, magnitude: freqs.map(() => 1), peaks }, summary: ['Peaks: 5.00 kHz'] });
const labels = () => draw.mock.calls.filter(([m]) => m === 'fillText').map(([, t]) => t);
const kilo = Array.from({ length: 101 }, (_, i) => i * 1000);

it('offers a Max frequency control for spectra, defaulting to Auto around the highest peak', () => {
  render(<AnalysisView view={spectrumView(kilo, [{ frequency_hz: 5000, magnitude: 1 }])} />);
  const select = screen.getByLabelText('Max frequency') as HTMLSelectElement;
  expect(select.value).toBe('auto');
  expect(Array.from(select.options).map((o) => o.textContent)).toEqual([
    'Auto (20 kHz)', 'Nyquist (100 kHz)', '1 kHz', '2 kHz', '5 kHz', '10 kHz', '20 kHz', '50 kHz']);
  expect(labels()).toContain('20 kHz');
  expect(labels()).not.toContain('100 kHz');
});

it('redraws the spectrum for a fixed limit or Nyquist, and the other kinds have no such control', () => {
  render(<AnalysisView view={spectrumView(kilo, [{ frequency_hz: 5000, magnitude: 1 }])} />);
  draw.mockClear();
  fireEvent.change(screen.getByLabelText('Max frequency'), { target: { value: 'nyquist' } });
  expect(labels()).toContain('100 kHz');
  draw.mockClear();
  fireEvent.change(screen.getByLabelText('Max frequency'), { target: { value: '2000' } });
  expect((screen.getByLabelText('Max frequency') as HTMLSelectElement).value).toBe('2000');
  expect(labels()).toContain('2 kHz');
  cleanup();
  render(<AnalysisView view={view()} />);
  expect(screen.queryByLabelText('Max frequency')).toBeNull();
});

it('falls back to Auto when the chosen limit does not fit a different spectrum', () => {
  const { rerender } = render(<AnalysisView view={spectrumView(kilo)} />);
  fireEvent.change(screen.getByLabelText('Max frequency'), { target: { value: '50000' } });
  rerender(<AnalysisView view={spectrumView([0, 500, 1000])} />);
  expect((screen.getByLabelText('Max frequency') as HTMLSelectElement).value).toBe('auto');
});

it('offers the Max frequency control for a spectrogram too, with Auto from where its energy ends', () => {
  const freqs = Array.from({ length: 101 }, (_, i) => i * 1000); // 0..100 kHz
  // energy at 0 Hz (ignored) and up to 4 kHz, so Auto is 4 kHz x 1.5 = 6 kHz
  const magnitude = [0, 1].map(() => freqs.map((f) => (f === 0 ? 50 : f <= 4000 ? 1 : 0)));
  render(<AnalysisView view={{ id: 'spectrogram:a3', kind: 'spectrogram', title: 'Spectrogram: a3', sessionId: 's',
    data: { freqs, times: [0, 0.01], magnitude } } as View} />);
  const select = screen.getByLabelText('Max frequency') as HTMLSelectElement;
  expect(select.value).toBe('auto');
  expect(select.options[0].textContent).toBe('Auto (6 kHz)');
});

// Pointer events: jsdom has no PointerEvent, so mouse events named like them stand in.
const pointer = (type: string, target: Element, x: number, y: number, pointerType = 'mouse') => {
  const event = new MouseEvent(type, { bubbles: true, clientX: x, clientY: y });
  Object.defineProperty(event, 'pointerType', { value: pointerType });
  act(() => { target.dispatchEvent(event); });
};
const readout = () => screen.getByLabelText('Cursor readout');

it('shows a readout under the pointer, draws a crosshair on the overlay, and clears both on leave', () => {
  render(<AnalysisView view={spectrumView(kilo, [{ frequency_hz: 5000, magnitude: 1 }])} />);
  const wrap = screen.getByLabelText('Spectrum: a0 chart').parentElement!;
  expect(readout().textContent).toBe('\u00a0');
  expect(readout().getAttribute('aria-live')).toBe('off');
  // 800 x 400 chart, font 12: plot left 68, top 13, width 693, height 348; x range 0..20 kHz
  draw.mockClear();
  pointer('pointermove', wrap, 68 + 693 * 0.5, 100);
  expect(readout().textContent).toBe('f 10 kHz · 1');
  expect(draw.mock.calls.filter(([m]) => m === 'moveTo')).toHaveLength(2);
  expect(draw.mock.calls.some(([m]) => m === 'fillRect')).toBe(false); // the chart itself is not redrawn
  pointer('pointermove', wrap, 5, 100);
  expect(readout().textContent).toBe('\u00a0');
  pointer('pointerdown', wrap, 68 + 693 * 0.25, 100);
  expect(readout().textContent).toBe('f 5 kHz · 1');
  pointer('pointerout', wrap, 0, 0);
  expect(readout().textContent).toBe('\u00a0');
});

it('keeps the readout of a tap after the finger lifts, and has no readout for event correlation', () => {
  render(<AnalysisView view={spectrumView(kilo)} />);
  const wrap = screen.getByLabelText('Spectrum: a0 chart').parentElement!;
  pointer('pointerdown', wrap, 68 + 693 * 0.5, 100, 'touch');
  pointer('pointerout', wrap, 0, 0, 'touch');
  expect(readout().textContent).toBe('f 50 kHz · 1');
  cleanup();
  render(<AnalysisView view={{ id: 'c', kind: 'event-correlation', title: 'Corr', sessionId: 's', ...viewMeta,
    data: { pairs: [], analogName: 'a', digitalName: 'd' } }} />);
  pointer('pointermove', screen.getByLabelText('Corr chart').parentElement!, 100, 100);
  expect(readout().textContent).toBe('\u00a0');
});

// Zoom. The spectrum plot of an 800 x 400 chart: left 68, top 13, width 693, height 348, 0..20 kHz.
const peak5k = [{ frequency_hz: 5000, magnitude: 1 }];
const plotX = (fraction: number) => 68 + 693 * fraction;
const capture = vi.fn();
const withCapture = () => Object.defineProperty(HTMLElement.prototype, 'setPointerCapture', { configurable: true, value: capture });
const wheel = (target: Element, x: number, y: number, deltaY: number) => {
  const event = new WheelEvent('wheel', { bubbles: true, cancelable: true, clientX: x, clientY: y, deltaY });
  act(() => { target.dispatchEvent(event); });
  return event;
};
const dragOn = (wrap: Element, from: [number, number], to: [number, number]) => {
  pointer('pointerdown', wrap, ...from);
  pointer('pointermove', wrap, ...to);
  pointer('pointerup', wrap, ...to);
};

it('zooms the spectrum to a dragged span, shows it as text, and resets from the button', () => {
  withCapture();
  render(<AnalysisView view={spectrumView(kilo, peak5k)} />);
  const wrap = screen.getByLabelText('Spectrum: a0 chart').parentElement!;
  expect(screen.queryByRole('button', { name: 'Reset zoom' })).toBeNull();
  pointer('pointerdown', wrap, plotX(0.25), 100);
  pointer('pointermove', wrap, plotX(0.5), 100);
  expect(draw.mock.calls.some(([m, , , w]) => m === 'strokeRect' && w > 0)).toBe(true); // the span being selected
  pointer('pointerup', wrap, plotX(0.5), 100);
  expect(capture).toHaveBeenCalled();
  expect(screen.getByText('Zoom 5 kHz–10 kHz')).toBeTruthy();
  expect(labels()).toContain('9 kHz');
  expect(useAnalysisViews.getState().zooms['spectrum:a0']).toEqual({ x: { lo: 5000, hi: 10000 } });
  fireEvent.click(screen.getByRole('button', { name: 'Reset zoom' }));
  expect(screen.queryByText(/^Zoom /)).toBeNull();
});

it('does not zoom on a click, a tiny drag, a right button or a cancelled drag', () => {
  withCapture();
  render(<AnalysisView view={spectrumView(kilo, peak5k)} />);
  const wrap = screen.getByLabelText('Spectrum: a0 chart').parentElement!;
  dragOn(wrap, [plotX(0.25), 100], [plotX(0.25), 100]);
  dragOn(wrap, [plotX(0.25), 100], [plotX(0.25) + 2, 100]);
  const right = new MouseEvent('pointerdown', { bubbles: true, clientX: plotX(0.2), clientY: 100, button: 2 });
  act(() => { wrap.dispatchEvent(right); });
  pointer('pointermove', wrap, plotX(0.6), 100);
  pointer('pointerup', wrap, plotX(0.6), 100);
  pointer('pointerdown', wrap, plotX(0.2), 100);
  pointer('pointermove', wrap, plotX(0.6), 100);
  pointer('pointercancel', wrap, plotX(0.6), 100);
  pointer('pointerup', wrap, plotX(0.6), 100);
  // dragged out and back to where it began: too short to zoom
  dragOn(wrap, [plotX(0.2), 100], [plotX(0.6), 100]);
  expect(screen.getByText(/^Zoom /)).toBeTruthy();
  fireEvent.doubleClick(wrap);
  pointer('pointerdown', wrap, plotX(0.2), 100);
  pointer('pointermove', wrap, plotX(0.6), 100);
  pointer('pointermove', wrap, plotX(0.2), 100);
  pointer('pointerup', wrap, plotX(0.2), 100);
  expect(screen.queryByText(/^Zoom /)).toBeNull();
});

it('zooms with the wheel around the pointer, out again, and leaves the page alone outside the plot', () => {
  render(<AnalysisView view={spectrumView(kilo, peak5k)} />);
  const wrap = screen.getByLabelText('Spectrum: a0 chart').parentElement!;
  expect(wheel(wrap, 5, 100, -100).defaultPrevented).toBe(false);
  expect(screen.queryByText(/^Zoom /)).toBeNull();
  const inside = wheel(wrap, plotX(0.5), 100, -100);
  expect(inside.defaultPrevented).toBe(true);
  expect(screen.getByText('Zoom 2 kHz–18 kHz')).toBeTruthy();
  wheel(wrap, plotX(0.5), 100, 100);
  expect(screen.queryByText(/^Zoom /)).toBeNull();
  for (let i = 0; i < 45; i++) wheel(wrap, plotX(0.5), 100, -100);
  expect(screen.getByText(/^Zoom /)).toBeTruthy();
});

it('resets the zoom on a double click and when the Max frequency changes, and keeps it across a remount', () => {
  const { unmount } = render(<AnalysisView view={spectrumView(kilo, peak5k)} />);
  wheel(screen.getByLabelText('Spectrum: a0 chart').parentElement!, plotX(0.5), 100, -100);
  unmount();
  render(<AnalysisView view={spectrumView(kilo, peak5k)} />);
  expect(screen.getByText('Zoom 2 kHz–18 kHz')).toBeTruthy();
  fireEvent.change(screen.getByLabelText('Max frequency'), { target: { value: '5000' } });
  expect(screen.queryByText(/^Zoom /)).toBeNull();
  const wrap = screen.getByLabelText('Spectrum: a0 chart').parentElement!;
  wheel(wrap, plotX(0.5), 100, -100);
  fireEvent.doubleClick(wrap);
  expect(screen.queryByText(/^Zoom /)).toBeNull();
});

it('zooms an xy chart to a rectangle in both directions and does not let the page pan over it', () => {
  withCapture();
  const xy: View = { id: 'xy:a-b', kind: 'xy', title: 'XY: a-b', sessionId: 's', ...viewMeta,
    data: { x: new Float32Array([0, 1, 2, 3]), y: new Float32Array([0, 1, 2, 3]), xName: 'a', yName: 'b' } };
  render(<AnalysisView view={xy} />);
  const wrap = screen.getByLabelText('XY: a-b chart').parentElement!;
  expect(wrap.style.touchAction).toBe('none');
  dragOn(wrap, [plotX(0.2), 100], [plotX(0.2) + 2, 102]);
  expect(screen.queryByText(/^Zoom /)).toBeNull();
  pointer('pointerdown', wrap, plotX(0.2), 100);
  pointer('pointermove', wrap, plotX(0.2), 140);
  pointer('pointermove', wrap, plotX(0.6), 200);
  pointer('pointerup', wrap, plotX(0.6), 200);
  expect(screen.getByText(/^Zoom x .* · y /)).toBeTruthy();
  wheel(wrap, plotX(0.5), 100, -100);
  expect(screen.getByText(/^Zoom x .* · y /)).toBeTruthy();
  cleanup();
  render(<AnalysisView view={spectrumView(kilo)} />);
  expect(screen.getByLabelText('Spectrum: a0 chart').parentElement!.style.touchAction).toBe('');
});

it('ignores a drag on a chart without geometry', () => {
  withCapture();
  render(<AnalysisView view={{ id: 'c', kind: 'event-correlation', title: 'Corr', sessionId: 's', ...viewMeta,
    data: { pairs: [], analogName: 'a', digitalName: 'd' } }} />);
  const wrap = screen.getByLabelText('Corr chart').parentElement!;
  dragOn(wrap, [100, 100], [300, 100]);
  expect(wheel(wrap, 100, 100, -100).defaultPrevented).toBe(false);
  expect(screen.queryByText(/^Zoom /)).toBeNull();
});

// Peak markers: the summary lists them by number, and pointing at either one highlights the pair.
const twoPeaks = (): View => ({ ...spectrumView(kilo, [{ frequency_hz: 5000, magnitude: 1 }, { frequency_hz: 12_000, magnitude: 0.5 }]),
  summary: ['Samples 1 to 2', 'Peaks: 1 5 kHz 1 · 2 12 kHz 0.5'] });
it('lists the peaks as numbered entries in the summary and highlights the marker of the entry pointed at', () => {
  render(<AnalysisView view={twoPeaks()} />);
  // The head shows the time range once; the sample numbers are in its tooltip, not a summary line.
  expect(screen.queryByText('Samples 1 to 2')).toBeNull();
  const first = screen.getByText('1 5 kHz 1'), second = screen.getByText('2 12 kHz 0.5');
  expect(first.className).toBe('analysis-view-peak');
  draw.mockClear();
  fireEvent.pointerEnter(second);
  expect(second.className).toBe('analysis-view-peak active');
  expect(first.className).toBe('analysis-view-peak');
  expect(draw.mock.calls.filter(([m]) => m === 'arc')).toHaveLength(2); // the marker and its ring
  fireEvent.pointerLeave(second);
  expect(second.className).toBe('analysis-view-peak');
});

it('highlights the summary entry of the marker under the pointer, and clears it when the pointer leaves', () => {
  render(<AnalysisView view={twoPeaks()} />);
  const wrap = screen.getByLabelText('Spectrum: a0 chart').parentElement!;
  const first = screen.getByText('1 5 kHz 1');
  pointer('pointermove', wrap, plotX(5 / 48), 23); // Auto range: 4 x 12 kHz
  expect(first.className).toBe('analysis-view-peak active');
  pointer('pointermove', wrap, plotX(5 / 48), 120);
  expect(first.className).toBe('analysis-view-peak');
  pointer('pointermove', wrap, plotX(0.25), 187); // half the height
  expect(screen.getByText('2 12 kHz 0.5').className).toBe('analysis-view-peak active');
  pointer('pointerout', wrap, 0, 0);
  expect(screen.getByText('2 12 kHz 0.5').className).toBe('analysis-view-peak');
});

it('shows a spectrum without peaks, and the peak line of one without markers in range, as plain text', () => {
  render(<AnalysisView view={{ ...spectrumView(kilo), summary: ['Peaks: none'] }} />);
  expect(screen.getByText('Peaks: none')).toBeTruthy();
});

// Range and recompute.
const ranged = (range: [number, number] | null): View => ({ ...spectrumView(kilo, peak5k), range, sampleRate: 1e6,
  request: { kind: 'spectrum', channel: 'a0' } });
const mark = (a: number | null, b: number | null) => {
  waveformView.cursorA = a; waveformView.cursorB = b;
  act(() => waveformView.notify());
};
const open = (extra: Partial<View> = {}) => {
  const v = { ...ranged(null), ...extra } as View;
  useApp.setState({ activeSession: session('s', { num_samples: 100000, sample_rate: 1e6 }) });
  useAnalysisViews.getState().show(v);
  return v;
};

it('says which samples the analysis used, in time', () => {
  const { unmount } = render(<AnalysisView view={ranged(null)} />);
  expect(screen.getByText('Whole capture')).toBeTruthy();
  unmount();
  render(<AnalysisView view={ranged([12400, 18750])} />);
  expect(screen.getByText('12.4–18.75 ms')).toBeTruthy();
  // The sample numbers sit in the tooltip, not a second line.
  expect(screen.getByText('12.4–18.75 ms').getAttribute('title')).toBe('Samples 12,400 to 18,750');
  expect(screen.getByText('12.4–18.75 ms').closest('.analysis-view-head')!.textContent).not.toContain('Samples');
});

it('offers recomputing for the current selection only while the waveform marks a different range', () => {
  render(<AnalysisView view={open()} />);
  const button = () => screen.getByRole('button', { name: 'Recompute for current selection' }) as HTMLButtonElement;
  expect(button().disabled).toBe(true);
  expect(screen.queryByRole('button', { name: 'Recompute for whole capture' })).toBeNull();
  mark(40, 10);
  expect(button().disabled).toBe(false);
  cleanup();
  render(<AnalysisView view={open({ range: [10, 40] })} />);
  expect(button().disabled).toBe(true); // already this range
  mark(10, 50);
  expect(button().disabled).toBe(false);
  expect((screen.getByRole('button', { name: 'Recompute for whole capture' }) as HTMLButtonElement).disabled).toBe(false);
});

it('has no recompute buttons for kinds that always use the whole capture', () => {
  render(<AnalysisView view={view()} />);
  expect(screen.queryByRole('button', { name: /^Recompute/ })).toBeNull();
  expect(screen.getByText('Whole capture')).toBeTruthy();
});

it('does not recompute a view that is not of the open session', () => {
  render(<AnalysisView view={open({ sessionId: 'other' })} />);
  mark(10, 40);
  expect((screen.getByRole('button', { name: 'Recompute for current selection' }) as HTMLButtonElement).disabled).toBe(true);
  cleanup();
  useApp.setState({ activeSession: null });
  render(<AnalysisView view={ranged([1, 2])} />);
  expect((screen.getByRole('button', { name: 'Recompute for whole capture' }) as HTMLButtonElement).disabled).toBe(true);
});

it('recomputes in place for the marked range, busy meanwhile, keeping the tab and clearing the zoom', async () => {
  let finish!: (value: { freqs: number[]; magnitude: number[] }) => void;
  const spectrum = vi.spyOn(api, 'spectrum').mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
  const v = open();
  useAnalysisViews.getState().show({ ...ranged(null), id: 'spectrum:other', title: 'Spectrum: other' } as View);
  useAnalysisViews.getState().setActive('spectrum:a0');
  useAnalysisViews.getState().setZoom('spectrum:a0', { x: { lo: 0, hi: 1 } });
  render(<AnalysisView view={v} />);
  mark(10, 40);
  fireEvent.click(screen.getByRole('button', { name: 'Recompute for current selection' }));
  expect(spectrum).toHaveBeenCalledWith('s', 'a0', 10, 40);
  const busy = screen.getByRole('button', { name: 'Recompute for current selection' }) as HTMLButtonElement;
  expect([busy.textContent, busy.getAttribute('aria-busy'), busy.disabled]).toEqual(['Computing…', 'true', true]);
  // the user moves to another tab meanwhile: it stays where they are
  act(() => useAnalysisViews.getState().setActive('spectrum:other'));
  await act(async () => finish({ freqs: [0, 1000], magnitude: [0, 1] }));
  const after = useAnalysisViews.getState();
  expect(after.views.find((x) => x.id === 'spectrum:a0')!.range).toEqual([10, 40]);
  expect(after.active).toBe('spectrum:other');
  expect(after.zooms).toEqual({});
  expect((screen.getByRole('button', { name: 'Recompute for current selection' }) as HTMLButtonElement).textContent)
    .toBe('Recompute for current selection');
});

it('recomputes for the whole capture, and reports a failure as a toast', async () => {
  const spectrum = vi.spyOn(api, 'spectrum')
    .mockResolvedValueOnce({ freqs: [0], magnitude: [1] })
    .mockRejectedValueOnce(new Error('backend gone'));
  const v = open({ range: [10, 40] });
  render(<AnalysisView view={v} />);
  fireEvent.click(screen.getByRole('button', { name: 'Recompute for whole capture' }));
  expect((screen.getByRole('button', { name: 'Recompute for whole capture' }) as HTMLButtonElement).textContent).toBe('Computing…');
  await waitFor(() => expect(useAnalysisViews.getState().views[0].range).toBeNull());
  expect(spectrum).toHaveBeenCalledWith('s', 'a0', 0, -1);
  fireEvent.click(screen.getByRole('button', { name: 'Recompute for whole capture' }));
  await waitFor(() => expect(useApp.getState().toasts.map((t) => t.message)).toContain('backend gone'));
  expect((screen.getByRole('button', { name: 'Recompute for whole capture' }) as HTMLButtonElement).disabled).toBe(false);
});

// Click a time chart to put cursor A there. Envelope: 0.1 s of a 1 MHz capture of 100,000 samples, x at 68 + 693 f.
const envelope = (extra: Partial<View> = {}): View => ({ id: 'envelope:a0', kind: 'envelope', title: 'Envelope: a0', sessionId: 's',
  ...viewMeta, sampleRate: 1e6, request: { kind: 'envelope', channel: 'a0' },
  data: { min: [0, 1], max: [2, 3], duration_s: 0.1 }, ...extra } as View);
const click = (wrap: Element, x: number, y = 100) => { pointer('pointerdown', wrap, x, y); pointer('pointerup', wrap, x, y); };
const envelopeWrap = () => screen.getByLabelText('Envelope: a0 chart').parentElement!;
const openSession = () => useApp.setState({ activeSession: session('s', { num_samples: 100000, sample_rate: 1e6 }) });

it('puts cursor A where a time chart is clicked, saves it, and says so in the readout', async () => {
  withCapture();
  const add = vi.spyOn(api, 'addMarker').mockResolvedValue({ id: 'm', kind: 'cursor_a', sample: 50000 } as never);
  openSession();
  render(<AnalysisView view={envelope()} />);
  pointer('pointermove', envelopeWrap(), plotX(0.5), 100);
  expect(readout().textContent).toBe('t 50 ms · 1–3 V · click to set cursor A');
  click(envelopeWrap(), plotX(0.5));
  expect(waveformView.cursorA).toBe(50000);
  await waitFor(() => expect(add).toHaveBeenCalledWith('s', { sample: 50000, kind: 'cursor_a', label: 'A' }));
  click(envelopeWrap(), plotX(0.25));
  expect(waveformView.cursorA).toBe(25000);
});

it('counts a time chart from the start of the range it covers and keeps the cursor inside it', () => {
  withCapture();
  vi.spyOn(api, 'addMarker').mockResolvedValue({} as never);
  openSession();
  const spectrogram = (range: [number, number] | null): View => ({ id: 'spectrogram:a0', kind: 'spectrogram', title: 'Spectrogram: a0', sessionId: 's',
    ...viewMeta, sampleRate: 1e6, range, request: { kind: 'spectrogram', channel: 'a0' },
    data: { freqs: [0, 1000], times: [0, 0.01], magnitude: [[1, 1], [1, 1]] } } as View);
  const { unmount } = render(<AnalysisView view={spectrogram([20000, 30000])} />);
  const wrap = () => screen.getByLabelText('Spectrogram: a0 chart').parentElement!;
  click(wrap(), plotX(0.5));
  expect(waveformView.cursorA).toBe(25000);
  unmount();
  // the chart's time can run past the capture's last sample (or the range's), which is as far as the cursor goes
  render(<AnalysisView view={spectrogram(null)} />);
  click(wrap(), plotX(1));
  expect(waveformView.cursorA).toBe(10000);
  cleanup();
  render(<AnalysisView view={envelope({ data: { min: [0], max: [1], duration_s: 1 } })} />);
  click(envelopeWrap(), plotX(1));
  expect(waveformView.cursorA).toBe(99999);
});

it('leaves the cursors alone for a drag, outside the plot, another session or a chart without time', () => {
  withCapture();
  const add = vi.spyOn(api, 'addMarker').mockResolvedValue({} as never);
  openSession();
  const { unmount } = render(<AnalysisView view={envelope()} />);
  dragOn(envelopeWrap(), [plotX(0.2), 100], [plotX(0.6), 100]);
  click(envelopeWrap(), 5);
  expect(waveformView.cursorA).toBeNull();
  unmount();
  render(<AnalysisView view={envelope({ sessionId: 'other' })} />);
  click(envelopeWrap(), plotX(0.5));
  expect(waveformView.cursorA).toBeNull();
  cleanup();
  render(<AnalysisView view={spectrumView(kilo)} />);
  click(screen.getByLabelText('Spectrum: a0 chart').parentElement!, plotX(0.5));
  pointer('pointermove', screen.getByLabelText('Spectrum: a0 chart').parentElement!, plotX(0.5), 100);
  expect(readout().textContent).toBe('f 50 kHz · 1');
  expect(screen.queryByRole('button', { name: 'Show in waveform' })).toBeNull();
  expect(waveformView.cursorA).toBeNull();
  expect(add).not.toHaveBeenCalled();
});

it('centres the waveform on cursor A from Show in waveform, and switches to it', () => {
  withCapture();
  vi.spyOn(api, 'addMarker').mockResolvedValue({} as never);
  openSession();
  const v = envelope();
  useAnalysisViews.getState().show(v);
  render(<AnalysisView view={v} />);
  expect(screen.queryByRole('button', { name: 'Show in waveform' })).toBeNull();
  click(envelopeWrap(), plotX(0.5));
  const jump = vi.spyOn(waveformView, 'jumpTo').mockImplementation(() => {});
  expect(useAnalysisViews.getState().active).toBe('envelope:a0');
  fireEvent.click(screen.getByRole('button', { name: 'Show in waveform' }));
  expect(jump).toHaveBeenCalledWith(50000);
  expect(useAnalysisViews.getState().active).toBe('waveform');
});
