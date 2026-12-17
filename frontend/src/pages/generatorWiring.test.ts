import { expect, it } from 'vitest';
import type { GeneratorConfig, GeneratorRouteCapability } from '../api/types';
import { pinName, routeWiring } from './generatorWiring';

const cfg = { protocol: 'uart', tx_pin: 20, scl_pin: 1, extra: {} } as unknown as GeneratorConfig;
const route = (outputs: Record<string, string>, physical = true) =>
  ({ protocol: 'x', name: 'X', available: true, physical, outputs, features: [], detail: '' }) as GeneratorRouteCapability;

it('names pins, including sensor pins and unknown ones', () => {
  expect(pinName(3)).toBe('D3 (J1/12)');
  expect(pinName(24)).toBe('Sensor SDA');
  expect(pinName(99)).toBe('pin 99');
});

it('does not claim a capture channel for pins beyond the sixteen channels', () => {
  expect(routeWiring(route({ tx: 'configurable' }), cfg)).toBe('Signal on PIO_06 (PMOD/8).');
});

it('shows nothing for routes it does not understand', () => {
  expect(routeWiring(route({ odd: 'weird' }), cfg)).toBeNull();
  expect(routeWiring(route({ tx: 'mystery' }), cfg)).toBeNull();
  expect(routeWiring(route({ de: 'configurable_gpio' }), cfg)).toBeNull();
  expect(routeWiring(route({ tx: 'd0' }, false), cfg)).toBe('Simulated output, no wiring needed. Send and capture records it on d0.');
  expect(routeWiring(route({ odd: 'weird' }, false), cfg)).toBeNull();
  expect(routeWiring({ ...route({}), outputs: undefined } as never, cfg)).toBeNull();
});
