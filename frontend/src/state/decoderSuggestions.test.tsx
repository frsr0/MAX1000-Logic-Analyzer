// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { DecoderSuggestion } from '../api/types';
import { session } from '../test/session';
import { useApp } from './appStore';
import {
  addSuggestedDecoder, captureBusy, channelRef, describeSuggestion, suggestionChannels, pendingSuggestions, useLoadSuggestions,
  useSuggestions,
} from './decoderSuggestions';
import { waveformView } from './waveformStore';

const uart = (extra: Partial<DecoderSuggestion> = {}): DecoderSuggestion => ({
  decoder_id: 'uart', name: 'UART', channels: { rx: 'd3' }, settings: { baud: 9600 },
  confidence: 0.9, reason: 'because', ...extra });

beforeEach(() => {
  sessionStorage.clear();
  useApp.setState(useApp.getInitialState(), true);
  useSuggestions.setState({ bySession: {}, dismissed: {} });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.useRealTimers(); });

it('keeps the answer per session and ignores one that arrives for a session no longer wanted', async () => {
  let release: (value: { suggestions: DecoderSuggestion[] }) => void = () => {};
  const slow = new Promise<{ suggestions: DecoderSuggestion[] }>((resolve) => { release = resolve; });
  vi.spyOn(api, 'decoderSuggestions').mockImplementation((id) =>
    id === 'old' ? slow : Promise.resolve({ suggestions: [uart({ name: 'new' })] }));
  const stale = useSuggestions.getState().load('old');
  await useSuggestions.getState().load('new');
  release({ suggestions: [uart({ name: 'old' })] });
  await stale;
  expect(Object.keys(useSuggestions.getState().bySession)).toEqual(['new']);
  expect(useSuggestions.getState().bySession.new[0].name).toBe('new');
});

it('shows nothing when the suggestion request fails', async () => {
  vi.spyOn(api, 'decoderSuggestions').mockRejectedValue(new Error('offline'));
  await useSuggestions.getState().load('s');
  expect(useSuggestions.getState().bySession.s).toEqual([]);
});

it('remembers a dismissal for this browser tab, and reads it back', async () => {
  useSuggestions.getState().dismiss('a');
  useSuggestions.getState().dismiss('b');
  expect(useSuggestions.getState().dismissed).toEqual({ a: true, b: true });
  expect(JSON.parse(sessionStorage.getItem('msa_dismissed_suggestions')!)).toEqual(['a', 'b']);
  vi.resetModules();
  expect((await import('./decoderSuggestions')).useSuggestions.getState().dismissed).toEqual({ a: true, b: true });
  sessionStorage.setItem('msa_dismissed_suggestions', '{"not":"a list"}');
  vi.resetModules();
  expect((await import('./decoderSuggestions')).useSuggestions.getState().dismissed).toEqual({});
  sessionStorage.setItem('msa_dismissed_suggestions', 'garbage');
  vi.resetModules();
  expect((await import('./decoderSuggestions')).useSuggestions.getState().dismissed).toEqual({});
});

it('says a capture is busy while it captures, is armed or a run is active', () => {
  expect(captureBusy(null)).toBe(false);
  expect(captureBusy({ capture_state: 'idle' })).toBe(false);
  expect(captureBusy({ capture_state: 'capturing' })).toBe(true);
  expect(captureBusy({ capture_state: 'armed' })).toBe(true);
  expect(captureBusy({ capture_state: 'idle', run_active: true })).toBe(true);
});

it('loads for the open session once it has samples, again after a capture or a decoder change', async () => {
  const lookup = vi.spyOn(api, 'decoderSuggestions').mockResolvedValue({ suggestions: [uart()] });
  renderHook(() => useLoadSuggestions());
  expect(lookup).not.toHaveBeenCalled();
  act(() => useApp.setState({ activeSession: session('s', { num_samples: 0 }) }));
  expect(lookup).not.toHaveBeenCalled();
  act(() => useApp.setState({ activeSession: session('s', { num_samples: 10 }) }));
  await waitFor(() => expect(lookup).toHaveBeenCalledTimes(1));
  expect(useSuggestions.getState().bySession.s).toHaveLength(1);
  act(() => useApp.setState({ status: { capture_state: 'capturing' } as never }));
  act(() => useApp.setState({ status: { capture_state: 'done' } as never }));
  await waitFor(() => expect(lookup).toHaveBeenCalledTimes(2));
  act(() => useApp.setState({ activeSession: session('s', { num_samples: 10,
    decoders: [{ id: 'd' } as never] }) }));
  await waitFor(() => expect(lookup).toHaveBeenCalledTimes(3));
});

it('leaves out suggestions the session already has, whatever the channel order', () => {
  const open = session('s', { decoders: [
    { decoder_id: 'i2c', channels: { scl: 'd1', sda: 'd2' } } as never] });
  const all = { s: [
    uart(), uart({ channels: { rx: 'd4' } }),
    uart({ decoder_id: 'i2c', name: 'I²C', channels: { sda: 'd2', scl: 'd1' } })] };
  expect(pendingSuggestions(open, all).map((s) => s.channels.rx)).toEqual(['d3', 'd4']);
  expect(pendingSuggestions(null, all)).toEqual([]);
  expect(pendingSuggestions(session('other'), all)).toEqual([]);
});

