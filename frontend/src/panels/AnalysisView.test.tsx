// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { AnalysisView } from './AnalysisView';
import type { AnalysisView as View } from '../state/analysisViews';

const draw = vi.fn();
const ctx = new Proxy({} as Record<string, unknown>, {
  get(object, property) { return object[property as string] ?? ((...args: unknown[]) => draw(String(property), ...args)); },
  set(object, property, value) { object[property as string] = value; return true; },
}) as unknown as CanvasRenderingContext2D;
const view = (extra: Partial<View> = {}): View => ({ id: 'eye:d0', kind: 'eye', title: 'Eye: d0', sessionId: 's',
  data: { channel: 'd0', baud: 9600, unit_samples: 5, traces: 3, grid: [[1]] }, summary: ['3 folded traces'], ...extra } as View);
let size = { w: 800, h: 400 };

beforeEach(() => {
  draw.mockClear(); size = { w: 800, h: 400 };
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(ctx);
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => size.w });
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, get: () => size.h });
  Object.defineProperty(window, 'devicePixelRatio', { configurable: true, value: 2 });
});
afterEach(() => {
  cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals();
  Reflect.deleteProperty(HTMLElement.prototype, 'clientWidth'); Reflect.deleteProperty(HTMLElement.prototype, 'clientHeight');
});

it('shows the title and summary as text and draws the chart at the wrapper size', () => {
  render(<AnalysisView view={view()} />);
  expect(screen.getByRole('region', { name: 'Eye: d0' })).toBeTruthy();
  expect(screen.getByText('3 folded traces')).toBeTruthy();
  const canvas = screen.getByLabelText('Eye: d0 chart') as HTMLCanvasElement;
  expect([canvas.width, canvas.height]).toEqual([1600, 800]);
  expect(draw.mock.calls.filter(([m]) => m === 'fillRect')).toHaveLength(1);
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
  id: 'spectrum:a0', kind: 'spectrum', title: 'Spectrum: a0', sessionId: 's',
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
  // 800 x 400 chart, font 12: plot left 62, top 12, width 702, height 352; x range 0..20 kHz
  draw.mockClear();
  pointer('pointermove', wrap, 62 + 702 * 0.5, 100);
  expect(readout().textContent).toBe('f 10 kHz · 1');
  expect(draw.mock.calls.filter(([m]) => m === 'moveTo')).toHaveLength(2);
  expect(draw.mock.calls.some(([m]) => m === 'fillRect')).toBe(false); // the chart itself is not redrawn
  pointer('pointermove', wrap, 5, 100);
  expect(readout().textContent).toBe('\u00a0');
  pointer('pointerdown', wrap, 62 + 702 * 0.25, 100);
  expect(readout().textContent).toBe('f 5 kHz · 1');
  pointer('pointerout', wrap, 0, 0);
  expect(readout().textContent).toBe('\u00a0');
});

it('keeps the readout of a tap after the finger lifts, and has no readout for event correlation', () => {
  render(<AnalysisView view={spectrumView(kilo)} />);
  const wrap = screen.getByLabelText('Spectrum: a0 chart').parentElement!;
  pointer('pointerdown', wrap, 62 + 702 * 0.5, 100, 'touch');
  pointer('pointerout', wrap, 0, 0, 'touch');
  expect(readout().textContent).toBe('f 50 kHz · 1');
  cleanup();
  render(<AnalysisView view={{ id: 'c', kind: 'event-correlation', title: 'Corr', sessionId: 's',
    data: { pairs: [], analogName: 'a', digitalName: 'd' } }} />);
  pointer('pointermove', screen.getByLabelText('Corr chart').parentElement!, 100, 100);
  expect(readout().textContent).toBe('\u00a0');
});
