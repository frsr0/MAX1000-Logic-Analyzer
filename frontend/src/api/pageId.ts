// One random id per page (per JavaScript realm), sent on every WebSocket as
// ?client=<id>. The backend counts distinct ids, so a window that holds seven
// sockets reads as one window. The accelerometer worker is a separate realm;
// it adopts the page's id from its own URL (see adoptPageId) so the window
// still counts once.
let id: string | null = null;

export const PAGE_ID_PARAM = 'client';

export function pageId(): string {
  id ??= `${Math.random().toString(36).slice(2, 12)}${Date.now().toString(36)}`;
  return id;
}

/** Use the id the page handed this realm (a worker); ignores an empty one. */
export function adoptPageId(value: string | null): void {
  if (value) id = value;
}

/** Test hook: forget the id so the next pageId() makes a new one. */
export function resetPageIdForTests(): void {
  id = null;
}
