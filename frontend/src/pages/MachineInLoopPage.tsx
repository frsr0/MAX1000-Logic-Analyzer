// Hardware lab: a launchpad of apps (see mil/apps.tsx). Every app stays
// mounted and is only hidden while it is not open, so the accelerometer's
// waveform worker, a running MAX6675 logger and the emulator poll survive
// opening and closing apps (and switching pages, see AppShell).
import { Suspense } from 'react';
import { MIL_APPS, findMilApp } from '../mil/apps';
import { useApp } from '../state/appStore';

export function MachineInLoopPage() {
  const milApp = useApp((s) => s.milApp);
  const setMilApp = useApp((s) => s.setMilApp);
  const badges = useApp((s) => s.milBadges);
  const open = findMilApp(milApp);

  return (
    <div className="page">
      {open ? (
        <div className="mil-app-bar">
          <button className="slim" onClick={() => setMilApp(null)}>
            <span aria-hidden="true">{'‹ '}</span>Apps
          </button>
          <h2>{open.title}</h2>
        </div>
      ) : (
        <>
          <div className="page-head">
            <h2>Hardware lab</h2>
          </div>
          <div className="mil-launchpad">
            {MIL_APPS.map((app) => (
              <button key={app.id} className="mil-tile" data-app-id={app.id}
                onClick={() => setMilApp(app.id)}>
                <span className="mil-tile-icon">{app.icon}</span>
                <span className="mil-tile-title">{app.title}</span>
                <span className="mil-tile-desc">{app.description}</span>
                {badges[app.id] && <span className="badge badge-hw mil-tile-badge">{badges[app.id]}</span>}
              </button>
            ))}
          </div>
        </>
      )}
      {MIL_APPS.map((app) => (
        <div key={app.id} data-app={app.id}
          className={open?.id === app.id ? 'mil-app' : 'mil-app mil-app-hidden'}
          aria-hidden={open?.id !== app.id} inert={open?.id !== app.id}>
          <Suspense fallback={<p className="hint">Loading...</p>}>
            <app.Component />
          </Suspense>
        </div>
      ))}
    </div>
  );
}
