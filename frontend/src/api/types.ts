// API types mirroring the backend pydantic models.

export interface DeviceMetadata {
  driver: string;
  device_name: string;
  connection: string;
  port: string;
  firmware_version: string;
  protocol_version: string;
  sys_clk_hz: number;
  sample_clk_hz: number;
  mock: boolean;
  extra: Record<string, unknown>;
}

export interface DeviceDescriptor {
  id: string;
  name: string;
  driver: string;
  connection: string;
  available: boolean;
  mock: boolean;
  detail: string;
}

export interface TriggerCapability {
  type: string;
  execution: 'hardware' | 'post_capture' | 'unavailable';
  description: string;
}

export interface GeneratorRouteCapability {
  protocol: string;
  name: string;
  available: boolean;
  physical: boolean;
  outputs: Record<string, string>;
  features: string[];
  detail: string;
}

export interface DeviceCapabilities {
  digital_channels: number;
  analog_channels: number;
  max_sample_rate: number;
  min_sample_rate: number;
  max_samples: number;
  bram_samples: number;
  sample_clk_hz: number;
  image_generation?: number | null;
  image_features?: Record<string, boolean> | null;
  read_compensation_active?: boolean | null;
  supports_pre_trigger: boolean;
  supports_rolling: boolean;
  supports_continuous: boolean;
  supports_analog: boolean;
  analog_rate_note: string;
  generator_protocols: string[];
  generator_routes?: GeneratorRouteCapability[];
  triggers: TriggerCapability[];
  trigger_matrix: TriggerCapability[];
  notes: string[];
  digital_pin_map: PinMapInfo[];
  analog_pin_map: PinMapInfo[];
  /** Pool pin of each capture channel on the connected image. */
  capture_channel_pins?: number[];
  pin_map_fixed?: boolean;
}

export type HealthStatus = 'ok' | 'warning' | 'bad' | 'info';

export interface HealthItem {
  id: string;
  label: string;
  /** null: the image or driver does not give it. */
  value: number | string | boolean | null;
  unit: string;
  meaning: string;
  status: HealthStatus;
  reason: string;
}

export interface LinkHealth {
  connected: boolean;
  source: 'live' | 'cached' | 'none';
  age_s: number | null;
  note: string;
  overall: { status: HealthStatus; text: string };
  groups: { id: string; label: string; items: HealthItem[] }[];
}

export interface PinMapInfo {
  pin_index?: number;
  board_label: string;
  fpga_pin?: string;
  header?: string;
  adc_channel?: number;
  available?: boolean;
  current_rtl_stream?: boolean;
  note?: string;
}

export interface TriggerConfig {
  type: string;
  channels: number[];
  channel_refs?: string[];
  pattern?: string | null;
  value?: number | null;
  width_s?: number | null;
  baud?: number | null;
  clock_source?: 'internal_baud' | 'external_edge';
  clock_edge?: 'rising' | 'falling';
  start_mode?: 'edge_on_channel' | 'none';
  start_channel?: number;
  start_polarity?: number;
  clock_channel?: number;
  frame_width?: number;
  match_mask?: number | null;
  bit_order?: 'msb_first' | 'lsb_first';
  occurrence?: number;
  window_s?: number | null;
  sequence_steps?: { type: string; value?: number | null; [key: string]: unknown }[];
  min_duration_s?: number | null;
  max_duration_s?: number | null;
  consecutive?: number;
  holdoff_s?: number | null;
  rearm?: boolean;
  pre_trigger_samples: number;
  position_pct: number;
  execution: string;
}

export interface CaptureSettings {
  sample_rate: number;
  num_samples: number;
  mode: 'single' | 'continuous' | 'rolling' | 'digital_narrow' | 'triggered' | 'analog' | 'mixed'
    | 'digital_narrow_single'
    | 'analog_fast' | 'analog_all' | 'analog_continuous'
    | 'analog_all_continuous' | 'mixed_continuous'
    | 'analog_pair' | 'analog_pair_continuous';
  analog_enabled: boolean;
  // Two-channel analog inputs by analog channel number (1..4 = AIN3, AIN1,
  // AIN4, AIN6); the backend defaults to [1, 2].
  analog_pair?: number[];
  // The input of the one-channel analog modes, numbered the same way; the
  // backend defaults to 1.
  analog_channel?: number;
  enabled_digital: number[];
  trigger: TriggerConfig;
  auto_rearm: boolean;
  repeat_count: number;
  auto_save: boolean;
  readback_compression: 'raw' | 'delta_rle' | 'delta' | 'rle';
  // 16-channel Live above 1.5 MHz (up to 5 MHz) over compressed readback;
  // gaps are flagged when the signals are too busy to compress.
  fast_live: boolean;
  mock_scenario?: string | null;
  packed_mode: boolean;
}

