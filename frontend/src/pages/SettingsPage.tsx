// Settings: appearance (themes), behaviour, capture defaults, control lock,
// decoder presets, shortcuts. Everything here is per-browser and local.
import { useState } from 'react';
import { api, clientId } from '../api/client';
import { useApp } from '../state/appStore';
import { START_PAGES, THEMES, TOAST_SECONDS, effectiveTheme } from '../state/themes';

const PAGE_LABELS: Record<typeof START_PAGES[number], string> = {
  capture: 'Capture', sessions: 'Sessions', device: 'Hardware',
  generator: 'Generator', mil: 'Hardware lab', diagnostics: 'Diagnostics',
};
const TOAST_LABELS: Record<number, string> = {
  2: '2 seconds', 4: '4 seconds (default)', 8: '8 seconds', 15: '15 seconds',
  0: 'Until dismissed',
};

export function SettingsPage() {
  const { viewerSettings, setViewerSettings, resetViewerSettings, status, refreshStatus,
          controlMode, setControlMode, toast, setCaptureSettings } = useApp();
  const [presets, setPresets] = useState<any[]>(
    JSON.parse(localStorage.getItem('msa_decoder_presets') ?? '[]'));

  const lock = status?.control;
  const iAmHolder = lock?.holder === clientId();
  const shown = effectiveTheme(viewerSettings);
  const [lockBusy, setLockBusy] = useState(false);
  const changeLock = async (change: () => Promise<void>) => {
    setLockBusy(true);
    try {
      await change();
      refreshStatus();
    } catch (e: any) {
      toast('error', e.message);
    } finally {
      setLockBusy(false);
    }
  };

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h2>Settings</h2>
          <p className="hint">These settings only affect this browser's web UI and the current control lock, not the hardware image.</p>
        </div>
        <button onClick={() => {
          resetViewerSettings();
          toast('success', 'Viewer settings reset to defaults');
        }}>Reset viewer settings</button>
      </div>

      <div className="gen-grid">
        <div className="card settings-wide">
          <h3>Appearance</h3>
          <div className="theme-grid" role="radiogroup" aria-label="Theme">
            {THEMES.map((t) => (
              <button key={t.id} role="radio" aria-checked={viewerSettings.theme === t.id}
                tabIndex={viewerSettings.theme === t.id ? 0 : -1}
                onKeyDown={(e) => {
                  // ARIA radio pattern: arrows move the choice, one tab stop.
                  const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
                  if (!step) return;
                  e.preventDefault();
                  const at = THEMES.findIndex((x) => x.id === t.id);
                  const next = THEMES[(at + step + THEMES.length) % THEMES.length];
                  setViewerSettings({ theme: next.id });
                  (e.currentTarget.parentElement!.children[
                    THEMES.indexOf(next)] as HTMLElement).focus();
                }}
                className={`theme-tile ${viewerSettings.theme === t.id ? 'selected' : ''}`}
                title={t.blurb} onClick={() => setViewerSettings({ theme: t.id })}>
                <span className="theme-swatch" aria-hidden="true"
                  style={{ background: t.swatch[0], borderColor: t.swatch[1] }}>
                  <i style={{ background: t.swatch[1] }} />
                  <i style={{ background: t.swatch[2] }} />
                </span>
                <span className="theme-name">{t.label}</span>
                <span className="theme-kind" aria-hidden="true">{t.scheme}</span>
              </button>
            ))}
          </div>
          <p className="hint">
            {THEMES.find((t) => t.id === viewerSettings.theme)?.blurb}
            {viewerSettings.followSystem && shown.id !== viewerSettings.theme
              && ` Showing ${shown.label} to match the system.`}
          </p>
          <label className="field checkbox">
            <input type="checkbox" checked={viewerSettings.followSystem}
              onChange={(e) => setViewerSettings({ followSystem: e.target.checked })} />
            <span>Match the system light/dark setting</span>
          </label>
          <label className="field checkbox">
            <input type="checkbox" checked={viewerSettings.reduceMotion}
              onChange={(e) => setViewerSettings({ reduceMotion: e.target.checked })} />
            <span>Reduce motion (no hover lift or transitions)</span>
          </label>
        </div>

        <div className="card">
          <h3>Behaviour</h3>
          <label className="field">
            <span>Open on</span>
            <select value={viewerSettings.startPage}
              onChange={(e) => setViewerSettings({ startPage: e.target.value as any })}>
              {START_PAGES.map((p) => <option key={p} value={p}>{PAGE_LABELS[p]}</option>)}
            </select>
          </label>
          <label className="field">
            <span>Notification time</span>
            <select value={viewerSettings.toastSeconds}
              onChange={(e) => setViewerSettings({ toastSeconds: Number(e.target.value) })}>
              {TOAST_SECONDS.map((v) => <option key={v} value={v}>{TOAST_LABELS[v]}</option>)}
            </select>
          </label>
          <p className="hint">Errors stay on screen twice as long.</p>
          <h3>Capture defaults</h3>
          <label className="field">
            <span>Default sample rate (Hz)</span>
            <input type="number" value={viewerSettings.defaultSampleRate}
              onChange={(e) => setViewerSettings({ defaultSampleRate: Number(e.target.value) })} />
          </label>
          <label className="field">
            <span>Default samples</span>
            <input type="number" value={viewerSettings.defaultNumSamples}
              onChange={(e) => setViewerSettings({ defaultNumSamples: Number(e.target.value) })} />
          </label>
          <button onClick={() => {
            if (!(viewerSettings.defaultSampleRate > 0 && viewerSettings.defaultNumSamples > 0)) {
              toast('error', 'Sample rate and samples must be above zero');
              return;
            }
            setCaptureSettings({
              sample_rate: viewerSettings.defaultSampleRate,
              num_samples: viewerSettings.defaultNumSamples,
            });
            toast('success', 'Applied defaults to capture settings');
          }}>Apply now</button>
        </div>

        <div className="card">
          <h3>Hardware control</h3>
          <p className="hint">Client id: <span className="mono">{clientId()}</span></p>
          <p className="hint">Acquire the control lock before sending capture or generator commands to the hardware.</p>
          <p>
            Lock: {lock?.held
              ? <>held by <strong>{lock.holder_name}</strong>{iAmHolder ? ' (you)' : ''}</>
              : 'free'}
          </p>
          {iAmHolder && !status?.device_connected && (
            <div className="finding warning">You hold control, but no device is connected.</div>
          )}
          <label className="field checkbox">
            <input type="checkbox" checked={controlMode}
              onChange={(e) => setControlMode(e.target.checked)} />
            <span>Control mode</span>
          </label>
          <div className="button-row">
            <button disabled={lockBusy} onClick={() => changeLock(async () => {
              const r = await api.acquireControl('me');
              toast(r.acquired ? 'success' : 'warning',
                r.acquired ? 'Control acquired' : 'Another client holds control');
            })}>Acquire control</button>
            <button className="warning" disabled={lockBusy || !controlMode || iAmHolder}
              onClick={() => changeLock(async () => {
                await api.acquireControl('me', true);
                toast('success', 'Control taken. Connect a device on the Hardware page.');
              })}>Force take</button>
            <button disabled={lockBusy} onClick={() => changeLock(async () => {
              await api.releaseControl();
            })}>Release</button>
          </div>
        </div>

        <div className="card">
          <h3>Decoder presets</h3>
          {!presets.length && <div className="hint">Save presets from the Decoders panel.</div>}
          {presets.map((p, i) => (
            <div key={i} className="button-row">
              <span style={{ flex: 1 }}>{p.name}</span>
              <button className="danger slim" aria-label={`Delete preset ${p.name}`} onClick={() => {
                const next = presets.filter((_, j) => j !== i);
                setPresets(next);
                localStorage.setItem('msa_decoder_presets', JSON.stringify(next));
              }}>Delete</button>
            </div>
          ))}

          <h3>Keyboard shortcuts</h3>
          <table className="data-table kv">
            <tbody>
              <tr><th>space</th><td>start / stop capture</td></tr>
              <tr><th>f</th><td>fit capture</td></tr>
              <tr><th>t</th><td>jump to trigger</td></tr>
              <tr><th>a / b</th><td>place cursor A / B at pointer</td></tr>
              <tr><th>left / right</th><td>pan</td></tr>
              <tr><th>+ / -</th><td>zoom</td></tr>
              <tr><th>n / p</th><td>next / previous decoder event</td></tr>
              <tr><th>e / E</th><td>next / previous digital edge</td></tr>
              <tr><th>r / R</th><td>next / previous decoder error</td></tr>
              <tr><th>ctrl+s</th><td>save session (JSON download)</td></tr>
              <tr><th>ctrl+k</th><td>open command palette</td></tr>
              <tr><th>shift+drag</th><td>select region</td></tr>
              <tr><th>double-click</th><td>cursor A snapped to edge (alt: B)</td></tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
