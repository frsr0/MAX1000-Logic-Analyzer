import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api/client';
import { TRIGGER_LABELS } from './TriggerPanel';
import { useApp } from '../state/appStore';
import { plural } from '../format/plural';
import {
  carryOverFor, hasCustomChannelSetup, readKeepChannels, readKeepDecoders, writeKeepChannels, writeKeepDecoders,
} from '../state/carryOver';
import {
  ANALOG_MODES, ANALOG_ONLY_MODES, LIVE_MODES, MODES, SOURCE_LABELS,
  type CaptureMode, type CaptureSource,
} from '../state/captureModes';

const DIGITAL_FAST_DEPTH = 1024;
const DIGITAL_SDRAM_DEPTH = 4_194_304;
const DIGITAL_RATES = [10e3, 100e3, 500e3, 1e6, 1.25e6, 2e6, 2.5e6, 5e6, 10e6, 12.5e6, 20e6, 50e6, 100e6, 200e6];
// Live capture streams the SDRAM ring with uncompressed readback and keeps
// every sample only while the host link keeps up: about 1.5 M words/s.
// 16-channel words carry 1.5 MS/s; packed narrow words carry 16 / lanes
// samples of 1, 2, 4 or 8 adjacent channels, so 24, 12, 6 or 3 MS/s.
const DIGITAL_LIVE_MAX_RATE = 1.5e6;
// Those ceilings are offered only in Live.
const LIVE_RATES = [...DIGITAL_RATES, 1.5e6, 3e6, 6e6, 12e6, 24e6].sort((a, b) => a - b);
const DIGITAL_LIVE_RATES = LIVE_RATES.filter((rate) => rate <= DIGITAL_LIVE_MAX_RATE);
// Fast Live compresses the 16-channel readback. The backend samples at 1.25 to
// 1.5 MHz when the signals are too busy for that.
const FAST_LIVE_MAX_RATE = 5e6;
// 4 MHz is offered only here.
const FAST_LIVE_RATES = [...LIVE_RATES.filter((rate) => rate < 4e6), 4e6, FAST_LIVE_MAX_RATE];
const NARROW_LIVE_MAX_RATE = 24e6;
const NARROW_LANE_COUNTS = [1, 2, 4, 8];

// Smallest aligned group of 1, 2, 4 or 8 channels holding every channel
// (the FPGA packs aligned groups), or null when there are none or they span
// both halves.
function narrowGroup(channels: number[]): { base: number; lanes: number } | null {
  if (channels.length === 0) return null;
  const lo = Math.min(...channels);
  const hi = Math.max(...channels);
  for (const lanes of NARROW_LANE_COUNTS) {
    const base = lo - (lo % lanes);
    if (hi < base + lanes) return { base, lanes };
  }
  return null;
}

function narrowLanes(channels: number[]) {
  return narrowGroup(channels)?.lanes ?? 1;
}

function narrowGroupChannels(base: number, lanes: number) {
  return Array.from({ length: lanes }, (_, i) => base + i);
}

function narrowGroupLabel(base: number, lanes: number) {
  return lanes === 1 ? `D${base}` : `D${base}–D${base + lanes - 1}`;
}
const DIGITAL_DEPTHS = [1024, 10_000, 50_000, 100_000, 250_000, 500_000, 1_048_576, 2_097_152, DIGITAL_SDRAM_DEPTH];
// The ADC writes one frame per conversion whatever rate is requested, so the
// analog time base is the ADC's own rate. Before image generation 7 it was
// 99.4 kS/s for one channel, half of that for the three-word mixed frame and a
// quarter per lane for packed four-channel. Generation 7 (image feature
// fast_adc) converts at 9.92 MHz / 10 = 992.08 kS/s and keeps one frame in N,
// so the one-channel and mixed rates are exact divisions of that.
const MIXED_RATES = [49.7e3];
const ANALOG_FAST_RATES = [99.4e3];
const ANALOG_ALL_RATES = [24.85e3];
const FAST_ADC_RATE = 992_080;
// Ascending, like every rate list here: the last entry is the default.
const FAST_ANALOG_FAST_RATES = [10, 4, 2, 1].map((n) => FAST_ADC_RATE / n);
const FAST_MIXED_RATES = [20, 8, 4, 2].map((n) => FAST_ADC_RATE / n);
// Live mixed carries three words per frame, so the full scan rate is 1.49 M
// words/s, just inside the 1.5 M words/s gap-free link budget.
const FAST_ANALOG_ALL_RATES = [FAST_ADC_RATE / 4];
// Two-channel analog (generation 8, image feature packed_pair): the packed
// sweep converts the two inputs alternately, half the ADC rate each.
const PAIR_RATES = [FAST_ADC_RATE / 2];
// Packed lanes as named in four-channel mode: a1..a4.
const PAIR_INPUTS = [
  { channel: 1, label: 'a1 · AIN3' },
  { channel: 2, label: 'a2 · AIN1' },
  { channel: 3, label: 'a3 · AIN4' },
  { channel: 4, label: 'a4 · AIN6' },
];
const ANALOG_DEPTHS = [1024, 10_000, 50_000, 100_000, 250_000];
const ROLLING_WINDOW_SECONDS = [
  100e-6, 500e-6, 1e-3, 5e-3, 10e-3, 50e-3,
  100e-3, 500e-3, 1, 5,
];
const ALL_DIGITAL = Array.from({ length: 16 }, (_, i) => i);
const NO_DIGITAL: number[] = [];