export interface ChannelInfo {
  id: string;
  name: string;
  type: 'digital' | 'analog' | 'derived' | 'decoder' | 'bus';
  enabled: boolean;
  color?: string | null;
  units: string;
  volts_per_div: number;
  offset: number;
  probe_attenuation: number;
  cal_gain: number;
  cal_offset: number;
  threshold: number;
  coupling: string;
  members: string[];
  display_base: 'bin' | 'hex' | 'dec' | 'ascii';
  display_height_scale?: number;
  source?: string | null;
  derive?: Record<string, unknown> | null;
  board_label?: string | null;
  fpga_pin?: string | null;
  header?: string | null;
  pin_index?: number | null;
  adc_channel?: number | null;
  physical_available?: boolean | null;
}

export interface DecoderInstance {
  id: string;
  decoder_id: string;
  name: string;
  enabled: boolean;
  channels: Record<string, string>;
  settings: Record<string, unknown>;
  region?: number[] | null;
  status: 'idle' | 'running' | 'done' | 'error' | 'cancelled';
  error?: string | null;
  event_count: number;
  warning_count: number;
  quality_score?: number | null;
}

export interface DecoderEvent {
  id: string;
  decoder_id: string;
  type: string;
  start_sample: number;
  end_sample: number;
  start_time: number;
  end_time: number;
  label: string;
  severity: 'normal' | 'warning' | 'error';
  fields: Record<string, any>;
}

export interface DecoderDescription {
  id: string;
  name: string;
  description: string;
  consumes: string | null;
  channels: { role: string; name: string; required: boolean; types: string[] }[];
  settings: {
    key: string; name: string; type: string; default: any;
    options?: any[] | null; min?: number | null; max?: number | null; help: string;
  }[];
}

/** A decoder the backend verified by test-decoding the capture. */
export interface DecoderSuggestion {
  decoder_id: string;
  name: string;
  channels: Record<string, string>;
  settings: Record<string, unknown>;
  confidence: number;
  reason: string;
}

export interface MeasurementInstance {
  id: string;
  type: string;
  channels: string[];
  scope: 'capture' | 'cursors' | 'region';
  region?: number[] | null;
  settings: Record<string, unknown>;
  result?: Record<string, any> | null;
  error?: string | null;
}

export interface MeasurementType {
  id: string;
  name: string;
  category: string;
  unit: string;
  channel_types: string[];
  needs_decoder: boolean;
  description: string;
}

export interface Marker {
  id: string;
  sample: number;
  label: string;
  note: string;
  kind: string;
  channel?: string | null;
  color?: string | null;
}

export interface UnusualWidth {
  start_sample: number;
  end_sample: number;
  level: number;
  duration_samples: number;
  duration_s: number;
  median_samples: number;
  expected_samples: number;
  deviation_samples: number;
}

export interface TimingSuspects {
  channel: string;
  median_samples: number | null;
  /** All there are; ``suspects`` holds the furthest ones up to the limit. */
  count: number;
  suspects: UnusualWidth[];
}

export type Verdict = 'passed' | 'failed' | 'not_checked';

export interface CheckSpec {
  expected_events?: { type: string; fields?: Record<string, unknown> }[];
  min_events?: number;
  max_errors?: number;
  duration_bounds?: { type: string; min_s?: number; max_s?: number }[];
}

export interface CheckResult {
  passed: boolean;
  verdict: Verdict;
  event_count: number;
  error_count: number;
  failures: string[];
  problems: string[];
  warnings: string[];
  rules: { rule: string; index: number; label: string; status: Verdict; reason: string; sample: number | null }[];
  junit_xml?: string;
}

export interface SessionSummary {
  id: string;
  name: string;
  created_at: number;
  modified_at: number;
  num_samples: number;
  sample_rate: number;
  duration_s: number;
  channel_count: number;
  has_analog: boolean;
  decoder_count: number;
  marker_count: number;
  tags: string[];
  notes: string;
  device: string;
  mock: boolean;
  /** Capture mode the session was taken in (absent from an older backend). */
  mode?: string;
}

