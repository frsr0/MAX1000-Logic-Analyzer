// Pure helpers for the SWD request form. The backend checks every request again.

/** One entry of extra.requests. "data" holds typed text only while it is not a number yet. */
export interface SwdRequest {
  ap?: boolean;
  read?: boolean;
  addr?: number;
  data?: number | string;
  ack?: number;
}

export const ADDRESSES = [0x0, 0x4, 0x8, 0xc];

// The SWD route's SWCLK. Open-drain lines want it slow; the floor is the generator
// divider's and the backend checks it too. 10 MHz is the fastest a 200 MHz capture
// can still sample ten times per period.
export const SWD_DEFAULT_CLOCK_HZ = 100_000;
export const SWD_MIN_CLOCK_HZ = 763;
export const SWD_MAX_CLOCK_HZ = 10_000_000;

// SWD line reset lengths in SWCLK cycles: the driver's, and the protocol's least.
export const SWD_RESET_CYCLES = 56;
export const SWD_MIN_RESET_CYCLES = 50;

/** What stops the swd route's pins and clock from being sent, or null. */
export function routeProblem(swdio: number, swclk: number, clock: number): string | null {
  if (swdio === swclk) return 'SWDIO and SWCLK need two different pins.';
  if (!(clock >= SWD_MIN_CLOCK_HZ && clock <= SWD_MAX_CLOCK_HZ)) {
    return `SWCLK must be ${SWD_MIN_CLOCK_HZ} Hz to ${SWD_MAX_CLOCK_HZ / 1e6} MHz.`;
  }
  return null;
}

/** A capture rate with at least twenty samples per SWCLK period. */
export const swdCaptureRate = (clock: number) => Math.max(2_000_000, 20 * clock);

// Arm ADIv5 names. The AP names are those of a MEM-AP with bank 0 selected, so only a hint.
const DP_READ = ['DPIDR', 'CTRL/STAT', 'RESEND', 'RDBUFF'];
const DP_WRITE = ['ABORT', 'CTRL/STAT', 'SELECT', 'TARGETSEL'];
const AP = ['CSW', 'TAR', '', 'DRW'];

export function registerName(ap: boolean, read: boolean, addr: number): string {
  const index = ADDRESSES.indexOf(addr);
  if (index < 0) return 'not a register';
  if (ap) return AP[index] ? `AP (MEM bank 0: ${AP[index]})` : 'AP register';
  return (read ? DP_READ : DP_WRITE)[index];
}

export const hex = (value: number, digits: number) => `0x${value.toString(16).toUpperCase().padStart(digits, '0')}`;

/** start, APnDP, RnW, A[2:3], even parity of those four, stop 0, park 1; start in bit 0. */
export function requestByte(ap: boolean, read: boolean, addr: number): number {
  const bits = [Number(ap), Number(read), (addr >> 2) & 1, (addr >> 3) & 1];
  const parity = bits.reduce((sum, bit) => sum ^ bit, 0);
  return bits.reduce((byte, bit, index) => byte | (bit << (index + 1)), 1 | (parity << 5) | 0x80);
}

/** Up to eight hex digits, with or without 0x; null if it is not that. */
export function parseData(text: string): number | null {
  const trimmed = text.trim();
  return /^(0x)?[0-9a-f]{1,8}$/i.test(trimmed) ? parseInt(trimmed, 16) : null;
}

const isFlag = (value: unknown) => value === undefined || [true, false, 0, 1].includes(value as boolean);
const isWhole = (value: unknown, max: number) =>
  value === undefined || (Number.isInteger(value) && (value as number) >= 0 && (value as number) <= max);

