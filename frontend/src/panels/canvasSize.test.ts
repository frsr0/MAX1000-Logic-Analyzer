// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest';
import { canvasContentWidth } from './canvasSize';

afterEach(() => { vi.restoreAllMocks(); document.body.innerHTML = ''; });

function element(width: number, parentWidth?: number, padding = '12px') {
  const canvas = document.createElement('canvas');
  Object.defineProperty(canvas, 'clientWidth', { configurable: true, value: width });
  if (parentWidth !== undefined) {
    const parent = document.createElement('div');
    parent.style.paddingLeft = padding; parent.style.paddingRight = padding;
    Object.defineProperty(parent, 'clientWidth', { configurable: true, value: parentWidth });
    parent.appendChild(canvas);
    document.body.appendChild(parent);
  }
  return canvas;
}

it('uses the canvas own content width, not the padded parent width', () => {
  expect(canvasContentWidth(element(300, 324))).toBe(300);
});

it('subtracts the parent padding when the canvas has no layout width yet', () => {
  expect(canvasContentWidth(element(0, 324))).toBe(300);
});

it('falls back when there is no parent or no usable width', () => {
  expect(canvasContentWidth(element(0))).toBe(480);
  expect(canvasContentWidth(element(0, 10))).toBe(480);
  expect(canvasContentWidth(element(0, 0, '0px'))).toBe(480);
});