export interface Session {
  id: string;
  name: string;
  created_at: number;
  modified_at: number;
  app_version: string;
  /** Commit of the app that made it (full hash, "-dirty" for uncommitted
   *  changes); "" or absent when unknown or older than the field. */
  app_commit?: string;
  device: DeviceMetadata;
  settings: CaptureSettings;
  sample_rate: number;
  divider?: number | null;
  sample_clk_hz: number;
  num_samples: number;
  trigger_sample?: number | null;
  channels: ChannelInfo[];
  decoders: DecoderInstance[];
  measurements: MeasurementInstance[];
  markers: Marker[];
  notes: string;
  tags: string[];
  exports: { id: string; format: string; filename: string; timestamp: number }[];
  diagnostics: { level: string; message: string; ts?: number }[];
}

export interface CaptureHealth {
  active: boolean;
  mode: string;
  dropped_samples: number | null;
  gaps: number;
  truncated_captures: number;
  observed_seconds: number;
  elapsed_seconds: number;
  observed_fraction: number | null;
  /** Fast Live slowed down: the board samples at this rate, held to the session's. */
  held_from_rate?: number;
}

export interface AppBuild {
  commit: string;
  dirty: boolean;
  /** ISO time a desktop bundle was built; "" when run from a checkout. */
  built_at: string;
  source: 'bundle' | 'git' | 'unknown';
}

export interface BackendStatus {
  app_version: string;
  /** The backend's commit, as Session.app_commit. */
  app_commit?: string;
  app_build?: AppBuild;
  uptime_s: number;
  device_connected: boolean;
  device_kind: string | null;
  device: DeviceMetadata | null;
  capture_state: string;
  run_active?: boolean;
  capture_progress: { samples_read: number; samples_total: number; message: string; repeat: number };
  capture_health?: CaptureHealth;
  last_session_id: string | null;
  last_error: string | null;
  control: { held: boolean; holder: string | null; holder_name: string; acquired_at: number };
  // Open sockets (a window holds several); ws_windows counts pages.
  ws_clients: number;
  ws_windows?: number;
  ws_limit?: number;
  session_count: number;
}

export interface VirtualComPair {
  index: string;
  a: string;
  b: string;
}

export interface VirtualBridgeStatus {
  driver: {
    available: boolean;
    name: string;
    setup_path?: string | null;
    ports: VirtualComPair[];
    error?: string | null;
  };
  running: boolean;
  transport?: 'tcp' | 'com' | null;
  app_port?: string | null;
  tcp_host?: string | null;
  tcp_port?: number | null;
  tcp_endpoint?: string | null;
  protocol: string;
  hardware_changes: boolean;
  physical_interfaces_untouched: boolean;
  detail: string;
}

export interface VirtualComPairCreateResponse {
  created: boolean;
  port_a: string;
  port_b: string;
  driver: VirtualBridgeStatus['driver'];
  output: string;
  pairs: VirtualComPair[];
}

export interface LogEntry {
  ts: number;
  level: string;
  logger: string;
  message: string;
}

export interface WsMessage {
  type: string;
  ts: number;
  data: any;
}

export interface ReplayRequest {
  session_id: string;
  channel: string;
  channel2: string | null;
  start: number;
  /** One past the last sample. */
  end: number;
  loop: boolean;
}

export interface ReplayPlayRequest extends ReplayRequest {
  pin: number;
  pin2: number | null;
}

export interface ReplayLane {
  channel: string;
  initial: number;
  source_edges_s: number[];
  replay_edges_s: number[];
}

export interface ReplayReport {
  symbol_count: number;
  divider: number;
  symbol_rate_hz: number;
  duration_asked_s: number;
  duration_played_s: number;
  edges_in: number[];
  edges_out: number[];
  worst_error_ns: number;
  rms_error_ns: number;
  worst_error_pct: number;
  shortest_pulse_s: number;
  start_shift_ns: number;
  loop: boolean;
  wrap_levels_equal: boolean | null;
  period_difference_ns: number | null;
  warnings: string[];
  lanes: ReplayLane[];
  simulated: boolean;
  clock_assumed: boolean;
}

export interface ReplayPlayResult extends ReplayReport {
  pins: number[];
}

