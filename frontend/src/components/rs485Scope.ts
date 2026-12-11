// Pure helpers for the RS-485 app: config checks and scope geometry.
import type { Rs485Byte, Rs485Config, Rs485Format } from '../api/types';

export const MAX_SEND_BYTES = 64;
export const SCOPE = { width: 960, height: 380, left: 52, right: 8 };
export const MIN_BAUD = 50;
export const MAX_BAUD = 500_000;
// The generator FIFO, and the idle bits sent either side of a message.
const FIFO_SYMBOLS = 1024;
const IDLE_BITS = 20;

export const DEFAULT_CONFIG: Rs485Config = {
  action: 'send', di_pin: 18, de_pin: 17, re_pin: 16, ro_pin: 15, a_adc: 1, b_adc: 2,
  divider: 2, data_hex: '01 03 00 00 00 02 C4 0B', baud: 9600, parity: 'none', stop_bits: 1,
  data_bits: 8, bit_order: 'lsb', invert: false, start_bits: 1, word_gap_bits: 0, lead_bits: null, trail_bits: null, threshold_v: 0.2, polarity: 'auto', window_ms: 100, reply_ms: 200,
  trigger: true, trigger_v: 0.5, quiet_ms: 5, max_ms: 500, wait_s: 10, modbus: false, save: true,
};

export function hexBytes(text: string): number[] | null {
  const compact = text.replace(/\s+/g, '');
  if (compact.length % 2 || /[^0-9a-f]/i.test(compact)) return null;
  return (compact.match(/../g) ?? []).map((pair) => parseInt(pair, 16));
}

export function toHex(words: number[], dataBits = 8): string {
  const width = Math.max(2, Math.ceil(dataBits / 4));
  return words.map((word) => word.toString(16).padStart(width, '0').toUpperCase()).join(' ');
}

/**
 * Words from hex, or null. Up to 8 data bits they are byte pairs; wider words
 * are separated by spaces, such as "101 03 A5".
 */
export function hexWords(text: string, dataBits: number): number[] | null {
  if (dataBits <= 8) return hexBytes(text);
  const tokens = text.split(/\s+/).filter(Boolean);
  if (tokens.some((token) => !/^[0-9a-f]{1,8}$/i.test(token))) return null;
  return tokens.map((token) => parseInt(token, 16));
}

/** The format settings alone, as the bridge and monitor send them. */
export function uartFormat(config: Rs485Format): Rs485Format {
  const {
    baud, data_bits, start_bits, parity, stop_bits, bit_order, invert, word_gap_bits, lead_bits, trail_bits,
  } = config;
  return {
    baud, data_bits, start_bits, parity, stop_bits, bit_order, invert, word_gap_bits, lead_bits, trail_bits,
  };
}

/** Generator symbols for *count* words, with *trail* idle bits after them. */
function frameSymbols(count: number, format: Rs485Format, trail = format.trail_bits ?? IDLE_BITS): number {
  const perBit = format.stop_bits % 1 ? 2 : 1;
  const word = perBit * (format.start_bits + format.data_bits + (format.parity === 'none' ? 0 : 1))
    + Math.round(format.stop_bits * perBit);
  const idle = (format.lead_bits ?? IDLE_BITS) + trail + Math.max(0, count - 1) * format.word_gap_bits;
  return Math.ceil((count * word + idle * perBit) / 4) * 4;
}

/** How long a send takes on the wire. An exchange lets the driver go early. */
function sendMs(count: number, config: Rs485Config): number {
  const trail = config.trail_bits ?? (config.action === 'exchange' ? 1 : IDLE_BITS);
  return (frameSymbols(count, config, trail) / (config.baud * (config.stop_bits % 1 ? 2 : 1))) * 1000;
}

// Kept from before the trigger, so it counts against the longest capture.
const PRE_TRIGGER_MS = 2;

export function textToHex(text: string): string {
  return toHex(Array.from(new TextEncoder().encode(text)));
}