it('describes a suggestion in a phrase', () => {
  expect(describeSuggestion(uart(), [])).toBe('UART at 9600 Bd on d3');
  expect(describeSuggestion(uart({ decoder_id: 'can', name: 'CAN', settings: { bit_rate: 500000 } }), []))
    .toBe('CAN at 500 kbit/s on d3');
  expect(describeSuggestion(uart({ name: 'I²C', settings: {}, channels: { scl: 'd1', sda: 'd2' } }), []))
    .toBe('I²C on d1, d2');
  expect(describeSuggestion(uart({ name: 'X', settings: {}, channels: { a: 'd1', b: 'd1' } }), [])).toBe('X on d1');
});

it('shows the name a channel was given, but not the default one', () => {
  const channels = [
    { id: 'd1', name: 'MIL TX CH1' }, { id: 'd2', name: 'CH2 D2' }, { id: 'd3', name: 'CH3' },
    { id: 'd4', name: 'CH1 odd' }, { id: 'd5', name: '' }, { id: 'a1', name: 'AIN3 J1 / 5' },
    { id: 'a2', name: 'ADC0 unmapped' }, { id: 'a3', name: 'Shunt' }, { id: 'd6', name: 'D6' },
  ];
  expect(describeSuggestion(uart({ channels: { rx: 'd1' } }), channels))
    .toBe('UART at 9600 Bd on MIL TX CH1 (d1)');
  expect(channelRef('d2', channels)).toBe('d2');
  expect(channelRef('d3', channels)).toBe('d3');
  expect(channelRef('d4', channels)).toBe('CH1 odd (d4)');
  expect(channelRef('d5', channels)).toBe('d5');
  expect(channelRef('a1', channels)).toBe('a1');
  expect(channelRef('a2', channels)).toBe('a2');
  expect(channelRef('a3', channels)).toBe('Shunt (a3)');
  expect(channelRef('d6', channels)).toBe('d6');
  expect(channelRef('d9', channels)).toBe('d9');
  expect(suggestionChannels(uart({ channels: { a: 'd1', b: 'd1', c: 'd2' } }))).toEqual(['d1', 'd2']);
});

it('adds a suggested decoder, then follows it until it is done', async () => {
  vi.useFakeTimers();
  const add = vi.spyOn(api, 'addDecoder').mockResolvedValue({} as never);
  const refresh = vi.fn().mockResolvedValue(undefined);
  useApp.setState({ refreshActiveSession: refresh, activeSession: session('s', { decoders: [
    { status: 'running' } as never] }) });
  const annotations = vi.spyOn(waveformView, 'requestAnnotations').mockResolvedValue();
  await addSuggestedDecoder('s', uart());
  expect(add).toHaveBeenCalledWith('s', { decoder_id: 'uart', name: 'UART', channels: { rx: 'd3' }, settings: { baud: 9600 } });
  expect(refresh).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(700);
  expect(refresh).toHaveBeenCalledTimes(2);
  expect(annotations).toHaveBeenCalledWith(0);
  // a second add replaces the first poll; done decoders end it
  await addSuggestedDecoder('s', uart());
  useApp.setState({ activeSession: session('s', { decoders: [{ status: 'done' } as never] }) });
  await vi.advanceTimersByTimeAsync(700);
  const calls = refresh.mock.calls.length;
  await vi.advanceTimersByTimeAsync(2100);
  expect(refresh.mock.calls.length).toBe(calls);
});

it('stops following when the session is closed or after a minute of polling', async () => {
  vi.useFakeTimers();
  vi.spyOn(api, 'addDecoder').mockResolvedValue({} as never);
  const refresh = vi.fn().mockResolvedValue(undefined);
  useApp.setState({ refreshActiveSession: refresh, activeSession: null });
  vi.spyOn(waveformView, 'requestAnnotations').mockResolvedValue();
  await addSuggestedDecoder('s', uart());
  await vi.advanceTimersByTimeAsync(700);
  const closed = refresh.mock.calls.length;
  await vi.advanceTimersByTimeAsync(2100);
  expect(refresh.mock.calls.length).toBe(closed);

  useApp.setState({ activeSession: session('s', { decoders: [{ status: 'running' } as never] }) });
  refresh.mockClear();
  await addSuggestedDecoder('s', uart());
  await vi.advanceTimersByTimeAsync(700 * 70);
  expect(refresh.mock.calls.length).toBe(1 + 61);
});

it('tells the user when adding fails and does not poll', async () => {
  vi.useFakeTimers();
  vi.spyOn(api, 'addDecoder').mockRejectedValue(new Error('no such channel'));
  const toast = vi.fn();
  const refresh = vi.fn();
  useApp.setState({ toast, refreshActiveSession: refresh });
  await addSuggestedDecoder('s', uart());
  expect(toast).toHaveBeenCalledWith('error', 'no such channel');
  await vi.advanceTimersByTimeAsync(2100);
  expect(refresh).not.toHaveBeenCalled();
});
