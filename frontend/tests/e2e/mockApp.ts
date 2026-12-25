import { type Page, type Request } from '@playwright/test';

type Json = Record<string, any>;

function digitalPinMap() {
  const pins = [
    ['D0', 'PIN_H8', 'J1 / 9'],
    ['D1', 'PIN_K10', 'J1 / 10'],
    ['D2', 'PIN_H5', 'J1 / 11'],
    ['D3', 'PIN_H4', 'J1 / 12'],
    ['D4', 'PIN_J1', 'J1 / 13'],
    ['D5', 'PIN_J2', 'J1 / 14'],
    ['D6', 'PIN_L12', 'J2 / 1'],
    ['D7', 'PIN_J12', 'J2 / 2'],
    ['D8', 'PIN_J13', 'J2 / 3'],
    ['D9', 'PIN_K11', 'J2 / 4'],
    ['D10', 'PIN_K12', 'J2 / 5'],
    ['D11', 'PIN_J10', 'J2 / 6'],
    ['D12', 'PIN_H10', 'J2 / 7'],
    ['D13', 'PIN_H13', 'J2 / 8'],
    ['D14', 'PIN_G12', 'J2 / 9'],
    ['PIO_01', 'PIN_M3', 'PMOD / 1'],
    ['SEN_SDO', 'PIN_K5', 'Accelerometer SDO'],
    ['SEN_SDI', 'PIN_J7', 'Accelerometer SDA'],
    ['SEN_SPC', 'PIN_J6', 'Accelerometer SCL'],
  ];
  return pins.map(([board_label, fpga_pin, header], index) => ({
    pin_index: index,
    board_label,
    fpga_pin,
    header,
  }));
}

function analogPinMap() {
  return [
    { board_label: 'AIN3', fpga_pin: 'PIN_D1', header: 'J1 / 5', adc_channel: 1, available: true, current_rtl_stream: true,
      note: 'High-speed single analog lane.' },
    { board_label: 'AIN1', fpga_pin: 'PIN_C2', header: 'J1 / 3', adc_channel: 2, available: true, current_rtl_stream: true },
    { board_label: 'AIN4', fpga_pin: 'PIN_E3', header: 'J1 / 6', adc_channel: 3, available: true, current_rtl_stream: true },
    { board_label: 'AIN6', fpga_pin: 'PIN_E4', header: 'J1 / 8', adc_channel: 4, available: true, current_rtl_stream: true },
  ];
}

function triggerMatrix() {
  const items = [
    ['none', 'hardware', 'No trigger'],
    ['rising', 'hardware', 'Edge trigger'],
    ['falling', 'hardware', 'Edge trigger'],
    ['uart_byte', 'hardware', 'UART byte match'],
    ['any_edge', 'post_capture', 'Software search after capture'],
    ['pattern', 'post_capture', 'Pattern match'],
  ];
  return items.map(([type, execution, description]) => ({ type, execution, description }));
}

function makeCap(): Json {
  return {
    digital_channels: 16,
    analog_channels: 4,
    max_sample_rate: 200e6,
    min_sample_rate: 6,
    max_samples: 4_194_304,
    bram_samples: 1024,
    sample_clk_hz: 200e6,
    image_generation: 4,
    read_compensation_active: false,
    image_features: {
      has_true_read_data: true,
      has_drop_counter: true,
      rle_flush_fixed: true,
      continuous_no_host_loss: true,
      narrow_no_loss: true,
      narrow_lanes: true,
      packed_analog_stream: true,
      fast_adc: true,
      gen_capture_unlimited: true,
    },
    supports_pre_trigger: true,
    supports_rolling: true,
    supports_continuous: true,
    supports_analog: true,
    analog_rate_note: 'MAX10 ADC supports 1 MSPS single-channel analog, a 4-input physical analog scan, and a reduced two-result mixed frame.',
    generator_protocols: ['uart', 'rs485', 'i2c', 'bitbang'],
    triggers: triggerMatrix(),
    trigger_matrix: triggerMatrix(),
    notes: [
      'The MAX1000 has 64 Mbit SDRAM for deep capture.',
      'Single-shot digital capture is validated up to the full 200 MHz sample clock.',
      'Maximum analog scans AIN3, AIN1, AIN4, and AIN6 at about 24 kS/s per lane.',
      'Mixed mode captures 16 digital bits plus two ADC results on a shared frame.',
    ],
    digital_pin_map: digitalPinMap(),
    capture_channel_pins: Array.from({ length: 16 }, (_, i) => i),
    pin_map_fixed: true,
    analog_pin_map: analogPinMap(),
  };
}

function makeDevice() {
  return {
    id: 'hardware',
    name: 'MAX1000 OLS Logic Analyzer',
    driver: 'ols_spi',
    connection: 'FTDI FT2232H MPSSE SPI (Channel B)',
    available: true,
    mock: false,
    detail: 'Board-aware MAX1000 capture device',
  };
}

function makeStatus(mock = false): Json {
  const device = mock ? {
    driver: 'mock', device_name: 'Mock MAX1000 Analyser', connection: 'mock',
    port: 'mock://0', firmware_version: 'mock-2.0', protocol_version: '2',
    sys_clk_hz: 100e6, sample_clk_hz: 200e6, mock: true, extra: {},
  } : {
    driver: 'ols_spi', device_name: 'MAX1000 OLS Logic Analyzer',
    connection: 'FTDI FT2232H MPSSE SPI (Channel B)', port: 'ftdi://channel-b',
    firmware_version: 'mock-firmware', protocol_version: '1',
    sys_clk_hz: 100.2e6, sample_clk_hz: 200.4e6, mock: false, extra: {},
  };
  return {
    app_version: '3.0.0',
    uptime_s: 7261,
    device_connected: true,
    device_kind: mock ? 'mock' : 'hardware',
    device,
    capture_state: 'idle',
    capture_progress: { samples_read: 0, samples_total: 0, message: '', repeat: 1 },
    capture_health: {
      active: false, mode: '', dropped_samples: null, gaps: 0,
      truncated_captures: 0,
      observed_seconds: 0, elapsed_seconds: 0, observed_fraction: null,
    },
    last_session_id: null,
    last_error: null,
    control: { held: true, holder: 'playwright', holder_name: 'Playwright', acquired_at: 1_725_000_000 },
    ws_clients: 1,
    session_count: 0,
  };
}

function makeSessionSummary(): Json {
  return {
    id: 'session-demo',
    name: 'MAX1000 hardware demo',
    created_at: 1_725_000_000,
    modified_at: 1_725_000_500,
    num_samples: 100_000,
    sample_rate: 1_000_000,
    duration_s: 0.1,
    channel_count: 16,
    has_analog: true,
    decoder_count: 0,
    marker_count: 0,
    tags: ['playwright', 'hardware'],
    notes: 'Fixture session for UI screenshots',
    device: 'MAX1000 OLS Logic Analyzer',
    mock: false,
  };
}

function makeAnalogSessionSummary(): Json {
  return {
    id: 'session-analog',
    name: 'MAX1000 mixed analog sweep',
    created_at: 1_725_100_000,
    modified_at: 1_725_100_600,
    num_samples: 50_000,
    sample_rate: 125_000,
    duration_s: 0.4,
     channel_count: 18,
    has_analog: true,
    decoder_count: 1,
    marker_count: 1,
    tags: ['playwright', 'analog', 'mixed'],
     notes: 'Fixture session with mixed digital + ADC1/ADC2 analog rows',
    device: 'MAX1000 OLS Logic Analyzer',
    mock: true,
  };
}

function makeAccelSessionSummary(): Json {
  return {
    id: 'session-accel',
    name: 'LIS3DH WHO_AM_I dialogue',
    created_at: 1_725_200_000,
    modified_at: 1_725_200_600,
    num_samples: 32_000,
    sample_rate: 2_000_000,
    duration_s: 0.016,
    channel_count: 16,
    has_analog: false,
    decoder_count: 1,
    marker_count: 0,
    tags: ['playwright', 'hardware', 'accelerometer'],
    notes: 'Fixture session for the on-board LIS3DH dialogue',
    device: 'MAX1000 OLS Logic Analyzer',
    mock: true,
  };
}

// What a long-lived store collects: self-tests and mock runs next to real captures.
function makeNoiseSessionSummaries(): Json[] {
  const base = makeSessionSummary();
  return [
    { ...base, id: 'session-selftest', name: 'Generator self-test (spi)', tags: ['self-test'], mode: 'single', mock: false, created_at: 1_725_300_000 },
    { ...base, id: 'session-mockscope', name: 'MCP4725 triangle (mock scope)', tags: ['mcp4725'], mode: 'analog', mock: true, has_analog: true, created_at: 1_725_310_000 },
    { ...base, id: 'session-long', name: 'Long name: PMOD loopback of the GP8600 pattern generator through the divider into AIN3, run 7', tags: ['gp8600', 'pmod', 'loopback', 'validated'], mode: 'mixed', created_at: 1_725_320_000 },
  ];
}

