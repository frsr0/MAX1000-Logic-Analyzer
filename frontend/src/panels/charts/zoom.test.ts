import { expect, it } from 'vitest';
import { describeZoom, dragZoom, wheelZoom } from './zoom';
import { geometryOf, zoomScale, zoomedRange, shownFraction } from './geometry';

const plot = { left: 10, top: 10, width: 100, height: 100 };
const full = { x: { lo: 0, hi: 100 }, y: { lo: 0, hi: 10 } };
const g = geometryOf(plot, full.x, full.y);

it('zooms a horizontal drag to its x span, either direction, and ignores y unless asked', () => {
  expect(dragZoom(g, false, { x: 30, y: 40 }, { x: 60, y: 90 })).toEqual({ x: { lo: 20, hi: 50 } });
  expect(dragZoom(g, false, { x: 60, y: 40 }, { x: 30, y: 40 })).toEqual({ x: { lo: 20, hi: 50 } });
});

it('treats a drag under four pixels as a click', () => {
  expect(dragZoom(g, false, { x: 30, y: 40 }, { x: 33, y: 40 })).toBeUndefined();
  expect(dragZoom(g, true, { x: 30, y: 40 }, { x: 33, y: 43 })).toBeUndefined();
  expect(dragZoom(g, false, { x: 30, y: 40 }, { x: 30, y: 80 })).toBeUndefined();
});

it('holds a drag to the plot and reports null when it covers everything', () => {
  expect(dragZoom(g, false, { x: -50, y: 0 }, { x: 500, y: 0 })).toBeNull();
  expect(dragZoom(g, false, { x: 60, y: 0 }, { x: 500, y: 0 })).toEqual({ x: { lo: 50, hi: 100 } });
});

it('zooms a rectangle in both directions, keeping a direction that was barely dragged', () => {
  expect(dragZoom(g, true, { x: 30, y: 20 }, { x: 60, y: 60 })).toEqual({ x: { lo: 20, hi: 50 }, y: { lo: 5, hi: 9 } });
  expect(dragZoom(g, true, { x: 30, y: 20 }, { x: 31, y: 60 })).toEqual({ x: full.x, y: { lo: 5, hi: 9 } });
  expect(dragZoom(g, true, { x: 30, y: 20 }, { x: 60, y: 21 })).toEqual({ x: { lo: 20, hi: 50 }, y: full.y });
  expect(dragZoom(g, true, { x: 0, y: 0 }, { x: 500, y: 500 })).toBeNull();
});

it('zooms in around the pointer with the wheel and back out to nothing', () => {
  const zoomed = wheelZoom(g, false, { x: 50, y: 5 }, true)!;
  expect(zoomed.x.lo).toBeCloseTo(10); expect(zoomed.x.hi).toBeCloseTo(90);
  const g2 = geometryOf(plot, zoomed.x, full.y, undefined, full);
  expect(wheelZoom(g2, false, { x: 50, y: 5 }, false)).toBeNull();
  // at the edge it slides back inside instead of leaving the range
  const edge = wheelZoom(g, false, { x: 0, y: 5 }, true)!;
  expect(edge.x.lo).toBe(0); expect(edge.x.hi).toBeCloseTo(80);
  expect(wheelZoom(g, false, { x: 100, y: 5 }, true)!.x.hi).toBe(100);
});

it('zooms both axes with the wheel for a rectangle chart', () => {
  const zoomed = wheelZoom(g, true, { x: 50, y: 5 }, true)!;
  expect(zoomed.y!.lo).toBeCloseTo(1); expect(zoomed.y!.hi).toBeCloseTo(9);
});

it('stops zooming in at a ten-thousandth of the range', () => {
  const tiny = geometryOf(plot, { lo: 50, hi: 50.01 }, full.y, undefined, full);
  expect(wheelZoom(tiny, false, { x: 50, y: 5 }, true)).toBeUndefined();
  expect(wheelZoom(tiny, false, { x: 50, y: 5 }, false)).not.toBeUndefined();
});

it('describes the zoom in the unit of each kind', () => {
  expect(describeZoom('spectrum', { x: { lo: 2000, hi: 6500 } })).toBe('Zoom 2 kHz–6.5 kHz');
  expect(describeZoom('spectrogram', { x: { lo: 0.001, hi: 0.0125 } })).toBe('Zoom 1 ms–12.5 ms');
  expect(describeZoom('envelope', { x: { lo: 1, hi: 2 } })).toBe('Zoom 1 s–2 s');
  expect(describeZoom('eye', { x: { lo: -0.25, hi: 0.1234 } })).toBe('Zoom −0.25 UI–+0.123 UI');
  expect(describeZoom('xy', { x: { lo: 1, hi: 2 }, y: { lo: 3, hi: 4 } })).toBe('Zoom x 1 V–2 V · y 3 V–4 V');
});

it('limits a zoom to the full range and measures how it magnifies', () => {
  expect(zoomedRange(full.x)).toBe(full.x);
  expect(zoomedRange(full.x, { lo: -5, hi: 50 })).toEqual({ lo: 0, hi: 50 });
  expect(zoomedRange(full.x, { lo: 200, hi: 300 })).toBe(full.x);
  expect(zoomScale(full.x, { lo: 0, hi: 25 })).toBe(4);
  expect(zoomScale({ lo: 0, hi: 0 }, { lo: 0, hi: 0 })).toBe(1);
  expect(shownFraction(0.5, full.x, { lo: 25, hi: 75 })).toBe(0.5);
  expect(shownFraction(0.5, { lo: 0, hi: 0 }, { lo: 0, hi: 0 })).toBe(0.5);
});
