// Plain-words wiring line for the generator page, built only from what the page
// already knows: the route capability the backend advertises and the pins chosen
// in the form. Anything it does not understand is left out rather than guessed.
import type { GeneratorConfig, GeneratorRouteCapability } from '../api/types';
import { PIN_OPTIONS } from '../components/milPins';

const SENSOR_PIN_LABELS: Record<number, string> = { 23: 'Sensor SDO', 24: 'Sensor SDA', 25: 'Sensor SCL' };
const LAST_CAPTURE_CHANNEL = 15;

/** Role names as the form words them, and where in the form the role's pin lives. */
const ROLES: Record<string, { label: string; pin: (cfg: GeneratorConfig) => number | undefined }> = {
  tx: { label: 'TX', pin: (cfg) => cfg.tx_pin },
  a: { label: 'A / -', pin: (cfg) => cfg.scl_pin },
  b: { label: 'B / +', pin: (cfg) => cfg.tx_pin },
  de: { label: 'DE', pin: (cfg) => cfg.extra?.de_pin },
  sda: { label: 'SDA', pin: (cfg) => cfg.tx_pin },
  scl: { label: 'SCL', pin: (cfg) => cfg.scl_pin },
  mosi: { label: 'MOSI', pin: (cfg) => cfg.tx_pin },
  sclk: { label: 'SCLK', pin: (cfg) => cfg.scl_pin },
  cs: { label: 'CS', pin: (cfg) => cfg.extra?.cs_pin },
  miso: { label: 'MISO', pin: (cfg) => cfg.extra?.miso_pin ?? 23 },
  swclk: { label: 'SWCLK', pin: (cfg) => cfg.scl_pin },
  swdio: { label: 'SWDIO', pin: (cfg) => cfg.tx_pin },
  data: { label: 'Data', pin: (cfg) => cfg.tx_pin },
  clock: { label: 'Clock', pin: (cfg) => cfg.scl_pin },
};

/** A pin by its name on the board, e.g. "D3 (J1/12)". */
export function pinName(pin: number): string {
  return PIN_OPTIONS.find((option) => option.pin === pin)?.label ?? SENSOR_PIN_LABELS[pin] ?? `pin ${pin}`;
}

/**
 * Where the signal comes out for this route and how to capture it, or null when
 * the route's outputs are not of a kind this page understands.
 */
export function routeWiring(route: GeneratorRouteCapability, cfg: GeneratorConfig): string | null {
  const roles = Object.entries(route.outputs ?? {}).filter(([role]) => role in ROLES);
  const fixed = roles.filter(([, where]) => /^d\d+$/.test(where)).map(([, where]) => where);
  if (!route.physical) {
    // A simulated route: no pins to wire, the channels are fixed.
    return fixed.length
      ? `Simulated output, no wiring needed. Send and capture records it on ${fixed.join(', ')}.`
      : null;
  }
  const named: string[] = [];
  const captured: string[] = [];
  for (const [role, where] of roles) {
    if (!where.startsWith('configurable')) continue;
    const { label, pin } = ROLES[role];
    const chosen = pin(cfg);
    if (chosen === undefined) continue;
    const kind = where === 'configurable_input' ? ' input' : '';
    named.push(`${label}${kind} on ${pinName(chosen)}`);
    if (where === 'configurable' && chosen <= LAST_CAPTURE_CHANNEL) captured.push(`d${chosen}`);
  }
  if (!named.length) return null;
  const subject = named.length === 1 && roles.length === 1 ? `Signal on ${named[0].replace(/^.* on /, '')}` : named.join(', ');
  const capture = captured.length
    ? ` Send and capture records ${captured.length === 1 ? 'it' : 'them'} on ${captured.join(', ')}.`
    : '';
  return `${subject}.${capture}`;
}
