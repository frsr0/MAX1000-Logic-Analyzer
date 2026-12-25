// Device view: discovery, connect/disconnect, hardware overview, pin maps,
// raw debug inspector, self-test.
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { api, clientId } from '../api/client';
import type { DeviceDescriptor } from '../api/types';
import { useApp } from '../state/appStore';
import { LinkHealthCard } from '../components/LinkHealthCard';
import { pinRows, type PinRow } from '../components/pinMap';
import { VirtualPortsCard } from './VirtualPortsCard';

function formatRate(rate: number) {
  return rate >= 1e6 ? `${(rate / 1e6).toFixed(1)} MHz` : `${(rate / 1e3).toFixed(0)} kHz`;
}

function formatSamples(samples: number) {
  return samples.toLocaleString();
}

const IMAGE_FEATURE_LABELS = [
  ['has_true_read_data', 'True read data'],
  ['has_drop_counter', 'Drop counter'],
  ['rle_flush_fixed', 'RLE flush fix'],
  ['continuous_no_host_loss', 'Continuous no host loss'],
  ['narrow_no_loss', 'Narrow no loss'],
  ['narrow_lanes', 'Narrow 2/4/8 channels'],
  ['packed_analog_stream', 'Four-channel analog Live'],
  ['packed_pair', 'Two-channel analog'],
  ['gen_capture_unlimited', 'Unlimited gen capture'],
] as const;


function formatUptime(seconds: number) {
  const total = Math.floor(seconds);
  if (total < 60) return `${total} s`;
  if (total < 3600) return `${Math.floor(total / 60)} min ${total % 60} s`;
  return `${Math.floor(total / 3600)} h ${Math.floor((total % 3600) / 60)} min`;
}

const SECTIONS_KEY = 'max1000.hardware.sections';

/** Which sections the person left open. localStorage can be blocked; then it lasts for this page only. */
function readSections(): Record<string, boolean> {
  try {
    const saved = JSON.parse(localStorage.getItem(SECTIONS_KEY) ?? '{}');
    return saved && typeof saved === 'object' ? saved : {};
  } catch {
    return {};
  }
}

function rememberSection(id: string, open: boolean) {
  try {
    localStorage.setItem(SECTIONS_KEY, JSON.stringify({ ...readSections(), [id]: open }));
  } catch {
    // Storage is unavailable: the choice is kept only until the page reloads.
  }
}

/** A collapsed-by-default section whose open/closed state is remembered. forceOpen overrides it without saving. */
function Section({ id, title, forceOpen = false, children }: {
  id: string; title: string; forceOpen?: boolean; children: ReactNode;
}) {
  const [open, setOpen] = useState(() => readSections()[id] === true);
  return (
    <details className="card hw-section" data-section={id} open={forceOpen || open}
      onToggle={(e) => {
        if (forceOpen) return;
        setOpen(e.currentTarget.open);
        rememberSection(id, e.currentTarget.open);
      }}>
      <summary>{title}</summary>
      <div className="hw-section-body">{children}</div>
    </details>
  );
}

function matchesPin(pin: PinRow, query: string) {
  return [String(pin.pin_index), pin.channelLabel, pin.board_label, pin.header, pin.fpga_pin]
    .some((value) => (value ?? '').toLowerCase().includes(query));
}

