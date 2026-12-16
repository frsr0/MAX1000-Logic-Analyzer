import { useEffect, type RefObject } from 'react';

/**
 * Keeps a canvas sized to its wrapper (CSS pixels times the device pixel
 * ratio) and calls `paint` at that size on mount, on resize and whenever
 * `paint` changes. A wrapper with no size yet (hidden, or not laid out) is
 * skipped; the ResizeObserver fires again once it has one. The overlay
 * canvas, drawn on top for crosshairs, is given the same size (and so cleared).
 */
export function useChartCanvas(
  wrapRef: RefObject<HTMLElement | null>,
  canvasRef: RefObject<HTMLCanvasElement | null>,
  overlayRef: RefObject<HTMLCanvasElement | null>,
  paint: (ctx: CanvasRenderingContext2D, width: number, height: number) => void,
): void {
  useEffect(() => {
    const wrap = wrapRef.current!;
    const canvas = canvasRef.current!;
    const overlay = overlayRef.current!;
    const draw = () => {
      const width = wrap.clientWidth;
      const height = wrap.clientHeight;
      if (width <= 0 || height <= 0) return;
      const dpr = window.devicePixelRatio || 1;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      overlay.width = canvas.width;
      overlay.height = canvas.height;
      const ctx = canvas.getContext('2d')!;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      paint(ctx, width, height);
    };
    draw();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(draw);
    observer.observe(wrap);
    return () => observer.disconnect();
  }, [wrapRef, canvasRef, overlayRef, paint]);
}
