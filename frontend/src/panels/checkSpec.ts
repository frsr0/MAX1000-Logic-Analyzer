// The Checks form and the spec it stands for (backend/app/validation.py).
import type { CheckSpec } from '../api/types';

export interface CheckForm {
  maxErrors: string;
  minEvents: string;
  expected: { type: string; fields: string }[];
  durations: { type: string; min: string; max: string }[];   // microseconds
}

const KEY = 'msa_checks';
export const emptyForm = (): CheckForm => ({ maxErrors: '', minEvents: '', expected: [], durations: [] });

/** The rules are kept per browser, like the decoder presets. */
export function loadForm(): CheckForm {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? '{}');
    const form = { ...emptyForm(), ...saved };
    return Array.isArray(form.expected) && Array.isArray(form.durations) ? form : emptyForm();
  } catch {
    return emptyForm();
  }
}

export function saveForm(form: CheckForm): void {
  try { localStorage.setItem(KEY, JSON.stringify(form)); } catch { /* kept until reload */ }
}

/** `0x55` and `12` are numbers, `true` a boolean, `"12"` or `ACK` text. */
function fieldValue(text: string): unknown {
  if (/^(true|false)$/i.test(text)) return text.toLowerCase() === 'true';
  if (/^-?(0x[0-9a-f]+|\d+(\.\d+)?)$/i.test(text)) return Number(text);
  return /^".*"$/.test(text) ? text.slice(1, -1) : text;
}

export function buildSpec(form: CheckForm): { spec: CheckSpec; errors: string[] } {
  const spec: CheckSpec = {};
  const errors: string[] = [];
  for (const [key, text, name] of [['max_errors', form.maxErrors, 'Most error events'],
    ['min_events', form.minEvents, 'Fewest events']] as const) {
    if (!text.trim()) continue;
    const count = Number(text);
    if (Number.isInteger(count) && count >= 0) spec[key] = count;
    else errors.push(`${name} must be a whole number, 0 or more`);
  }
  if (form.expected.length) {
    spec.expected_events = form.expected.map((row, i) => {
      if (!row.type.trim()) errors.push(`Expected event ${i + 1} needs an event type`);
      const fields: Record<string, unknown> = {};
      for (const part of row.fields.split(',').map((p) => p.trim()).filter(Boolean)) {
        const [name, ...rest] = part.split('=');
        if (!rest.length || !name.trim()) errors.push(`Expected event ${i + 1}: write fields as name=value`);
        else fields[name.trim()] = fieldValue(rest.join('=').trim());
      }
      return { type: row.type.trim(), ...(Object.keys(fields).length ? { fields } : {}) };
    });
  }
  if (form.durations.length) {
    spec.duration_bounds = form.durations.map((row, i) => {
      if (!row.type.trim()) errors.push(`Duration rule ${i + 1} needs an event type`);
      const limit = (text: string) => (text.trim() ? Number(text) / 1e6 : undefined);
      const min_s = limit(row.min);
      const max_s = limit(row.max);
      if (min_s === undefined && max_s === undefined) errors.push(`Duration rule ${i + 1} needs a shortest or longest time`);
      else if (Number.isNaN(min_s) || Number.isNaN(max_s)) errors.push(`Duration rule ${i + 1}: times must be numbers`);
      return { type: row.type.trim(), ...(min_s !== undefined ? { min_s } : {}), ...(max_s !== undefined ? { max_s } : {}) };
    });
  }
  return { spec, errors: [...new Set(errors)] };
}
