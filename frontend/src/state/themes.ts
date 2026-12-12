// Appearance: the theme registry and the code that applies viewer settings to
// the document. Colours for the UI live in global.css ([data-theme="id"]
// blocks; `dark` is :root, `light` is the original light block). This file
// names the themes, previews them, and carries the waveform canvas palette
// that CSS variables cannot reach.
import { COLORS, DEFAULT_COLORS } from '../waveform/renderer';
import { waveformView } from './waveformStore';

export interface ThemeDef {
  id: string;
  label: string;
  blurb: string;
  scheme: 'dark' | 'light';
  /** Preview chips: page background, panel, accent. */
  swatch: [string, string, string];
  /** Overrides for the waveform canvas; the rest keep the defaults. */
  canvas?: Partial<typeof COLORS>;
}

export const THEMES: ThemeDef[] = [
  { id: 'dark', label: 'Original dark', scheme: 'dark',
    blurb: 'The default look: deep navy with a cyan accent.',
    swatch: ['#0b1020', '#172238', '#7ad9ff'] },
  { id: 'light', label: 'Original light', scheme: 'light',
    blurb: 'The original light look: cool grey-blue.',
    swatch: ['#eef3f8', '#d8e2ef', '#005f8c'] },
  { id: 'amber', label: 'Amber terminal', scheme: 'dark',
    blurb: 'Warm amber on near-black, like an old bench scope.',
    swatch: ['#120c05', '#2a1d0c', '#ffb454'],
    canvas: { bg: '#0f0a04', grid: '#2a1d0c', axis: '#d9b172', label: '#e6c58f',
      labelBg: '#171007', selection: 'rgba(255,180,84,0.14)', density: '#8f6a3d',
      annotNormal: '#5a4020' } },
  { id: 'phosphor', label: 'Phosphor green', scheme: 'dark',
    blurb: 'Green CRT phosphor on black.',
    swatch: ['#040b06', '#0f2415', '#4ef08a'],
    canvas: { bg: '#030906', grid: '#0f2415', axis: '#7fd9a0', label: '#9be8b5',
      labelBg: '#07120b', selection: 'rgba(78,240,138,0.13)', density: '#3d8f5a',
      annotNormal: '#1f5236' } },
  { id: 'dusk', label: 'Dusk', scheme: 'dark',
    blurb: 'Violet twilight with a soft pink accent.',
    swatch: ['#15102a', '#261c4a', '#c9a0ff'],
    canvas: { bg: '#0f0c1f', grid: '#211a3d', axis: '#b6a6dd', label: '#c8baea',
      labelBg: '#161230', selection: 'rgba(201,160,255,0.14)', density: '#6a4f9f',
      annotNormal: '#43336e' } },
  { id: 'arctic', label: 'Arctic', scheme: 'dark',
    blurb: 'Cool slate and ice blue, easy on the eyes.',
    swatch: ['#1b222d', '#2e3848', '#88c0d0'],
    canvas: { bg: '#161c25', grid: '#252e3b', axis: '#a9bccd', label: '#c0cfdd',
      labelBg: '#1b222d', selection: 'rgba(136,192,208,0.14)', density: '#587a91',
      annotNormal: '#3b5468' } },
  { id: 'graphite', label: 'Graphite', scheme: 'dark',
    blurb: 'Neutral greys with a clean white accent.',
    swatch: ['#16171a', '#2a2c31', '#e4e6eb'],
    canvas: { bg: '#101113', grid: '#222428', axis: '#b4b8c0', label: '#cdd0d6',
      labelBg: '#16171a', selection: 'rgba(228,230,235,0.12)', density: '#6c7078',
      annotNormal: '#40444c' } },
  { id: 'sand', label: 'Sand', scheme: 'light',
    blurb: 'Warm paper tones for bright rooms.',
    swatch: ['#f6f1e7', '#e5dbc6', '#9a4d12'] },
  { id: 'contrast', label: 'High contrast', scheme: 'dark',
    blurb: 'Black, white and yellow with strong borders.',
    swatch: ['#000000', '#1a1a1a', '#ffe600'],
    canvas: { bg: '#000000', grid: '#3a3a3a', axis: '#ffffff', label: '#ffffff',
      labelBg: '#000000', selection: 'rgba(255,230,0,0.2)', density: '#9a9a9a',
      annotNormal: '#444444' } },
];

