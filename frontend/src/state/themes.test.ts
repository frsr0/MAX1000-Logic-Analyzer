// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest';
import { COLORS, DEFAULT_COLORS } from '../waveform/renderer';
import {
  DEFAULT_VIEWER_SETTINGS, THEMES, applyAppearance, effectiveTheme, sanitizeViewerSettings,
} from './themes';

afterEach(() => { vi.unstubAllGlobals(); applyAppearance(DEFAULT_VIEWER_SETTINGS); });

it('keeps the original dark and light looks first, with unique ids', () => {
  expect(THEMES.slice(0, 2).map((t) => t.id)).toEqual(['dark', 'light']);
  expect(new Set(THEMES.map((t) => t.id)).size).toBe(THEMES.length);
});

it('has a CSS block for every themed id other than the default', async () => {
  // global.css is the source of truth for colours; a theme without a block
  // would silently render as the dark default.
  // @ts-expect-error node builtins have no types in this browser-only project
  const { readFileSync } = await import('node:fs');
  const css = readFileSync('src/styles/global.css', 'utf-8') as string;
  for (const t of THEMES.filter((x) => x.id !== 'dark')) {
    expect(css).toContain(`[data-theme="${t.id}"]`);
  }
});

it('gives every light theme its own light shading, not the dark defaults', async () => {
  // A light theme that leaves these to :root draws dark panels, inputs and
  // buttons under its dark text (Original light did, until 2026-12-15).
  // @ts-expect-error node builtins have no types in this browser-only project
  const { readFileSync } = await import('node:fs');
  const css = readFileSync('src/styles/global.css', 'utf-8') as string;
  const declared = (id: string) => {
    const names = new Set<string>();
    for (const rule of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      const selectors = rule[1].split(',').map((s) => s.trim());
      if (!selectors.includes(`[data-theme="${id}"]`)) continue;
      for (const decl of rule[2].matchAll(/(--[\w-]+)\s*:/g)) names.add(decl[1]);
    }
    return names;
  };
  const shading = ['--shade-rgb', '--chrome-rgb', '--chrome-hi-rgb', '--btn-rgb',
    '--primary-a', '--primary-b', '--primary-border', '--accent-rgb', '--glow-rgb'];
  const light = THEMES.filter((t) => t.scheme === 'light');
  expect(light.map((t) => t.id)).toEqual(['light', 'sand']);
  for (const t of light) {
    const names = declared(t.id);
    expect(shading.filter((name) => !names.has(name)), t.id).toEqual([]);
    expect(names.has('--deep-rgb'), `${t.id} --deep-rgb`).toBe(false);
  }
  // Buttons, alerts, badges and toasts hard-coded for a dark page: every light
  // theme overrides the same ones.
  const overridden = (id: string) => new Set([...css.matchAll(
    new RegExp(`\\[data-theme="${id}"\\] ([^,{]+)`, 'g'))].map((m) => m[1].trim()));
  const sand = overridden('sand');
  expect(sand.has('button.danger')).toBe(true);
  for (const t of light) {
    const own = overridden(t.id);
    expect([...sand].filter((sel) => !own.has(sel)), t.id).toEqual([]);
  }
});

it('only accepts the offered notification times', () => {
  for (const bad of [3, 1e12, -1, '4', null]) {
    expect(sanitizeViewerSettings({ toastSeconds: bad }).toastSeconds).toBe(4);
  }
  for (const ok of [2, 8, 15, 0]) expect(sanitizeViewerSettings({ toastSeconds: ok }).toastSeconds).toBe(ok);
});

it('drops unknown or malformed stored values', () => {
  expect(sanitizeViewerSettings({ theme: 'nope', startPage: 'x', toastSeconds: -3,
    defaultSampleRate: 'big', reduceMotion: 'yes' })).toEqual(DEFAULT_VIEWER_SETTINGS);
  expect(sanitizeViewerSettings('junk')).toEqual(DEFAULT_VIEWER_SETTINGS);
  expect(sanitizeViewerSettings({ theme: 'dusk', startPage: 'device' }))
    .toMatchObject({ theme: 'dusk', startPage: 'device' });
});

it('follows the system scheme, keeping the chosen theme when it already fits', () => {
  const media = (dark: boolean) => vi.stubGlobal('matchMedia', () => ({ matches: dark }));
  media(false);
  expect(effectiveTheme({ theme: 'amber', followSystem: true }).id).toBe('light');
  expect(effectiveTheme({ theme: 'sand', followSystem: true }).id).toBe('sand');
  media(true);
  expect(effectiveTheme({ theme: 'sand', followSystem: true }).id).toBe('dark');
  expect(effectiveTheme({ theme: 'amber', followSystem: true }).id).toBe('amber');
  expect(effectiveTheme({ theme: 'sand', followSystem: false }).id).toBe('sand');
});

it('assumes dark when the browser cannot report a system scheme', () => {
  vi.stubGlobal('matchMedia', undefined);
  expect(effectiveTheme({ theme: 'sand', followSystem: true }).id).toBe('dark');
});

it('falls back to the default theme for an unknown id', () => {
  expect(effectiveTheme({ theme: 'nope', followSystem: false }).id).toBe('dark');
});

it('leaves the original looks with their original minimap colours', () => {
  for (const theme of ['dark', 'light', 'sand']) {
    applyAppearance({ ...DEFAULT_VIEWER_SETTINGS, theme });
    expect([COLORS.minimapBg, COLORS.minimapFrame]).toEqual(['#10131a', '#7fa3c8']);
  }
  applyAppearance({ ...DEFAULT_VIEWER_SETTINGS, theme: 'amber' });
  expect(COLORS.minimapBg).not.toBe('#10131a');
});

it('applies the waveform palette per theme and restores the defaults', () => {
  applyAppearance({ ...DEFAULT_VIEWER_SETTINGS, theme: 'phosphor' });
  expect(COLORS.bg).not.toBe(DEFAULT_COLORS.bg);
  expect(COLORS.cursorA).toBe(DEFAULT_COLORS.cursorA);
  applyAppearance({ ...DEFAULT_VIEWER_SETTINGS, theme: 'dark' });
  expect(COLORS).toEqual(DEFAULT_COLORS);
});
