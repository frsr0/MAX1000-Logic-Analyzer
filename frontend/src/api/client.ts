// REST client. Every request carries a stable per-browser client id used by
// the backend's hardware control lock.
import type {
  BackendStatus, CaptureSettings, ChannelInfo, DecoderDescription, DecoderSuggestion,
  DecoderEvent, DecoderInstance, DeviceCapabilities, DeviceDescriptor,
  CheckResult, CheckSpec, TimingSuspects, DeviceMetadata, GeneratorConfig, GeneratorRouteCapability, LogEntry, Marker, MeasurementInstance,
  MeasurementType, MilConfig, MilPresetSummary, MilRuntimeStatus,
  MilTransactionResponse, I2cClearResult, I2cRoute, I2cScanResult, I2cTarget, I2cTransferResult, Gp8600PatternRequest, Gp8600PatternStatus, Gp8600Request, Gp8600Result, Gp8600ScopeRequest, Gp8600Trace, MilAccelerometerConfig, MilAccelerometerStatus, Mcp4725TestResult, Mcp4725WaveformConfig, Mcp4725WaveformResult, Rs485BridgeConfig, Rs485BridgeStatus, Rs485Config, Rs485MonitorConfig, Rs485MonitorLog, Rs485MonitorStatus, Rs485Result, Rs485Trace, Session, SessionSummary, VirtualBridgeStatus,
  VirtualComPairCreateResponse, Max6675Config, Max6675Data, Max6675Note, Max6675NotesResponse, Max6675ReadResult, Max6675Status,
  ModbusBuild, ModbusPath, ModbusRequest, ModbusTransaction, Rs485Format,
  SpiTransferRequest, SpiTransferResult,
  ReplayRequest, ReplayPlayRequest, ReplayReport, ReplayPlayResult,
  SweepRequest, SweepStatus, LinkHealth,
  AccelFifo, AccelRegisterReply, AccelRegisterSnapshot, Mcp4725Eeprom, Mcp4725PowerDown, Mcp4725Route,
} from './types';
import { parseWaveformPayload, WaveformPayload } from './binary';
import { backendUrl } from './endpoint';
import { reportControlLost, reportUnpaired } from './pairing';
import type { CarryOver } from '../state/carryOver';

/** Request-body fields naming the sessions a new capture copies from. */
function carryBody(carry: CarryOver) {
  return {
    ...(carry.decodersFrom ? { copy_decoders_from: carry.decodersFrom } : {}),
    ...(carry.channelsFrom ? { copy_channels_from: carry.channelsFrom } : {}),
  };
}

export interface EyeDiagram {
  channel: string; baud: number; unit_samples: number; traces: number; grid: number[][];
  kind?: 'digital' | 'analog';
  units?: string;
  subtract?: string | null;
  v_min?: number; v_max?: number; threshold?: number;
  eye_height_v?: number | null; eye_width_ui?: number | null;
  ui_width?: number; bins_x?: number; bins_y?: number; max_traces?: number;
  hysteresis_pct?: number; edge?: EyeEdge; holdoff_ui?: number;
}
export type EyeEdge = 'both' | 'rising' | 'falling';
export interface EyeOptions {
  subtract?: string; threshold?: number;
  uiWidth?: number; binsX?: number; binsY?: number; maxTraces?: number;
  hysteresisPct?: number; edge?: EyeEdge; holdoffUi?: number;
}

export type TriggerEdge = 'rising' | 'falling';
/** Times are seconds; a left-out value is chosen by the backend. */
export interface PersistenceQuery {
  channel: string; trigger: string; edge: TriggerEdge;
  before?: number; after?: number; level?: number; hysteresis?: number;
  vMin?: number; vMax?: number; since?: number; armed?: boolean;
}
export interface Persistence {
  channel: string; trigger: string; edge: TriggerEdge; kind: 'analog' | 'digital';
  units: string; trigger_units: string;
  before_s: number; after_s: number; period_s: number | null;
  bins_x: number; bins_y: number; v_min: number; v_max: number;
  level: number | null; hysteresis: number;
  triggers: number; passes: number; skipped: number; grid: number[][];
  clipped_low: number; clipped_high: number; data_min: number | null; data_max: number | null;
  too_short: boolean; data_s: number;
  next: number | null; armed: boolean; gap: boolean; restarted: boolean; tracked: boolean;
  stream_gaps: number | null;
}

