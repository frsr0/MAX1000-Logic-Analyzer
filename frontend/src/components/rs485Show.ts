// How decoded words are written out: the choice shared by the scope,
// transcript and bus monitor.
import { toHex } from './rs485Scope';

export const SHOW_KINDS = [
  { kind: 'hex', label: 'Hex' },
  { kind: 'bin', label: 'Binary' },
  { kind: 'dec', label: 'Decimal' },
  { kind: 'ascii', label: 'ASCII' },
] as const;
export type ShowKind = (typeof SHOW_KINDS)[number]['kind'];

const SHOW_KEY = 'msa_rs485_show';
const DEFAULT_SHOW: ShowKind[] = ['hex', 'ascii'];

export function formatWords(words: number[], kind: ShowKind, dataBits = 8): string {
  if (kind === 'hex') return toHex(words, dataBits);
  if (kind === 'bin') return words.map((word) => word.toString(2).padStart(dataBits, '0')).join(' ');
  if (kind === 'dec') return words.join(' ');
  return words.map((word) => (word >= 32 && word < 127 ? String.fromCharCode(word) : '.')).join('');
}

/** The chosen kinds, in the order they are listed. */
export function toggleShow(show: ShowKind[], kind: ShowKind): ShowKind[] {
  const next = SHOW_KINDS.map((item) => item.kind)
    .filter((item) => (item === kind ? !show.includes(item) : show.includes(item)));
  return next.length ? next : show;      // something must be shown
}

export function loadShow(): ShowKind[] {
  try {
    const saved = JSON.parse(window.localStorage.getItem(SHOW_KEY) ?? 'null');
    const kept = SHOW_KINDS.map((item) => item.kind).filter((kind) => saved?.includes(kind));
    return kept.length ? kept : DEFAULT_SHOW;
  } catch {
    return DEFAULT_SHOW;
  }
}

export function saveShow(show: ShowKind[]): void {
  try {
    window.localStorage.setItem(SHOW_KEY, JSON.stringify(show));
  } catch {
    // Storage may be unavailable; the choice then lasts until reload.
  }
}