export interface GeneratorConfig {
  protocol: string;
  data_hex: string;
  baud: number;
  tx_pin: number;
  scl_pin: number;
  i2c_address: number;
  i2c_register: number;
  i2c_read_len: number;
  freq_hz: number;
  duty_pct: number;
  repeat: number;
  continuous: boolean;
  extra?: Record<string, any>;
}

export type SweepField = 'baud' | 'rx_error_pct' | 'capture_rate' | 'data_len' | 'data_hex';

export interface SweepAxis { field: SweepField; values: (number | string)[] }

export interface SweepRequest {
  base: GeneratorConfig;
  axes: SweepAxis[];
  repeats: number;
  keep: 'failures' | 'all' | 'none';
  capture_rate?: number;
  expected_hex?: string;
}

export interface SweepCell {
  x: number; y: number; index: number;
  requested: { baud: number; capture_rate: number; rx_error_pct: number; data_len: number };
  actual: { baud: number | null; capture_rate: number | null; rx_baud: number | null };
  runs: number; passes: number; errors: number;
  status: 'ok' | 'marginal' | 'fail' | 'error' | 'not_possible' | 'not_run';
  detail: string;
  session_id: string | null;
}

/** The running or last sweep. Before the first one only id, state and cells are filled. */
export interface SweepStatus {
  id: number;
  state: 'idle' | 'running' | 'stopping' | 'done' | 'stopped' | 'error';
  reason: string;
  seq: number;
  protocol: string;
  axes: SweepAxis[];
  repeats: number;
  cells: SweepCell[];
  runs_done: number; runs_total: number;
  captures_done: number; captures_total: number;
}

export interface SwdReportRow {
  ap: boolean;
  read: boolean;
  addr: number;
  register: string;
  request_byte: number;
  data: number | null;
  status: 'ok' | 'wait' | 'fault' | 'no_answer' | 'stuck_low' | 'bad_ack' | 'not_decoded';
  ack?: number;
  value: number | null;
  parity_ok: boolean | null;
  complete: boolean;
  dpidr: { designer: number; designer_name: string | null; part: number; version: number; revision: number } | null;
}

export interface SwdReport {
  simulated: boolean;
  requests: number;
  decoded: number;
  stuck_low?: boolean;       // the SWDIO pin never read high
  rows: SwdReportRow[];
}

export type MilProtocol ='uart' | 'modbus_uart' | 'rs485_modbus';

export interface MilRegister {
  address: number;
  name: string;
  width: number;
  access: 'ro' | 'rw' | 'wo';
  value: number;
  response_hex?: string | null;
  description: string;
}

export interface MilTrigger {
  mode: 'uart_start_bit' | 'modbus_frame';
  rx_pin: number;
  tx_pin: number;
  baud: number;
  data_bits: number;
  parity: 'none' | 'even' | 'odd';
  stop_bits: number;
  rs485_de_pin?: number | null;
  frame_gap_chars: number;
}

export interface MilTiming {
  response_delay_us: number;
  inter_byte_gap_us: number;
  jitter_us: number;
}

export interface MilCaptureConfig {
  mode: 'auto' | 'manual';
  sample_rate: number;
  max_response_bytes: number;
  manual_post_packet_us: number;
  extra_digital_channels: number[];
}

export interface MilConfig {
  name: string;
  protocol: MilProtocol;
  description: string;
  trigger: MilTrigger;
  timing: MilTiming;
  capture: MilCaptureConfig;
  unit_id: number;
  registers: MilRegister[];
  default_response_hex: string;
  notes: string[];
}

export interface MilPresetSummary {
  id: string;
  name: string;
  protocol: MilProtocol;
  description: string;
  source: string;
}

export interface MilRuntimeStatus {
  loaded: boolean;
  running: boolean;
  config?: MilConfig | null;
  preset_id?: string | null;
  last_error?: string | null;
  events: Record<string, any>[];
}

export interface MilAccelerometerSample {
  x_g: number;
  y_g: number;
  z_g: number;
  timestamp: number;
}

export interface AccelRegisterField {
  label: string;
  bits: string;
  value: number;
  meaning: string;
}

export interface AccelRegister {
  address: number;
  name: string;
  access: 'r' | 'rw';
  description: string;
  /** What a read of it changes; null when nothing. */
  side_effect: string | null;
  /** Null when it was not read. */
  value: number | null;
  hex: string | null;
  binary: string | null;
  summary: string;
  fields: AccelRegisterField[];
  skipped: string | null;
}