/** The first reason the backend would refuse this config, or null. */
export function configProblem(config: Rs485Config): string | null {
  const pins = [config.di_pin, config.de_pin, config.re_pin, config.ro_pin].filter((pin) => pin !== null);
  if (new Set(pins).size !== pins.length) return 'DI, DE, RE and RO must use different pins.';
  if (config.a_adc === config.b_adc) return 'A and B must use different analog inputs.';
  if (!(Number.isInteger(config.baud) && config.baud >= MIN_BAUD && config.baud <= MAX_BAUD)) {
    return `The baud rate must be ${MIN_BAUD} to ${MAX_BAUD}.`;
  }
  const whole = (value: number, low: number, high: number) => (
    Number.isInteger(value) && value >= low && value <= high);
  if (!whole(config.data_bits, 1, 32)) return 'Data bits must be 1 to 32.';
  if (!whole(config.start_bits, 1, 16)) return 'Start bits must be 1 to 16.';
  if (!(whole(config.stop_bits * 2, 1, 32))) return 'Stop bits must be 0.5 to 16, in halves.';
  if (!whole(config.word_gap_bits, 0, 200)) return 'The gap between words must be 0 to 200 bits.';
  if ([config.lead_bits, config.trail_bits].some((bits) => bits !== null && !whole(bits, 0, 400))) {
    return 'The idle before and after must be 0 to 400 bits.';
  }
  if (!(config.divider >= 1 && config.divider <= 20)) return 'The divider ratio must be 1 to 20.';
  if (!(config.threshold_v >= 0 && config.threshold_v <= 5)) return 'The threshold must be 0 to 5 V.';
  const live = config.trigger || config.action === 'exchange';
  if (config.action === 'exchange' && !(config.reply_ms >= 1 && config.reply_ms <= 1500)) {
    return 'The reply wait must be 1 to 1500 ms.';
  }
  if (live) {
    if (!(config.trigger_v >= 0.05 && config.trigger_v <= 20)) return 'The trigger level must be 0.05 to 20 V.';
    if (!(config.quiet_ms >= 0.1 && config.quiet_ms <= 1000)) return 'The quiet time must be 0.1 to 1000 ms.';
    if (!(config.max_ms >= 10 && config.max_ms <= 2000)) return 'The longest capture must be 10 to 2000 ms.';
    if (!(config.wait_s >= 1 && config.wait_s <= 60)) return 'The give-up time must be 1 to 60 s.';
  }
  if (config.action === 'listen') {
    if (config.trigger) return null;
    return config.window_ms >= 5 && config.window_ms <= 1000 ? null : 'The listen window must be 5 to 1000 ms.';
  }
  if (config.di_pin === null) return 'Sending needs a DI pin.';
  const data = hexWords(config.data_hex, config.data_bits);
  if (!data) {
    return config.data_bits > 8
      ? 'Over 8 data bits, separate the hex words with spaces, such as 101 03 A5.'
      : 'Data must be whole hex bytes, such as 01 03 00 0A.';
  }
  const high = 2 ** config.data_bits - 1;
  if (data.some((word) => word > high)) {
    return `Each word must be 0 to ${high.toString(16).toUpperCase()} with ${config.data_bits} data bits.`;
  }
  if (!data.length) return 'Enter at least one byte to send.';
  if (data.length > MAX_SEND_BYTES) return `At most ${MAX_SEND_BYTES} bytes can be sent.`;
  if (frameSymbols(data.length, config) > FIFO_SYMBOLS) {
    return 'Too many words for the generator with this format: send fewer, or shorten the gaps.';
  }
  if (live && sendMs(data.length, config) + PRE_TRIGGER_MS > config.max_ms) {
    return `The message takes ${Math.ceil(sendMs(data.length, config))} ms to send, longer than the longest capture: `
      + 'raise that (2000 ms at most), send fewer words or use a faster baud rate.';
  }
  return null;
}

/** The request for *config*: a field that is not on screen takes its default,
 * so nothing the user cannot see gets the run refused. */
export function requestConfig(config: Rs485Config): Rs485Config {
  const live = config.trigger || config.action === 'exchange';
  const hidden: (keyof Rs485Config)[] = [
    ...(config.action === 'exchange' ? [] : ['reply_ms' as const]),
    ...(config.action === 'listen' && !live ? [] : ['window_ms' as const]),
    ...(live ? [] : ['trigger_v', 'quiet_ms', 'max_ms', 'wait_s'] as const),
  ];
  const request = { ...config, ...Object.fromEntries(hidden.map((key) => [key, DEFAULT_CONFIG[key]])) };
  // Nothing is sent when listening, and what is in the send box may not fit the format.
  return config.action === 'listen' ? { ...request, data_hex: '' } : request;
}