function makeAccelSession(): Json {
  const channels = Array.from({ length: 16 }, (_, i) => ({
    id: `d${i}`,
    name: `D${i}`,
    type: 'digital',
    enabled: true,
    color: undefined,
    units: '',
    volts_per_div: 1,
    offset: 0,
    probe_attenuation: 1,
    cal_gain: 1,
    cal_offset: 0,
    threshold: 1.65,
    coupling: 'DC',
    members: [],
    display_base: 'hex',
    board_label: `D${i}`,
    fpga_pin: 'PIN_XX',
    header: 'J1',
    pin_index: i,
  }));
  return {
    id: 'session-accel',
    name: 'LIS3DH WHO_AM_I dialogue',
    created_at: 1_725_200_000,
    modified_at: 1_725_200_600,
    app_version: '3.0.0',
    device: makeStatus().device,
    settings: {
      sample_rate: 2_000_000,
      num_samples: 32_000,
      mode: 'single',
      analog_enabled: false,
      enabled_digital: [13, 14, 15],
      trigger: { type: 'none', channels: [], pre_trigger_samples: 0, position_pct: 0, execution: 'hardware' },
      auto_rearm: false,
      repeat_count: 1,
      auto_save: false,
      readback_compression: 'raw',
      mock_scenario: 'accel_whoami',
    },
    sample_rate: 2_000_000,
    divider: null,
    sample_clk_hz: 2_000_000,
    num_samples: 32_000,
    trigger_sample: null,
    channels,
    decoders: [
      {
        id: 'dec-accel',
        decoder_id: 'i2c',
        name: 'LIS3DH WHO_AM_I decode',
        enabled: true,
        channels: { sda: 'd13', scl: 'd14' },
        settings: { address: '0x19', speed: 100_000 },
        region: null,
        status: 'done',
        error: null,
        event_count: 4,
        warning_count: 0,
      },
    ],
    measurements: [],
    markers: [],
    notes: 'Accelerometer dialogue fixture',
    tags: ['playwright', 'hardware', 'accelerometer'],
    exports: [],
    diagnostics: [],
  };
}

function makeSession(): Json {
  const channels = Array.from({ length: 16 }, (_, i) => ({
    id: `d${i}`,
    name: `D${i}`,
    type: 'digital',
    enabled: true,
    color: undefined,
    units: '',
    volts_per_div: 1,
    offset: 0,
    probe_attenuation: 1,
    cal_gain: 1,
    cal_offset: 0,
    threshold: 1.65,
    coupling: 'DC',
    members: [],
    display_base: 'hex',
    board_label: `D${i}`,
    fpga_pin: 'PIN_XX',
    header: 'J1',
    pin_index: i,
  }));
  return {
    id: 'session-demo',
    name: 'MAX1000 hardware demo',
    created_at: 1_725_000_000,
    modified_at: 1_725_000_500,
    app_version: '3.0.0',
    device: makeStatus().device,
    settings: {
      sample_rate: 1_000_000,
      num_samples: 100_000,
      mode: 'single',
      analog_enabled: false,
      enabled_digital: Array.from({ length: 16 }, (_, i) => i),
      trigger: { type: 'none', channels: [], pre_trigger_samples: 0, position_pct: 0, execution: 'hardware' },
      auto_rearm: false,
      repeat_count: 1,
      auto_save: false,
      readback_compression: 'raw',
      mock_scenario: null,
    },
    sample_rate: 1_000_000,
    divider: null,
    sample_clk_hz: 200.4e6,
    num_samples: 100_000,
    trigger_sample: null,
    channels,
    decoders: [
      {
        id: 'dec-fixture',
        decoder_id: 'uart',
        name: 'UART decode',
        enabled: true,
        channels: { rx: 'd0' },
        settings: { baud: 115200, parity: 'none' },
        region: null,
        status: 'done',
        error: null,
        event_count: 3,
        warning_count: 0,
      },
    ],
    measurements: [{
      id: 'measurement-fixture', type: 'dig_frequency', channels: ['d0'],
      scope: 'capture', region: null, result: { value: 115200, unit: 'Hz', region: [0, 100000] }, error: null,
    }],
    markers: [],
    notes: '',
    tags: ['playwright', 'hardware'],
    exports: [],
    diagnostics: [],
  };
}

function makeAnalogSession(): Json {
  const channels = [
    ...Array.from({ length: 16 }, (_, i) => ({
      id: `d${i}`,
      name: `D${i}`,
      type: 'digital',
      enabled: i < 2,
      color: undefined,
      units: '',
      volts_per_div: 1,
      offset: 0,
      probe_attenuation: 1,
      cal_gain: 1,
      cal_offset: 0,
      threshold: 1.65,
      coupling: 'DC',
      members: [],
      display_base: 'hex',
      board_label: `D${i}`,
      fpga_pin: 'PIN_XX',
      header: 'J1',
      pin_index: i,
    })),
    {
      id: 'a1',
      name: 'AIN3',
      type: 'analog',
      enabled: true,
      color: undefined,
      units: 'V',
      volts_per_div: 0.5,
      offset: 1.65,
      probe_attenuation: 1,
      cal_gain: 1,
      cal_offset: 0,
      threshold: 1.65,
      coupling: 'DC',
      members: [],
      display_base: 'hex',
      board_label: 'AIN3',
      fpga_pin: 'PIN_D1',
      header: 'J1 / 5',
      adc_channel: 1,
      physical_available: true,
    },
    {
      id: 'a2',
      name: 'AIN1',
      type: 'analog',
      enabled: true,
      color: undefined,
      units: 'V',
      volts_per_div: 0.5,
      offset: 1.65,
      probe_attenuation: 1,
      cal_gain: 1,
      cal_offset: 0,
      threshold: 1.65,
      coupling: 'DC',
      members: [],
      display_base: 'hex',
      board_label: 'AIN1',
      fpga_pin: 'PIN_C2',
      header: 'J1 / 3',
      adc_channel: 2,
      physical_available: true,
    },
  ];
  return {
    id: 'session-analog',
    name: 'MAX1000 mixed analog sweep',
    created_at: 1_725_100_000,
    modified_at: 1_725_100_600,
    app_version: '3.0.0',
    device: makeStatus().device,
    settings: {
      sample_rate: 125_000,
      num_samples: 50_000,
      mode: 'mixed',
      analog_enabled: true,
      enabled_digital: [0, 1],
      trigger: { type: 'none', channels: [], pre_trigger_samples: 0, position_pct: 0, execution: 'hardware' },
      auto_rearm: false,
      repeat_count: 1,
      auto_save: false,
      readback_compression: 'raw',
      mock_scenario: 'analog_demo',
    },
    sample_rate: 125_000,
    divider: null,
    sample_clk_hz: 125_000,
    num_samples: 50_000,
    trigger_sample: null,
    channels,
    decoders: [
      {
        id: 'dec-fixture',
        decoder_id: 'uart',
        name: 'UART decode',
        enabled: true,
        channels: { rx: 'd0' },
        settings: { baud: 115200, parity: 'none' },
        region: null,
        status: 'done',
        error: null,
        event_count: 3,
        warning_count: 0,
      },
    ],
    measurements: [],
    markers: [
      { id: 'm-1', sample: 8_000, label: 'A1', note: 'analog marker', kind: 'glitch', channel: 'a1', color: '#ba68c8' },
    ],
    notes: 'Analog-heavy mixed capture fixture',
    tags: ['playwright', 'analog', 'mixed'],
    exports: [],
    diagnostics: [],
  };
}

function makeDecoderRows() {
  return {
    total: 3,
    events: [
      {
        id: 'evt-1',
        decoder_id: 'dec-fixture',
        type: 'start',
        start_sample: 1200,
        end_sample: 1200,
        start_time: 0.0012,
        end_time: 0.0012,
        label: 'START',
        severity: 'normal',
        fields: { value: 0x48, ascii: 'H' },
      },
      {
        id: 'evt-2',
        decoder_id: 'dec-fixture',
        type: 'byte',
        start_sample: 4200,
        end_sample: 4200,
        start_time: 0.0042,
        end_time: 0.0042,
        label: '0x45',
        severity: 'normal',
        fields: { value: 0x45, ascii: 'E' },
      },
      {
        id: 'evt-3',
        decoder_id: 'dec-fixture',
        type: 'stop',
        start_sample: 8800,
        end_sample: 8800,
        start_time: 0.0088,
        end_time: 0.0088,
        label: 'STOP',
        severity: 'normal',
        fields: { value: 0x4c, ascii: 'L' },
      },
    ],
  };
}

