import { lazy, type ComponentType } from 'react';

function LoadFailed() {
  return (
    <p className="err" role="alert">
      This app could not be loaded. Reload the page to try again.
    </p>
  );
}

/** A Hardware lab app in its own file, fetched when the lab first renders
 * (right after the page itself, see AppShell), so the first screen does not
 * wait for it. A failed fetch shows a note in that app instead of taking the
 * whole page down. */
export function labApp(load: () => Promise<ComponentType>) {
  return lazy(() => load().catch(() => LoadFailed).then((Component) => ({ default: Component })));
}
