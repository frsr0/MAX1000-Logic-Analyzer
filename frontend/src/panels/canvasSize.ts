// CSS pixel width a panel canvas should be drawn at. The canvas is styled
// `width: 100%`, so its own clientWidth is the content-box width of the panel.
// The parent's clientWidth must not be used on its own: it includes the
// parent's padding, which made the canvas overflow the side panel.
export function canvasContentWidth(canvas: HTMLElement, fallback = 480): number {
  if (canvas.clientWidth > 0) return canvas.clientWidth;
  const parent = canvas.parentElement;
  if (!parent) return fallback;
  const style = getComputedStyle(parent);
  const inner = parent.clientWidth - (parseFloat(style.paddingLeft) || 0) - (parseFloat(style.paddingRight) || 0);
  return inner > 0 ? inner : fallback;
}