export interface AccelSensorReply { mock: boolean; i2c_address: number }
export interface AccelRegisterSnapshot extends AccelSensorReply {
  fifo_on: boolean;
  registers: AccelRegister[];
}
export interface AccelRegisterReply extends AccelSensorReply { register: AccelRegister }

export interface AccelFifo extends AccelSensorReply {
  fifo_on: boolean;
  mode: string;
  level: number;
  overrun: boolean;
  watermark: boolean;
  full_scale_g: number;
  operating_mode: string;
  samples: { x_g: number; y_g: number; z_g: number }[];
  warnings: string[];
}

export type Mcp4725PowerDown = 'normal' | '1k' | '100k' | '500k';
export interface Mcp4725Route { address: number; sda_pin: number; scl_pin: number }
export interface Mcp4725Value { code: number; power_down: Mcp4725PowerDown; voltage_v: number }
export interface Mcp4725Eeprom {
  mock: boolean;
  address: number;
  ready: boolean;
  dac: Mcp4725Value;
  eeprom: Mcp4725Value;
}

export interface Mcp4725TestResult {
  mock: boolean;
  address: number;
  sda: string;
  scl: string;
  sda_pin: number;
  scl_pin: number;
  adc_channel: 1 | 2 | 3 | 4;
  analog_input: string;
  tolerance_v: number;
  passed: boolean;
  bus_passed: boolean;
  steps: {
    code: number;
    expected_v: number;
    measured_v: number;
    error_v: number;
    acknowledgements: boolean[] | null;
    voltage_passed: boolean;
    bus_passed: boolean;
    passed: boolean;
  }[];
}

export type Gp8600Mode = '5v' | '6v' | '10v' | '12v' | '20ma';

export interface Gp8600Request {
  action: 'probe' | 'set' | 'sweep' | 'off';
  address: number;
  sda_pin: number;
  scl_pin: number;
  adc_channel: 1 | 2 | 3 | 4;
  mode: Gp8600Mode;
  value: number;
  shunt_fitted: boolean;
  read_back: boolean;
}

export type Gp8600Preset = 'sine' | 'triangle' | 'sawtooth' | 'square' | 'pulse';

export interface Gp8600PatternRequest {
  address: number;
  sda_pin: number;
  scl_pin: number;
  adc_channel: 1 | 2 | 3 | 4;
  mode: Gp8600Mode;
  shunt_fitted: boolean;
  values: number[];
  frequency_hz: number;
}

export interface Gp8600PatternStatus {
  running: boolean;
  points: number;
  presets: Record<Gp8600Preset, number[]>;
  min_frequency_hz: number;
  max_frequency_hz: number;
  mock?: boolean;
  mode?: Gp8600Mode;
  unit?: 'V' | 'mA';
  values?: number[];
  frequency_hz?: number;
  actual_frequency_hz?: number;
}

export type Gp8600ScopeRequest = Omit<Gp8600PatternRequest, 'values' | 'frequency_hz'> & {
  window_s: number;
};

export interface Gp8600Trace {
  mock: boolean;
  unit: 'V' | 'mA';
  running: boolean;
  input_confirmed: boolean;
  loop_frequency_hz: number | null;
  duration_s: number;
  values: number[];
  ain_min_v: number;
  ain_max_v: number;
  warning: string | null;
}

export interface Gp8600Result {
  mock: boolean;
  action: Gp8600Request['action'];
  passed: boolean;
  output_on: boolean | null;
  address: number;
  mode: Gp8600Mode;
  unit: 'V' | 'mA';
  sda: string;
  scl: string;
  analog_input: string;
  steps: {
    value: number;
    code: number;
    expected_ain_v: number;
    measured_ain_v: number | null;
    measured_value: number | null;
    passed: boolean | null;
  }[];
}

export interface I2cRoute {
  sda_pin: number;
  scl_pin: number;
  speed_hz: number;
}

export interface I2cTarget extends I2cRoute {
  address: number;
  /** null: no register, a plain read or write. */
  register_address: number | null;
  register_bytes: 1 | 2;
  allow_reserved: boolean;
}

export interface I2cReply {
  mock: boolean;
  sda: string;
  scl: string;
  speed_hz: number;
}

export interface I2cScanResult extends I2cReply {
  found: number[];
  probed: number;
  first_address: number;
  last_address: number;
}

