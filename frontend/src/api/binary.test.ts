import { describe, expect, it } from 'vitest';
import { buildWaveformPayload } from '../test/waveformPayload';
import { parseWaveformPayload } from './binary';

describe('parseWaveformPayload', () => {
  it('parses every wire dtype and preserves four-byte array alignment', () => {
    const payload = buildWaveformPayload('session-1', [
      { name: 'byte', dtype: 'u1', values: [1, 2, 255] },
      { name: 'word', dtype: 'u2', values: [256, 65_535] },
      { name: 'dword', dtype: 'u4', values: [1, 0xfeedbeef] },
      { name: 'float', dtype: 'f4', values: [1.5, -2.25] },
    ]);

    const parsed = parseWaveformPayload(payload);

    expect(parsed.header.session_id).toBe('session-1');
    expect(Array.from(parsed.arrays.get('byte')!)).toEqual([1, 2, 255]);
    expect(Array.from(parsed.arrays.get('word')!)).toEqual([256, 65_535]);
    expect(Array.from(parsed.arrays.get('dword')!)).toEqual([1, 0xfeedbeef]);
    expect(Array.from(parsed.arrays.get('float')!)).toEqual([1.5, -2.25]);
  });

  it('rejects payloads without the MSAW magic', () => {
    const payload = buildWaveformPayload('bad');
    new Uint8Array(payload)[0] = 0;
    expect(() => parseWaveformPayload(payload)).toThrow(
      'Bad waveform payload: magic is not MSAW');
  });

  // A payload with a hand-written header (padded to 4 bytes) and body.
  function raw(header: unknown, body = 0, hlenOverride?: number): ArrayBuffer {
    const text = typeof header === 'string' ? header : JSON.stringify(header);
    const encoded = new TextEncoder().encode(text);
    const hlen = encoded.length + ((-(8 + encoded.length) % 4) + 4) % 4;
    const buffer = new ArrayBuffer(8 + hlen + body);
    const bytes = new Uint8Array(buffer);
    bytes.set([0x4d, 0x53, 0x41, 0x57], 0);
    new DataView(buffer).setUint32(4, hlenOverride ?? hlen, true);
    bytes.fill(0x20, 8, 8 + hlen);
    bytes.set(encoded, 8);
    return buffer;
  }

  it.each([
    ['a short preamble', new ArrayBuffer(3), 'shorter than the 8-byte preamble'],
    ['a header length past the end', raw({ arrays: [] }, 0, 4096), 'runs past the end'],
    ['a header that is not JSON', raw('{nope'), 'not valid JSON'],
    ['a header with no array list', raw({}), 'no array list'],
    ['a null header', raw('null'), 'no array list'],
    ['an unknown dtype', raw({ arrays: [{ name: 'x', dtype: 'i8', count: 1 }] }, 8),
      'unknown dtype i8'],
    ['a negative count', raw({ arrays: [{ name: 'x', dtype: 'u1', count: -1 }] }, 4),
      'bad count for x'],
    ['a fractional count', raw({ arrays: [{ name: 'x', dtype: 'u1', count: 1.5 }] }, 4),
      'bad count for x'],
    ['an array longer than the body', raw({ arrays: [{ name: 'x', dtype: 'u4', count: 3 }] }, 8),
      'x is truncated'],
    ['a repeated array name', raw({ arrays: [{ name: 'x', dtype: 'u1', count: 4 },
      { name: 'x', dtype: 'u1', count: 4 }] }, 8), 'duplicate array x'],
    ['bytes after the last array', raw({ arrays: [{ name: 'x', dtype: 'u1', count: 4 }] }, 12),
      'arrays end at byte \\d+ but the payload is \\d+ bytes'],
    ['a body shorter than the last array padding',
      raw({ arrays: [{ name: 'x', dtype: 'u1', count: 3 }] }, 3),
      'arrays end at byte \\d+ but the payload is \\d+ bytes'],
  ])('rejects %s with a clear error', (_label, payload, message) => {
    expect(() => parseWaveformPayload(payload as ArrayBuffer)).toThrow(
      new RegExp(`^Bad waveform payload: .*${message}`));
  });

  it('rejects an unpadded header, which would mis-slice even a u1 array', () => {
    const header = { arrays: [{ name: 'x', dtype: 'u1', count: 4 }] };
    const payload = raw(header, 8);
    // Claim a header two bytes longer (two more spaces, still valid JSON), so
    // the array would start two bytes off the 4-byte boundary.
    const dv = new DataView(payload);
    const hlen = dv.getUint32(4, true);
    dv.setUint32(4, hlen + 2, true);
    new Uint8Array(payload).fill(0x20, 8 + hlen, 8 + hlen + 2);
    expect(() => parseWaveformPayload(payload)).toThrow(
      `Bad waveform payload: header length ${hlen + 2} is not padded to 4 bytes`);
  });
});
