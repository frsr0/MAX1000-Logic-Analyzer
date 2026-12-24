// Signal generator: configure, send, loopback capture, and compare against the
// MAX1000 hardware routing constraints.
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { GeneratorConfig, GeneratorRouteCapability } from '../api/types';
import { ModbusRequestForm, RepeatWriteChoice } from '../components/ModbusRequestForm';
import { isModbusWrite } from '../components/modbus';
import { PIN_OPTIONS } from '../components/milPins';
import { DEFAULT_CONFIG, hexBytes, uartFormat } from '../components/rs485Scope';
import {
  SWD_DEFAULT_CLOCK_HZ, SWD_MAX_CLOCK_HZ, SWD_MIN_CLOCK_HZ, SWD_MIN_RESET_CYCLES, SWD_RESET_CYCLES,
  hasWrite, listProblem, maxRequests, routeProblem, swdCaptureRate,
} from '../components/swd';
import { SwdRequestForm } from '../components/SwdRequestForm';
import { SwdResults } from '../components/SwdResults';
import { useApp } from '../state/appStore';
import { routeWiring } from './generatorWiring';

const DEFAULT_CFG: GeneratorConfig = {
  protocol: 'uart',
  data_hex: '48656c6c6f21',
  baud: 115200,
  tx_pin: 0,
  scl_pin: 1,
  i2c_address: 0x19,
  i2c_register: 0x0f,
  i2c_read_len: 1,
  freq_hz: 100000,
  duty_pct: 50,
  repeat: 1,
  continuous: false,
  extra: {},
};
const MAX_GENERATOR_PAYLOAD_BYTES = 256;
const UART_BITS_PER_BYTE = 10;
const UART_CAPTURE_GUARD_SAMPLES = 2000;
const UART_CAPTURE_MARGIN = 1.2;

function byteLen(hex: string): number {
  return Math.floor(hex.length / 2);
}

function uartCaptureSamples(cfg: GeneratorConfig, captureRate: number): number {
  if (!['uart', 'rs485'].includes(cfg.protocol)) return 60_000;
  const baud = Math.max(1, cfg.baud || 1);
  const samples = byteLen(cfg.data_hex) * UART_BITS_PER_BYTE * captureRate / baud;
  return Math.max(4_000, Math.ceil(samples * UART_CAPTURE_MARGIN) + UART_CAPTURE_GUARD_SAMPLES);
}

const SENSOR_PINS = [
  { pin: 23, label: 'Sensor SDO' },
  { pin: 24, label: 'Sensor SDA' },
  { pin: 25, label: 'Sensor SCL' },
];
const ALL_PINS = [...PIN_OPTIONS, ...SENSOR_PINS];

/** An output or input pin, by its name on the board. */
function PinSelect({ value, onChange, max = 15, none, label }: {
  value: number | undefined; onChange: (pin: number | undefined) => void;
  max?: number; none?: string; label?: string;
}) {
  const options = ALL_PINS.filter((option) => option.pin <= max);
  return (
    <select aria-label={label} value={value ?? ''}
      onChange={(e) => onChange(e.target.value === '' ? undefined : Number(e.target.value))}>
      {none && <option value="">{none}</option>}
      {options.map((option) => <option key={option.pin} value={option.pin}>{option.label}</option>)}
    </select>
  );
}

/** A capture channel, named as the capture view names it. */
function ChannelSelect({ value, onChange, none, label }: {
  value: number | undefined; onChange: (channel: number | undefined) => void; none?: string; label: string;
}) {
  return (
    <select aria-label={label} value={value ?? ''}
      onChange={(e) => onChange(e.target.value === '' ? undefined : Number(e.target.value))}>
      {none && <option value="">{none}</option>}
      {Array.from({ length: 16 }, (_, channel) => <option key={channel} value={channel}>D{channel}</option>)}
    </select>
  );
}