export interface I2cTransferResult extends I2cReply {
  address: number;
  register_address: number | null;
  ok: boolean;
  /** Which byte was not acknowledged. */
  error: string | null;
  acks: { label: string; value: number; acked: boolean }[];
  data_hex: string | null;
}

export interface I2cClearResult extends I2cReply {
  ok: boolean;
  sda_high: boolean;
  scl_high: boolean;
}

export interface SpiTransferRequest {
  sclk_pin: number;
  /** null: not connected (also MISO and CS). */
  mosi_pin: number | null;
  miso_pin: number | null;
  cs_pin: number | null;
  mode: 0 | 1 | 2 | 3;
  clock_hz: number;
  data_hex: string;
  /** Extra bytes to clock in after the sent ones. */
  read_length: number;
  fill: 0 | 255;
  bit_order: 'msb' | 'lsb';
  /** Needed for mode 1 unless CS is given without MOSI. */
  allow_extra_edge: boolean;
}

export interface SpiTransferResult {
  mock: boolean;
  sclk: string;
  mosi: string | null;
  miso: string | null;
  cs: string | null;
  mode: number;
  clock_hz: number;
  bit_order: 'msb' | 'lsb';
  sent_hex: string;
  fill_hex: string;
  read_length: number;
  /** Received while sending; null without a MISO pin. */
  received_hex: string | null;
  read_hex: string | null;
  hint: string | null;
  warnings: string[];
}

export interface Mcp4725WaveformConfig {
  address: number;
  sda_pin: number;
  scl_pin: number;
  adc_channel: 1 | 2 | 3 | 4;
  waveform: 'sine' | 'triangle' | 'sawtooth' | 'square';
  frequency_hz: number;
  steps_per_cycle: number;
  cycles: number;
  min_v: number;
  max_v: number;
  tolerance_v: number;
}

/** How one character looks on the wire. */
export interface Rs485Format {
  baud: number;
  data_bits: number;
  start_bits: number;
  parity: 'none' | 'even' | 'odd' | 'mark' | 'space';
  stop_bits: number;
  bit_order: 'lsb' | 'msb';
  invert: boolean;
  /** Extra idle bits between words. */
  word_gap_bits: number;
  /** Idle bits driven before and after a message; null is automatic. */
  lead_bits: number | null;
  trail_bits: number | null;
}

export interface Rs485Config extends Rs485Format {
  action: 'listen' | 'send' | 'exchange';
  /** Quiet time that ends the wait for a reply. */
  reply_ms: number;
  di_pin: number | null;
  de_pin: number | null;
  re_pin: number | null;
  ro_pin: number | null;
  a_adc: 1 | 2 | 3 | 4;
  b_adc: 1 | 2 | 3 | 4;
  divider: number;
  data_hex: string;
  threshold_v: number;
  polarity: 'auto' | 'A>B is 1' | 'B>A is 1';
  window_ms: number;
  trigger: boolean;
  trigger_v: number;
  quiet_ms: number;
  max_ms: number;
  wait_s: number;
  modbus: boolean;
  save: boolean;
}

export interface ModbusRequest {
  unit: number;
  function: number;
  /** Zero-based, as on the wire. */
  address: number;
  quantity?: number;
  value?: number;
  values?: number[];
}

export type ModbusPath = 'exchange' | 'monitor' | 'generator';

export interface ModbusBuild {
  frame_hex: string;
  length: number;
  limit: number | null;
  writes: boolean;
  broadcast: boolean;
  breakdown: { name: string; hex: string; text: string }[];
}

export interface ModbusReply {
  status: string;
  ok: boolean;
  message: string;
  reply_hex: string;
  values: { address: number; value: number }[] | null;
  simulated?: boolean;
}

export interface ModbusTransaction {
  frame_hex: string;
  result: Rs485Result;
  reply: ModbusReply;
}

export interface Rs485BridgeConfig extends Rs485Format {
  port: string;
  di_pin: number;
  de_pin: number | null;
  re_pin: number | null;
  ro_pin: number;
  echo: boolean;
}

export interface Rs485BridgeStatus {
  running: boolean;
  port: string | null;
  baud: number | null;
  mock: boolean;
  tx_bytes: number;
  rx_bytes: number;
  rx_errors: number;
  dropped: number;
  gaps: number;
  last_tx_hex: string;
  last_rx_hex: string;
  error: string | null;
}

export interface Rs485MonitorConfig extends Rs485Format {
  /** With DI and DE, messages can be sent while it runs. */
  di_pin: number | null;
  de_pin: number | null;
  re_pin: number | null;
  ro_pin: number;
  gap_chars: number;
  modbus: boolean;
}