const ALLOWED: Partial<Record<keyof Rs485Config, readonly unknown[]>> = {
  action: ['listen', 'send', 'exchange'], parity: ['none', 'even', 'odd', 'mark', 'space'],
  bit_order: ['lsb', 'msb'], polarity: ['auto', 'A>B is 1', 'B>A is 1'], a_adc: [1, 2, 3, 4], b_adc: [1, 2, 3, 4],
};
const PINS: (keyof Rs485Config)[] = ['di_pin', 'de_pin', 're_pin', 'ro_pin'];

/** Saved settings over the defaults, dropping any value the app could not have saved. */
export function restoreConfig(saved: unknown): Rs485Config {
  if (!saved || typeof saved !== 'object') return DEFAULT_CONFIG;
  const usable = (key: keyof Rs485Config, value: unknown) => {
    const allowed = ALLOWED[key];
    if (allowed) return allowed.includes(value);
    if (PINS.includes(key)) {
      return value === null || (Number.isInteger(value) && (value as number) >= 0 && (value as number) <= 22);
    }
    if (key === 'lead_bits' || key === 'trail_bits') return value === null || Number.isFinite(value);
    if (typeof DEFAULT_CONFIG[key] === 'number') return Number.isFinite(value);
    return typeof value === typeof DEFAULT_CONFIG[key];
  };
  return {
    ...DEFAULT_CONFIG,
    ...Object.fromEntries(Object.entries(saved).filter(
      ([key, value]) => key in DEFAULT_CONFIG && usable(key as keyof Rs485Config, value))),
  };
}

/** A number box's value: an emptied one is no number, not zero. */
export const numberFrom = (text: string): number => (text === '' ? NaN : Number(text));
export const numberText = (value: number): number | '' => (Number.isNaN(value) ? '' : value);

export interface ScopeView { start: number; length: number }

/** A window of *length* samples at *start*, kept inside the capture. */
export function clampView(total: number, start: number, length: number): ScopeView {
  const size = Math.max(Math.min(16, total), Math.min(total, Math.round(length)));
  return { start: Math.max(0, Math.min(total - size, Math.round(start))), length: size };
}

export function xAt(view: ScopeView, sample: number): number {
  const span = SCOPE.width - SCOPE.left - SCOPE.right;
  return SCOPE.left + ((sample - view.start) / Math.max(1, view.length - 1)) * span;
}

/** Path through the samples in view; each pixel column keeps its min and max. */
export function tracePath(
  values: ArrayLike<number>, view: ScopeView, low: number, high: number, top: number, height: number,
): string {
  const y = (value: number) => (top + height - ((value - low) / (high - low || 1)) * height).toFixed(1);
  const columns = SCOPE.width - SCOPE.left - SCOPE.right;
  const end = Math.min(values.length, view.start + view.length);
  const parts: string[] = [];
  if (view.length <= columns * 2) {
    for (let i = view.start; i < end; i++) {
      parts.push(`${parts.length ? 'L' : 'M'}${xAt(view, i).toFixed(1)} ${y(values[i])}`);
    }
    return parts.join('');
  }
  const perColumn = view.length / columns;
  for (let column = 0; column < columns; column++) {
    const from = view.start + Math.floor(column * perColumn);
    const to = Math.min(end, view.start + Math.floor((column + 1) * perColumn));
    if (from >= to) continue;
    let min = values[from];
    let max = values[from];
    for (let i = from + 1; i < to; i++) {
      if (values[i] < min) min = values[i];
      if (values[i] > max) max = values[i];
    }
    const x = (SCOPE.left + column).toFixed(1);
    parts.push(`${parts.length ? 'L' : 'M'}${x} ${y(min)}L${x} ${y(max)}`);
  }
  return parts.join('');
}

export function range(...series: number[][]): [number, number] {
  let low = 0;
  let high = 1;
  for (const values of series) {
    for (const value of values) {
      if (value < low) low = value;
      if (value > high) high = value;
    }
  }
  return [low, high];
}

/** A view starting just before the first good byte, about a dozen bytes wide. */
export function firstByteView(
  bytes: Rs485Byte[], sampleRate: number, baud: number, total: number,
): ScopeView {
  const first = bytes.find((byte) => !byte.error) ?? bytes[0];
  const length = (sampleRate / baud) * 10 * 12;
  return first
    ? clampView(total, first.start_s * sampleRate - length / 24, length)
    : clampView(total, 0, total);
}