export function DevicePage() {
  const { status, refreshStatus, refreshCapabilities, capabilities, toast, controlMode } = useApp();
  const [devices, setDevices] = useState<DeviceDescriptor[]>([]);
  const [debug, setDebug] = useState<any>(null);
  const [selfTest, setSelfTest] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [pinFilter, setPinFilter] = useState('');

  const scan = () => api.devices().then((r) => setDevices(r.devices)).catch(() => {});
  useEffect(() => {
    scan();
  }, []);

  const connect = async (id: string) => {
    setBusy(true);
    try {
      await api.connect(id);
      await refreshStatus();
      await refreshCapabilities();
      toast('success', 'Device connected');
    } catch (e: any) {
      toast('error', e.message);
    } finally {
      setBusy(false);
    }
  };

  const disconnect = async () => {
    await api.disconnect().catch(() => {});
    await refreshStatus();
    setDebug(null);
    setSelfTest(null);
  };

  const loadDebug = () => api.deviceDebug().then(setDebug).catch((e) => toast('error', e.message));
  const runSelfTest = async () => {
    setBusy(true);
    try {
      setSelfTest(await api.selfTest());
    } catch (e: any) {
      toast('error', e.message);
    } finally {
      setBusy(false);
    }
  };

  const meta = status?.device;
  const connected = Boolean(status?.device_connected);
  const glanceFacts = useMemo(() => {
    if (!meta) return [];
    const control = status?.control;
    return [
      { label: 'Board', value: `${meta.device_name}${meta.mock ? ' (mock)' : ''}` },
      { label: 'Firmware', value: meta.firmware_version, mono: true },
      ...(typeof capabilities?.image_generation === 'number'
        ? [{ label: 'FPGA image', value: `generation ${capabilities.image_generation}` }]
        : []),
      { label: 'Control', value: !control?.held ? 'Free'
        : control.holder === clientId() ? 'You have control' : `Held by ${control.holder_name}` },
      { label: 'Open windows', value: `${status!.ws_windows ?? status!.ws_clients}` },
      { label: 'Live connections', value: `${status!.ws_clients} of ${status!.ws_limit ?? 64}` },
      { label: 'Backend uptime', value: formatUptime(status!.uptime_s) },
      ...(capabilities ? [
        { label: 'Digital inputs', value: `${capabilities.digital_channels}` },
        { label: 'Analog inputs', value: `${capabilities.analog_channels}` },
        { label: 'Max sample rate', value: formatRate(capabilities.max_sample_rate) },
        { label: 'Capture depth', value: `${formatSamples(capabilities.max_samples)} samples` },
      ] : []),
    ];
  }, [meta, status, capabilities]);
  const query = pinFilter.trim().toLowerCase();
  const channelPins = capabilities?.capture_channel_pins;
  const allPins = pinRows(capabilities?.digital_pin_map ?? [], channelPins);
  const shownPins = query ? allPins.filter((pin) => matchesPin(pin, query)) : allPins;

  return (
    <div className="page device-page">
      <div className="page-head">
        <div>
          <h2>Hardware</h2>
          <p className="hint">Connect a board, see what it can do at a glance, and find where a pin is wired.</p>
        </div>
        <button onClick={scan}>Rescan</button>
      </div>

      <div className="card-grid device-grid">
        {devices.map((d) => (
          <div key={d.id} className={`card device-card ${d.available ? '' : 'unavailable'}${d.mock ? ' mock-device-card' : ''}`}>
            <div className="card-head">
              <div>
                <h3>{d.name}{d.mock ? ' (mock)' : ''}</h3>
                <p className="hint">{d.connection}</p>
              </div>
              <span className={`badge ${d.available ? 'badge-hw' : 'badge-na'}`}>
                {d.available ? 'available' : 'offline'}
              </span>
            </div>
            {d.detail && <p className="hint">{d.detail}</p>}
            {connected && status?.device_kind === d.id ? (
              <button className="danger" onClick={disconnect} disabled={!controlMode}>Disconnect</button>
            ) : (
              <button className={d.mock ? '' : 'primary'} disabled={!d.available || busy || !controlMode}
                onClick={() => connect(d.id)}>Connect</button>
            )}
          </div>
        ))}
      </div>

      {meta && (
        <div className="card at-a-glance">
          <div className="card-head">
            <h3>At a glance</h3>
            <span className="hint">{meta.connection} · {meta.port}</span>
          </div>
          {meta.mock && (
            <div className="finding info">
              Only the mock device is connected: this is a simulated board, so everything here is synthetic and no real hardware is attached.
            </div>
          )}
          <div className="hero-badges">
            <span className="badge badge-hw">{formatRate(meta.sample_clk_hz)} sample clock</span>
            <span className="badge badge-soft">{formatRate(meta.sys_clk_hz)} system clock</span>
            <span className="badge badge-soft">{meta.protocol_version === 'unknown' ? 'protocol unknown' : `protocol v${meta.protocol_version}`}</span>
          </div>
          <div className="fact-grid">
            {glanceFacts.map((fact) => (
              <div key={fact.label} className="fact">
                <span>{fact.label}</span>
                <strong className={fact.mono ? 'mono' : undefined}>{fact.value}</strong>
              </div>
            ))}
          </div>
        </div>
      )}

      <LinkHealthCard connectionKey={connected ? String(status?.device_kind) : 'none'} />

      {capabilities?.read_compensation_active && (
        <div className="finding warning" role="alert">
          <strong>This FPGA image needs host-side SDRAM read compensation.</strong>{' '}
          One lead word per SDRAM block is discarded while reading. Flash a current
          image for uncompensated reads; a branch build that already has the fix can be
          run with OLS_SDRAM_READ_LEAD_WORDS=0.
        </div>
      )}

      {capabilities && (
        <div className="device-stack">
          {capabilities.image_features && (
            <Section id="capabilities" title={`Capabilities (${IMAGE_FEATURE_LABELS.length})`}>
              <div className="trigger-matrix">
                {IMAGE_FEATURE_LABELS.map(([key, label]) => (
                  <span key={key}
                    className={`badge ${capabilities.image_features![key] ? 'badge-hw' : 'badge-na'}`}
                    title={capabilities.image_features![key]
                      ? `${label} is supported by this FPGA image`
                      : `${label} is not reported by this FPGA image`}>
                    {label}
                  </span>
                ))}
              </div>
            </Section>
          )}

          {capabilities.triggers.length > 0 && (
          <Section id="triggers" title={`Trigger types (${capabilities.triggers.length})`}>
              <p className="hint">Hardware triggers run in the FPGA; the others are applied to the captured data afterwards.</p>
              <div className="trigger-matrix">
                {capabilities.triggers.map((t) => (
                  <span key={t.type}
                    className={`badge ${t.execution === 'hardware' ? 'badge-hw'
                      : t.execution === 'post_capture' ? 'badge-soft' : 'badge-na'}`}
                    title={t.description}>
                    {t.type.replace(/_/g, ' ')}
                  </span>
                ))}
              </div>
            </Section>
          )}

          <Section id="specs" title="More specs">
            <div className="fact-grid">
              <div className="fact"><span>BRAM fast depth</span><strong>{formatSamples(capabilities.bram_samples)}</strong></div>
              <div className="fact"><span>Generator</span><strong>{capabilities.generator_protocols.join(', ') || 'none'}</strong></div>
            </div>
          </Section>

          {capabilities.notes.length > 0 && (
            <Section id="notes" title={`Board notes (${capabilities.notes.length})`}>
              <div className="note-list">
                {capabilities.notes.map((note) => <div key={note} className="finding info">{note}</div>)}
              </div>
            </Section>
          )}

          {capabilities.analog_pin_map.length > 0 && (
          <Section id="analog" title={`Analog inputs (${capabilities.analog_pin_map.length})`}>
              <p className="hint">{capabilities.analog_rate_note || 'Analog capture available'}</p>
              <table className="data-table">
                <thead>
                  <tr><th>ADC</th><th>Board input</th><th>Header</th><th>FPGA pin</th><th>Status</th></tr>
                </thead>
                <tbody>
                  {capabilities.analog_pin_map.map((p, idx) => (
                    <tr key={`analog-${p.board_label}-${idx}`} title={p.note || ''}>
                      <td className="mono">{p.adc_channel !== undefined ? `ADC${p.adc_channel}` : '—'}</td>
                      <td>{p.board_label}</td>
                      <td>{p.header || '—'}</td>
                      <td className="mono">{p.fpga_pin || '—'}</td>
                      <td>{p.current_rtl_stream ? 'captured' : p.available ? 'board pin' : 'not input'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Section>
          )}

          {allPins.length > 0 && (
          <>
          <label className="field hw-find">
              <span>Find a pin</span>
              <input type="search" value={pinFilter} placeholder="D3, J1/12, PIN_H4, PMOD ..."
                onChange={(e) => setPinFilter(e.target.value)} />
            </label>
            <Section id="pins" forceOpen={query !== ''}
              title={query ? `Digital pin map (${shownPins.length} of ${allPins.length} pins)` : `Digital pin map (${allPins.length} pins)`}>
              {channelPins?.length ? (
                <p className="hint">
                  {capabilities.pin_map_fixed
                    ? 'The channel mapping is fixed in this FPGA image: it cannot be changed from the app. While the generator is attached to the accelerometer bus, CH13, CH14 and CH15 show SEN_SDI, SEN_SPC and SEN_SDO instead.'
                    : 'This is the power-up mapping. This FPGA image can change it at run time.'}
                </p>
              ) : <p className="hint">The channel mapping is not reported.</p>}
              <div className="pin-table">
                <table className="data-table">
                  <thead>
                    <tr><th>Channel</th><th>Board label</th><th>Header</th><th>FPGA pin</th><th>Use</th></tr>
                  </thead>
                  <tbody>
                    {shownPins.map((p) => (
                      <tr key={`pin-${p.pin_index}`}>
                        <td className="mono">{p.channelLabel}</td>
                        <td>{p.board_label}</td>
                        <td>{p.header || '—'}</td>
                        <td className="mono">{p.fpga_pin || '—'}</td>
                        <td>{p.use}</td>
                      </tr>
                    ))}
                    {shownPins.length === 0 && <tr><td colSpan={5}>No pin matches "{pinFilter.trim()}".</td></tr>}
                  </tbody>
                </table>
              </div>
            </Section>
          </>
          )}
        </div>
      )}

      {connected && (
        <div className="card">
          <div className="card-head">
            <h3>Diagnostics</h3>
            <span className="badge badge-soft">live driver access</span>
          </div>
          <div className="button-row">
            <button onClick={loadDebug}>Raw debug inspector</button>
            <button onClick={runSelfTest} disabled={busy || !controlMode}>Run self-test</button>
          </div>
          {selfTest && (
            <div className={`finding ${selfTest.passed ? 'info' : 'error'}`}>
              <strong>{selfTest.passed ? 'PASS' : 'FAIL'}</strong> - {selfTest.message}
              <ul>
                {selfTest.checks.map((c: any, i: number) => (
                  <li key={i}>{c.passed ? 'OK' : 'FAIL'} {c.name}: {c.detail}</li>
                ))}
              </ul>
            </div>
          )}
          {debug && (
            <details open>
              <summary>Raw debug data</summary>
              <pre className="debug-pre">{JSON.stringify(debug, null, 2)}</pre>
            </details>
          )}
        </div>
      )}

      <section className="settings-section" aria-label="Virtual debug ports">
        <div className="gen-grid"><VirtualPortsCard /></div>
      </section>
    </div>
  );
}