function makeAccelDecoderRows() {
  return {
    total: 4,
    events: [
      {
        id: 'evt-1',
        decoder_id: 'dec-accel',
        type: 'start',
        start_sample: 1800,
        end_sample: 1800,
        start_time: 0.0009,
        end_time: 0.0009,
        label: 'START',
        severity: 'normal',
        fields: { value: 0x19 },
      },
      {
        id: 'evt-2',
        decoder_id: 'dec-accel',
        type: 'byte',
        start_sample: 3800,
        end_sample: 3800,
        start_time: 0.0019,
        end_time: 0.0019,
        label: '0x0F',
        severity: 'normal',
        fields: { value: 0x0f },
      },
      {
        id: 'evt-3',
        decoder_id: 'dec-accel',
        type: 'byte',
        start_sample: 7600,
        end_sample: 7600,
        start_time: 0.0038,
        end_time: 0.0038,
        label: '0x33',
        severity: 'normal',
        fields: { value: 0x33, ascii: '3' },
      },
      {
        id: 'evt-4',
        decoder_id: 'dec-accel',
        type: 'stop',
        start_sample: 11200,
        end_sample: 11200,
        start_time: 0.0056,
        end_time: 0.0056,
        label: 'STOP',
        severity: 'normal',
        fields: { value: 0x33 },
      },
    ],
  };
}

function buildAccelBuffer(mode: 'lod' | 'overview' = 'lod') {
  const rawSamples = 32_000;
  const bins = mode === 'overview' ? 512 : 2048;
  const digital = buildDigitalSeries(rawSamples);
  const header: Json = {
    session_id: 'session-accel',
    start: 0,
    end: rawSamples,
    num_samples: rawSamples,
    sample_rate: 2_000_000,
    mode,
    samples_per_bin: Math.floor(rawSamples / bins),
    bin_start: 0,
  };
  const arrays: Array<{ name: string; dtype: 'u2' | 'u4'; data: Uint16Array | Uint32Array }> = [];
  const { andMask, orMask, edges } = downsampleDigital(digital, bins);
  header.edges_channels = 16;
  arrays.push({ name: 'digital_and', dtype: 'u2', data: andMask });
  arrays.push({ name: 'digital_or', dtype: 'u2', data: orMask });
  arrays.push({ name: 'digital_edges', dtype: 'u4', data: edges });

  const headerBytes = new TextEncoder().encode(JSON.stringify({
    ...header,
    arrays: arrays.map((arr) => ({ name: arr.name, dtype: arr.dtype, count: arr.data.length })),
  }));
  const pad = (4 - ((8 + headerBytes.length) % 4)) % 4;
  const total = 8 + headerBytes.length + pad
    + arrays.reduce((sum, arr) => sum + arr.data.byteLength + ((4 - (arr.data.byteLength % 4)) % 4), 0);
  const buf = new ArrayBuffer(total);
  const dv = new DataView(buf);
  const u8 = new Uint8Array(buf);
  u8.set([0x4d, 0x53, 0x41, 0x57], 0);
  dv.setUint32(4, headerBytes.length + pad, true);
  u8.set(headerBytes, 8);
  u8.fill(0x20, 8 + headerBytes.length, 8 + headerBytes.length + pad);
  let offset = 8 + headerBytes.length + pad;
  for (const arr of arrays) {
    u8.set(new Uint8Array(arr.data.buffer, arr.data.byteOffset, arr.data.byteLength), offset);
    offset += arr.data.byteLength;
    const arrayPad = (4 - (arr.data.byteLength % 4)) % 4;
    if (arrayPad) {
      u8.fill(0x00, offset, offset + arrayPad);
      offset += arrayPad;
    }
  }
  return buf;
}

function buildDigitalSeries(length: number) {
  const digital = new Uint16Array(length);
  for (let i = 0; i < length; i += 1) {
    let word = 0;
    if (Math.floor(i / 40) % 2) word |= 1 << 0;
    if (Math.floor(i / 90) % 2) word |= 1 << 1;
    if ((i % 48) < 24) word |= 1 << 2;
    if (Math.sin(i / 70) > 0) word |= 1 << 3;
    digital[i] = word;
  }
  return digital;
}

function buildAnalogSeries(length: number) {
  const a0 = new Float32Array(length);
  const a1 = new Float32Array(length);
  const a2 = new Float32Array(length);
  const a3 = new Float32Array(length);
  const a4 = new Float32Array(length);
  const a5 = new Float32Array(length);
  const a6 = new Float32Array(length);
  const a7 = new Float32Array(length);
  for (let i = 0; i < length; i += 1) {
    const t = i / Math.max(1, length - 1);
    a0[i] = 1.65 + 1.4 * Math.sin(t * Math.PI * 14);
    a1[i] = 1.65 + 1.05 * Math.sin(t * Math.PI * 12) + 0.15 * Math.sin(t * Math.PI * 60);
    a2[i] = 0.6 + 1.25 * (0.5 + 0.5 * Math.sin(t * Math.PI * 6 + 0.7));
    a3[i] = 1.4 + 0.9 * Math.sin(t * Math.PI * 8 + 0.3);
    a4[i] = 1.2 + 0.7 * Math.sin(t * Math.PI * 10 + 1.1);
    a5[i] = 1.0 + 0.8 * (0.5 + 0.5 * Math.sin(t * Math.PI * 4 + 1.8));
    a6[i] = 1.65 + 1.5 * Math.sin(t * Math.PI * 18 + 0.5);
    a7[i] = 0.9 + 1.2 * (0.5 + 0.5 * Math.sin(t * Math.PI * 5 + 2.2));
  }
  return { a0, a1, a2, a3, a4, a5, a6, a7 };
}

function downsampleDigital(series: Uint16Array, bins: number) {
  const andMask = new Uint16Array(bins);
  const orMask = new Uint16Array(bins);
  const edges = new Uint32Array(bins * 16);
  const total = series.length;
  for (let i = 0; i < bins; i += 1) {
    const start = Math.floor((i * total) / bins);
    const end = Math.max(start + 1, Math.floor(((i + 1) * total) / bins));
    let andWord = 0xffff;
    let orWord = 0;
    let prev = series[start];
    for (let s = start; s < end; s += 1) {
      const word = series[s];
      andWord &= word;
      orWord |= word;
      if (s > start) {
        const delta = prev ^ word;
        for (let bit = 0; bit < 16; bit += 1) {
          if (delta & (1 << bit)) edges[i * 16 + bit] += 1;
        }
      }
      prev = word;
    }
    andMask[i] = andWord;
    orMask[i] = orWord;
  }
  return { andMask, orMask, edges };
}

function downsampleAnalog(series: Float32Array, bins: number) {
  const vmin = new Float32Array(bins);
  const vmax = new Float32Array(bins);
  const total = series.length;
  for (let i = 0; i < bins; i += 1) {
    const start = Math.floor((i * total) / bins);
    const end = Math.max(start + 1, Math.floor(((i + 1) * total) / bins));
    let lo = Number.POSITIVE_INFINITY;
    let hi = Number.NEGATIVE_INFINITY;
    for (let s = start; s < end; s += 1) {
      const v = series[s];
      if (v < lo) lo = v;
      if (v > hi) hi = v;
    }
    vmin[i] = lo;
    vmax[i] = hi;
  }
  return { vmin, vmax };
}