function entryProblem(entry: unknown): string | null {
  if (typeof entry !== 'object' || entry === null || Array.isArray(entry)) return 'is not an object.';
  const { ap, read, addr, data, ack } = entry as Record<string, unknown>;
  if (!isFlag(ap) || !isFlag(read)) return 'ap and read must be true or false.';
  if (addr !== undefined && !ADDRESSES.includes(addr as number)) return 'addr must be 0, 4, 8 or 12 (0xC).';
  if (!isWhole(data, 0xffffffff)) return 'data must be a number from 0 to 0xFFFFFFFF (up to 8 hex digits).';
  if (!isWhole(ack, 7)) return 'ack must be a number from 0 to 7.';
  return null;
}

/** What is wrong with the entries themselves, whatever their number. */
export function shapeProblem(requests: unknown): string | null {
  if (!Array.isArray(requests)) return 'SWD requests must be a list.';
  for (let index = 0; index < requests.length; index += 1) {
    const problem = entryProblem(requests[index]);
    if (problem) return `Request ${index + 1}: ${problem}`;
  }
  return null;
}

/** Why this list must not be sent, or null. */
export function listProblem(requests: unknown, limit: number, discovery = false): string | null {
  const shape = shapeProblem(requests);
  if (shape) return shape;
  const count = (requests as SwdRequest[]).length;
  if (!count && !discovery) return 'SWD needs at least one request.';
  if (count > limit) return `${count} requests do not fit the generator: it holds ${limit}. Nothing is sent.`;
  return null;
}

/** Does the list change the target? Anything that is not clearly a read counts. */
export function hasWrite(requests: unknown): boolean {
  return Array.isArray(requests)
    && requests.some((entry) => entry?.read !== undefined && !entry.read);
}

/**
 * Requests that fit one burst of the 1024-symbol generator FIFO.
 * The swd route: the driver's max_swd_ops (7 with JTAG-to-SWD, 8 without; 108 symbols each).
 * Bit Banger: the same packets at 2 symbols per SWCLK cycle (7 and 8 with the
 * default settings); repeat, line reset, idle and turnaround cycles change it.
 */
export function maxRequests(extra: Record<string, any>, bitbang: boolean): number {
  const connect = extra.jtag_to_swd !== false && extra.jtag_to_swd !== 0;
  if (!bitbang) return connect ? 7 : 8;
  const cycles = (value: unknown, fallback: number, low: number) =>
    Math.max(low, Math.trunc(Number(value ?? fallback)));
  const fifo = Math.floor(1024 / cycles(extra.repeat, 1, 1));
  const reset = cycles(extra.line_reset_cycles, SWD_RESET_CYCLES, SWD_MIN_RESET_CYCLES);
  // reset and 4 idle clocks; JTAG-to-SWD puts a reset and 16 select clocks before that
  const prefix = 2 * ((connect ? 2 * reset + 16 : reset) + 4);
  const packet = 2 * (44 + 2 * cycles(extra.turnaround_cycles, 1, 1) + cycles(extra.idle_cycles, 8, 0));
  const slots = Math.floor((fifo - prefix) / packet);
  return Math.max(0, slots - (extra.idcode_discovery ? 1 : 0));
}

const DPIDR_READ: SwdRequest = { ap: false, read: true, addr: 0x0, data: 0 };

export const PRESETS: { name: string; note?: string; requests: SwdRequest[] }[] = [
  { name: 'Read DPIDR', requests: [DPIDR_READ] },
  {
    name: 'Power up debug',
    note: 'Reads DPIDR first (a target expects that after a line reset), writes CTRL/STAT 0x50000000 and reads it back.',
    requests: [DPIDR_READ, { ap: false, read: false, addr: 0x4, data: 0x50000000 },
      { ap: false, read: true, addr: 0x4, data: 0 }],
  },
  {
    name: 'Read AP IDR',
    note: 'AP reads are posted: the AP read returns an old value and RDBUFF returns the IDR. Power up debug first.',
    requests: [DPIDR_READ, { ap: false, read: false, addr: 0x8, data: 0xf0 },
      { ap: true, read: true, addr: 0xc, data: 0 }, { ap: false, read: true, addr: 0xc, data: 0 }],
  },
];