export const DEFAULT_THEME = 'dark';
export const themeById = (id: string) => THEMES.find((t) => t.id === id);

export const START_PAGES = ['capture', 'sessions', 'device', 'generator', 'mil',
  'diagnostics'] as const;
export type StartPage = typeof START_PAGES[number];

/** Allowed notification times in seconds; 0 keeps a toast until it is dismissed. */
export const TOAST_SECONDS = [2, 4, 8, 15, 0] as const;

export interface ViewerSettings {
  theme: string;
  /** Follow the OS light/dark setting, using the chosen theme where it fits. */
  followSystem: boolean;
  reduceMotion: boolean;
  /** How long an info/success toast stays (errors stay twice as long); 0 = until clicked. */
  toastSeconds: number;
  startPage: StartPage;
  defaultSampleRate: number;
  defaultNumSamples: number;
}

export const DEFAULT_VIEWER_SETTINGS: ViewerSettings = {
  theme: DEFAULT_THEME,
  followSystem: false,
  reduceMotion: false,
  toastSeconds: 4,
  startPage: 'capture',
  defaultSampleRate: 1_000_000,
  defaultNumSamples: 100_000,
};

/** Fills gaps and drops values this build does not know (old or hand-edited storage). */
export function sanitizeViewerSettings(raw: unknown): ViewerSettings {
  const src = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>;
  const d = DEFAULT_VIEWER_SETTINGS;
  const num = (v: unknown, fallback: number) =>
    typeof v === 'number' && Number.isFinite(v) ? v : fallback;
  return {
    theme: typeof src.theme === 'string' && themeById(src.theme) ? src.theme : d.theme,
    followSystem: src.followSystem === true,
    reduceMotion: src.reduceMotion === true,
    toastSeconds: (TOAST_SECONDS as readonly unknown[]).includes(src.toastSeconds)
      ? src.toastSeconds as number : d.toastSeconds,
    startPage: (START_PAGES as readonly unknown[]).includes(src.startPage)
      ? src.startPage as StartPage : d.startPage,
    // 0 is kept: it is what a cleared input holds while the user retypes it.
    defaultSampleRate: Math.max(0, num(src.defaultSampleRate, d.defaultSampleRate)),
    defaultNumSamples: Math.max(0, num(src.defaultNumSamples, d.defaultNumSamples)),
  };
}

/** The OS colour-scheme query, or null where the browser has none. */
export const systemScheme = () =>
  typeof window.matchMedia === 'function'
    ? window.matchMedia('(prefers-color-scheme: dark)') : null;
const systemPrefersDark = () => systemScheme()?.matches ?? true;

/** The theme actually shown, after "follow system" is taken into account. */
export function effectiveTheme(s: Pick<ViewerSettings, 'theme' | 'followSystem'>): ThemeDef {
  const chosen = themeById(s.theme) ?? THEMES[0];
  if (!s.followSystem) return chosen;
  const want = systemPrefersDark() ? 'dark' : 'light';
  return chosen.scheme === want ? chosen : themeById(want)!;
}

/** Pushes the viewer settings onto the document and the waveform canvas. */
export function applyAppearance(s: ViewerSettings) {
  const theme = effectiveTheme(s);
  const root = document.documentElement;
  root.dataset.theme = theme.id;
  root.dataset.motion = s.reduceMotion ? 'reduced' : 'full';
  // Themes with their own canvas tint the minimap to match it.
  const c = theme.canvas;
  Object.assign(COLORS, DEFAULT_COLORS, c && { minimapBg: c.labelBg, minimapFrame: c.axis }, c);
  waveformView.notify();
}