function buildMixedAnalogBuffer(mode: 'lod' | 'overview' = 'lod') {
  const rawSamples = 50_000;
  const bins = mode === 'overview' ? 512 : 2048;
  const digital = buildDigitalSeries(rawSamples);
  const syntheticAnalog = buildAnalogSeries(rawSamples);
  // Mixed MAX1000 frames expose only physical ADC1/ADC2. Keep generic a0..a7
  // series available for synthetic fixtures, but map this hardware-shaped
  // fixture to the physical channel ids explicitly.
  const analog = { a1: syntheticAnalog.a0, a2: syntheticAnalog.a1 };
  const header: Json = {
    session_id: 'session-analog',
    start: 0,
    end: rawSamples,
    num_samples: rawSamples,
    sample_rate: 125_000,
    mode,
    samples_per_bin: Math.floor(rawSamples / bins),
    bin_start: 0,
  };
  const arrays: Array<{ name: string; dtype: 'u2' | 'u4' | 'f4'; data: Uint16Array | Uint32Array | Float32Array }> = [];
  const { andMask, orMask, edges } = downsampleDigital(digital, bins);
  const analogStats = Object.fromEntries(
    Object.entries(analog).map(([name, data]) => [name, downsampleAnalog(data, bins)]),
  ) as Record<string, { vmin: Float32Array; vmax: Float32Array }>;
  header.edges_channels = 16;
  arrays.push({ name: 'digital_and', dtype: 'u2', data: andMask });
  arrays.push({ name: 'digital_or', dtype: 'u2', data: orMask });
  arrays.push({ name: 'digital_edges', dtype: 'u4', data: edges });
  for (const [name, stats] of Object.entries(analogStats)) {
    arrays.push({ name: `analog_min:${name}`, dtype: 'f4', data: stats.vmin });
    arrays.push({ name: `analog_max:${name}`, dtype: 'f4', data: stats.vmax });
  }

  const headerBytes = new TextEncoder().encode(JSON.stringify({
    ...header,
    arrays: arrays.map((arr) => ({ name: arr.name, dtype: arr.dtype, count: arr.data.length })),
  }));
  const pad = (4 - ((8 + headerBytes.length) % 4)) % 4;
  const total = 8 + headerBytes.length + pad
    + arrays.reduce((sum, arr) => sum + arr.data.byteLength + ((4 - (arr.data.byteLength % 4)) % 4), 0);
  const buf = new ArrayBuffer(total);
  const dv = new DataView(buf);
  const u8 = new Uint8Array(buf);
  u8.set([0x4d, 0x53, 0x41, 0x57], 0);
  dv.setUint32(4, headerBytes.length + pad, true);
  u8.set(headerBytes, 8);
  u8.fill(0x20, 8 + headerBytes.length, 8 + headerBytes.length + pad);
  let offset = 8 + headerBytes.length + pad;
  for (const arr of arrays) {
    u8.set(new Uint8Array(arr.data.buffer, arr.data.byteOffset, arr.data.byteLength), offset);
    offset += arr.data.byteLength;
    const arrayPad = (4 - (arr.data.byteLength % 4)) % 4;
    if (arrayPad) {
      u8.fill(0x00, offset, offset + arrayPad);
      offset += arrayPad;
    }
  }
  return buf;
}

function buildMsawBuffer(mode: 'lod' | 'overview' = 'lod') {
  const bins = mode === 'overview' ? 256 : 1024;
  const start = 0;
  const end = 100000;
  const sampleRate = 1_000_000;
  const samplesPerBin = Math.floor((end - start) / bins);
  const digitalAnd = new Uint16Array(bins);
  const digitalOr = new Uint16Array(bins);
  const digitalEdges = new Uint32Array(bins * 16);

  for (let i = 0; i < bins; i += 1) {
    let word = 0;
    if (Math.floor(i / 16) % 2) word |= 1 << 0;
    if (Math.floor(i / 32) % 2) word |= 1 << 1;
    if (i % 8 < 4) word |= 1 << 2;
    if (Math.sin(i / 12) > 0) word |= 1 << 3;
    digitalAnd[i] = word;
    digitalOr[i] = word;
    digitalEdges[i * 16 + 0] = i % 16 === 0 ? 1 : 0;
    digitalEdges[i * 16 + 1] = i % 32 === 0 ? 1 : 0;
    digitalEdges[i * 16 + 2] = i % 8 === 0 ? 1 : 0;
    digitalEdges[i * 16 + 3] = i % 12 === 0 ? 1 : 0;
  }

  const header = {
    session_id: 'session-demo',
    start,
    end,
    num_samples: end,
    sample_rate: sampleRate,
    mode,
    samples_per_bin: samplesPerBin,
    bin_start: 0,
    edges_channels: 16,
    arrays: [
      { name: 'digital_and', dtype: 'u2', count: digitalAnd.length },
      { name: 'digital_or', dtype: 'u2', count: digitalOr.length },
      { name: 'digital_edges', dtype: 'u4', count: digitalEdges.length },
    ],
  };
  const headerBytes = new TextEncoder().encode(JSON.stringify(header));
  const pad = (4 - ((8 + headerBytes.length) % 4)) % 4;
  const total = 8 + headerBytes.length + pad + digitalAnd.byteLength + digitalOr.byteLength + digitalEdges.byteLength;
  const buf = new ArrayBuffer(total);
  const dv = new DataView(buf);
  const u8 = new Uint8Array(buf);
  u8.set([0x4d, 0x53, 0x41, 0x57], 0);
  dv.setUint32(4, headerBytes.length + pad, true);
  u8.set(headerBytes, 8);
  u8.fill(0x20, 8 + headerBytes.length, 8 + headerBytes.length + pad);
  let offset = 8 + headerBytes.length + pad;
  u8.set(new Uint8Array(digitalAnd.buffer), offset);
  offset += digitalAnd.byteLength + ((4 - (digitalAnd.byteLength % 4)) % 4);
  u8.set(new Uint8Array(digitalOr.buffer), offset);
  offset += digitalOr.byteLength + ((4 - (digitalOr.byteLength % 4)) % 4);
  u8.set(new Uint8Array(digitalEdges.buffer), offset);
  return buf;
}

function okJson(data: Json, status = 200) {
  return { status, contentType: 'application/json', body: JSON.stringify(data) };
}

function okText(body: string, status = 200) {
  return { status, contentType: 'text/plain', body };
}

function matches(method: string, req: Request, suffix: string) {
  return req.method() === method && new URL(req.url()).pathname === suffix;
}

const isTestRun = (x: any) => x.tags.some((t: string) => ['test', 'self-test', 'selftest'].includes(t.toLowerCase()))
  || ['generator self-test', 'hw validated '].some((p) => String(x.name).trim().toLowerCase().startsWith(p));

