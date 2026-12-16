// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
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
  expect(screen.getByRole('heading', { name: 'Eye: d0' })).toBeTruthy();
  expect(screen.getByText('3 folded traces')).toBeTruthy();
  const canvas = screen.getByLabelText('Eye: d0 chart') as HTMLCanvasElement;
  expect([canvas.width, canvas.height]).toEqual([1600, 800]);
  expect(draw.mock.calls.filter(([m]) => m === 'fillRect')).toHaveLength(1);
  expect(draw.mock.calls).toContainEqual(['setTransform', 2, 0, 0, 2, 0, 0]);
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
