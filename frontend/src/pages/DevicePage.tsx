// Device view: discovery, connect/disconnect, hardware overview, pin maps,
// raw debug inspector, self-test.
import { useEffect, useMemo, useState } from 'react';
import { api, clientId } from '../api/client';
import type { DeviceDescriptor } from '../api/types';
import { useApp } from '../state/appStore';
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

export function DevicePage() {
  const { status, refreshStatus, refreshCapabilities, capabilities, toast, controlMode } = useApp();
  const [devices, setDevices] = useState<DeviceDescriptor[]>([]);
  const [debug, setDebug] = useState<any>(null);
  const [selfTest, setSelfTest] = useState<any>(null);
  const [busy, setBusy] = useState(false);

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
  const control = status?.control;
  const iAmHolder = control?.holder === clientId();
  const acquireControl = async (force = false) => {
    setBusy(true);
    try {
      const result = await api.acquireControl('me', force);
      toast(result.acquired ? 'success' : 'warning', result.acquired
        ? 'Control acquired — the device is ready to use'
        : 'Another client is using the device');
      await refreshStatus();
    } catch (e: any) {
      toast('error', e.message);
    } finally {
      setBusy(false);
    }
  };

  const keyFacts = useMemo(() => {
    if (!capabilities) return [];
    return [
      { label: 'Digital inputs', value: `${capabilities.digital_channels}` },
      { label: 'Analog inputs', value: `${capabilities.analog_channels}` },
      { label: 'Max sample rate', value: formatRate(capabilities.max_sample_rate) },
      { label: 'Capture depth', value: `${formatSamples(capabilities.max_samples)} samples` },
      ...(typeof capabilities.image_generation === 'number'
        ? [{ label: 'FPGA image', value: `generation ${capabilities.image_generation}` }]
        : []),
      { label: 'BRAM fast depth', value: formatSamples(capabilities.bram_samples) },
      { label: 'Generator', value: capabilities.generator_protocols.join(', ') || 'none' },
    ];
  }, [capabilities]);

  return (
    <div className="page device-page">
      <div className="page-head">
        <div>
          <h2>Hardware</h2>
          <p className="hint">Connect a board and choose who can control it. Settings, pin maps, capabilities, and diagnostics are below.</p>
        </div>
        <button onClick={scan}>Rescan</button>
      </div>

      <div className="card control-ownership-card">
        <div className="card-head">
          <div>
            <h3>Control ownership</h3>
            <p className="hint">Only the client with control can connect, capture, or drive the generator.</p>
          </div>
          <span className={`badge ${control?.held ? 'badge-hw' : 'badge-soft'}`}>
            {control?.held ? `controlled by ${control.holder_name}${iAmHolder ? ' (you)' : ''}` : 'available'}
          </span>
        </div>
        <div className="control-ownership-row">
          <span>{controlMode ? 'This browser can issue hardware commands.' : 'This browser is in read-only mode.'}</span>
          <div className="button-row">
            {!controlMode && <button onClick={() => useApp.getState().setControlMode(true)}>Enable control mode</button>}
            <button className="primary" disabled={busy || Boolean(control?.held && !iAmHolder)}
              onClick={() => void acquireControl()}>
              {control?.held ? 'Refresh control' : 'Request control'}
            </button>
            <button className="warning" disabled={busy || Boolean(control?.held && iAmHolder)}
              onClick={() => void acquireControl(true)}>Take control</button>
          </div>
        </div>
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
        <div className="card device-hero">
          <div className="hero-copy">
            <h3>{meta.device_name}{meta.mock ? ' (mock)' : ''}</h3>
            <p className="hint">{meta.connection} · {meta.port}</p>
            <div className="hero-badges">
              <span className="badge badge-hw">{formatRate(meta.sample_clk_hz)} sample clock</span>
              <span className="badge badge-soft">{formatRate(meta.sys_clk_hz)} system clock</span>
              <span className="badge badge-soft">{meta.protocol_version === 'unknown' ? 'protocol unknown' : `protocol v${meta.protocol_version}`}</span>
              {capabilities?.image_features && IMAGE_FEATURE_LABELS.map(([key, label]) => (
                <span key={key}
                  className={`badge ${capabilities.image_features![key] ? 'badge-hw' : 'badge-na'}`}
                  title={capabilities.image_features![key]
                    ? `${label} is supported by this FPGA image`
                    : `${label} is not reported by this FPGA image`}>
                  {label}
                </span>
              ))}
            </div>
          </div>
          <div className="hero-meta">
            <div><span>Firmware</span><strong className="mono">{meta.firmware_version}</strong></div>
            <div><span>Backend uptime</span><strong className="mono">{Math.floor(status!.uptime_s)} s</strong></div>
            <div><span>Connected clients</span><strong className="mono">{status!.ws_clients}</strong></div>
            <div><span>Control</span><strong>{status?.control?.held ? `held by ${status.control.holder_name}` : 'free'}</strong></div>
          </div>
        </div>
      )}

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
          <div className="card">
            <div className="card-head">
              <h3>Hardware summary</h3>
              <span className="badge badge-hw">MAX1000 board map</span>
            </div>
            <div className="fact-grid">
              {keyFacts.map((fact) => (
                <div key={fact.label} className="fact">
                  <span>{fact.label}</span>
                  <strong>{fact.value}</strong>
                </div>
              ))}
            </div>
            {capabilities.notes.length > 0 && (
              <div className="note-list">
                {capabilities.notes.map((note) => <div key={note} className="finding info">{note}</div>)}
              </div>
            )}
          </div>

          <div className="card">
            <div className="card-head">
              <h3>Capture matrix</h3>
              <span className="badge badge-soft">hardware + software triggers</span>
            </div>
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
          </div>

          <div className="card">
            <div className="card-head">
              <h3>Analog inputs</h3>
              <span className="badge badge-soft">{capabilities.analog_rate_note || 'Analog capture available'}</span>
            </div>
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
          </div>

          <div className="card">
            <div className="card-head">
              <h3>Digital pin pool</h3>
              <span className="badge badge-soft">D0-D14, PMOD, sensor bus</span>
            </div>
            <table className="data-table">
              <thead>
                <tr><th>Pin</th><th>Board input</th><th>Header</th><th>FPGA pin</th></tr>
              </thead>
              <tbody>
                {capabilities.digital_pin_map.map((p) => (
                  <tr key={`pin-${p.pin_index}`}>
                    <td className="mono">{p.pin_index}</td>
                    <td>{p.board_label}</td>
                    <td>{p.header || '—'}</td>
                    <td className="mono">{p.fpga_pin || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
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
          {debug && <pre className="debug-pre">{JSON.stringify(debug, null, 2)}</pre>}
        </div>
      )}

      <section className="settings-section" aria-label="Virtual debug ports">
        <div className="gen-grid"><VirtualPortsCard /></div>
      </section>
    </div>
  );
}