export async function installMockApp(page: Page, options: { mockDevice?: boolean; denyAcquire?: boolean; noBoard?: boolean; suggestDecoders?: boolean } = {}) {
  const deletedSessionIds: string[] = [];
  // Same search and filter rules as backend/app/api/sessions.py.
  const listedSessions = (q: URLSearchParams) => {
    const all = [makeSessionSummary(), makeAnalogSessionSummary(), makeAccelSessionSummary(), ...makeNoiseSessionSummaries()]
      .filter((x: any) => !deletedSessionIds.includes(x.id)).map((x: any) => ({ mode: 'single', ...x }));
    const needle = (q.get('search') ?? '').trim().toLowerCase();
    const found = all.filter((x: any) => !needle || x.name.toLowerCase().includes(needle) || x.id.includes(needle)
      || x.tags.some((t: string) => t.toLowerCase().includes(needle)));
    const shown = found.filter((x: any) => !(q.get('hide_mock') && x.mock) && !(q.get('hide_tests') && isTestRun(x))
      && (!q.get('mode') || x.mode === q.get('mode')) && (!q.get('source') || (q.get('source') === 'mock') === x.mock));
    const modes: Record<string, number> = {};
    for (const x of found) modes[x.mode] = (modes[x.mode] ?? 0) + 1;
    return { sessions: shown, total: shown.length, offset: 0, limit: 100,
      counts: { all: found.length, mock: found.filter((x: any) => x.mock).length, tests: found.filter(isTestRun).length, modes } };
  };
  const mockDevice = Boolean(options.mockDevice);
  const denyAcquire = Boolean(options.denyAcquire);
  const noBoard = Boolean(options.noBoard);
  // The demo capture arrives with no decoders and the backend sees a UART on d3.
  const suggestDecoders = Boolean(options.suggestDecoders);
  let addedDecoder: Json | null = null;
  const fixtureMarkers: Json[] = [];
  // In-memory MAX6675 datalogger: channel 1 on SO 15 / CS 16 / SCK 17, the rest disabled.
  const max6675 = {
    interval_s: 1,
    running: false,
    bus: null as Json,
    stopAfter: null as number | null,
    autoResume: true,
    autoReconnect: true,
    channels: [
      { name: 'Channel 1', enabled: true, so_pin: 15, cs_pin: 16, sck_pin: 17, offset_c: 0, alarm_high_c: null, alarm_low_c: null, alarm_on_fault: true },
      { name: 'Channel 2', enabled: false, so_pin: 15, cs_pin: 18, sck_pin: 17, offset_c: 0, alarm_high_c: null, alarm_low_c: null, alarm_on_fault: true },
      { name: 'Channel 3', enabled: false, so_pin: 15, cs_pin: 19, sck_pin: 17, offset_c: 0, alarm_high_c: null, alarm_low_c: null, alarm_on_fault: true },
      { name: 'Channel 4', enabled: false, so_pin: 15, cs_pin: 20, sck_pin: 17, offset_c: 0, alarm_high_c: null, alarm_low_c: null, alarm_on_fault: true },
    ] as Json[],
    rows: [] as Json[],
    nextSeq: 0,
    last: [null, null, null, null] as (Json | null)[],
    alarmEvents: [] as Json[],
    alarmState: [null, null, null, null] as (string | null)[],
    notes: [] as Json[],
  };
  // A channel is in high alarm when its simulated temperature is above alarm_high_c (and low likewise).
  const max6675Alarm = (index: number): string | null => {
    const channel = max6675.channels[index];
    const reading = max6675.last[index] as Json | null;
    if (!channel.enabled || !reading || reading.status !== 'ok') return null;
    if (channel.alarm_high_c !== null && reading.temp_c > channel.alarm_high_c) return 'high';
    if (channel.alarm_low_c !== null && reading.temp_c < channel.alarm_low_c) return 'low';
    return null;
  };
  const max6675Status = () => ({
    running: max6675.running, interval_s: max6675.interval_s, paused_reason: null, last_error: null,
    started_at: max6675.running ? 1_700_000_000 : null, row_count: max6675.rows.length,
    dropped_rows: 0, next_seq: max6675.nextSeq,
    channels: max6675.channels.map((channel, index) => {
      const alarm = max6675Alarm(index);
      return { ...channel, last: max6675.last[index], alarm, alarm_since: alarm ? 1_700_000_000 : null };
    }),
    stop_after_s: max6675.stopAfter, auto_resume: max6675.autoResume, auto_reconnect: max6675.autoReconnect,
    bus: max6675.bus,
    alarm_events: max6675.alarmEvents.slice(-100), stop_at: null, stopped_reason: null,
    persistent: false, corrupt_lines: 0,
  });
  const appendMax6675Row = () => {
    const seq = max6675.nextSeq;
    const t = 1_700_000_000 + seq * max6675.interval_s;
    const readings = max6675.channels.map((channel) => (channel.enabled
      ? { temp_c: Math.round((21 + ((seq * 0.37) % 2) + Number(channel.offset_c)) * 100) / 100, status: 'ok' }
      : null));
    max6675.rows.push({ seq, t, elapsed_s: seq * max6675.interval_s, readings });
    max6675.nextSeq += 1;
    max6675.last = readings;
    max6675.channels.forEach((channel, index) => {
      const alarm = max6675Alarm(index);
      if (alarm === max6675.alarmState[index]) return;
      max6675.alarmState[index] = alarm;
      max6675.alarmEvents.push({
        t, channel: index + 1, name: channel.name, kind: alarm ?? 'clear', temp_c: (readings[index] as Json | null)?.temp_c ?? null,
      });
    });
  };
  await page.addInitScript(() => {
    // The fixture sessions are flagged mock: show them unless a test sets its own filters.
    if (!localStorage.getItem('msa_sessions_filters')) {
      localStorage.setItem('msa_sessions_filters', JSON.stringify({ hideTests: false, hideMock: false }));
    }
    const sockets: MockWebSocket[] = [];
    // Controllable fixture: tests can push backend-originated WS messages
    // (e.g. capture_error) into the stub by url suffix, so the app's WS
    // handlers (App.tsx: 'Capture failed: …' toast) run without a backend.
    // The window is a global extension only the mock harness installs.
    (window as unknown as Window & { __mockWsEmit: (urlSuffix: string, message: unknown) => boolean })
      .__mockWsEmit = (urlSuffix: string, message: unknown) => {
      // React StrictMode mounts effects twice in dev, so two sockets with the
      // same URL exist: the first has an empty (unsubscribed) handler set, the
      // second is live. Emit to EVERY matching socket — stale ones no-op, the
      // live one delivers — instead of find() hitting the stale mount.
      const matched = sockets.filter((s) => s.url.split('?')[0].endsWith(urlSuffix) && s.onmessage);
      for (const sock of matched) {
        sock.onmessage(new MessageEvent('message', { data: JSON.stringify(message) }));
      }
      return matched.length > 0;
    };
    class MockWebSocket {
      url: string;
      readyState = 1;
      onopen: ((ev: Event) => void) | null = null;
      onmessage: ((ev: MessageEvent<string>) => void) | null = null;
      onclose: ((ev: CloseEvent) => void) | null = null;
      onerror: ((ev: Event) => void) | null = null;
      constructor(url: string) {
        this.url = url;
        sockets.push(this);
        setTimeout(() => this.onopen?.(new Event('open')), 0);
      }
      send() {}
      close() {
        this.readyState = 3;
        this.onclose?.(new CloseEvent('close'));
      }
    }
    // @ts-expect-error test stub
    window.WebSocket = MockWebSocket;
  });

  await page.route('**/*', async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;

    if (!path.startsWith('/api/')) {
      await route.continue();
      return;
    }

    if (matches('GET', req, '/api/status')) return route.fulfill(okJson(noBoard
      ? { ...makeStatus(mockDevice), device_connected: false, device_kind: null, device: null }
      : makeStatus(mockDevice)));
    if (matches('GET', req, '/api/devices')) return route.fulfill(okJson({ devices: [makeDevice(), { ...makeDevice(), id: 'mock', name: 'Mock MAX1000 Analyser', driver: 'mock', connection: 'mock', mock: true, detail: 'Synthetic device for preview and tests' }] }));
    if (matches('POST', req, '/api/connect')) return route.fulfill(okJson({ connected: true, metadata: makeStatus(mockDevice).device }));
    if (matches('POST', req, '/api/disconnect')) return route.fulfill(okJson({ connected: false }));
    if (matches('GET', req, '/api/device/metadata')) return route.fulfill(okJson(makeStatus(mockDevice).device));
    if (matches('GET', req, '/api/device/capabilities')) return route.fulfill(okJson(makeCap()));
    if (matches('GET', req, '/api/device/debug')) return route.fulfill(okJson({ raw_metadata: 'mock', raw_status: { ok: true }, last_command: 'noop', last_response: 'ok', last_error: '', command_log: [], timings: {}, extra: {} }));
    if (matches('GET', req, '/api/device/health')) return route.fulfill(okJson({ connected: true, source: 'live', age_s: 0, note: 'Read from the board just now.', overall: { status: 'ok', text: 'No problems found' }, groups: [{ id: 'link', label: 'Link', items: [{ id: 'connection', label: 'Connection', value: 'connected', unit: '', meaning: 'Whether the app holds an open link to a board.', status: 'info', reason: '' }] }] }));
    if (matches('POST', req, '/api/capture/jobs')) return route.fulfill(okJson({ id: 'job-fixture', state: 'queued', name: 'Queued capture', session_id: null, error: null }));
    if (matches('GET', req, '/api/capture/jobs/job-fixture')) return route.fulfill(okJson({ id: 'job-fixture', state: 'done', name: 'Queued capture', session_id: 'session-demo', error: null }));
    if (matches('POST', req, '/api/device/self-test')) {
      return route.fulfill(okJson({ passed: true, message: 'Self-test passed', checks: [{ passed: true, name: 'SPI link', detail: 'fixture ok' }] }));
    }

    if (matches('GET', req, '/api/decoders')) return route.fulfill(okJson({ decoders: [
      { id: 'uart', name: 'UART', consumes: null,
        channels: [{ role: 'rx', name: 'RX', required: true, types: ['digital', 'derived', 'analog'] }],
        settings: [{ key: 'baud', name: 'Baud', type: 'int', default: 115200, min: 1 }], },
      { id: 'i2c', name: 'I²C', consumes: null,
        channels: [
          { role: 'scl', name: 'SCL', required: true, types: ['digital', 'derived', 'analog'] },
          { role: 'sda', name: 'SDA', required: true, types: ['digital', 'derived', 'analog'] },
        ], settings: [], },
    ] }));
    if (matches('GET', req, '/api/measurements/types')) return route.fulfill(okJson({ types: [
      { id: 'dig_frequency', name: 'Frequency', category: 'digital', unit: 'Hz', needs_decoder: false },
      { id: 'dig_edge_count', name: 'Edge count (any)', category: 'digital', unit: '', needs_decoder: false },
    ] }));
    if (matches('GET', req, '/api/sessions')) {
      const found = listedSessions(new URL(req.url()).searchParams);
      if (noBoard) return route.fulfill(okJson({ ...found, sessions: [], total: 0, counts: { all: 0, mock: 0, tests: 0, modes: {} } }));
      return route.fulfill(okJson(found));
    }
    if (matches('POST', req, '/api/sessions/delete-matching')) {
      const body = req.postDataJSON() ?? {};
      const params = new URLSearchParams();
      params.set('search', body.search ?? '');
      for (const key of ['hide_mock', 'hide_tests', 'mode', 'source']) if (body[key]) params.set(key, String(body[key]));
      const { sessions } = listedSessions(params);
      if (sessions.length !== body.expected) return route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ detail: `${sessions.length} sessions match now, not ${body.expected}.` }) });
      deletedSessionIds.push(...sessions.map((x: any) => x.id));
      return route.fulfill(okJson({ deleted: sessions.length }));
    }
    if (req.method() === 'POST' && /\/api\/sessions\/[^/]+\/compare\/[^/]+$/.test(new URL(req.url()).pathname)) {
      return route.fulfill(okJson({
        a: { id: 'session-demo', name: 'MAX1000 demo capture' },
        b: { id: 'session-analog', name: 'MAX1000 mixed analog sweep' },
        settings_diff: {}, channel_diffs: [], sample_count_diff: 0,
        identical_digital: false, alignment_offset: 2,
        first_divergence: { a: 420, b: 418 },
        timing_deltas: [{ channel: 'd0', first_edge_delta_samples: 2, mean_period_delta_samples: 0.5, median_period_delta_samples: 1 }],
      }));
    }
    if (req.method() === 'GET' && /\/api\/sessions\/[^/]+\/dashboard$/.test(new URL(req.url()).pathname)) {
      return route.fulfill(okJson({ event_count: 12, error_count: 1, warning_count: 2,
        events_per_second: 4.5, by_type: { uart_byte: 10, decoder_error: 2 },
        timeline: [0, 2, 1, 4, 3], error_timeline: [0, 0, 1, 0, 0],
        bus_health: {
          can: { frames: 3, error_frames: 1, load_pct: 18.4, arbitration_ids: { '42': 2 }, ack_errors: 1, crc_errors: 1 },
          lin: { frames: 2, error_frames: 1, load_pct: 7.2, identifiers: { '7': 2 }, checksum_errors: 1 },
        },
        events: [
          { id: 'ev-1', type: 'uart_byte', label: '0x48 H', severity: 'normal', start_sample: 1200, start_time: 0.0012, end_sample: 1300, end_time: 0.0013 },
          { id: 'ev-2', type: 'decoder_error', label: 'framing error', severity: 'error', start_sample: 2400, start_time: 0.0024, end_sample: 2500, end_time: 0.0025 },
        ] }));
    }
    if (req.method() === 'GET' && /\/api\/sessions\/[^/]+\/eye$/.test(new URL(req.url()).pathname)) {
      const eyeUrl = new URL(req.url());
      const baud = Number(eyeUrl.searchParams.get('baud')) || 115200;
      // A deterministic open-eye fixture: stable high/low rails with short
      // transitions at the UI boundaries, rather than a diagonal stripe that
      // can look like a barber pole while still producing a visible canvas.
      const grid = Array.from({ length: 64 }, (_, y) => Array.from({ length: 160 }, (_, x) => {
        const rail = (y >= 10 && y <= 14) || (y >= 49 && y <= 53);
        const transition = (x < 16 || x >= 144) && y >= 14 && y <= 49;
        return rail ? 8 : transition ? 4 : 0;
      }));
      return route.fulfill(okJson({ channel: 'd0', baud, unit_samples: 125000 / baud, traces: 24, grid }));
    }
    if (req.method() === 'GET' && /\/api\/sessions\/[^/]+\/timing-suspects$/.test(new URL(req.url()).pathname)) {
      return route.fulfill(okJson({ channel: 'd0', median_samples: 10, mad_samples: 0, threshold_samples: 5,
        count: 1, suspects: [{ start_sample: 800, end_sample: 840, level: 1, duration_samples: 40, expected_samples: 10 }] }));
    }
    if (req.method() === 'GET' && /\/api\/sessions\/[^/]+\/measurements\/results$/.test(new URL(req.url()).pathname)) {
      return route.fulfill(okJson({ measurements: makeSession().measurements }));
    }
    if (req.method() === 'GET' && /\/api\/sessions\/[^/]+\/raw$/.test(new URL(req.url()).pathname)) {
      // Honor the start/end query params (client.rawWindow) so paging in the
      // raw inspector actually moves the window; values are a function of the
      // absolute sample index so successive pages differ.
      const rawUrl = new URL(req.url());
      const start = Math.max(0, Number(rawUrl.searchParams.get('start')) || 0);
      const end = Math.max(start + 1, Number(rawUrl.searchParams.get('end')) || start + 64);
      const count = Math.min(end - start, 8192);
      const digital_packed = Array.from({ length: count }, (_, i) => ((start + i) * 3) & 0xffff);
      return route.fulfill(okJson({ start, end, count, digital_packed }));
    }
    if (req.method() === 'GET' && /\/api\/sessions\/[^/]+\/(spectrum|spectrogram|correlation|envelope|threshold-sweep|event-correlation)$/.test(new URL(req.url()).pathname)) {
      const endpoint = new URL(req.url()).pathname.split('/').pop();
      if (endpoint === 'spectrum') return route.fulfill(okJson({ freqs: [0, 1_000, 2_000], magnitude: [0.2, 1.0, 0.4], peaks: [{ frequency_hz: 1_000, magnitude: 1.0 }] }));
      if (endpoint === 'spectrogram') return route.fulfill(okJson({ freqs: [0, 1_000], times: [0, 1], magnitude: [[0.2, 0.8], [0.4, 1.0]] }));
      if (endpoint === 'correlation') return route.fulfill(okJson({ delay_s: 0.000002, correlation: 0.875 }));
      if (endpoint === 'envelope') return route.fulfill(okJson({ min: [0.1, 0.2], max: [0.8, 0.9] }));
      if (endpoint === 'threshold-sweep') return route.fulfill(okJson({ levels: [{ level: 1.2, rising_edges: 4, frequency_hz: 125 } ] }));
      return route.fulfill(okJson({ threshold: 0.5, pairs: [{ analog_edge: 10, digital_edge: 12, lag_samples: 2 }] }));
    }
    if (req.method() === 'GET' && /\/api\/sessions\/[^/]+\/markers$/.test(new URL(req.url()).pathname)) {
      return route.fulfill(okJson({ markers: fixtureMarkers }));
    }
    if (req.method() === 'POST' && /\/api\/sessions\/[^/]+\/markers$/.test(new URL(req.url()).pathname)) {
      const body = req.postDataJSON() as Json;
      const marker = { id: 'marker-fixture', sample: Number(body.sample ?? 0),
        label: body.label ?? 'fixture', note: '', kind: 'bookmark' };
      fixtureMarkers.push(marker);
      return route.fulfill(okJson(marker));
    }
    if (req.method() === 'POST' && /\/api\/sessions\/[^/]+\/decoders$/.test(new URL(req.url()).pathname)) {
      const body = req.postDataJSON() as Json;
      addedDecoder = { id: 'dec-added', decoder_id: body.decoder_id ?? 'uart',
        name: '', enabled: true, channels: body.channels ?? { rx: 'd0' },
        settings: body.settings ?? { baud: 115200 }, region: body.region ?? null,
        status: 'done', error: null, event_count: 3, warning_count: 0,
        quality_score: 1 };
      return route.fulfill(okJson(addedDecoder));
    }
    if (req.method() === 'POST' && /\/api\/sessions\/[^/]+\/export\/(csv|json|vcd|pulseview|npz|report|pdf)$/.test(new URL(req.url()).pathname)) {
      const format = new URL(req.url()).pathname.split('/').pop() ?? 'export';
      return route.fulfill({ status: 200, contentType: format === 'report' ? 'text/html' : (format === 'pdf' ? 'application/pdf' : 'application/octet-stream'),
        headers: { 'Content-Disposition': `attachment; filename="fixture.${format === 'report' ? 'html' : format}"` }, body: `fixture ${format}` });
    }
    if (matches('GET', req, '/api/logs')) return route.fulfill(okJson({ logs: [] }));
    if (matches('GET', req, '/api/diagnostics')) return route.fulfill(okJson({ lan_urls: ['http://127.0.0.1:4173', 'http://192.168.0.10:4173'] }));
    if (matches('GET', req, '/api/capture/scenarios')) return route.fulfill(okJson({ scenarios: [
      { id: 'demo_mixed', name: 'Demo mixed' }, { id: 'uart', name: 'UART' },
      { id: 'i2c', name: 'I2C' }, { id: 'i2c_nack', name: 'I2C NACK' },
      { id: 'spi', name: 'SPI' }, { id: 'rs485', name: 'RS-485' },
      { id: 'onewire', name: '1-Wire' }, { id: 'manchester', name: 'Manchester' },
      { id: 'differential_manchester', name: 'Differential Manchester' },
      { id: 'nrz', name: 'NRZ' }, { id: 'ps2', name: 'PS/2' },
      { id: 'midi', name: 'MIDI' }, { id: 'lin', name: 'LIN' },
      { id: 'swd', name: 'SWD' }, { id: 'uart_fault', name: 'UART parity fault' },
      { id: 'pwm_fault', name: 'PWM shortened pulse' },
      { id: 'capture_start_failure', name: 'Capture start failure' },
    ] }));
    if (matches('POST', req, '/api/capture/start')) {
      // Fixture failure scenario: reject the start so the UI's ApiError path
      // (client.ts throws ApiError with the response detail) surfaces a toast.
      // Any other scenario falls through to the 404 handler below, matching
      // the previous behavior exactly.
      const body = req.postDataJSON() as { settings?: { mock_scenario?: string | null } };
      if (body.settings?.mock_scenario === 'capture_start_failure') {
        return route.fulfill(okJson({
          detail: 'Capture failed: mock capture rejected by fixture scenario (capture_start_failure)',
        }, 500));
      }
    }
    if (matches('POST', req, '/api/capture/settings/validate')) return route.fulfill(okJson({ findings: [] }));
    if (matches('POST', req, '/api/control/acquire')) {
      if (denyAcquire) {
        // Backend shape (backend/app/api/status.py): { acquired, **info }.
        // SettingsPage toasts 'Another client holds control' when acquired is
        // false; a non-2xx would throw ApiError and render nothing there.
        return route.fulfill(okJson({ acquired: false, holder: 'other', holder_name: 'Other Client', acquired_at: 1_725_000_000 }));
      }
      return route.fulfill(okJson({ acquired: true }));
    }
    if (matches('POST', req, '/api/control/release')) return route.fulfill(okJson({ released: true }));

    if (matches('GET', req, '/api/generator/capabilities')) {
      return route.fulfill(okJson({ protocols: ['uart', 'rs485', 'i2c', 'spi', 'swd', 'bitbang'], routes: [
        { protocol: 'uart', name: 'UART TX', available: true, physical: false,
          outputs: { tx: 'd0' }, features: ['capture_loopback'], detail: 'fixture route' },
        { protocol: 'rs485', name: 'RS-485 A/B + DE', available: true, physical: false,
          outputs: { a: 'd1', b: 'd0', de: 'd2' }, features: ['de_timing', 'direction_changes'], detail: 'fixture route' },
        { protocol: 'spi', name: 'SPI SCLK/MOSI/MISO/CS', available: true, physical: false,
          outputs: { sclk: 'd4', mosi: 'd5', miso: 'd6', cs: 'd7' }, features: ['cs', 'miso'], detail: 'fixture route' },
        { protocol: 'swd', name: 'SWD transaction fixture', available: true, physical: false,
          outputs: { swclk: 'd0', swdio: 'd1' }, features: ['transaction_capture'], detail: 'fixture route' },
      ], status: { busy: false, running: false, supported: true, detail: 'fixture ready' } }));
    }
    if (matches('GET', req, '/api/generator/bitbang/presets')) return route.fulfill(okJson({ presets: ['idle', 'pulse', 'square', 'alternating', 'counter', 'walking', 'prbs'] }));
    if (matches('POST', req, '/api/generator/preview')) return route.fulfill(okJson({ symbols: [3, 0, 1, 2], count: 4, duration_s: 0.0004, tx_levels: [1, 0, 1, 0], clock_levels: [1, 0, 0, 1] }));
    if (matches('POST', req, '/api/generator/sweep-preview')) return route.fulfill(okJson({ count: 3, passed: 3, failed: 0,
      rows: [{ protocol: 'bitbang', status: 'ok' }, { protocol: 'bitbang', status: 'ok' }, { protocol: 'bitbang', status: 'ok' }] }));
    if (matches('POST', req, '/api/generator/sweep-capture')) return route.fulfill(okJson({ count: 2, requested_count: 2, passed: 2, failed: 0,
      rows: [{ protocol: 'bitbang', status: 'passed', passed: true, session_id: 'session-demo' },
        { protocol: 'bitbang', status: 'passed', passed: true, session_id: 'session-demo-2' }] }));
    if (matches('POST', req, '/api/generator/sweep') || matches('GET', req, '/api/generator/sweep')) {
      if (req.method() === 'GET') return route.fulfill(okJson({ id: 0, state: 'idle', reason: '', seq: 0, cells: [] }));
      const body = req.postDataJSON() as { axes: Array<{ values: number[] }> };
      const [x, y] = body.axes;
      const cells = y.values.flatMap((baud, row) => x.values.map((error, column) => {
        const ok = Math.abs(error) <= 5;
        return { x: column, y: row, index: row * x.values.length + column,
          requested: { baud, capture_rate: 2000000, rx_error_pct: error, data_len: 6 },
          actual: { baud, capture_rate: 2000000, rx_baud: baud * (1 + error / 100) },
          runs: 1, passes: ok ? 1 : 0, errors: 0, status: ok ? 'ok' : 'fail', detail: ok ? '' : 'framing error at byte 0',
          session_id: ok ? null : 'session-demo' };
      }));
      return route.fulfill(okJson({ id: 1, state: 'done', reason: '', seq: 1, protocol: 'uart', repeats: 1, axes: body.axes,
        cells, runs_done: cells.length, runs_total: cells.length, captures_done: 4, captures_total: 4 }));
    }
    if (matches('GET', req, '/api/generator/status')) return route.fulfill(okJson({ busy: false, running: false, supported: true, detail: 'fixture ready' }));
    if (matches('POST', req, '/api/generator/send')) {
      const body = req.postDataJSON() as Json;
      if ((body.config as Json | undefined)?.protocol === 'swd') {
        return route.fulfill(okJson({ passed: true, sent_hex: '', decoded_hex: '', detail: 'PASS - captured and decoded 1 SWD transaction(s)', session_id: 'session-demo' }));
      }
      return route.fulfill(okJson({ passed: true, sent_hex: '48656c6c6f21', decoded_hex: '48656c6c6f21', detail: 'fixture loopback', session_id: 'session-demo' }));
    }
    if (matches('POST', req, '/api/generator/self-test')) return route.fulfill(okJson({ passed: true, sent_hex: '48656c6c6f21', decoded_hex: '48656c6c6f21', detail: 'fixture self-test' }));
    if (matches('POST', req, '/api/generator/configure')) return route.fulfill(okJson({ ok: true }));
    if (matches('POST', req, '/api/generator/start')) return route.fulfill(okJson({ ok: true }));
    if (matches('POST', req, '/api/generator/stop')) return route.fulfill(okJson({ ok: true }));

    if (matches('GET', req, '/api/mil/max6675/status')) return route.fulfill(okJson(max6675Status()));
    // The GP8600 pattern panel polls this while mounted, whichever app is open.
    if (matches('GET', req, '/api/mil/gp8600/status')) return route.fulfill(okJson({
      running: false, points: 6, min_frequency_hz: 0.1, max_frequency_hz: 396, mock: true,
      presets: {
        sine: [0, 0.25, 0.75, 1, 0.75, 0.25], triangle: [0, 1 / 3, 2 / 3, 1, 2 / 3, 1 / 3],
        sawtooth: [0, 0.2, 0.4, 0.6, 0.8, 1], square: [0, 0, 0, 1, 1, 1], pulse: [1, 0, 0, 0, 0, 0],
      },
    }));
    if (matches('PUT', req, '/api/mil/max6675/config')) {
      if (max6675.running) return route.fulfill(okJson({ detail: 'Stop logging before changing the MAX6675 configuration' }, 409));
      const body = req.postDataJSON() as { interval_s: number; channels: Json[]; bus?: Json; stop_after_s?: number | null; auto_resume?: boolean; auto_reconnect?: boolean };
      max6675.interval_s = body.interval_s;
      max6675.channels = body.channels;
      max6675.bus = body.bus ?? null;
      max6675.stopAfter = body.stop_after_s ?? null;
      max6675.autoResume = body.auto_resume ?? true;
      max6675.autoReconnect = body.auto_reconnect ?? true;
      return route.fulfill(okJson(max6675Status()));
    }
    if (matches('GET', req, '/api/mil/max6675/notes')) return route.fulfill(okJson({ notes: max6675.notes }));
    if (matches('POST', req, '/api/mil/max6675/notes')) {
      const text = String((req.postDataJSON() as { text?: unknown }).text ?? '').trim();
      if (text.length < 1 || text.length > 200) return route.fulfill(okJson({ detail: 'Note must be 1-200 characters' }, 422));
      // Notes sit at the newest logged time so they fall inside the default graph window.
      const note = { t: max6675.rows.length ? (max6675.rows[max6675.rows.length - 1] as Json).t : 1_700_000_000, text };
      max6675.notes.push(note);
      return route.fulfill(okJson(note));
    }
    if (matches('POST', req, '/api/mil/max6675/read')) {
      max6675.last = [{ temp_c: 21.25, status: 'ok' }, null, null, null];
      return route.fulfill(okJson({ t: 1_700_000_000, readings: max6675.last }));
    }
    if (matches('POST', req, '/api/mil/max6675/start')) {
      max6675.running = true;
      return route.fulfill(okJson(max6675Status()));
    }
    if (matches('POST', req, '/api/mil/max6675/stop')) {
      max6675.running = false;
      return route.fulfill(okJson(max6675Status()));
    }
    if (matches('POST', req, '/api/mil/max6675/clear')) {
      max6675.rows = [];
      max6675.nextSeq = 0;
      max6675.last = [null, null, null, null];
      max6675.alarmEvents = [];
      max6675.alarmState = [null, null, null, null];
      max6675.notes = [];
      return route.fulfill(okJson(max6675Status()));
    }
    if (matches('GET', req, '/api/mil/max6675/data')) {
      // While logging, each poll adds one or two rows so the graph grows.
      if (max6675.running) {
        for (let i = 0; i < 1 + (max6675.nextSeq % 2); i += 1) appendMax6675Row();
      }
      const since = Number(new URL(req.url()).searchParams.get('since') ?? 0);
      const rows = max6675.rows.filter((row) => row.seq >= since);
      return route.fulfill(okJson({ next_seq: max6675.nextSeq, dropped_rows: 0, rows }));
    }
    if (matches('GET', req, '/api/mil/max6675/export.csv')) {
      return route.fulfill({ status: 200, contentType: 'text/csv', body: 'seq,t,channel_1_c\n' });
    }
    if (matches('GET', req, '/api/mil/presets')) return route.fulfill(okJson({ presets: [
      { id: 'modbus-rtu-demo', name: 'Modbus RTU demo', protocol: 'modbus_uart', description: 'Fixture preset', source: 'tests' },
    ] }));
    if (matches('GET', req, '/api/mil/status')) return route.fulfill(okJson({
      loaded: false,
      running: false,
      config: null,
      preset_id: null,
      last_error: null,
      events: [],
    }));
    if (matches('POST', req, '/api/mil/load')) {
      return route.fulfill(okJson({
        loaded: true,
        running: false,
        preset_id: 'modbus-rtu-demo',
        last_error: null,
        events: [],
        config: {
          name: 'Modbus RTU Demo',
          protocol: 'modbus_uart',
          description: 'Fixture preset',
          trigger: {
            mode: 'modbus_frame',
            rx_pin: 0,
            tx_pin: 1,
            baud: 115200,
            data_bits: 8,
            parity: 'none',
            stop_bits: 1,
            rs485_de_pin: null,
            frame_gap_chars: 3.5,
          },
          timing: {
            response_delay_us: 1000,
            inter_byte_gap_us: 0,
            jitter_us: 0,
          },
          capture: {
            mode: 'auto',
            sample_rate: 14_000_000,
            max_response_bytes: 64,
            manual_post_packet_us: 1000,
            extra_digital_channels: [],
          },
          unit_id: 17,
          registers: [
            { address: 256, name: 'status', width: 16, access: 'ro', value: 1, response_hex: '0042', description: 'Status register' },
          ],
          default_response_hex: '0042',
          notes: ['fixture'],
        },
      }));
    }
    if (req.method() === 'POST' && /\/api\/sessions\/[^/]+\/trigger-search$/.test(path)) {
      return route.fulfill(okJson({ sample: 2400, time_s: 0.0024, event_count: 1, execution: 'post_capture',
        event: { start_sample: 2400, end_sample: 2500 },
        scopes: [{ decoder_id: 'dec-fixture', start_sample: 2300, end_sample: 2600, event_count: 1 }] }));
    }
    if (matches('POST', req, '/api/mil/start')) {
      return route.fulfill(okJson({
        loaded: true,
        running: true,
        preset_id: 'modbus-rtu-demo',
        last_error: null,
        events: [],
      }));
    }
    if (matches('POST', req, '/api/mil/stop')) {
      return route.fulfill(okJson({
        loaded: true,
        running: false,
        preset_id: 'modbus-rtu-demo',
        last_error: null,
        events: [],
      }));
    }
    if (matches('POST', req, '/api/mil/transaction')) {
      return route.fulfill(okJson({
        request_hex: '110301000002c767',
        response_hex: '1103040042004300',
        detail: 'fixture transaction',
        register_address: 256,
        action: 'response',
        session_id: 'session-demo',
      }));
    }

    if (matches('POST', req, '/api/diagnostics/mock-capture')) {
      const body = req.postDataJSON() as { scenario?: string; analog?: boolean };
      return route.fulfill(okJson({ started: true, scenario: body.scenario ?? 'demo_mixed', analog: !!body.analog }));
    }
    if (matches('GET', req, '/api/sessions/session-demo')) {
      const session = makeSession();
      if (suggestDecoders) session.decoders = [];
      if (addedDecoder) session.decoders.push(addedDecoder);
      return route.fulfill(okJson(session));
    }
    if (matches('GET', req, '/api/sessions/session-demo/decoder-suggestions')) {
      return route.fulfill(okJson({ suggestions: suggestDecoders ? [{
        decoder_id: 'uart', name: 'UART', channels: { rx: 'd3' },
        settings: { baud: 9600, auto_baud: false, idle_level: 1 }, confidence: 0.93,
        reason: 'Idle-high line with 104 \u00b5s bits on d3 (9600 Bd); a test decode read 40 bytes with no framing errors.',
      }] : [] }));
    }
    if (matches('GET', req, '/api/sessions/session-demo/metadata')) {
      return route.fulfill(okJson({ num_samples: 100_000, sample_rate: 1_000_000 }));
    }
    if (matches('GET', req, '/api/sessions/session-demo/overview')) {
      return route.fulfill({
        status: 200,
        contentType: 'application/octet-stream',
        body: Buffer.from(buildMsawBuffer('overview')),
      });
    }
    if (matches('GET', req, '/api/sessions/session-demo/waveform')) {
      return route.fulfill({
        status: 200,
        contentType: 'application/octet-stream',
        body: Buffer.from(buildMsawBuffer('lod')),
      });
    }
    if (path === '/api/sessions/session-demo/decoders/dec-fixture/table') {
      return route.fulfill(okJson(makeDecoderRows()));
    }
    if (path === '/api/sessions/session-demo/decoder-events') {
      return route.fulfill(okJson({ events: makeDecoderRows().events }));
    }
    if (path === '/api/sessions/session-demo/decoders/dec-fixture/annotations') {
      return route.fulfill(okJson({ events: makeDecoderRows().events, truncated: false }));
    }
    if (matches('GET', req, '/api/sessions/session-analog')) return route.fulfill(okJson(makeAnalogSession()));
    if (matches('GET', req, '/api/sessions/session-analog/metadata')) {
      return route.fulfill(okJson({ num_samples: 50_000, sample_rate: 125_000 }));
    }
    if (matches('GET', req, '/api/sessions/session-analog/overview')) {
      return route.fulfill({
        status: 200,
        contentType: 'application/octet-stream',
        body: Buffer.from(buildMixedAnalogBuffer('overview')),
      });
    }
    if (matches('GET', req, '/api/sessions/session-analog/waveform')) {
      return route.fulfill({
        status: 200,
        contentType: 'application/octet-stream',
        body: Buffer.from(buildMixedAnalogBuffer('lod')),
      });
    }
    if (matches('GET', req, '/api/sessions/session-accel')) return route.fulfill(okJson(makeAccelSession()));
    if (matches('GET', req, '/api/sessions/session-accel/metadata')) {
      return route.fulfill(okJson({ num_samples: 32_000, sample_rate: 2_000_000 }));
    }
    if (matches('GET', req, '/api/sessions/session-accel/overview')) {
      return route.fulfill({
        status: 200,
        contentType: 'application/octet-stream',
        body: Buffer.from(buildAccelBuffer('overview')),
      });
    }
    if (matches('GET', req, '/api/sessions/session-accel/waveform')) {
      return route.fulfill({
        status: 200,
        contentType: 'application/octet-stream',
        body: Buffer.from(buildAccelBuffer('lod')),
      });
    }
    if (path === '/api/sessions/session-accel/decoders/dec-accel/table') {
      return route.fulfill(okJson(makeAccelDecoderRows()));
    }
    if (path === '/api/sessions/session-accel/decoder-events') {
      return route.fulfill(okJson({ events: makeAccelDecoderRows().events }));
    }
    if (path === '/api/sessions/session-accel/decoders/dec-accel/annotations') {
      return route.fulfill(okJson({ events: makeAccelDecoderRows().events, truncated: false }));
    }
    if (path === '/api/sessions/session-analog/decoders/dec-fixture/table') {
      return route.fulfill(okJson(makeDecoderRows()));
    }
    if (path === '/api/sessions/session-analog/decoder-events') {
      return route.fulfill(okJson({ events: makeDecoderRows().events }));
    }
    if (path === '/api/sessions/session-analog/decoders/dec-fixture/annotations') {
      return route.fulfill(okJson({ events: makeDecoderRows().events, truncated: false }));
    }

    if (matches('POST', req, '/api/diagnostics/debug-bundle')) return route.fulfill(okText('mock zip', 200));

    return route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: `Unhandled ${req.method()} ${path}` }) });
  });
}

/** The tracked images the docs use are only rewritten on request
 *  (UPDATE_SCREENSHOTS=1); an ordinary run writes to the ignored folder. */
export function screenshotsDir() {
  return process.env.UPDATE_SCREENSHOTS
    ? 'test-results/screenshots' : 'test-results/playwright/screenshots';
}