const READBACK_CHOICES = [
  { codec: 'rle', label: 'RLE',
    title: 'Run-length encoding: fastest for logic signals (recommended)' },
  { codec: 'delta_rle', label: 'Delta + RLE',
    title: 'Delta + RLE: only for numeric buses that change in small steps, e.g. counters or parallel ADC data' },
  { codec: 'raw', label: 'Uncompressed', title: 'No compression' },
] as const;

type Acquisition = 'single' | 'live';


const SOURCES: {
  source: CaptureSource;
  label: string;
  detail: string;
  channels: string;
  // Image feature the source needs; it is hidden without it.
  needs?: string;
}[] = [
  {
    source: 'digital',
    label: SOURCE_LABELS.digital,
    detail: '16 inputs, up to 200 MHz, deep SDRAM reads up to 4,194,304 samples',
    channels: 'D0-D15',
  },
  {
    source: 'mixed',
    label: SOURCE_LABELS.mixed,
    detail: '16 digital + two packed ADC results, time-correlated at the scan frame rate',
    channels: 'D0-D15 + ADC1/AIN3, ADC2/AIN1',
  },
  {
    source: 'digital_narrow',
    label: SOURCE_LABELS.digital_narrow,
    detail: '1, 2, 4 or 8 adjacent lines packed for faster gap-free live capture and longer single captures',
    channels: '1-8 adjacent lines',
  },
  {
    source: 'analog_fast',
    label: SOURCE_LABELS.analog_fast,
    detail: 'One analog input of your choice at the highest ADC rate',
    channels: '1 of AIN3, AIN1, AIN4, AIN6',
  },
  {
    source: 'analog_pair',
    label: SOURCE_LABELS.analog_pair,
    detail: 'Two analog inputs sampled alternately at half the ADC rate each, gap-free live',
    channels: '2 of AIN3, AIN1, AIN4, AIN6',
    needs: 'packed_pair',
  },
  {
    source: 'analog_all',
    label: SOURCE_LABELS.analog_all,
    detail: 'Four physical analog inputs captured together at the scan rate',
    channels: 'AIN3, AIN1, AIN4, AIN6',
  },
];

function modeForSource(source: CaptureSource, acq: Acquisition): CaptureMode {
  switch (source) {
    case 'digital':
      return acq === 'live' ? 'rolling' : 'single';
    case 'digital_narrow':
      return acq === 'live' ? 'digital_narrow' : 'digital_narrow_single';
    case 'mixed':
      return acq === 'live' ? 'mixed_continuous' : 'mixed';
    case 'analog_fast':
      return acq === 'live' ? 'analog_continuous' : 'analog_fast';
    case 'analog_pair':
      return acq === 'live' ? 'analog_pair_continuous' : 'analog_pair';
    case 'analog_all':
      return acq === 'live' ? 'analog_all_continuous' : 'analog_all';
  }
}

function sourceForMode(mode: CaptureMode): CaptureSource {
  return MODES[mode]?.source ?? 'digital';
}

function acquisitionForMode(mode: CaptureMode): Acquisition {
  return LIVE_MODES.includes(mode) ? 'live' : 'single';
}

function formatRate(rate: number) {
  return rate >= 1e6 ? `${+(rate / 1e6).toFixed(3)} MHz` : `${+(rate / 1e3).toFixed(3)} kHz`;
}

function formatWindow(seconds: number) {
  if (seconds >= 1) return `${seconds.toFixed(seconds >= 5 ? 0 : 1)} s`;
  if (seconds >= 1e-3) {
    const ms = seconds * 1e3;
    return `${ms.toFixed(ms >= 10 ? 0 : 1)} ms`;
  }
  return `${(seconds * 1e6).toFixed(0)} us`;
}

function samplesForWindow(sampleRate: number, seconds: number) {
  return Math.max(1, Math.round(sampleRate * seconds));
}

function formatDroppedSamples(value: number | null) {
  if (value === null) return 'unknown';
  return value >= 0xFFFF ? '65535+' : value.toLocaleString();
}

// `lanes` is the packed narrow lane count (1, 2, 4 or 8); other modes ignore it.
function maxWindowSamplesForMode(mode: CaptureMode, lanes = 1) {
  if (mode === 'digital_narrow') return DIGITAL_SDRAM_DEPTH * (16 / lanes);
  return DIGITAL_SDRAM_DEPTH;
}

function windowOptionsForMode(mode: CaptureMode, sampleRate: number, lanes = 1) {
  const maxSamples = maxWindowSamplesForMode(mode, lanes);
  return ROLLING_WINDOW_SECONDS.filter((seconds) => samplesForWindow(sampleRate, seconds) <= maxSamples);
}

function nearestWindowSeconds(samples: number, sampleRate: number, mode: CaptureMode, lanes = 1) {
  return nearestWindowSecondsForDuration(samples / Math.max(1, sampleRate), sampleRate, mode, lanes);
}

function nearestWindowSecondsForDuration(durationSeconds: number, sampleRate: number, mode: CaptureMode,
  lanes = 1) {
  const options = windowOptionsForMode(mode, sampleRate, lanes);
  return options.reduce((best, value) => (
    Math.abs(value - durationSeconds) < Math.abs(best - durationSeconds) ? value : best
  ), options[0]);
}