/** The list filters the backend applies; a left-out one does not filter. */
export interface SessionFilters { hide_mock?: boolean; hide_tests?: boolean; mode?: string; source?: 'hardware' | 'mock' }
export interface SessionCounts { all: number; mock: number; tests: number; modes: Record<string, number> }
export interface SessionListing {
  sessions: SessionSummary[]; total: number; offset: number; limit: number;
  /** Over the search alone, so the page can say what the filters hide. */
  counts?: SessionCounts;
}

function filterQuery(filters: SessionFilters): string {
  return Object.entries(filters).filter(([, v]) => v !== undefined && v !== false && v !== '')
    .map(([k, v]) => `&${k}=${encodeURIComponent(String(v))}`).join('');
}

export function clientId(): string {
  let id = localStorage.getItem('msa_client_id');
  if (!id) {
    id = `web_${Math.random().toString(36).slice(2, 12)}`;
    localStorage.setItem('msa_client_id', id);
  }
  return id;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

/** FastAPI's 422 detail is a list of problems, not a sentence. */
function detailText(detail: unknown): string {
  if (!Array.isArray(detail)) return detail as string;
  return detail.map((item: { loc?: unknown[]; msg?: string }) => {
    const message = String(item.msg).replace(/^Value error, /, '');
    // The last part of "loc" names the field; a whole-request rule has only "body".
    const field = item.loc?.[item.loc.length - 1];
    return field === undefined || field === 'body' ? message : `${field}: ${message}`;
  }).join('; ');
}

async function req<T>(method: string, path: string, body?: unknown,
                      cache?: RequestCache, signal?: AbortSignal): Promise<T> {
  const res = await fetch(backendUrl(path), {
    method,
    headers: {
      'Content-Type': 'application/json',
      'X-Client-Id': clientId(),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
    ...(cache ? { cache } : {}),
    ...(signal ? { signal } : {}),
  });
  if (!res.ok) {
    if (res.status === 401) reportUnpaired();
    let detail = res.statusText;
    try {
      const j = await res.json();
      detail = j.detail ?? JSON.stringify(j);
    } catch { /* keep statusText */ }
    let message = detailText(detail);
    // Another screen holds the control lock: say so plainly and show the button.
    if (res.status === 409 && String(message).includes('controlled by another client')) {
      reportControlLost();
      message = 'Another device is in control. Press “Control from here” to take over.';
    }
    throw new ApiError(res.status, message);
  }
  const ct = res.headers.get('content-type') ?? '';
  if (ct.includes('application/json')) return res.json() as Promise<T>;
  return res.text() as unknown as Promise<T>;
}

const get = <T,>(p: string) => req<T>('GET', p);
const getNoStore = <T,>(p: string) => req<T>('GET', p, undefined, 'no-store');
const post = <T,>(p: string, b?: unknown) => req<T>('POST', p, b);
const put = <T,>(p: string, b?: unknown) => req<T>('PUT', p, b);
const patch = <T,>(p: string, b?: unknown) => req<T>('PATCH', p, b);
const del = <T,>(p: string) => req<T>('DELETE', p);

export const api = {
  // status / control
  status: () => get<BackendStatus>('/api/status'),
  acquireControl: (name: string, force = false) =>
    post<{ acquired: boolean }>('/api/control/acquire', { name, force }),
  releaseControl: () => post('/api/control/release'),

  // devices
  devices: () => get<{ devices: DeviceDescriptor[] }>('/api/devices'),
  connect: (device_id: string) =>
    post<{ connected: boolean; metadata: DeviceMetadata }>('/api/connect', { device_id }),
  disconnect: () => post('/api/disconnect'),
  deviceMetadata: () => get<DeviceMetadata>('/api/device/metadata'),
  capabilities: () => get<DeviceCapabilities>('/api/device/capabilities'),
  deviceHealth: () => get<LinkHealth>('/api/device/health'),
  deviceDebug: () => get<Record<string, any>>('/api/device/debug'),
  selfTest: () => post<{ passed: boolean; checks: any[]; message: string }>('/api/device/self-test'),

  // capture
  startCapture: (settings: CaptureSettings, name = '', carry: CarryOver = {}) =>
    post('/api/capture/start', { settings, name, ...carryBody(carry) }),
  stopCapture: () => post('/api/capture/stop'),
  captureState: () => get<{ state: string; progress: any; last_session_id: string | null; last_error: string | null }>('/api/capture/state'),
  validateSettings: (settings: CaptureSettings) =>
    post<{ findings: { level: string; message: string }[] }>('/api/capture/settings/validate', settings),
  mockScenarios: () => get<{ scenarios: { id: string; name: string }[] }>('/api/capture/scenarios'),

  // sessions
  sessions: (search = '', offset = 0, limit = 100, filters: SessionFilters = {}) => get<SessionListing>(
    `/api/sessions?search=${encodeURIComponent(search)}&offset=${offset}&limit=${limit}${filterQuery(filters)}`),
  session: (id: string) => get<Session>(`/api/sessions/${id}`),
  patchSession: (id: string, body: Partial<{ name: string; notes: string; notes_base: string; tags: string[]; channels: Partial<ChannelInfo>[] }>) =>
    patch<Session>(`/api/sessions/${id}`, body),
  deleteSession: (id: string) => del(`/api/sessions/${id}`),
  deleteMatchingSessions: (search: string, expected: number, filters: SessionFilters = {}) =>
    post<{ deleted: number }>('/api/sessions/delete-matching', { search, expected, ...filters }),
  duplicateSession: (id: string) => post<SessionSummary>(`/api/sessions/${id}/duplicate`),
  compareSessions: (a: string, b: string, alignmentOffset?: number) =>
    post<any>(`/api/sessions/${a}/compare/${b}${alignmentOffset != null ? `?alignment_offset=${alignmentOffset}` : ''}`),
  triggerSearch: (id: string, trigger: any, decoder_instance?: string, auto_scope = false) =>
    post<any>(`/api/sessions/${id}/trigger-search`, { trigger, decoder_instance, auto_scope }),
  submitCaptureJob: (settings: CaptureSettings, name = '', carry: CarryOver = {}) =>
    post<any>('/api/capture/jobs', { settings, name, ...carryBody(carry) }),
  captureJob: (jobId: string) => get<any>(`/api/capture/jobs/${jobId}`),
  sessionDashboard: (id: string, bins = 32) => get<any>(`/api/sessions/${id}/dashboard?bins=${bins}`),
  importSession: (json_text: string) => post<SessionSummary>('/api/sessions', { json_text }),
  importWaveform: (source_text: string, source_format: 'csv' | 'vcd', sample_rate = 1_000_000) =>
    post<SessionSummary>('/api/sessions', { source_text, source_format, sample_rate }),

  // waveform
  waveformMeta: (id: string) => get<any>(`/api/sessions/${id}/metadata`),
  waveformWindow: async (id: string, start: number, end: number,
                         resolution: number, channels?: string[],
                         signal?: AbortSignal): Promise<WaveformPayload> => {
    const ch = channels?.length ? `&channels=${channels.join(',')}` : '';
    const res = await fetch(backendUrl(
      `/api/sessions/${id}/waveform?start=${Math.floor(start)}&end=${Math.ceil(end)}&resolution=${resolution}${ch}`),
      { signal, headers: { 'X-Client-Id': clientId() } });
    if (!res.ok) throw new ApiError(res.status, await res.text());
    return parseWaveformPayload(await res.arrayBuffer());
  },
  overview: async (id: string, bins = 1024): Promise<WaveformPayload> => {
    const res = await fetch(backendUrl(`/api/sessions/${id}/overview?bins=${bins}`));
    if (!res.ok) throw new ApiError(res.status, await res.text());
    return parseWaveformPayload(await res.arrayBuffer());
  },
  edges: (id: string, channel: string, kind: string, start = 0, end = -1, limit = 5000,
          last = false) =>
    get<{ edges: number[]; times: number[]; count: number; truncated: boolean }>(
      `/api/sessions/${id}/edges?channel=${channel}&kind=${kind}&start=${start}&end=${end}&limit=${limit}${last ? '&last=true' : ''}`),
  valueAt: (id: string, sample: number, channels: string[]) =>
    get<{ sample: number; time_s: number; values: Record<string, number | null>; buses: Record<string, any> }>(
      `/api/sessions/${id}/value-at?sample=${sample}&channels=${channels.join(',')}`),
  rawWindow: (id: string, start: number, end: number) =>
    get<any>(`/api/sessions/${id}/raw?start=${start}&end=${end}`),
  sanity: (id: string) => get<{ findings: any[] }>(`/api/sessions/${id}/sanity`),
  addBus: (id: string, name: string, members: string[], display_base = 'hex') =>
    post<ChannelInfo>(`/api/sessions/${id}/buses`, { name, members, display_base }),
  addDerivedChannel: (id: string, source: string, derive: Record<string, unknown>, name?: string) =>
    post<ChannelInfo>(`/api/sessions/${id}/derived-channels`, { source, derive, name }),
  spectrum: (id: string, channel: string, start = 0, end = -1) =>
    get<{ freqs: number[]; magnitude: number[]; peaks?: { frequency_hz: number; magnitude: number }[] }>(
      `/api/sessions/${id}/spectrum?channel=${channel}&start=${start}&end=${end}`),
  spectrogram: (id: string, channel: string, start = 0, end = -1) =>
    get<{ freqs: number[]; times: number[]; magnitude: number[][] }>(
      `/api/sessions/${id}/spectrogram?channel=${channel}&start=${start}&end=${end}`),
  correlation: (id: string, a: string, b: string, start = 0, end = -1) =>
    get<{ delay_s: number | null; lag_samples?: number; correlation?: number }>(
      `/api/sessions/${id}/correlation?channel_a=${encodeURIComponent(a)}&channel_b=${encodeURIComponent(b)}&start=${start}&end=${end}`),
  envelope: (id: string, channel: string, bins = 512) =>
    get<{ channel: string; min: number[]; max: number[]; units?: string }>(
      `/api/sessions/${id}/envelope?channel=${encodeURIComponent(channel)}&bins=${bins}`),
  thresholdSweep: (id: string, channel: string, levels = 16) =>
    get<{ channel: string; units?: string; levels: { level: number; rising_edges: number; frequency_hz: number }[] }>(
      `/api/sessions/${id}/threshold-sweep?channel=${encodeURIComponent(channel)}&levels=${levels}`),
  eventCorrelation: (id: string, analog: string, digital: string, threshold?: number, edge = 'rising') => {
    const q = new URLSearchParams({ analog_channel: analog, digital_channel: digital, edge });
    if (threshold !== undefined) q.set('threshold', String(threshold));
    return get<any>(`/api/sessions/${id}/event-correlation?${q.toString()}`);
  },
  eyeDiagram: (id: string, channel: string, baud: number, opts: EyeOptions = {}) => {
    let url = `/api/sessions/${id}/eye?channel=${encodeURIComponent(channel)}&baud=${encodeURIComponent(baud)}`;
    if (opts.subtract) url += `&subtract=${encodeURIComponent(opts.subtract)}`;
    if (opts.threshold !== undefined) url += `&threshold=${encodeURIComponent(opts.threshold)}`;
    const extra: [string, number | string | undefined][] = [
      ['ui_width', opts.uiWidth], ['bins_x', opts.binsX], ['bins_y', opts.binsY],
      ['max_traces', opts.maxTraces], ['hysteresis_pct', opts.hysteresisPct],
      ['edge', opts.edge], ['holdoff_ui', opts.holdoffUi]];
    for (const [key, value] of extra) if (value !== undefined) url += `&${key}=${encodeURIComponent(value)}`;
    return get<EyeDiagram>(url);
  },
  persistence: (id: string, query: PersistenceQuery, signal?: AbortSignal) => {
    const { vMin, vMax, ...rest } = query;
    const q = new URLSearchParams();
    for (const [key, value] of Object.entries({ ...rest, v_min: vMin, v_max: vMax })) {
      if (value !== undefined) q.set(key, String(value));
    }
    return req<Persistence>('GET', `/api/sessions/${id}/persistence?${q.toString()}`, undefined, undefined, signal);
  },
  timingSuspects: (id: string, channel: string, limit?: number, signal?: AbortSignal) =>
    req<TimingSuspects>('GET',
      `/api/sessions/${id}/timing-suspects?channel=${encodeURIComponent(channel)}${limit ? `&limit=${limit}` : ''}`,
      undefined, undefined, signal),
  validateSession: (id: string, body: { spec: CheckSpec; decoder_instance?: string; junit?: boolean }) =>
    post<CheckResult>(`/api/sessions/${id}/validate`, body),

  // decoders
  decoderTypes: () => get<{ decoders: DecoderDescription[] }>('/api/decoders'),
  decoderSuggestions: (id: string) =>
    get<{ suggestions: DecoderSuggestion[] }>(`/api/sessions/${id}/decoder-suggestions`),
  addDecoder: (id: string, body: { decoder_id: string; name?: string; channels: Record<string, string>; settings?: Record<string, unknown>; region?: number[] }) =>
    post<DecoderInstance>(`/api/sessions/${id}/decoders`, body),
  patchDecoder: (id: string, decId: string, body: Record<string, unknown>) =>
    patch<DecoderInstance>(`/api/sessions/${id}/decoders/${decId}`, body),
  deleteDecoder: (id: string, decId: string) => del(`/api/sessions/${id}/decoders/${decId}`),
  runDecoder: (id: string, decId: string, region?: number[]) =>
    post(`/api/sessions/${id}/decoders/${decId}/run`, { region: region ?? null }),
  cancelDecoder: (id: string, decId: string) =>
    post(`/api/sessions/${id}/decoders/${decId}/cancel`),
  decoderAnnotations: (id: string, decId: string, start: number, end: number, limit = 3000) =>
    get<{ events: DecoderEvent[]; truncated: boolean }>(
      `/api/sessions/${id}/decoders/${decId}/annotations?start=${Math.floor(start)}&end=${Math.ceil(end)}&limit=${limit}`),
  decoderTable: (id: string, decId: string, offset: number, limit: number, search = '', severity = '') =>
    get<{ total: number; events: DecoderEvent[] }>(
      `/api/sessions/${id}/decoders/${decId}/table?offset=${offset}&limit=${limit}&search=${encodeURIComponent(search)}&severity=${severity}`),

  // measurements
  measurementTypes: () => get<{ types: MeasurementType[] }>('/api/measurements/types'),
  addMeasurement: (id: string, body: { type: string; channels: string[]; scope?: string; region?: number[]; settings?: Record<string, unknown> }) =>
    post<MeasurementInstance>(`/api/sessions/${id}/measurements`, body),
  deleteMeasurement: (id: string, mid: string) => del(`/api/sessions/${id}/measurements/${mid}`),
  measurementResults: (id: string, cursorA?: number, cursorB?: number) => {
    const q = cursorA !== undefined && cursorB !== undefined
      ? `?cursor_a=${Math.floor(cursorA)}&cursor_b=${Math.floor(cursorB)}` : '';
    return get<{ measurements: MeasurementInstance[] }>(`/api/sessions/${id}/measurements/results${q}`);
  },

  // markers
  markers: (id: string) => get<{ markers: Marker[] }>(`/api/sessions/${id}/markers`),
  addMarker: (id: string, body: Partial<Marker> & { sample: number }) =>
    post<Marker>(`/api/sessions/${id}/markers`, body),
  patchMarker: (id: string, mid: string, body: Partial<Marker>) =>
    patch<Marker>(`/api/sessions/${id}/markers/${mid}`, body),
  deleteMarker: (id: string, mid: string) => del(`/api/sessions/${id}/markers/${mid}`),

  // waveform replay
  replayPreview: (body: ReplayRequest) => post<ReplayReport>('/api/generator/replay/preview', body),
  replayPlay: (body: ReplayPlayRequest) => post<ReplayPlayResult>('/api/generator/replay/play', body),

  // generator
  generatorCapabilities: () => get<{ protocols: string[]; routes: GeneratorRouteCapability[]; status: any }>('/api/generator/capabilities'),
  generatorConfigure: (cfg: GeneratorConfig) => post('/api/generator/configure', cfg),
  generatorStart: () => post('/api/generator/start'),
  generatorStop: () => post('/api/generator/stop'),
  generatorStatus: () => get<any>('/api/generator/status'),
  generatorPreview: (cfg: GeneratorConfig) => post<any>('/api/generator/preview', cfg),
  generatorSweepPreview: (body: { base: GeneratorConfig; axes: Record<string, unknown[]>; limit?: number }) =>
    post<any>('/api/generator/sweep-preview', body),
  generatorSweepCapture: (body: { base: GeneratorConfig; axes: Record<string, unknown[]>; limit?: number; capture_rate?: number; capture_samples?: number; expected_hex?: string; stop_on_failure?: boolean }) =>
    post<any>('/api/generator/sweep-capture', body),
  sweepStart: (body: SweepRequest) => post<SweepStatus>('/api/generator/sweep', body),
  sweepStatus: () => get<SweepStatus>('/api/generator/sweep'),
  sweepStop: () => post<SweepStatus>('/api/generator/sweep/stop'),
  bitbangPresets: () => get<{ presets: string[] }>('/api/generator/bitbang/presets'),
  generatorSend: (body: { config: GeneratorConfig; capture: boolean; live?: boolean; capture_rate?: number; capture_samples?: number; expected_hex?: string }) =>
    post<any>('/api/generator/send', body),
  generatorSelfTest: () => post<any>('/api/generator/self-test'),

  // app-only virtual COM / SWD bridge
  virtualSerialStatus: () => get<VirtualBridgeStatus>('/api/serial/virtual'),
  createVirtualComPair: (port_a: string, port_b: string) =>
    post<VirtualComPairCreateResponse>('/api/serial/virtual/com-pair', { port_a, port_b }),
  startVirtualBridge: (body: { transport: 'tcp' | 'com'; app_port?: string; baud?: number }) =>
    post<VirtualBridgeStatus>('/api/serial/virtual/start', body),
  stopVirtualBridge: () => post<VirtualBridgeStatus>('/api/serial/virtual/stop'),

  // machine-in-loop emulator
  milPresets: () => get<{ presets: MilPresetSummary[] }>('/api/mil/presets'),
  milStatus: () => get<MilRuntimeStatus>('/api/mil/status'),
  milLoad: (body: { preset_id?: string; path?: string; config?: MilConfig }) =>
    post<MilRuntimeStatus>('/api/mil/load', body),
  milStart: () => post<MilRuntimeStatus>('/api/mil/start'),
  milStop: () => post<MilRuntimeStatus>('/api/mil/stop'),
  milTransaction: (body: { request_hex: string; protocol?: string; capture_evidence?: boolean }) =>
    post<MilTransactionResponse>('/api/mil/transaction', body),
  milMcp4725Test: (body: { address: number; sda_pin: number; scl_pin: number; adc_channel: 1 | 2 | 3 | 4; codes: number[]; tolerance_v: number }) =>
    post<Mcp4725TestResult>('/api/mil/mcp4725/test', body),
  milMcp4725Waveform: (body: Mcp4725WaveformConfig) =>
    post<Mcp4725WaveformResult>('/api/mil/mcp4725/waveform', body),
  milGp8600Run: (body: Gp8600Request) => post<Gp8600Result>('/api/mil/gp8600/run', body),
  milI2cScan: (body: I2cRoute & { allow_reserved?: boolean }) =>
    post<I2cScanResult>('/api/mil/i2c/scan', body),
  milI2cRead: (body: I2cTarget & { length: number }) =>
    post<I2cTransferResult>('/api/mil/i2c/read', body),
  milI2cWrite: (body: I2cTarget & { data_hex: string }) =>
    post<I2cTransferResult>('/api/mil/i2c/write', body),
  milI2cClear: (body: I2cRoute) => post<I2cClearResult>('/api/mil/i2c/clear', body),
  milSpiTransfer: (body: SpiTransferRequest) =>
    post<SpiTransferResult>('/api/mil/spi/transfer', body),
  uiClaim: (id: string) => post<{ yours: boolean }>(`/api/ui/claim/${id}`),
  uiReply: (id: string, body: { result?: unknown; error?: string }) => post<{ ok: boolean }>(`/api/ui/reply/${id}`, body),
  milGp8600Scope: (body: Gp8600ScopeRequest) => post<Gp8600Trace>('/api/mil/gp8600/scope', body),
  milGp8600Status: () => get<Gp8600PatternStatus>('/api/mil/gp8600/status'),
  milGp8600PatternStart: (body: Gp8600PatternRequest) => post<Gp8600PatternStatus>('/api/mil/gp8600/pattern', body),
  milGp8600PatternStop: () => post<Gp8600PatternStatus>('/api/mil/gp8600/pattern/stop'),
  milRs485Run: (body: Rs485Config) => post<Rs485Result>('/api/mil/rs485/run', body),
  milRs485Decode: (capture_id: string, config: Rs485Config) => post<Rs485Result>('/api/mil/rs485/decode', { capture_id, config }),
  milModbusBuild: (body: { request: ModbusRequest; path: ModbusPath; format: Rs485Format }) =>
    post<ModbusBuild>('/api/mil/modbus/build', body),
  milModbusTransact: (body: { request: ModbusRequest; config: Rs485Config }) =>
    post<ModbusTransaction>('/api/mil/modbus/transact', body),
  milRs485Last: () => get<Rs485Result>('/api/mil/rs485/last'),
  milRs485Trace: () => get<Rs485Trace>('/api/mil/rs485/trace'),
  milRs485Bridge: () => get<Rs485BridgeStatus>('/api/mil/rs485/bridge'),
  milRs485BridgeStart: (body: Rs485BridgeConfig) => post<Rs485BridgeStatus>('/api/mil/rs485/bridge/start', body),
  milRs485BridgeStop: () => post<Rs485BridgeStatus>('/api/mil/rs485/bridge/stop'),
  milRs485MonitorLog: (since: number, limit = 500) =>
    get<Rs485MonitorLog>(`/api/mil/rs485/monitor?since=${since}&limit=${limit}`),
  milRs485MonitorStart: (body: Rs485MonitorConfig) => post<Rs485MonitorStatus>('/api/mil/rs485/monitor/start', body),
  milRs485MonitorSend: (data_hex: string) => post<Rs485MonitorStatus>('/api/mil/rs485/monitor/send', { data_hex }),
  milRs485MonitorStop: () => post<Rs485MonitorStatus>('/api/mil/rs485/monitor/stop'),
  milRs485MonitorClear: () => post<Rs485MonitorStatus>('/api/mil/rs485/monitor/clear'),
  // This endpoint contains a live sample timestamp. Explicitly bypass the
  // browser/proxy HTTP cache so a cached response cannot make the card show
  // seconds-old data while the transport is healthy.
  milAccelRegisters: (includeSideEffects = false) => getNoStore<AccelRegisterSnapshot>(
    `/api/mil/accelerometer/registers?include_side_effects=${includeSideEffects}`),
  milAccelRegister: (address: number) =>
    getNoStore<AccelRegisterReply>(`/api/mil/accelerometer/registers/${address}`),
  milAccelRegisterWrite: (address: number, value: number, allowWrites: boolean) =>
    post<AccelRegisterReply>(`/api/mil/accelerometer/registers/${address}`,
      { value, allow_writes: allowWrites }),
  milAccelRestore: (allowWrites: boolean) =>
    post<{ restored: number }>('/api/mil/accelerometer/registers/restore', { allow_writes: allowWrites }),
  milAccelFifoRead: () => post<AccelFifo>('/api/mil/accelerometer/fifo/read'),
  milMcp4725EepromRead: (route: Mcp4725Route) =>
    post<Mcp4725Eeprom>('/api/mil/mcp4725/eeprom/read', route),
  milMcp4725EepromWrite: (body: Mcp4725Route & { code: number; power_down: Mcp4725PowerDown; confirm: boolean }) =>
    post<Mcp4725Eeprom>('/api/mil/mcp4725/eeprom', body),
  milAccelerometerStatus: () => getNoStore<MilAccelerometerStatus>('/api/mil/accelerometer/status'),
  milAccelerometerConfig: () => get<MilAccelerometerConfig>('/api/mil/accelerometer/config'),
  milAccelerometerUpdateConfig: (config: MilAccelerometerConfig) =>
    put<MilAccelerometerConfig>('/api/mil/accelerometer/config', config),
  milAccelerometerStart: () => post<MilAccelerometerStatus>('/api/mil/accelerometer/start'),
  milAccelerometerStop: () => post<MilAccelerometerStatus>('/api/mil/accelerometer/stop'),
  milAccelerometerReconnect: () => post<MilAccelerometerStatus>('/api/mil/accelerometer/reconnect'),
  milMax6675Status: () => get<Max6675Status>('/api/mil/max6675/status'),
  milMax6675Config: (body: Max6675Config) => put<Max6675Status>('/api/mil/max6675/config', body),
  milMax6675Read: () => post<Max6675ReadResult>('/api/mil/max6675/read'),
  milMax6675Start: () => post<Max6675Status>('/api/mil/max6675/start'),
  milMax6675Stop: () => post<Max6675Status>('/api/mil/max6675/stop'),
  milMax6675Clear: () => post<Max6675Status>('/api/mil/max6675/clear'),
  milMax6675Data: (since: number, limit = 5000) =>
    get<Max6675Data>(`/api/mil/max6675/data?since=${since}&limit=${limit}`),
  milMax6675Notes: () => get<Max6675NotesResponse>('/api/mil/max6675/notes'),
  milMax6675AddNote: (text: string) => post<Max6675Note>('/api/mil/max6675/notes', { text }),

  // diagnostics
  logs: (limit = 500) => get<{ logs: LogEntry[] }>(`/api/logs?limit=${limit}`),
  diagnostics: () => get<any>('/api/diagnostics'),
  mockCapture: (scenario: string, sample_rate = 1_000_000, num_samples = 50_000, analog = false) =>
    post('/api/diagnostics/mock-capture', { scenario, sample_rate, num_samples, analog }),
};

export function max6675ExportUrl(): string {
  return backendUrl('/api/mil/max6675/export.csv');
}

// Exports trigger a browser download via a hidden form post.
export async function downloadExport(sessionId: string, format: string, body: unknown = {}) {
  const res = await fetch(backendUrl(`/api/sessions/${sessionId}/export/${format}`), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Client-Id': clientId() },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new ApiError(res.status, (await res.json()).detail ?? res.statusText);
  const blob = await res.blob();
  const cd = res.headers.get('content-disposition') ?? '';
  const m = cd.match(/filename="([^"]+)"/);
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = m?.[1] ?? `${sessionId}.${format}`;
  a.click();
  URL.revokeObjectURL(a.href);
}

export async function downloadDebugBundle() {
  const res = await fetch(backendUrl('/api/diagnostics/debug-bundle'), {
    method: 'POST', headers: { 'X-Client-Id': clientId() },
  });
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  const blob = await res.blob();
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'debug_bundle.zip';
  a.click();
  URL.revokeObjectURL(a.href);
}
