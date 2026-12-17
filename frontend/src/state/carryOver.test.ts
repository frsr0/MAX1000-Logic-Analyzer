// @vitest-environment jsdom
import { beforeEach, expect, it } from 'vitest';
import type { ChannelInfo } from '../api/types';
import { session } from '../test/session';
import {
  carryOverFor, hasCustomChannelSetup, readKeepChannels, readKeepDecoders, writeKeepChannels, writeKeepDecoders,
} from './carryOver';

beforeEach(() => localStorage.clear());

it('remembers both preferences, on by default', () => {
  expect(readKeepDecoders()).toBe(true);
  expect(readKeepChannels()).toBe(true);
  writeKeepDecoders(false);
  writeKeepChannels(false);
  expect(readKeepDecoders()).toBe(false);
  expect(readKeepChannels()).toBe(false);
  writeKeepDecoders(true);
  writeKeepChannels(true);
  expect(readKeepDecoders()).toBe(true);
  expect(readKeepChannels()).toBe(true);
});

it('names the sessions to copy from: decoders only for single captures that have them, channels always', () => {
  const withDecoders = { id: 's1', decoders: [{}] } as never;
  const both = { decoders: true, channels: true };
  expect(carryOverFor(withDecoders, 'single')).toEqual({ decodersFrom: 's1', channelsFrom: 's1' });
  expect(carryOverFor(withDecoders, 'rolling')).toEqual({ channelsFrom: 's1' });
  expect(carryOverFor({ id: 's1', decoders: [] }, 'single')).toEqual({ channelsFrom: 's1' });
  expect(carryOverFor(null, 'single')).toEqual({});
  expect(carryOverFor(withDecoders, 'single', { decoders: false, channels: true })).toEqual({ channelsFrom: 's1' });
  expect(carryOverFor(withDecoders, 'single', { decoders: true, channels: false })).toEqual({ decodersFrom: 's1' });
  expect(carryOverFor(withDecoders, 'single', { decoders: false, channels: false })).toEqual({});
  expect(carryOverFor(withDecoders, 'single', both)).toEqual({ decodersFrom: 's1', channelsFrom: 's1' });
  writeKeepDecoders(false);
  expect(carryOverFor(withDecoders, 'single')).toEqual({ channelsFrom: 's1' });
  writeKeepChannels(false);
  expect(carryOverFor(withDecoders, 'single')).toEqual({});
});

const digital = (i: number, extra: Partial<ChannelInfo> = {}) => ({
  id: `d${i}`, name: `CH${i} PIN${i}`, type: 'digital', enabled: true, units: 'V',
  color: ['#4fc3f7', '#81c784', '#ffb74d'][i], ...extra,
}) as ChannelInfo;
const analog = (i: number, extra: Partial<ChannelInfo> = {}) => ({
  id: `a${i}`, name: `AIN${i} PMOD`, board_label: `AIN${i}`, type: 'analog', enabled: true,
  color: ['#ffd54f', '#4fc3f7'][i], ...extra,
}) as ChannelInfo;
const withChannels = (channels: ChannelInfo[], enabled_digital = [0, 1, 2]) => {
  const s = session('x', { channels });
  s.settings = { ...s.settings, enabled_digital };
  return s;
};

it('tells a default channel setup from a customised one', () => {
  expect(hasCustomChannelSetup(null)).toBe(false);
  expect(hasCustomChannelSetup(withChannels([digital(0), digital(1), analog(0), analog(1)]))).toBe(false);
  // channels without a colour or board label (imports) are not customised
  expect(hasCustomChannelSetup(withChannels([digital(0, { color: null }), analog(0, { board_label: null, color: null })]))).toBe(false);
  // a row type that is neither (decoder row) is ignored
  expect(hasCustomChannelSetup(withChannels([digital(0), { id: 'dec', type: 'decoder', name: 'row' } as ChannelInfo]))).toBe(false);
  // a line the capture never took is not "hidden"
  expect(hasCustomChannelSetup(withChannels([digital(0), digital(1, { enabled: false })], [0]))).toBe(false);

  expect(hasCustomChannelSetup(withChannels([digital(0, { name: 'RX' })]))).toBe(true);
  expect(hasCustomChannelSetup(withChannels([digital(0, { color: '#000000' })]))).toBe(true);
  expect(hasCustomChannelSetup(withChannels([digital(1, { enabled: false })]))).toBe(true);
  expect(hasCustomChannelSetup(withChannels([analog(0, { name: 'Sense' })]))).toBe(true);
  expect(hasCustomChannelSetup(withChannels([analog(0), analog(1, { color: '#000000' })]))).toBe(true);
  expect(hasCustomChannelSetup(withChannels([analog(0, { enabled: false })]))).toBe(true);
  expect(hasCustomChannelSetup(withChannels([digital(0), { id: 'bus_a', type: 'bus', name: 'B' } as ChannelInfo]))).toBe(true);
  expect(hasCustomChannelSetup(withChannels([{ id: 'x_1', type: 'derived', name: 'F' } as ChannelInfo]))).toBe(true);
  const noSettings = withChannels([digital(0, { enabled: false })]);
  (noSettings as { settings: unknown }).settings = undefined;
  expect(hasCustomChannelSetup(noSettings)).toBe(false);
});