// `fastAdc`: the image converts at 992 kS/s and decimates (generation 7).
function rateOptionsForMode(mode: CaptureMode, lanes = 1, fastAdc = false, fastLive = false) {
  if (mode === 'analog_fast' || mode === 'analog' || mode === 'analog_continuous') {
    return fastAdc ? FAST_ANALOG_FAST_RATES : ANALOG_FAST_RATES;
  }
  if (mode === 'analog_all' || mode === 'analog_all_continuous') {
    return fastAdc ? FAST_ANALOG_ALL_RATES : ANALOG_ALL_RATES;
  }
  if (mode === 'analog_pair' || mode === 'analog_pair_continuous') return PAIR_RATES;
  if (mode === 'mixed' || mode === 'mixed_continuous') return fastAdc ? FAST_MIXED_RATES : MIXED_RATES;
  if (mode === 'digital_narrow') return LIVE_RATES.filter((rate) => rate <= NARROW_LIVE_MAX_RATE / lanes);
  if (LIVE_MODES.includes(mode)) return fastLive ? FAST_LIVE_RATES : DIGITAL_LIVE_RATES;
  return DIGITAL_RATES;
}

function depthOptionsForMode(mode: CaptureMode, lanes = 1) {
  if (mode === 'digital_narrow_single') {
    // 2, 4, 8 and 16 times the SDRAM depth, as far as this many lanes pack.
    const packed = [2, 4, 8, 16].filter((n) => n <= 16 / lanes).map((n) => n * DIGITAL_SDRAM_DEPTH);
    return [...DIGITAL_DEPTHS, ...packed];
  }
  if (!ANALOG_MODES.includes(mode)) return DIGITAL_DEPTHS;
  // One packed capture (four- and two-channel analog) ends after about 21 ms,
  // but the backend reads a longer untriggered one from the ring stream, and
  // warns when it cannot. So every analog depth is offered.
  return ANALOG_DEPTHS;
}

// The smallest offered depth that holds *samples*, else the deepest.
function fitDepth(samples: number, depths: number[]) {
  return depths.find((depth) => depth >= samples) ?? depths[depths.length - 1];
}

function labelForMode(mode: CaptureMode) {
  const src = SOURCES.find((s) => s.source === sourceForMode(mode))!;
  return acquisitionForMode(mode) === 'live' ? `${src.label} (live)` : src.label;
}

// `packedStream`: the image can stream four-channel analog Live gap-free
// (generation 6); older images repeat short captures.
function hardwareSummary(mode: CaptureMode, packedStream = false, compressed = false) {
  switch (mode) {
    case 'single':
      return 'Deep digital capture uses the full 16-channel probe pool and SDRAM readback.';
    case 'rolling':
    case 'continuous':
      return compressed
        ? 'Fast Live streams the SDRAM ring compressed, up to 5 MHz on 16 channels.'
        : 'Live digital capture streams the SDRAM ring uncompressed and keeps every sample, up to 1.5 MHz on 16 channels.';
    case 'digital_narrow':
      return 'Packed narrow mode streams 1, 2, 4 or 8 adjacent lines live without gaps, up to 24, 12, 6 or 3 MHz.';
    case 'digital_narrow_single':
      return 'Packed narrow mode captures 1, 2, 4 or 8 adjacent lines once, up to 200 MHz and '
        + '16, 8, 4 or 2 times the 16-channel depth.';
    case 'mixed':
    case 'mixed_continuous':
      return 'Mixed mode captures 16 digital bits plus ADC1/AIN3 and ADC2/AIN1, sampled together at a shared scan frame rate.';
    case 'analog':
    case 'analog_fast':
    case 'analog_continuous':
      return 'High-speed analog captures the chosen analog input at the best ADC rate.';
    case 'analog_all':
      return 'Maximum analog captures the physical MAX1000 analog profile: AIN3, AIN1, AIN4, and AIN6.';
    case 'analog_pair':
    case 'analog_pair_continuous':
      return 'Two-channel analog converts the two chosen inputs alternately, each at half the ADC rate, '
        + 'evenly spaced; live view streams both without gaps.';
    case 'analog_all_continuous':
      return 'Maximum analog captures the physical MAX1000 analog profile: AIN3, AIN1, AIN4, and AIN6. '
        + (packedStream
          ? 'Live view streams all four lanes without gaps.'
          : 'Live view repeats short captures and misses the time between them.');
    default:
      return 'This mode is selected by the MAX1000 hardware profile.';
  }
}

