import { afterEach, describe, expect, it, vi } from 'vitest';
import { backendUrl, backendWebSocketUrl, localOriginRedirect } from './endpoint';

const loc = (hostname: string, port: string, protocol = 'http:') => ({
  hostname, port, protocol, host: port ? `${hostname}:${port}` : hostname,
  pathname: '/capture', search: '?a=1', hash: '#x',
});

describe('backend endpoint URLs', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('keeps every request same-origin (the access cookie is per origin)', () => {
    vi.stubGlobal('location', loc('127.0.0.1', '8000'));
    expect(backendUrl('/api/status')).toBe('/api/status');
    expect(backendWebSocketUrl('/ws/status')).toBe('ws://127.0.0.1:8000/ws/status');

    vi.stubGlobal('location', loc('192.168.1.12', '8000', 'https:'));
    expect(backendWebSocketUrl('/ws/status')).toBe('wss://192.168.1.12:8000/ws/status');
  });

  it('moves a localhost:8000 page to 127.0.0.1 (no Windows IPv6 stall)', () => {
    expect(localOriginRedirect(loc('localhost', '8000')))
      .toBe('http://127.0.0.1:8000/capture?a=1#x');
    expect(localOriginRedirect(loc('localhost', '5173'))).toBeNull();
    expect(localOriginRedirect(loc('127.0.0.1', '8000'))).toBeNull();
    expect(localOriginRedirect(loc('192.168.1.12', '8000'))).toBeNull();
  });

  it('reads the real location by default', () => {
    vi.stubGlobal('location', loc('localhost', '8000'));
    expect(localOriginRedirect()).toBe('http://127.0.0.1:8000/capture?a=1#x');
  });
});