export interface Rs485MonitorStatus {
  running: boolean;
  baud: number | null;
  can_send?: boolean;
  mock: boolean;
  frames_total: number;
  gaps: number;
  error: string | null;
}

export interface Rs485Frame {
  seq: number;
  sent?: boolean;
  time: number;
  t_s: number;
  length: number;
  data_hex: string;
  text: string;
  errors: number;
  modbus: { label: string; crc_ok: boolean } | null;
  data_bits?: number;
}

export interface Rs485MonitorLog extends Rs485MonitorStatus {
  frames: Rs485Frame[];
  next_since: number;
}

/** What an MCP agent is doing with the analyser. */
export interface AgentActivity {
  id: number;
  tool: string;
  label: string;
  page: string | null;
  app: string | null;
  state: 'running' | 'done' | 'error';
  error?: string;
  /** What it was asked and what came back, each on one short line. */
  detail?: string;
  result?: string;
  /** A capture to open, or an RS-485 scope to draw, once done. */
  session_id?: string;
  capture_id?: string;
}

/** The latest burst on RO while the RS-485 bus is open. */
export interface Rs485Trace {
  source: string;
  baud: number;
  data_bits: number;
  version: number;
  length_ms: number;
  level: number;
  edges: [number, number][];
  bytes: { start_ms: number; end_ms: number; byte: number; error: boolean; sent: boolean }[];
  /** What went over the open bus, for the transcript. */
  lines?: { seq: number; time: number; dir: 'TX' | 'RX'; words: number[]; data_bits: number }[];
}

export interface Rs485Byte {
  start_s: number;
  end_s: number;
  byte: number;
  error: boolean;
}

export interface Rs485Result {
  mock: boolean;
  /** The run's samples, still held for decoding again or saving. */
  capture_id?: string;
  session_id: string | null;
  action: 'listen' | 'send' | 'exchange';
  reply?: Rs485Byte[] | null;
  reply_after_ms?: number | null;
  sample_rate: number;
  baud: number;
  data_bits?: number;
  polarity: string;
  a_v: number[];
  b_v: number[];
  ro: number[] | null;
  bytes: Rs485Byte[];
  ro_bytes: Rs485Byte[] | null;
  frames: { start_s: number; label: string; error: boolean }[] | null;
  sent_hex: string | null;
  passed: boolean | null;
  warnings: string[];
}

export interface Mcp4725WaveformResult {
  mock: boolean;
  passed: boolean;
  voltage_passed: boolean;
  timing_passed: boolean;
  bus_passed: boolean;
  trace_source: 'synthetic' | 'preflight_measured_levels';
  session_id: string;
  waveform: Mcp4725WaveformConfig['waveform'];
  sda: string;
  scl: string;
  adc_channel: 1 | 2 | 3 | 4;
  analog_input: string;
  requested_frequency_hz: number;
  actual_frequency_hz: number;
  measured_min_v: number;
  measured_max_v: number;
  max_error_v: number;
  sample_rate_hz: number;
  trace_v: number[];
}

export interface MilAccelerometerConfig {
  output_data_rate_hz: 1 | 10 | 25 | 50 | 100 | 200 | 400 | 1344 | 1600 | 5376;
  full_scale_g: 2 | 4 | 8 | 16;
  operating_mode: 'normal' | 'high_resolution' | 'low_power';
  bdu: boolean;
  endian: 'little' | 'big';
  self_test: 'normal' | 'positive' | 'negative';
  x_enabled: boolean;
  y_enabled: boolean;
  z_enabled: boolean;
}