export function CaptureControls({ onEditTrigger }: { onEditTrigger?: () => void } = {}) {
  const { status, captureSettings, setCaptureSettings, toast, controlMode, capabilities, activeSession } = useApp();
  const packedStream = Boolean(capabilities?.image_features?.packed_analog_stream);
  const fastAdc = Boolean(capabilities?.image_features?.fast_adc);
  const imageFeatures = capabilities?.image_features ?? {};
  const [scenarios, setScenarios] = useState<{ id: string; name: string }[]>([]);
  const [findings, setFindings] = useState<{ level: string; message: string }[]>([]);
  const [milRunning, setMilRunning] = useState(false);
  const [accelerometerRunning, setAccelerometerRunning] = useState(false);
  const [name, setName] = useState('');
  // On by default: the next capture re-creates this session's decoders.
  const [keepDecoders, setKeepDecoders] = useState(readKeepDecoders);
  const [keepChannels, setKeepChannels] = useState(readKeepChannels);
  const [job, setJob] = useState<any>(null);
  const validationRequest = useRef(0);
  const jobPollTimer = useRef<number | null>(null);
  const jobPollMounted = useRef(true);
  useEffect(() => {
    jobPollMounted.current = true;
    return () => {
      jobPollMounted.current = false;
      if (jobPollTimer.current !== null) window.clearTimeout(jobPollTimer.current);
    };
  }, []);

  const connected = status?.device_connected ?? false;
  const capturing = status?.capture_state === 'capturing' || status?.capture_state === 'armed';
  const isMock = status?.device_kind === 'mock';
  const hasErrors = findings.some((f) => f.level === 'error');
  const analogMode = ANALOG_MODES.includes(captureSettings.mode as CaptureMode);
  const analogOnlyMode = ANALOG_ONLY_MODES.includes(captureSettings.mode as CaptureMode);
  const rollingMode = LIVE_MODES.includes(captureSettings.mode as CaptureMode);
  const narrowMode = sourceForMode(captureSettings.mode as CaptureMode) === 'digital_narrow';
  const narrowSingle = captureSettings.mode === 'digital_narrow_single';
  const narrowSelection = narrowMode ? narrowGroup(captureSettings.enabled_digital) : null;
  const lanes = narrowMode ? narrowLanes(captureSettings.enabled_digital) : 1;
  // Only 16-channel Live has a fast option; above 1.5 MHz it reads compressed.
  const wideLive = captureSettings.mode === 'rolling' || captureSettings.mode === 'continuous';
  const fastLive = wideLive && captureSettings.fast_live;
  const compressedLive = fastLive && captureSettings.sample_rate > DIGITAL_LIVE_MAX_RATE;
  const rateOptions = useMemo(
    () => rateOptionsForMode(captureSettings.mode as CaptureMode, lanes, fastAdc, fastLive),
    [captureSettings.mode, lanes, fastAdc, fastLive],
  );
  const depthOptions = useMemo(
    () => depthOptionsForMode(captureSettings.mode as CaptureMode, lanes),
    [captureSettings.mode, lanes],
  );
  const windowOptions = useMemo(
    () => windowOptionsForMode(captureSettings.mode as CaptureMode, captureSettings.sample_rate, lanes),
    [captureSettings.mode, captureSettings.sample_rate, lanes],
  );
  const activeModeLabel = labelForMode(captureSettings.mode as CaptureMode);
  const activeWindowSeconds = captureSettings.num_samples / Math.max(1, captureSettings.sample_rate);
  const digitalCompressionMode = !analogMode
    && captureSettings.mode !== 'mixed'
    && captureSettings.mode !== 'mixed_continuous';
  // Live ignores the codec Single has selected: the backend reads it back
  // uncompressed, or RLE for fast Live, which has its own setting.
  // The stored choice is kept so switching back to Single restores it.
  const effectiveSettings = useMemo(
    () => (rollingMode && captureSettings.readback_compression !== 'raw'
      ? { ...captureSettings, readback_compression: 'raw' as const }
      : captureSettings),
    [captureSettings, rollingMode],
  );
  const captureHealth = status?.capture_health;
  const healthAlert = Number(captureHealth?.dropped_samples ?? 0) > 0
    || (captureHealth?.gaps ?? 0) > 0
    || Number(captureHealth?.truncated_captures ?? 0) > 0;

  useEffect(() => {
    if (isMock) api.mockScenarios().then((r) => setScenarios(r.scenarios)).catch(() => {});
    else setScenarios([]);
  }, [isMock, connected]);

  // MIL is a separate control-plane service, so its running state is not
  // part of the hardware capture status snapshot.  Poll just while this
  // panel is mounted so arriving at Capture after starting MIL immediately
  // explains what the Live capture button will do.
  useEffect(() => {
    let alive = true;
    const refreshMil = () => {
      api.milStatus().then((next) => {
        if (alive) setMilRunning(next.running);
      }).catch(() => {
        if (alive) setMilRunning(false);
      });
    };
    refreshMil();
    const timer = window.setInterval(refreshMil, 2000);
    return () => { alive = false; window.clearInterval(timer); };
  }, []);

  useEffect(() => {
    let alive = true;
    const refreshAccelerometer = () => {
      api.milAccelerometerStatus().then((next) => {
        if (alive) setAccelerometerRunning(next.running);
      }).catch(() => {
        if (alive) setAccelerometerRunning(false);
      });
    };
    refreshAccelerometer();
    const timer = window.setInterval(refreshAccelerometer, 2000);
    return () => { alive = false; window.clearInterval(timer); };
  }, []);

  useEffect(() => {
    const request = ++validationRequest.current;
    if (!connected) {
      setFindings([]);
      return;
    }
    const t = setTimeout(() => {
      api.validateSettings(effectiveSettings)
        .then((r) => {
          if (request === validationRequest.current) setFindings(r.findings);
        })
        .catch(() => {
          if (request === validationRequest.current) setFindings([]);
        });
    }, 300);
    return () => clearTimeout(t);
  }, [effectiveSettings, connected]);

  useEffect(() => {
    // Narrow mode needs every enabled channel inside one aligned group of at
    // most 8 (D0-D7 or D8-D15); anything else falls back to D0.
    const narrowSelectionOk = !narrowMode
      || narrowGroup(captureSettings.enabled_digital) !== null;
    const digitalSelectionOk = (!analogOnlyMode
      || captureSettings.enabled_digital.length === 0) && narrowSelectionOk;
    const sampleWindowOk = rollingMode
      ? captureSettings.num_samples <= maxWindowSamplesForMode(captureSettings.mode as CaptureMode, lanes)
      : depthOptions.includes(captureSettings.num_samples);
    if (rateOptions.includes(captureSettings.sample_rate)
        && sampleWindowOk
        && captureSettings.analog_enabled === analogMode
        && digitalSelectionOk) {
      return;
    }
    setCaptureSettings({
      analog_enabled: analogMode,
      sample_rate: rateOptions.includes(captureSettings.sample_rate)
        ? captureSettings.sample_rate
        : rateOptions[rateOptions.length - 1],
      num_samples: sampleWindowOk
        ? captureSettings.num_samples
        : rollingMode
          ? samplesForWindow(
            captureSettings.sample_rate,
            nearestWindowSeconds(
              captureSettings.num_samples,
              captureSettings.sample_rate,
              captureSettings.mode as CaptureMode,
              lanes,
            ),
          )
          : narrowSingle
            ? fitDepth(captureSettings.num_samples, depthOptions)
            : depthOptions[Math.min(depthOptions.length - 1, 1)],
      enabled_digital: analogOnlyMode
        ? NO_DIGITAL
        : !narrowSelectionOk
          ? [0]
          : captureSettings.enabled_digital?.length
            ? captureSettings.enabled_digital
            : ALL_DIGITAL,
      readback_compression: (!analogMode
        && captureSettings.mode !== 'mixed'
        && captureSettings.mode !== 'mixed_continuous')
        ? captureSettings.readback_compression
        : 'raw',
    });
  }, [
    analogMode,
    analogOnlyMode,
    captureSettings.analog_enabled,
    captureSettings.enabled_digital,
    captureSettings.mode,
    captureSettings.num_samples,
    captureSettings.readback_compression,
    captureSettings.sample_rate,
    depthOptions,
    lanes,
    narrowMode,
    narrowSingle,
    rateOptions,
    rollingMode,
    setCaptureSettings,
  ]);

  const setMode = (mode: CaptureMode) => {
    const isAnalog = ANALOG_MODES.includes(mode);
    const isAnalogOnly = ANALOG_ONLY_MODES.includes(mode);
    const isRolling = LIVE_MODES.includes(mode);
    const isNarrow = sourceForMode(mode) === 'digital_narrow';
    // Switching Single/Live keeps the packed group, and its rate where allowed.
    const keepGroup = isNarrow && narrowMode && narrowGroup(captureSettings.enabled_digital) !== null;
    const nextLanes = keepGroup ? lanes : 1;
    const nextRates = rateOptionsForMode(mode, nextLanes, fastAdc);
    const rate = keepGroup && nextRates.includes(captureSettings.sample_rate)
      ? captureSettings.sample_rate
      : nextRates[nextRates.length - 1];
    const nextDepths = depthOptionsForMode(mode, nextLanes);
    const nearestWindow = nearestWindowSecondsForDuration(activeWindowSeconds, rate, mode, nextLanes);
    const numSamples = isRolling
      ? samplesForWindow(rate, nearestWindow)
      : nextDepths.includes(captureSettings.num_samples)
        ? captureSettings.num_samples
        // a Live window is rarely a listed depth: round it up, not to 67 M
        : isNarrow
          ? fitDepth(captureSettings.num_samples, nextDepths)
          : nextDepths[nextDepths.length - 1];
    setCaptureSettings({
      mode,
      auto_rearm: isRolling,
      analog_enabled: isAnalog,
      enabled_digital: isAnalogOnly ? NO_DIGITAL
        : keepGroup ? captureSettings.enabled_digital : isNarrow ? [0] : ALL_DIGITAL,
      sample_rate: rate,
      num_samples: numSamples,
      fast_live: false,
      // packed transfer is a 16-channel format
      ...(mode === 'digital_narrow_single' ? { packed_mode: false } : {}),
      readback_compression: sourceForMode(mode) === 'digital' || isNarrow
        ? captureSettings.readback_compression
        : 'raw',
    });
  };

  const currentSource = sourceForMode(captureSettings.mode as CaptureMode);
  const currentAcq = acquisitionForMode(captureSettings.mode as CaptureMode);

  const selectSource = (source: CaptureSource) => {
    setMode(modeForSource(source, currentAcq));
  };
  const selectAcquisition = (acq: Acquisition) => {
    setMode(modeForSource(currentSource, acq));
  };
  // Both ways move to a rate the new choice is meant for and keep the window's
  // duration, as the rate list does.
  const setFastLive = (fast_live: boolean) => {
    const sample_rate = fast_live
      ? FAST_LIVE_MAX_RATE
      : Math.min(captureSettings.sample_rate, DIGITAL_LIVE_MAX_RATE);
    const seconds = nearestWindowSecondsForDuration(
      activeWindowSeconds, sample_rate, captureSettings.mode as CaptureMode);
    setCaptureSettings({
      fast_live, sample_rate, num_samples: samplesForWindow(sample_rate, seconds),
    });
  };
  // Packed narrow group: fewer lanes allow a higher gap-free live rate and a
  // deeper single capture. Keep the current rate and depth when the new group
  // still allows them, else take its max.
  const selectNarrowGroup = (value: string) => {
    const [base, nextLanes] = value.split(':').map(Number);
    const mode = captureSettings.mode as CaptureMode;
    const nextRates = rateOptionsForMode(mode, nextLanes);
    const sample_rate = nextRates.includes(captureSettings.sample_rate)
      ? captureSettings.sample_rate
      : nextRates[nextRates.length - 1];
    setCaptureSettings({
      enabled_digital: narrowGroupChannels(base, nextLanes),
      sample_rate,
      num_samples: narrowSingle
        ? fitDepth(captureSettings.num_samples, depthOptionsForMode(mode, nextLanes))
        : samplesForWindow(sample_rate, nearestWindowSecondsForDuration(
          activeWindowSeconds, sample_rate, mode, nextLanes)),
    });
  };

  // Live keeps its own session (and decoders), so only single captures carry over.
  const carryOver = carryOverFor(activeSession, captureSettings.mode,
    { decoders: keepDecoders, channels: keepChannels });
  const keptDecoders = carryOver.decodersFrom ? activeSession!.decoders.length : 0;
  const keptChannels = Boolean(carryOver.channelsFrom) && hasCustomChannelSetup(activeSession);
  const changeKeepDecoders = (keep: boolean) => {
    setKeepDecoders(keep);
    writeKeepDecoders(keep);
  };
  const changeKeepChannels = (keep: boolean) => {
    setKeepChannels(keep);
    writeKeepChannels(keep);
  };

  const start = async () => {
    try {
      await api.startCapture(effectiveSettings, name, carryOver);
    } catch (e: any) {
      toast('error', e.message);
    }
  };
  const stop = async () => {
    try {
      await api.stopCapture();
    } catch (e: any) {
      toast('error', e.message);
    }
  };

  const queue = async () => {
    try {
      const created = await api.submitCaptureJob(effectiveSettings, name || 'Queued capture', carryOver);
      setJob(created);
      const poll = async () => {
        const current = await api.captureJob(created.id);
        // The panel may have unmounted while the poll was in flight.
        if (!jobPollMounted.current) return;
        setJob(current);
        if (['queued', 'starting', 'running'].includes(current.state)) {
          jobPollTimer.current = window.setTimeout(poll, 400);
        }
      };
      jobPollTimer.current = window.setTimeout(poll, 100);
    } catch (e: any) { toast('error', e.message); }
  };

  const duration = captureSettings.num_samples / captureSettings.sample_rate;
  const durationLabel = duration >= 1 ? `${duration.toFixed(2)} s` : `${(duration * 1e3).toFixed(2)} ms`;
  const captureBlocked = !connected || !controlMode || hasErrors;
  const firstError = findings.find((f) => f.level === 'error');
  const blockedReason = !connected
    ? 'Connect a board to capture.'
    : !controlMode
      ? 'Read-only mode is on. Turn on control mode in Settings to capture.'
      : firstError?.message ?? null;
  const footerReasonShown = !capturing && !status?.run_active && !!blockedReason;
  // The footer already shows the first blocking error; list only the rest.
  const listedFindings = findings.filter((f) => !(footerReasonShown && f === firstError && blockedReason === f.message));
  const analogCoverage = captureSettings.mode === 'analog_continuous'
    || captureSettings.mode === 'mixed_continuous'
    || captureSettings.mode === 'analog_pair_continuous'
    || (captureSettings.mode === 'analog_all_continuous' && packedStream);
  const triggerType = captureSettings.trigger.type;
  const triggerLabel = TRIGGER_LABELS[triggerType] ?? triggerType;

  return (
    <div className="panel-body">
      {capturing && rollingMode && captureHealth && (
        <div className={`finding ${healthAlert ? 'warning' : 'info'}`} role="status">
          <strong>Live capture health</strong><br />
          Dropped samples: {formatDroppedSamples(captureHealth.dropped_samples)}<br />
          Truncated captures: {captureHealth.truncated_captures}<br />
          Flagged gaps: {captureHealth.gaps}<br />
          {captureHealth.held_from_rate !== undefined && (
            <>Sampling slowed to {formatRate(captureHealth.held_from_rate)}; newer edges are that much coarser<br /></>
          )}
          {captureHealth.observed_fraction !== null && (
            <>
              Recording {(captureHealth.observed_fraction * 100).toFixed(1)}% of real time
              {' '}({captureHealth.observed_seconds.toFixed(3)} s observed /{' '}
              {captureHealth.elapsed_seconds.toFixed(1)} s elapsed)
            </>
          )}
        </div>
      )}
      {accelerometerRunning && rollingMode && !analogMode ? (
        <div className="finding info" role="status">
          Accelerometer tracking is active — Capture will open a live LIS3DH
          I²C bus waveform on CH13/CH14/CH15.
        </div>
      ) : milRunning && rollingMode && !analogMode && (
        <div className="finding info" role="status">
          MIL emulator is running — Capture will open a live RX/TX digital
          waveform fed by MIL transactions. It does not reserve the hardware
          capture engine, so the accelerometer can keep streaming.
        </div>
      )}
      {status?.capture_state === 'error' && status.last_error && (
        <div className="finding error" role="alert">{status.last_error}</div>
      )}
      {activeSession && (
        <div className="hint" aria-label="Next capture configuration">
          These settings are for the next capture. The loaded session keeps its own.
        </div>
      )}

      <div className="field">
        <span>Source</span>
        <div className="source-list">
          {SOURCES.filter((opt) => !opt.needs || imageFeatures[opt.needs]
            || opt.source === currentSource).map((opt) => (
            <button
              key={opt.source}
              type="button"
              className={`source-row ${currentSource === opt.source ? 'active' : ''}`}
              aria-pressed={currentSource === opt.source}
              onClick={() => selectSource(opt.source)}
              title={opt.detail}
            >
              {/* The space keeps the accessible name (and app_ui's label)
                  from running the title into the channels. */}
              <span className="mode-title">{opt.label}</span>{' '}
              <span className="mode-channels mono">{opt.channels}</span>
            </button>
          ))}
        </div>
      </div>

      <div className="field">
        <div className="seg-toggle" role="group" aria-label="Acquisition">
          <button
            type="button"
            className={`seg ${currentAcq === 'single' ? 'active' : ''}`}
            aria-pressed={currentAcq === 'single'}
            onClick={() => selectAcquisition('single')}
            title="Single: capture a fixed number of samples once, then read back"
          >
            Single
          </button>
          <button
            type="button"
            className={`seg ${currentAcq === 'live' ? 'active' : ''}`}
            aria-pressed={currentAcq === 'live'}
            onClick={() => selectAcquisition('live')}
            title="Live: continuously capture into the SDRAM ring for a rolling view"
          >
            Live
          </button>
        </div>
      </div>

      {narrowMode && (
        <label className="field">
          <span>Packed channels</span>
          <select
            value={narrowSelection ? `${narrowSelection.base}:${narrowSelection.lanes}` : '0:1'}
            onChange={(e) => selectNarrowGroup(e.target.value)}
          >
            {NARROW_LANE_COUNTS.map((n) => (
              <optgroup key={n} label={`${n} channel${n > 1 ? 's' : ''}, ${narrowSingle
                ? `up to ${(DIGITAL_SDRAM_DEPTH * (16 / n)).toLocaleString()} samples`
                : `live up to ${formatRate(NARROW_LIVE_MAX_RATE / n)}`}`}>
                {Array.from({ length: 16 / n }, (_, g) => g * n).map((base) => (
                  <option key={base} value={`${base}:${n}`}>{narrowGroupLabel(base, n)}</option>
                ))}
              </optgroup>
            ))}
          </select>
        </label>
      )}

      {currentSource === 'analog_fast' && (
        <label className="field">
          <span>Analog input</span>
          <select value={captureSettings.analog_channel ?? 1}
            onChange={(e) => setCaptureSettings({ analog_channel: Number(e.target.value) })}>
            {PAIR_INPUTS.map((input) => (
              <option key={input.channel} value={input.channel}>{input.label}</option>
            ))}
          </select>
        </label>
      )}

      {currentSource === 'analog_pair' && (
        <div className="field">
          <span>Analog inputs</span>
          {[0, 1].map((slot) => {
            const pair = captureSettings.analog_pair ?? [1, 2];
            return (
              <select
                key={slot}
                aria-label={slot === 0 ? 'First analog input' : 'Second analog input'}
                value={pair[slot]}
                onChange={(e) => {
                  const next = [...pair];
                  const chosen = Number(e.target.value);
                  // Picking the other slot's input swaps the two.
                  if (next[1 - slot] === chosen) next[1 - slot] = next[slot];
                  next[slot] = chosen;
                  setCaptureSettings({ analog_pair: next });
                }}
              >
                {PAIR_INPUTS.map((input) => (
                  <option key={input.channel} value={input.channel}>{input.label}</option>
                ))}
              </select>
            );
          })}
        </div>
      )}

      <div className="field-pair">
        <label className="field">
          <span>Sample rate</span>
          <select value={captureSettings.sample_rate}
            onChange={(e) => {
              const sample_rate = Number(e.target.value);
              const patch: Partial<typeof captureSettings> = { sample_rate };
              if (rollingMode) {
                const seconds = nearestWindowSecondsForDuration(
                  activeWindowSeconds,
                  sample_rate,
                  captureSettings.mode as CaptureMode,
                  lanes,
                );
                patch.num_samples = samplesForWindow(sample_rate, seconds);
              }
              setCaptureSettings(patch);
            }}>
            {rateOptions.map((rate) => (
              <option key={rate} value={rate}>{formatRate(rate)}</option>
            ))}
            {!rateOptions.includes(captureSettings.sample_rate) && (
              <option value={captureSettings.sample_rate}>{formatRate(captureSettings.sample_rate)}</option>
            )}
          </select>
        </label>

        {rollingMode ? (
          <label className="field">
            <span>Window duration</span>
            <select value={nearestWindowSeconds(
              captureSettings.num_samples,
              captureSettings.sample_rate,
              captureSettings.mode as CaptureMode,
              lanes,
            )}
              onChange={(e) => setCaptureSettings({
                num_samples: samplesForWindow(captureSettings.sample_rate, Number(e.target.value)),
              })}>
              {windowOptions.map((seconds) => (
                <option key={seconds} value={seconds}>
                  {formatWindow(seconds)} ({samplesForWindow(captureSettings.sample_rate, seconds).toLocaleString()} samples)
                </option>
              ))}
              {!windowOptions.includes(activeWindowSeconds) && (
                <option value={activeWindowSeconds}>
                  {formatWindow(activeWindowSeconds)} ({captureSettings.num_samples.toLocaleString()} samples)
                </option>
              )}
            </select>
          </label>
        ) : (
          <label className="field">
            <span>Capture length</span>
            <select value={captureSettings.num_samples}
              onChange={(e) => setCaptureSettings({ num_samples: Number(e.target.value) })}>
              {depthOptions.map((depth) => <option key={depth} value={depth}>{depth.toLocaleString()}</option>)}
            </select>
          </label>
        )}
      </div>

      {wideLive && (
        <div className="field">
          <label className="checkbox-label">
            <input type="checkbox" checked={fastLive} disabled={!controlMode || captureSettings.packed_mode}
              onChange={(e) => setFastLive(e.target.checked)} />
            <span>Fast Live (up to 5 MHz)</span>
          </label>
          <span className="mode-detail">
            Compresses the data to go faster. If the signals are too busy for that, sampling slows to
            1.25 to 1.5 MHz, without a gap.
          </span>
        </div>
      )}

      <div className="mode-note">
        <strong>{activeModeLabel}</strong>{' '}
        <span>{hardwareSummary(captureSettings.mode as CaptureMode, packedStream, compressedLive)}</span>
        {rollingMode && !analogMode && (
          <>
            {' '}
            <span>
              {compressedLive
                ? 'If the signals turn too busy while it runs, sampling slows to 1.25 to 1.5 MHz without a gap.'
                : 'Live keeps every sample: 16 channels up to 1.5 MHz; 8, 4, 2 or 1 packed channels '
                  + 'up to 3, 6, 12 or 24 MHz. Use Single for faster rates.'}
            </span>
          </>
        )}
        {analogCoverage && (
          <>
            {' '}
            <span>
              Live keeps every ADC frame at {formatRate(captureSettings.sample_rate)}
              {captureSettings.mode === 'analog_all_continuous' ? ' per lane' : ''}
              {captureSettings.mode === 'analog_pair_continuous' ? ' per channel' : ''}.
            </span>
          </>
        )}
      </div>
      {captureSettings.mode === 'analog_all_continuous' && !packedStream && (
        <div className="finding warning">
          <strong>Live view has gaps</strong><br />
          Four-channel analog live repeats short captures and misses the time
          between them. Use Single for an uninterrupted record.
        </div>
      )}

      <div className="trigger-line">
        <span>Trigger: <strong>{triggerLabel}</strong></span>
        {onEditTrigger && (
          <button type="button" className="slim" aria-label="Edit trigger" onClick={onEditTrigger}>Edit</button>
        )}
      </div>

      {listedFindings.map((f, i) => (
        <div key={i} className={`finding ${f.level}`}>{f.message}</div>
      ))}

      {isMock && (
        <label className="field">
          <span>Mock scenario</span>
          <select value={captureSettings.mock_scenario ?? 'demo_mixed'}
            onChange={(e) => setCaptureSettings({ mock_scenario: e.target.value })}>
            {scenarios.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        </label>
      )}

      <details className="advanced-options">
        <summary>More options</summary>
        <div className="advanced-options-body">
          <label className="field">
            <span>Capture name</span>
            <input value={name} placeholder="(auto)" onChange={(e) => setName(e.target.value)} />
          </label>
          {(captureSettings.mode === 'single' || narrowSingle || captureSettings.mode === 'analog'
            || captureSettings.mode === 'analog_fast' || captureSettings.mode === 'analog_all'
            || captureSettings.mode === 'analog_pair' || captureSettings.mode === 'mixed') && (
            <label className="field">
              <span>Repeat N</span>
              <input type="number" min={1} max={100} value={captureSettings.repeat_count}
                onChange={(e) => setCaptureSettings({ repeat_count: Math.max(1, Number(e.target.value)) })} />
            </label>
          )}
          <div className="field">
            <label className="checkbox-label">
              <input type="checkbox" checked={keepDecoders}
                onChange={(e) => changeKeepDecoders(e.target.checked)} />
              <span>Keep decoders for the next capture</span>
            </label>
            <span className="mode-detail">
              A new capture re-creates and runs the open session's decoders when their channels exist in it.
              Live keeps its own.
            </span>
          </div>
          <div className="field">
            <label className="checkbox-label">
              <input type="checkbox" checked={keepChannels}
                onChange={(e) => changeKeepChannels(e.target.checked)} />
              <span>Keep channel names and colours for the next capture</span>
            </label>
            <span className="mode-detail">
              A new capture, Live included, reuses the open session's channel names, colours, hidden lines,
              order and buses where the same channels exist.
            </span>
          </div>
          <div className="field">
            <span>Transfer optimization</span>
            {rollingMode && digitalCompressionMode ? (
              <span className="mode-detail">
                {compressedLive
                  ? 'Fast Live reads back run-length compressed.'
                  : 'Live view reads back uncompressed so every sample keeps up with the link.'}
                {' '}RLE and Delta are available for Single.
              </span>
            ) : digitalCompressionMode ? (
              <div className="seg-toggle" role="group" aria-label="Digital readback compression">
                {READBACK_CHOICES.map(({ codec, label, title }) => (
                  <button
                    key={codec}
                    type="button"
                    className={`seg ${captureSettings.readback_compression === codec ? 'active' : ''}`}
                    onClick={() => setCaptureSettings({ readback_compression: codec })}
                    disabled={!controlMode}
                    title={title}
                  >
                    {label}
                  </button>
                ))}
              </div>
            ) : (
              <span className="mode-detail">Analog and mixed captures transfer without compression.</span>
            )}
          </div>
          <div className="field">
            <label className="checkbox-label">
              <input type="checkbox"
                checked={captureSettings.packed_mode}
                onChange={(e) => {
                  // Packed Live repeats short captures, so fast Live has nothing to stream.
                  if (e.target.checked && fastLive) setFastLive(false);
                  setCaptureSettings({ packed_mode: e.target.checked });
                }}
                disabled={!controlMode || analogMode || narrowSingle}
              />
              <span>Use packed rolling transfer</span>
            </label>
            {captureSettings.packed_mode && (
              <span className="mode-detail">Capture-side packing is active; packed Live view repeats short captures and misses the time between them.</span>
            )}
          </div>
        </div>
      </details>

      <div className="capture-footer sticky-actions">
        <div className="capture-oneline">
          {activeModeLabel} · {formatRate(captureSettings.sample_rate)} · {durationLabel} · {analogOnlyMode ? 'analog only' : analogMode ? 'digital + analog' : 'digital only'}
          {keptDecoders > 0 && ` · keeps ${plural(keptDecoders, 'decoder')}`}
          {keptChannels && ' · keeps channel names'}
        </div>
        {footerReasonShown && (
          <div className="finding error compact" role="status">{blockedReason}</div>
        )}
        <div className="button-row">
          {!capturing && !status?.run_active ? (
            <button className="primary big" disabled={captureBlocked} onClick={start}>
              Capture
            </button>
          ) : (
            <button className="danger big" onClick={stop}>Stop</button>
          )}
          <button disabled={captureBlocked} onClick={queue}>
            Run in background
          </button>
        </div>
      </div>
      {job && <div className={`finding ${job.state === 'done' ? 'success' : job.state === 'error' ? 'error' : 'info'}`}>
        <strong>Headless job {job.state}</strong>
        {job.session_id ? ` · session ${job.session_id}` : ''}
        {job.error ? ` · ${job.error}` : ''}
      </div>}
    </div>
  );
}
