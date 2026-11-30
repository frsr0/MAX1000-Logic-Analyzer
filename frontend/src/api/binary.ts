// Parser for the backend's binary waveform wire format (MSAW).
// Arrays are returned as zero-copy TypedArray views onto the response buffer
// — nothing here ever lands in React state.

export interface WaveformHeader {
  session_id: string;
  start: number;
  end: number;
  num_samples: number;
  sample_rate: number;
  mode: 'raw' | 'lod' | 'overview';
  samples_per_bin: number;
  bin_start?: number;
  edges_channels?: number;
  arrays: { name: string; dtype: 'u1' | 'u2' | 'u4' | 'f4'; count: number }[];
}

type WaveArray = Uint8Array | Uint16Array | Uint32Array | Float32Array;

export interface WaveformPayload {
  header: WaveformHeader;
  arrays: Map<string, WaveArray>;
}

const MAGIC = 0x4d534157; // 'MSAW' big-endian read

const VIEWS = {
  u1: Uint8Array,
  u2: Uint16Array,
  u4: Uint32Array,
  f4: Float32Array,
} as const;

function bad(reason: string): never {
  throw new Error(`Bad waveform payload: ${reason}`);
}

// Every length and count comes from the response, so check each one before
// it reaches a DataView or TypedArray constructor: a truncated or corrupt
// payload gets a clear error instead of a RangeError from deep inside.
export function parseWaveformPayload(buf: ArrayBuffer): WaveformPayload {
  if (buf.byteLength < 8) bad(`${buf.byteLength} bytes is shorter than the 8-byte preamble`);
  const dv = new DataView(buf);
  if (dv.getUint32(0, false) !== MAGIC) bad('magic is not MSAW');
  const hlen = dv.getUint32(4, true);
  if (hlen > buf.byteLength - 8) bad(`header length ${hlen} runs past the end`);
  // The backend pads the header so the arrays start 4-byte aligned, and
  // pads every array to 4 bytes, so each array start is aligned for any
  // dtype. An unpadded header would mis-slice even a u1 array silently.
  if ((8 + hlen) % 4 !== 0) bad(`header length ${hlen} is not padded to 4 bytes`);
  let header: WaveformHeader;
  try {
    header = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 8, hlen)));
  } catch {
    bad('header is not valid JSON');
  }
  if (!header || !Array.isArray(header.arrays)) bad('header has no array list');
  let offset = 8 + hlen;
  const arrays = new Map<string, WaveArray>();
  for (const a of header.arrays) {
    const View = VIEWS[a?.dtype as keyof typeof VIEWS];
    if (!View) bad(`unknown dtype ${String(a?.dtype)}`);
    if (!Number.isSafeInteger(a.count) || a.count < 0) bad(`bad count for ${a.name}`);
    if (arrays.has(a.name)) bad(`duplicate array ${a.name}`);
    const bytes = a.count * View.BYTES_PER_ELEMENT;
    if (bytes > buf.byteLength - offset) bad(`${a.name} is truncated`);
    arrays.set(a.name, new View(buf, offset, a.count));
    offset += bytes + ((-bytes % 4) + 4) % 4; // arrays are 4-byte padded
  }
  // The arrays (with their padding) must account for the whole body: a
  // mismatch means the header and the data disagree.
  if (offset !== buf.byteLength) {
    bad(`arrays end at byte ${offset} but the payload is ${buf.byteLength} bytes`);
  }
  return { header, arrays };
}