export interface MilAccelerometerStatus {
  running: boolean;
  available: boolean;
  /** Requested sensor ODR, retained under the legacy API name. */
  sample_rate_hz: number;
  /** ODR read back from the LIS3DH CTRL_REG1 after tracking starts. */
  effective_odr_hz?: number;
  /** Completed host-side six-byte XYZ transactions, not sensor ODR. */
  host_read_rate_hz?: number;
  host_data_rate_bytes_per_s?: number;
  /** Deprecated aliases for older backends. */
  measured_rate_hz?: number;
  data_rate_bytes_per_s?: number;
  sample: MilAccelerometerSample | null;
  last_sample_at?: number | null;
  samples_read: number;
  last_error: string | null;
  effective_config?: MilAccelerometerConfig | null;
  register_readback?: { ctrl1: number; ctrl4: number } | null;
  last_sample_sequence?: number;
  source_sample_index?: number | null;
  /** Raw source age of the decoded point within its transport window. */
  source_age_samples?: number;
  /** Unread samples remaining in the FPGA ring after the transport window. */
  source_backlog_samples?: number;
  /** Frontend raw-stream transport counters, independent of FPGA ring age. */
  waveform_packet_count?: number;
  waveform_sequence_gaps?: number;
  waveform_disconnects?: number;
  frontend_decode_latency_ms?: number;
  capture_to_publish_latency_ms?: number;
  decoded_to_publish_latency_ms?: number;
  live_timing?: Record<string, any> | null;
}

export type Max6675ReadingStatus = 'ok' | 'open' | 'bad_frame' | 'skipped' | 'error';
export interface Max6675Reading { temp_c: number | null; raw_temp_c?: number | null; status: Max6675ReadingStatus; }   // temp_c includes the offset
export interface Max6675Bus { so_pin: number; sck_pin: number; }
export interface Max6675ChannelConfig {
  name: string; enabled: boolean; so_pin: number; cs_pin: number; sck_pin: number;
  offset_c: number;                            // -20..20
  alarm_high_c: number | null; alarm_low_c: number | null;   // -50..1100; low < high when both set
  alarm_on_fault: boolean;
}
export interface Max6675Config {
  interval_s: number; channels: Max6675ChannelConfig[];   // always 4 channels
  bus?: Max6675Bus | null;                                 // shared SO/SCK when set
  sck_hz: number;                                          // 50000..2000000 (a fixed list)
  stop_after_s: number | null; auto_resume: boolean; auto_reconnect: boolean;
}
export type Max6675AlarmKind = 'high' | 'low' | 'fault' | 'clear';
export interface Max6675ChannelStatus extends Max6675ChannelConfig {
  last: Max6675Reading | null;
  alarm: 'high' | 'low' | 'fault' | null;
  alarm_since: number | null;
}
export interface Max6675AlarmEvent { t: number; channel: number; name: string; kind: Max6675AlarmKind; temp_c: number | null; }
export interface Max6675Status {
  running: boolean; interval_s: number; paused_reason: string | null; last_error: string | null;
  started_at: number | null; row_count: number; dropped_rows: number; next_seq: number;
  channels: Max6675ChannelStatus[];            // always 4 entries
  bus: Max6675Bus | null;
  sck_hz: number;
  stop_after_s: number | null; auto_resume: boolean; auto_reconnect: boolean;
  alarm_events: Max6675AlarmEvent[];           // newest 100, oldest first
  stop_at: number | null; stopped_reason: string | null;
  persistent: boolean; corrupt_lines: number;
}
export interface Max6675Note { t: number; text: string; }
export interface Max6675NotesResponse { notes: Max6675Note[]; }
export interface Max6675Row { seq: number; t: number; elapsed_s: number; readings: (Max6675Reading | null)[]; }  // 4 entries, null = channel disabled
export interface Max6675Data { next_seq: number; dropped_rows: number; rows: Max6675Row[]; }
export interface Max6675ReadResult { t: number; readings: (Max6675Reading | null)[]; }   // 4 entries

export interface MilTransactionResponse {
  request_hex: string;
  response_hex: string;
  detail: string;
  register_address?: number | null;
  action: string;
  session_id?: string | null;
}

export const defaultTrigger = (): TriggerConfig => ({
  type: 'none', channels: [], pre_trigger_samples: 0, position_pct: 0,
  execution: 'hardware', clock_source: 'external_edge', clock_edge: 'rising',
  start_mode: 'edge_on_channel', start_channel: 0, start_polarity: 0,
  clock_channel: 0, frame_width: 8, match_mask: 0xFFFFFFFF, bit_order: 'lsb_first',
});

export const defaultCaptureSettings = (): CaptureSettings => ({
  sample_rate: 1_000_000,
  num_samples: 100_000,
  mode: 'single',
  analog_enabled: false,
  enabled_digital: Array.from({ length: 16 }, (_, i) => i),
  trigger: defaultTrigger(),
  auto_rearm: false,
  repeat_count: 1,
  auto_save: false,
  readback_compression: 'rle',
  fast_live: false,
  packed_mode: false,
  mock_scenario: 'demo_mixed',
});