export function GeneratorPage() {
  const { status, toast, controlMode, openSession, setPage } = useApp();
  const [protocols, setProtocols] = useState<string[]>([]);
  const [routes, setRoutes] = useState<GeneratorRouteCapability[]>([]);
  const [genStatus, setGenStatus] = useState<any>(null);
  const [cfg, setCfg] = useState<GeneratorConfig>(DEFAULT_CFG);
  const [result, setResult] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [text, setText] = useState('Hello!');
  const [expected, setExpected] = useState('');
  const [preview, setPreview] = useState<any>(null);
  const [sweepResult, setSweepResult] = useState<any>(null);
  const [bitbangPresets, setBitbangPresets] = useState<string[]>([]);
  const [allowedWrite, setAllowedWrite] = useState('');
  const [allowedSwd, setAllowedSwd] = useState('');
  const [swdJsonProblem, setSwdJsonProblem] = useState<string | null>(null);

  const connected = status?.device_connected ?? false;

  useEffect(() => {
    if (!connected) return;
    api.generatorCapabilities()
      .then((r) => {
        setProtocols(r.protocols);
        setRoutes(r.routes ?? []);
        setGenStatus(r.status);
      })
      .catch(() => setProtocols([]));
    api.bitbangPresets().then((r) => setBitbangPresets(r.presets)).catch(() => {});
    const t = setInterval(() => {
      api.generatorStatus().then(setGenStatus).catch(() => {});
    }, 2000);
    return () => clearInterval(t);
  }, [connected]);

  useEffect(() => {
    if (!connected || status?.device_kind !== 'hardware') return;
    if (cfg.protocol === 'uart' || cfg.protocol === 'rs485') {
      setCfg((prev) => (prev.tx_pin === 0 ? { ...prev, tx_pin: 3 } : prev));
    }
  }, [connected, status?.device_kind]);

  const set = (p: Partial<GeneratorConfig>) => setCfg({ ...cfg, ...p });
  const setExtra = (p: Record<string, any>) => set({ extra: { ...cfg.extra, ...p } });

  const setProtocol = (protocol: string) => {
    if (protocol === 'i2c') {
      setCfg({ ...cfg, protocol, tx_pin: 2, scl_pin: 1, baud: 400000 });
    } else if (protocol === 'rs485') {
      setCfg({ ...cfg, protocol, tx_pin: status?.device_kind === 'mock' ? 0 : 3, scl_pin: 1, baud: 115200 });
    } else if (protocol === 'uart') {
      setCfg({ ...cfg, protocol, tx_pin: status?.device_kind === 'mock' ? 0 : 3, baud: 115200 });
    } else if (protocol === 'spi') {
      setCfg({ ...cfg, protocol, tx_pin: status?.device_kind === 'mock' ? 5 : 3, scl_pin: status?.device_kind === 'mock' ? 4 : 1, baud: 1000000 });
    } else if (protocol === 'swd') {
      setCfg({ ...cfg, protocol, tx_pin: status?.device_kind === 'mock' ? 1 : 3, scl_pin: status?.device_kind === 'mock' ? 0 : 1, baud: SWD_DEFAULT_CLOCK_HZ,
        extra: { requests: [{ ap: false, read: true, addr: 0, data: 0 }], jtag_to_swd: true } });
    } else if (protocol === 'pattern' || protocol === 'bitbang') {
      setCfg({ ...cfg, protocol, tx_pin: 0, baud: 9600 });
    } else {
      setCfg({ ...cfg, protocol });
    }
  };

  const setTextData = (t: string) => {
    setText(t);
    set({ data_hex: Array.from(new TextEncoder().encode(t))
      .map((b) => b.toString(16).padStart(2, '0')).join('') });
  };

  const runSweep = async () => {
    try {
      const axes: Record<string, unknown[]> = cfg.protocol === 'bitbang'
        ? { 'extra.repeat': [1, 2, 4] }
        : { baud: [Math.max(1, Math.floor(cfg.baud / 2)), cfg.baud, cfg.baud * 2] };
      setSweepResult(await api.generatorSweepPreview({ base: cfg, axes, limit: 16 }));
    } catch (e: any) { toast('error', e.message); }
  };

  const runCaptureSweep = async () => {
    try {
      const axes: Record<string, unknown[]> = cfg.protocol === 'bitbang'
        ? { 'extra.repeat': [1, 2] }
        : { baud: [Math.max(1, Math.floor(cfg.baud / 2)), cfg.baud] };
      const captureRate = cfg.protocol === 'swd' ? swdCaptureRate(cfg.baud) : 2_000_000;
      setSweepResult(await api.generatorSweepCapture({
        base: cfg, axes, limit: 8, capture_rate: captureRate,
        capture_samples: uartCaptureSamples(cfg, captureRate),
        expected_hex: expected || undefined,
      }));
      toast('success', 'Capture-backed sweep complete');
    } catch (e: any) { toast('error', e.message); }
  };

  const exportBitbangScript = () => {
    const payload = { format: 'ols-bitbang-v1', symbol_rate: cfg.baud, ...cfg.extra };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url; link.download = 'bitbang-script.json'; link.click();
    URL.revokeObjectURL(url);
  };

  const importBitbangScript = async (file?: File) => {
    if (!file) return;
    try {
      const parsed = JSON.parse(await file.text());
      const extra = parsed.extra ?? parsed;
      if (!Array.isArray(extra.symbols) && !Array.isArray(extra.script)) {
        throw new Error('JSON must contain symbols or script');
      }
      setCfg({ ...cfg, protocol: 'bitbang', baud: Number(parsed.symbol_rate ?? cfg.baud), extra });
      toast('success', 'Bit Banger script imported');
    } catch (e: any) { toast('error', `Could not import script: ${e.message}`); }
  };

  const send = async (capture: boolean, live = false) => {
    setBusy(true);
    setResult(null);
    try {
      if (byteLen(cfg.data_hex) > MAX_GENERATOR_PAYLOAD_BYTES) {
        throw new Error(`Generator FIFO holds ${MAX_GENERATOR_PAYLOAD_BYTES} bytes; this payload is ${byteLen(cfg.data_hex)} bytes.`);
      }
      const captureRate = cfg.protocol === 'swd' ? swdCaptureRate(cfg.baud) : 2_000_000;
      const r = await api.generatorSend({
        config: cfg,
        capture,
        live,
        capture_rate: captureRate,
        capture_samples: uartCaptureSamples(cfg, captureRate),
        expected_hex: expected || undefined,
      });
      setResult(r);
      r.warnings?.forEach((warning: string) => toast('warning', warning));
      if (capture && r.session_id) toast('success', r.detail ?? 'Loopback captured');
      else if (live) toast('success', 'Live stream started — it repeats until Stop and shows in rolling captures');
      else toast('success', 'Pattern sent');
    } catch (e: any) {
      toast('error', e.message);
    } finally {
      setBusy(false);
    }
  };

  const selectedRoute = routes.find((route) => route.protocol === cfg.protocol);
  const wiring = selectedRoute ? routeWiring(selectedRoute, cfg) : null;
  const needsData = ['uart', 'rs485', 'spi', 'pattern', 'i2c', 'bitbang'].includes(cfg.protocol);
  const canLoopbackCapture = ['uart', 'rs485', 'i2c', 'spi', 'swd'].includes(cfg.protocol) || status?.device_kind === 'mock';
  const canStandaloneSend = !['spi', 'pattern', 'counter', 'prbs'].includes(cfg.protocol)
    || status?.device_kind === 'mock';
  const canLiveStream = ['uart', 'rs485', 'bitbang'].includes(cfg.protocol);
  // A Modbus write in the payload must not be repeated unless the user says so.
  const uartLike = ['uart', 'rs485'].includes(cfg.protocol);
  const write = (uartLike || ['uart', 'rs485'].includes(cfg.extra?.encoding))
    && isModbusWrite(hexBytes(cfg.data_hex));
  // SWD requests, on their own route or as a Bit Banger template.
  const swdBitbang = cfg.protocol === 'bitbang' && cfg.extra?.encoding === 'swd' && !cfg.extra.script;
  const swd = cfg.protocol === 'swd' || swdBitbang;
  const swdLimit = maxRequests(cfg.extra!, swdBitbang);
  const swdDiscovery = swdBitbang && Boolean(cfg.extra?.idcode_discovery);
  const swdRouteProblem = cfg.protocol === 'swd' ? routeProblem(cfg.tx_pin, cfg.scl_pin, cfg.baud) : null;
  const swdProblem = swd
    ? swdRouteProblem ?? swdJsonProblem ?? listProblem(cfg.extra?.requests ?? [], swdLimit, swdDiscovery) : null;
  const swdWrite = swd && hasWrite(cfg.extra?.requests);
  const swdKey = swdWrite ? JSON.stringify(cfg.extra!.requests) : '';
  const repeatBlocked = (write && allowedWrite !== cfg.data_hex) || (swdWrite && allowedSwd !== swdKey);
  // RS-485 loops the pattern by itself when Continuous or a repeat count is set.
  const sendLoops = (cfg.protocol === 'rs485' && (cfg.continuous || cfg.repeat !== 1))
    || (swd && (cfg.continuous || Number(cfg.extra?.repeat ?? 1) > 1));
  const swdForm = (
    <>
      <SwdRequestForm requests={cfg.extra?.requests} limit={swdLimit} discovery={swdDiscovery}
        onChange={(requests) => setExtra({ requests })} onProblem={setSwdJsonProblem} />
      {swdWrite && (
        <RepeatWriteChoice allowed={allowedSwd === swdKey}
          what="These requests include an SWD write, which can change the target. A capture that does not pass is retried, which sends them again."
          onChange={(yes) => setAllowedSwd(yes ? swdKey : '')} />
      )}
    </>
  );

  if (!connected) {
    return (
      <div className="page">
        <h2>Signal generator</h2>
        <div className="hint">Connect a device first on the Device page.</div>
      </div>
    );
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h2>Signal generator</h2>
          <p className="hint">Pick a protocol and what to send. The buttons stay at the bottom of the screen.</p>
        </div>
        {genStatus && (
          <span className={`badge ${genStatus.busy ? 'badge-soft' : 'badge-hw'}`}>
            {genStatus.busy ? 'BUSY' : 'idle'}{genStatus.detail ? ` · ${genStatus.detail}` : ''}
            {genStatus.actual_symbol_rate
              ? ` · ~${(genStatus.actual_symbol_rate / 1000).toFixed(1)} kS/s`
              : ''}
            {genStatus.below_floor ? ' · ⚠ below divider floor' : ''}
            {genStatus.divider_width >= 24 ? ' · 24-bit divider' : ''}
          </span>
        )}
      </div>

      <div className="gen-grid">
        <div className="card">
          <div className="card-head">
            <h3>Protocol</h3>
            <span className="badge badge-soft">{protocols.length ? `${protocols.length} supported` : 'loading'}</span>
          </div>
          <label className="field">
            <span>Generator protocol</span>
            <select value={cfg.protocol} onChange={(e) => setProtocol(e.target.value)}>
              {protocols.map((p) => <option key={p} value={p}>{p.toUpperCase()}</option>)}
            </select>
          </label>
          {selectedRoute && (
            <div className="hint" data-testid="generator-route-capabilities">
              <strong>{selectedRoute.name || selectedRoute.protocol.toUpperCase()}</strong>
              {': '}{selectedRoute.detail || selectedRoute.features.join(', ') || 'basic route'}
            </div>
          )}
          {wiring && <div className="hint gen-wiring" data-testid="generator-wiring">{wiring}</div>}

          <div className="gen-fields">
          {needsData && (
            <>
              <label className="field">
                <span>Data text - {byteLen(cfg.data_hex)}/{MAX_GENERATOR_PAYLOAD_BYTES} bytes</span>
                <input value={text} onChange={(e) => setTextData(e.target.value)} />
              </label>
              <label className="field">
                <span>Data hex</span>
                <input className="mono" value={cfg.data_hex}
                  onChange={(e) => {
                    const data_hex = e.target.value.replace(/[^0-9a-fA-F]/g, '');
                    set({ data_hex, ...(cfg.protocol === 'bitbang' && cfg.extra?.encoding
                      ? { extra: { ...cfg.extra, data_hex } } : {}) });
                  }} />
              </label>
            </>
          )}

          {uartLike && (
            <ModbusRequestForm path="generator"
              format={{ ...uartFormat(DEFAULT_CONFIG), baud: cfg.baud }}
              onFill={(hex) => set({ data_hex: hex.replace(/ /g, '') })} />
          )}
          {write && (
            <RepeatWriteChoice allowed={!repeatBlocked}
              onChange={(yes) => setAllowedWrite(yes ? cfg.data_hex : '')} />
          )}

          {['uart', 'rs485'].includes(cfg.protocol) && (
            <>
              <label className="field">
                <span>Baud</span>
                <input type="number" value={cfg.baud} onChange={(e) => set({ baud: Number(e.target.value) })} />
              </label>
              {cfg.protocol === 'rs485' ? (
                <>
                  <label className="field">
                    <span>B / + pin</span>
                    <PinSelect value={cfg.tx_pin} onChange={(pin) => set({ tx_pin: pin! })} />
                  </label>
                  <label className="field">
                    <span>A / - pin</span>
                    <PinSelect value={cfg.scl_pin} onChange={(pin) => set({ scl_pin: pin! })} />
                  </label>
                  <label className="field">
                    <span>Optional DE pin</span>
                    <PinSelect max={25} none="None (internal timing)" value={cfg.extra?.de_pin}
                      onChange={(de_pin) => setExtra({ de_pin })} />
                  </label>
                  <div className="hint">B carries the UART logic level; A carries the inverted complement. DE, when selected, is high for the active generator burst.</div>
                </>
              ) : (
                <label className="field">
                  <span>TX pin</span>
                  <PinSelect value={cfg.tx_pin} onChange={(pin) => set({ tx_pin: pin! })} />
                </label>
              )}
            </>
          )}

          {cfg.protocol === 'i2c' && (
            <>
              <label className="field">
                <span>Speed (Hz)</span>
                <input type="number" value={cfg.baud} onChange={(e) => set({ baud: Number(e.target.value) })} />
              </label>
              <label className="field">
                <span>Address (hex)</span>
                <input className="mono" value={cfg.i2c_address.toString(16)}
                  onChange={(e) => set({ i2c_address: parseInt(e.target.value, 16) || 0 })} />
              </label>
              <label className="field">
                <span>Register (hex)</span>
                <input className="mono" value={cfg.i2c_register.toString(16)}
                  onChange={(e) => set({ i2c_register: parseInt(e.target.value, 16) || 0 })} />
              </label>
              <label className="field">
                <span>SDA channel / SCL channel</span>
                <span className="button-row">
                  <PinSelect value={cfg.tx_pin} onChange={(pin) => set({ tx_pin: pin! })} />
                  <PinSelect value={cfg.scl_pin} onChange={(pin) => set({ scl_pin: pin! })} />
                </span>
              </label>
            </>
          )}

          {cfg.protocol === 'spi' && (
            <>
              <label className="field">
                <span>Clock rate (Hz)</span>
                <input type="number" value={cfg.baud} onChange={(e) => set({ baud: Number(e.target.value) })} />
              </label>
              <label className="field">
                <span>MOSI pin / SCLK pin</span>
                <span className="button-row">
                  <PinSelect value={cfg.tx_pin} onChange={(pin) => set({ tx_pin: pin! })} />
                  <PinSelect value={cfg.scl_pin} onChange={(pin) => set({ scl_pin: pin! })} />
                </span>
              </label>
              <label className="field">
                <span>Optional CS pin / MISO input pin</span>
                <span className="button-row">
                  <PinSelect max={25} none="Sensor CS" label="CS pin" value={cfg.extra?.cs_pin}
                    onChange={(cs_pin) => setExtra({ cs_pin,
                      cs_capture_channel: cs_pin === undefined ? undefined : (cfg.extra?.cs_capture_channel ?? 14) })} />
                  <PinSelect max={25} label="MISO input pin" value={cfg.extra?.miso_pin ?? 23}
                    onChange={(miso_pin) => setExtra({ miso_pin })} />
                </span>
              </label>
              <label className="field">
                <span>CS capture channel / MISO capture channel</span>
                <span className="button-row">
                  <ChannelSelect none="Not captured" label="CS capture channel" value={cfg.extra?.cs_capture_channel}
                    onChange={(cs_capture_channel) => setExtra({ cs_capture_channel })} />
                  <ChannelSelect label="MISO capture channel" value={cfg.extra?.miso_capture_channel ?? 15}
                    onChange={(miso_capture_channel) => setExtra({ miso_capture_channel })} />
                </span>
              </label>
              {status?.device_kind !== 'mock' && (
                <div className="hint">
                  Hardware SPI drives MOSI/SCLK with optional GPIO CS and configurable MISO; standalone
                  Send is unsupported — use Send + capture.
                </div>
              )}
            </>
          )}

          {cfg.protocol === 'swd' && (
            <>
              <label className="field">
                <span>SWDIO pin / SWCLK pin</span>
                <span className="button-row">
                  <PinSelect value={cfg.tx_pin} onChange={(pin) => set({ tx_pin: pin! })} />
                  <PinSelect value={cfg.scl_pin} onChange={(pin) => set({ scl_pin: pin! })} />
                </span>
              </label>
              <label className="field">
                <span>SWCLK speed (Hz)</span>
                <input type="number" min={SWD_MIN_CLOCK_HZ} max={SWD_MAX_CLOCK_HZ} value={cfg.baud}
                  onChange={(e) => set({ baud: Number(e.target.value) })} />
              </label>
              <div className="hint">
                Open drain: pull SWDIO and SWCLK up to the target&apos;s supply (about 2.2 kΩ each, never above 3.3 V)
                and share ground. No series resistor.
              </div>
              {swdRouteProblem && <div className="finding error">{swdRouteProblem}</div>}
              {swdForm}
              <label className="field checkbox"><input type="checkbox" checked={cfg.extra?.jtag_to_swd !== false}
                onChange={(e) => setExtra({ jtag_to_swd: e.target.checked })} /><span>Send JTAG-to-SWD sequence</span></label>
              <div className="hint">Send and capture records the SWDIO pin, so the target&apos;s answers are decoded.</div>
            </>
          )}

          {cfg.protocol === 'bitbang' && (
            <>
              <label className="field">
                <span>Protocol template</span>
                <select value={cfg.extra?.encoding ?? ''} onChange={(e) => {
                  const encoding = e.target.value;
                  const extra = { ...cfg.extra, data_hex: cfg.data_hex } as Record<string, any>;
                  if (encoding) extra.encoding = encoding; else delete extra.encoding;
                  if (encoding === 'swd') extra.requests ??= [{ ap: false, read: true, addr: 0, data: 0 }];
                  set({ extra });
                }}>
                  <option value="">Raw symbols / preset</option>
                  {['uart', 'rs485', 'spi', 'i2c', 'onewire', 'pwm', 'swd', 'manchester', 'differential_manchester', 'nrz', 'ps2', 'midi', 'lin']
                    .map((p) => <option key={p} value={p}>{p.toUpperCase()}</option>)}
                </select>
              </label>
              {cfg.extra?.encoding === 'rs485' && (
                <>
                  <label className="field"><span>DE assert delay (µs)</span>
                    <input type="number" min={0} value={cfg.extra.de_assert_us ?? 0}
                      onChange={(e) => setExtra({ de_assert_us: Number(e.target.value) })} /></label>
                  <label className="field"><span>DE release delay (µs)</span>
                    <input type="number" min={0} value={cfg.extra.de_release_us ?? 0}
                      onChange={(e) => setExtra({ de_release_us: Number(e.target.value) })} /></label>
                  <label className="field"><span>Turnaround delay (µs)</span>
                    <input type="number" min={0} value={cfg.extra.turnaround_us ?? 0}
                      onChange={(e) => setExtra({ turnaround_us: Number(e.target.value) })} /></label>
                  <label className="field"><span>Direction changes</span>
                    <input type="number" min={0} value={cfg.extra.direction_changes ?? 0}
                      onChange={(e) => setExtra({ direction_changes: Number(e.target.value) })} /></label>
                </>
              )}
              {cfg.extra?.encoding === 'spi' && (
                <>
                  <label className="field"><span>SPI mode</span>
                    <select value={`${cfg.extra.cpol ?? 0}${cfg.extra.cpha ?? 0}`} onChange={(e) => setExtra({ cpol: Number(e.target.value[0]), cpha: Number(e.target.value[1]) })}>
                      {[0, 1, 2, 3].map((mode) => <option key={mode} value={`${Math.floor(mode / 2)}${mode % 2}`}>Mode {mode}</option>)}
                    </select></label>
                  <label className="field"><span>Bit order / word size</span>
                    <span className="button-row"><select value={cfg.extra.bit_order ?? 'msb'} onChange={(e) => setExtra({ bit_order: e.target.value })}><option value="msb">MSB first</option><option value="lsb">LSB first</option></select><input type="number" min={4} max={32} value={cfg.extra.word_size ?? 8} onChange={(e) => setExtra({ word_size: Number(e.target.value) })} /></span></label>
                  <label className="field"><span>Inter-word gap (symbols)</span>
                    <input type="number" min={0} value={cfg.extra.gap_symbols ?? 0} onChange={(e) => setExtra({ gap_symbols: Number(e.target.value) })} /></label>
                  <div className="hint">Bit Banger maps MOSI to bit 0 and clock to bit 1; CS/MISO require separate routing.</div>
                </>
              )}
              {cfg.extra?.encoding === 'i2c' && (
                <>
                  <label className="field"><span>7-bit address (hex)</span>
                    <input className="mono" value={(cfg.extra.address ?? 0x50).toString(16)}
                      onChange={(e) => setExtra({ address: parseInt(e.target.value, 16) || 0 })} /></label>
                  <label className="field"><span>Register (hex)</span>
                    <input className="mono" value={(cfg.extra.register ?? 0).toString(16)}
                      onChange={(e) => setExtra({ register: parseInt(e.target.value, 16) || 0 })} /></label>
                  <label className="field"><span>Read length</span>
                    <input type="number" min={0} value={cfg.extra.read_len ?? 0}
                      onChange={(e) => setExtra({ read_len: Number(e.target.value) })} /></label>
                  <label className="field checkbox"><input type="checkbox" checked={cfg.extra.repeated_start !== false}
                    onChange={(e) => setExtra({ repeated_start: e.target.checked })} /><span>Repeated start</span></label>
                  <label className="field checkbox"><input type="checkbox" checked={cfg.extra.ack !== false}
                    onChange={(e) => setExtra({ ack: e.target.checked })} /><span>ACK writes</span></label>
                  <label className="field"><span>Bus recovery clocks</span>
                    <input type="number" min={0} max={16} value={cfg.extra.recovery_clocks ?? 0}
                      onChange={(e) => setExtra({ recovery_clocks: Number(e.target.value) })} /></label>
                  <label className="field"><span>Clock stretch (µs)</span>
                    <input type="number" min={0} value={cfg.extra.clock_stretch_us ?? 0}
                      onChange={(e) => setExtra({ clock_stretch_us: Number(e.target.value) })} /></label>
                </>
              )}
              {cfg.extra?.encoding === 'onewire' && (
                <label className="field"><span>Read slots</span>
                  <input type="number" min={0} max={64} value={cfg.extra.read_slots ?? 0}
                    onChange={(e) => setExtra({ read_slots: Number(e.target.value) })} /></label>
              )}
              {cfg.extra?.encoding === 'swd' && (
                <>
                  <div className="finding warning">
                    Plays the target&apos;s answers too and drives SWDIO push-pull throughout: do not connect it to a real
                    target, both would drive the line. For a target use the SWD protocol.
                  </div>
                  {swdForm}
                  <label className="field"><span>Line reset / idle cycles</span>
                    <span className="button-row"><input type="number" min={SWD_MIN_RESET_CYCLES}
                      value={cfg.extra.line_reset_cycles ?? SWD_RESET_CYCLES}
                      onChange={(e) => setExtra({ line_reset_cycles: Number(e.target.value) })} /><input type="number" min={0} value={cfg.extra.idle_cycles ?? 8}
                      onChange={(e) => setExtra({ idle_cycles: Number(e.target.value) })} /></span></label>
                  <label className="field checkbox"><input type="checkbox" checked={cfg.extra.jtag_to_swd !== false}
                    onChange={(e) => setExtra({ jtag_to_swd: e.target.checked })} /><span>JTAG-to-SWD transition</span></label>
                  <label className="field checkbox"><input type="checkbox" checked={Boolean(cfg.extra.idcode_discovery)}
                    onChange={(e) => setExtra({ idcode_discovery: e.target.checked })} /><span>Prepend IDCODE discovery</span></label>
                  <div className="hint">SWDIO is bit 0 and SWCLK is bit 1. SWCLK is half the symbol rate.</div>
                </>
              )}
              {cfg.extra?.encoding === 'pwm' && (
                <>
                  <label className="field"><span>Frequency (Hz)</span>
                    <input type="number" min={1} value={cfg.extra.frequency_hz ?? 1000}
                      onChange={(e) => setExtra({ frequency_hz: Number(e.target.value) })} /></label>
                  <label className="field"><span>End frequency (Hz)</span>
                    <input type="number" min={1} value={cfg.extra.end_frequency_hz ?? cfg.extra.frequency_hz ?? 1000}
                      onChange={(e) => setExtra({ end_frequency_hz: Number(e.target.value) })} /></label>
                  <label className="field"><span>Duty / end duty (%)</span>
                    <span className="button-row"><input type="number" min={0} max={100} value={cfg.extra.duty_pct ?? 50}
                      onChange={(e) => setExtra({ duty_pct: Number(e.target.value) })} /><input type="number" min={0} max={100} value={cfg.extra.end_duty_pct ?? cfg.extra.duty_pct ?? 50}
                      onChange={(e) => setExtra({ end_duty_pct: Number(e.target.value) })} /></span></label>
                  <label className="field"><span>Sweep steps / cycles</span>
                    <span className="button-row"><input type="number" min={1} value={cfg.extra.sweep_steps ?? 1}
                      onChange={(e) => setExtra({ sweep_steps: Number(e.target.value) })} /><input type="number" min={1} value={cfg.extra.cycles ?? 8}
                      onChange={(e) => setExtra({ cycles: Number(e.target.value) })} /></span></label>
                  <label className="field"><span>Start phase (degrees)</span>
                    <input type="number" min={0} max={360} value={cfg.extra.phase_deg ?? 0}
                      onChange={(e) => setExtra({ phase_deg: Number(e.target.value) })} /></label>
                </>
              )}
              {cfg.extra?.encoding && (
                <label className="field"><span>Fault injection</span>
                  <select value={cfg.extra.fault ?? ''} onChange={(e) => {
                    const fault = e.target.value;
                    if (fault) setExtra({ fault });
                    else { const { fault: _fault, ...extra } = cfg.extra!; set({ extra }); }
                  }}>
                    <option value="">None</option>
                    <option value="wrong_parity">Wrong parity</option>
                    <option value="invalid_stop">Invalid stop bit</option>
                    <option value="malformed_checksum">Malformed checksum</option>
                    <option value="missing_ack">Missing ACK</option>
                    <option value="shortened_pulse">Shortened pulse</option>
                    <option value="illegal_transition">Illegal bus transition</option>
                  </select>
                </label>
              )}
              <label className="field">
                <span>Symbol rate (symbols/s)</span>
                <input type="number" min={1} value={cfg.baud}
                  onChange={(e) => set({ baud: Number(e.target.value) })} />
              </label>
              {swdBitbang && <div className="hint">SWCLK is {cfg.baud / 2} Hz.</div>}
              <label className="field">
                <span>2-bit symbols (0–3, comma separated)</span>
                <input className="mono"
                  value={(cfg.extra?.symbols ?? []).join(',')}
                  onChange={(e) => set({ extra: { ...cfg.extra, symbols: e.target.value.split(',').map((v) => Number(v.trim())).filter((v) => Number.isFinite(v) && v >= 0 && v <= 3) } })} />
              </label>
              <label className="field">
                <span>Preset</span>
                <select value={cfg.extra?.preset ?? ''} onChange={(e) => {
                  const preset = e.target.value;
                  if (preset) set({ extra: { ...cfg.extra, preset, count: cfg.extra?.count ?? 32 } });
                  else { const { preset: _preset, ...extra } = cfg.extra!; set({ extra }); }
                }}>
                  <option value="">Custom symbols</option>
                  {bitbangPresets.map((preset) => <option key={preset} value={preset}>{preset}</option>)}
                </select>
              </label>
              {cfg.extra?.preset && <label className="field">
                <span>Preset symbols</span>
                <input type="number" min={1} max={1024} value={cfg.extra.count ?? 32}
                  onChange={(e) => set({ extra: { ...cfg.extra, count: Number(e.target.value) } })} />
              </label>}
              <div className="hint">Bit 0 drives TX/SDA/MOSI; bit 1 drives SCL/SCLK. The hardware FIFO supports 1024 symbols per burst.</div>
              <button onClick={async () => {
                try { setPreview(await api.generatorPreview({
                  ...cfg, extra: { ...cfg.extra, data_hex: cfg.data_hex },
                })); }
                catch (e: any) { toast('error', e.message); }
              }}>Preview waveform</button>
              <div className="button-row">
                <button onClick={exportBitbangScript}>Export JSON</button>
                <label className="button">
                  Import JSON
                  <input type="file" accept="application/json,.json" hidden
                    onChange={(e) => { void importBitbangScript(e.target.files?.[0]); e.currentTarget.value = ''; }} />
                </label>
              </div>
              {preview && <div className="finding info">
                {preview.count} symbols · {(preview.duration_s * 1e6).toFixed(1)} µs
                {preview.output_frequency_hz
                  ? ` · TX ~${preview.output_frequency_hz >= 1000
                    ? `${(preview.output_frequency_hz / 1000).toFixed(1)} kHz`
                    : `${Math.round(preview.output_frequency_hz)} Hz`}`
                  : ''}
                {preview.actual_symbol_rate
                  ? ` · ${(preview.actual_symbol_rate / 1000).toFixed(1)} kS/s actual`
                  : ''}
                {preview.below_floor && (
                  <div className="hint">Requested rate is below the Bit_Engine 16-bit divider floor (~1.5 kHz) — the FPGA truncates the divider and the pattern runs much faster. Raise the rate.</div>
                )}
                <div className="mono">TX {preview.tx_levels.join('')}<br />CLK {preview.clock_levels.join('')}</div>
              </div>}
            </>
          )}

          {cfg.protocol === 'pattern' && (
            <>
              <label className="field">
                <span>Bit rate (bits/s)</span>
                <input type="number" value={cfg.baud} onChange={(e) => set({ baud: Number(e.target.value) })} />
              </label>
              <label className="field">
                <span>Output pin</span>
                <PinSelect value={cfg.tx_pin} onChange={(pin) => set({ tx_pin: pin! })} />
              </label>
              <div className="hint">
                Bit-banger playback of the data bytes above, MSB-first, one bit per
                {' '}{cfg.baud ? (1e6 / cfg.baud).toFixed(1) : '?'} µs — no protocol framing.
                {status?.device_kind !== 'mock' && ' Mock only; the Bit_Engine has no raw-pattern mode on this firmware.'}
              </div>
            </>
          )}

          {['counter', 'prbs'].includes(cfg.protocol) && (
            <div className="hint">Pattern generator: {cfg.protocol === 'counter'
              ? '16-bit counter across all channels' : 'pseudo-random bits on the output pin'}.
              {status?.device_kind !== 'mock' && ' Mock only.'}</div>
          )}

          <label className="field checkbox">
            <input type="checkbox" checked={cfg.continuous}
              onChange={(e) => set({ continuous: e.target.checked })} />
            <span>Continuous</span>
          </label>

          <label className="field">
            <span>Expected hex for compare</span>
            <input className="mono" value={expected} placeholder="(same as sent)"
              onChange={(e) => setExpected(e.target.value.replace(/[^0-9a-fA-F]/g, ''))} />
          </label>

          <details className="advanced-options">
            <summary>Sweeps and self-test</summary>
            <div className="advanced-options-body">
          <button disabled={busy || !controlMode} onClick={async () => {
            setBusy(true);
            try {
              const next = await api.generatorSelfTest();
              setResult(next);
              next.warnings?.forEach((warning: string) => toast('warning', warning));
            } catch (e: any) {
              toast('error', e.message);
            } finally {
              setBusy(false);
            }
          }}>Run generator self-test</button>
          <div className="button-row">
            <button onClick={runSweep}>Preview sweep</button>
            <button className="primary" disabled={busy || !controlMode || !canLoopbackCapture || repeatBlocked || Boolean(swdProblem)}
              onClick={runCaptureSweep}>Run sweep + capture</button>
            {sweepResult && <span className={`badge ${sweepResult.failed ? 'badge-na' : 'badge-soft'}`}>
              {sweepResult.passed}/{sweepResult.count} variants valid
            </span>}
          </div>
          {sweepResult && <div className="sweep-results">
            {sweepResult.rows.map((row: any, index: number) => <div key={index} className="hint">
              {row.session_id && <button className="slim" onClick={async () => {
                await openSession(row.session_id);
                setPage('capture');
              }}>Open capture</button>}
              {index + 1}. {row.protocol} · {row.status}{row.error ? ` · ${row.error}` : ''}
            </div>)}
          </div>}

            </div>
          </details>
          </div>
          <div className="button-row wrap sticky-actions">
            <button className="primary"
              disabled={busy || !controlMode || !canStandaloneSend || (repeatBlocked && sendLoops) || Boolean(swdProblem)}
              onClick={() => send(false)}>Send pattern</button>
            <button disabled={busy || !controlMode || !canLiveStream || repeatBlocked || Boolean(swdProblem)}
              title="Repeats the pattern continuously; the driver re-arms it every capture chunk, so a rolling/live capture shows it"
              onClick={() => send(false, true)}>Stream continuously</button>
            {/* A capture that does not match is retried, which sends again. */}
            <button className="primary" disabled={busy || !controlMode || !canLoopbackCapture || repeatBlocked || Boolean(swdProblem)}
              onClick={() => send(true)}>
              Send and capture
            </button>
            <button disabled={!controlMode} onClick={() => api.generatorStop().catch(() => {})}>Stop output</button>
          </div>

        </div>

        <div className="card">
          <h3>Result</h3>
          {!result && (
            <div className="hint">
              Send a pattern to see the loopback result.
            </div>
          )}
          {result?.swd && (
            <>
              <SwdResults report={result.swd} passed={result.passed} detail={result.detail} />
              {(result.warnings ?? []).map((warning: string, index: number) => (
                <div key={`${index}-${warning}`} className="finding warning">{warning}</div>
              ))}
            </>
          )}
          {result && 'passed' in result && !result.swd && (
            <div className={`finding ${result.passed ? 'info' : 'error'}`}>
              <strong>{result.passed ? 'PASS' : 'FAIL'}</strong><br />
              sent: <span className="mono">{result.sent_hex}</span><br />
              decoded: <span className="mono">{result.decoded_hex}</span><br />
              {result.detail}
              {(result.warnings ?? []).map((warning: string, index: number) => (
                <div key={`${index}-${warning}`} className="finding warning">{warning}</div>
              ))}
            </div>
          )}
          {result?.session_id && (
            <button onClick={async () => {
              await openSession(result.session_id);
              setPage('capture');
            }}>Open loopback capture</button>
          )}
          <details className="advanced-options">
            <summary>How each protocol is routed</summary>
            <div className="advanced-options-body">
          {routes.length > 0 && (
            <div className="hint" data-testid="generator-route-all">
              {routes.map((route) => (
                <div key={route.protocol}>
                  <strong>{route.name || route.protocol.toUpperCase()}</strong>: {route.detail || route.features.join(', ') || 'basic route'}
                </div>
              ))}
            </div>
          )}
          <div className="finding info">
            Generator output is captured through the same board pins and the same backend driver path as the analyzer.
          </div>
          <ul className="sanity-list">
            <li>UART and RS-485 support loopback capture in one action.</li>
            <li>I2C uses the configured SDA and SCL capture channels.</li>
            <li>SPI loops MOSI/SCLK into capture and supports optional GPIO CS/MISO routes; mock simulates full SCLK/MOSI/MISO/CS on CH4-7.</li>
            <li>SWD uses the existing SWCLK/SWDIO two-output route and records decoded transaction events during Send + capture.</li>
            <li>Raw Bit Banger mode drives TX/SDA/MOSI and SCL/SCLK from a bounded 2-bit symbol list.</li>
          </ul>
            </div>
          </details>
        </div>
      </div>
    </div>
  );
}
