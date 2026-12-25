// The pin table's rows: capture channel -> board label -> header -> FPGA pin.
import type { PinMapInfo } from '../api/types';

export type PinRow = PinMapInfo & { channel: number; channelLabel: string; use: string };

// Pool 0-22 are the MKR and PMOD pads the generator can drive; 23-25 are the
// on-board accelerometer's SDO (input only), SDA and SCL.
const SENSOR_SDO = 23;

function useOf(pin: number, captured: boolean): string {
  if (pin > SENSOR_SDO) return captured ? 'captured; sensor bus' : 'sensor bus; not captured directly';
  if (pin === SENSOR_SDO) return captured ? 'captured; sensor output' : 'sensor output (input only); not captured directly';
  return captured ? 'captured; generator can drive' : 'generator can drive; not captured directly';
}

/** Captured pins first in channel order, then the rest in pin order. */
export function pinRows(pins: PinMapInfo[], channelPins?: number[]): PinRow[] {
  return pins.map((pin) => {
    const index = pin.pin_index ?? -1;
    const channel = channelPins?.indexOf(index) ?? -1;
    return {
      ...pin,
      channel,
      channelLabel: channel >= 0 ? `CH${channel}` : '—',
      use: channelPins?.length ? useOf(index, channel >= 0) : '—',
    };
  }).sort((a, b) => (a.channel < 0 ? 100 + (a.pin_index ?? 0) : a.channel)
    - (b.channel < 0 ? 100 + (b.pin_index ?? 0) : b.channel));
}
