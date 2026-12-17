// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { ChannelInfo, DecoderDescription, DecoderInstance, DecoderSuggestion } from '../api/types';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { session } from '../test/session';
import { DecoderPanel } from './DecoderPanel';
import { useSuggestions } from '../state/decoderSuggestions';

const channel = (id: string, type: ChannelInfo['type']): ChannelInfo => ({ id, name: id.toUpperCase(), type,
  enabled: true, color: null, units: '', volts_per_div: 1, offset: 0, probe_attenuation: 1,
  cal_gain: 1, cal_offset: 0, threshold: 0, coupling: 'DC', members: [], display_base: 'hex' });
const decoder = (id: string, extra: Partial<DecoderInstance> = {}): DecoderInstance => ({ id, decoder_id: 'uart',
  name: '', enabled: true, channels: { rx: 'd0' }, settings: {}, status: 'done', event_count: 3,
  warning_count: 0, ...extra });
const uart: DecoderDescription = { id: 'uart', name: 'UART', description: '', consumes: null,
  channels: [{ role: 'rx', name: 'RX', required: true, types: ['digital', 'analog'] }], settings: [
    { key: 'baud', name: 'Baud', type: 'enum', default: 9600, options: [9600, 'auto'], help: '' },
    { key: 'invert', name: 'Invert', type: 'bool', default: false, help: '' },
    { key: 'label', name: 'Label', type: 'str', default: '', help: '' },
    { key: 'bits', name: 'Bits', type: 'int', default: 8, help: '' },
  ] };
const multi: DecoderDescription = { id: 'multi', name: 'Parallel', description: '', consumes: null,
  channels: Array.from({ length: 10 }, (_, bit) => ({ role: `bit${bit}`, name: `Bit ${bit}`,
    required: bit < 2, types: ['digital'] })), settings: [] };
const stacked: DecoderDescription = { id: 'stacked', name: 'Stacked', description: '', consumes: 'uart', channels: [], settings: [] };
const custom: DecoderDescription = { id: 'custom', name: 'Custom', description: '', consumes: null, channels: [], settings: [
  { key: 'mode', name: 'Mode', type: 'enum', default: 'legacy', options: null, help: '' },
  { key: 'note', name: 'Note', type: 'str', default: undefined, help: '' },
] };

const nativeSetInterval = globalThis.setInterval;
const nativeClearInterval = globalThis.clearInterval;
let intervalCallback: (() => Promise<void>) | undefined;
beforeEach(() => {
  localStorage.clear(); useApp.setState(useApp.getInitialState(), true);
  useSuggestions.setState({ bySession: {} });
  intervalCallback = undefined;
  vi.spyOn(globalThis, 'setInterval').mockImplementation(((callback: TimerHandler, delay?: number, ...args: unknown[]) => {
    if (delay === 700) { intervalCallback = callback as () => Promise<void>; return 42 as never; }
    return nativeSetInterval(callback, delay, ...args);
  }) as typeof setInterval);
  vi.spyOn(globalThis, 'clearInterval').mockImplementation(((handle?: number) => {
    if (handle !== 42) nativeClearInterval(handle);
  }) as typeof clearInterval);
  vi.spyOn(api, 'addDecoder').mockResolvedValue({} as never);
  vi.spyOn(api, 'runDecoder').mockResolvedValue({} as never);
  vi.spyOn(api, 'patchDecoder').mockResolvedValue({} as never);
  vi.spyOn(api, 'cancelDecoder').mockResolvedValue({} as never);
  vi.spyOn(api, 'deleteDecoder').mockResolvedValue({} as never);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); waveformView.selectionStart = null; waveformView.selectionEnd = null; });

it('shows the empty state', () => {
  render(<DecoderPanel />); expect(screen.getByText('No session open.')).toBeTruthy();
});

const suggestion = (extra: Partial<DecoderSuggestion> = {}): DecoderSuggestion => ({
  decoder_id: 'uart', name: 'UART', channels: { rx: 'd0' }, settings: { baud: 9600 },
  confidence: 0.9, reason: 'Idle-high line with 104 µs bits on d0.', ...extra });

it('offers a suggestion from the backend with both ways to take it', async () => {
  const toast = vi.fn();
  const refreshActiveSession = vi.fn().mockResolvedValue(undefined);
  useApp.setState({ activeSession: session('s', {
    channels: [channel('d0', 'digital')], decoders: [],
  }), decoderTypes: [uart], toast, refreshActiveSession });
  useSuggestions.setState({ bySession: { s: [suggestion()] } });
  render(<DecoderPanel />);
  expect(screen.getByText(/Suggested protocol: UART/)).toBeTruthy();
  expect(screen.getByText(/104 µs bits on d0/)).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: 'Configure UART on d0' }));
  expect(screen.getByRole('combobox', { name: 'Decoder' })).toHaveProperty('value', 'uart');
  expect(screen.getByRole('combobox', { name: 'RX *' })).toHaveProperty('value', 'd0');
  expect(toast).not.toHaveBeenCalled();
  expect(api.addDecoder).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: 'Add and decode UART on d0' }));
  await waitFor(() => expect(api.addDecoder).toHaveBeenCalledWith('s', {
    decoder_id: 'uart', name: 'UART', channels: { rx: 'd0' }, settings: { baud: 9600 } }));
  await waitFor(() => expect(refreshActiveSession).toHaveBeenCalled());
});

it('gives each suggestion card controls with their own names, even for the same decoder type', () => {
  useApp.setState({ activeSession: session('s', {
    channels: [{ ...channel('d1', 'digital'), name: 'MIL TX CH1' }, channel('d0', 'digital')], decoders: [],
  }), decoderTypes: [uart] });
  useSuggestions.setState({ bySession: { s: [
    suggestion({ channels: { rx: 'd1' } }), suggestion({ channels: { rx: 'd0' } })] } });
  render(<DecoderPanel />);
  const names = screen.getAllByRole('button').map((b) => b.getAttribute('aria-label') ?? b.textContent);
  expect(names).toEqual(expect.arrayContaining([
    'Add and decode UART on d1', 'Configure UART on d1', 'Add and decode UART on d0', 'Configure UART on d0']));
  expect(new Set(names).size).toBe(names.length);
  expect(screen.getByText(/Suggested protocol: UART at 9600 Bd on MIL TX CH1 \(d1\)/)).toBeTruthy();
});

it('does not offer a suggestion the session already has, nor for a session with none', () => {
  useApp.setState({ activeSession: session('s', {
    channels: [channel('d0', 'digital')], decoders: [decoder('have', { channels: { rx: 'd0' } })],
  }), decoderTypes: [uart] });
  useSuggestions.setState({ bySession: { s: [suggestion(), suggestion({ decoder_id: 'i2c', name: 'I²C',
    channels: { scl: 'd1', sda: 'd2' }, settings: {} })], other: [suggestion()] } });
  render(<DecoderPanel />);
  expect(screen.queryByText(/Suggested protocol: UART/)).toBeNull();
  expect(screen.getByText(/Suggested protocol: I²C/)).toBeTruthy();
  cleanup();
  useApp.setState({ activeSession: session('none', { decoders: [] }) });
  render(<DecoderPanel />);
  expect(screen.queryByText(/Suggested protocol/)).toBeNull();
});

it('manages existing decoders, selection runs, presets, polling and errors', async () => {
  waveformView.selectionStart = 20.8; waveformView.selectionEnd = 5.2;
  const decoders = [decoder('run', { name: 'Serial', status: 'running', quality_score: .87,
    region: [2, 9], error: 'framing' }), decoder('done', { channels: {}, quality_score: null })];
  const refreshActiveSession = vi.fn().mockResolvedValue(undefined); const toast = vi.fn();
  useApp.setState({ activeSession: session('s', { channels: [channel('d0', 'digital')], decoders }), decoderTypes: [uart],
    refreshActiveSession, toast });
  const annotations = vi.spyOn(waveformView, 'requestAnnotations').mockResolvedValue();
  render(<DecoderPanel />);
  expect(screen.getByText('Serial')).toBeTruthy(); expect(screen.getByText(/quality 87%/)).toBeTruthy();
  waveformView.notify();
  expect(screen.getByText(/samples 2–9/)).toBeTruthy(); expect(screen.getByText('framing')).toBeTruthy();
  const cards = screen.getAllByText(/events/).map((node) => node.closest('.decoder-card') as HTMLElement);
  fireEvent.click(within(cards[0]).getByRole('checkbox', { name: 'Enable Serial' }));
  await waitFor(() => expect(api.patchDecoder).toHaveBeenCalledWith('s', 'run', { enabled: false }));
  fireEvent.click(within(cards[0]).getByRole('button', { name: 'Run decoder Serial' }));
  await waitFor(() => expect(api.runDecoder).toHaveBeenCalledWith('s', 'run', undefined));
  fireEvent.click(within(cards[0]).getByRole('button', { name: 'Run decoder Serial on selection' }));
  await waitFor(() => expect(api.runDecoder).toHaveBeenCalledWith('s', 'run', [5, 21]));
  await waitFor(() => expect(setInterval).toHaveBeenCalled());
  fireEvent.click(within(cards[0]).getByRole('button', { name: 'Cancel decoder Serial' }));
  expect(api.cancelDecoder).toHaveBeenCalledWith('s', 'run');
  fireEvent.click(within(cards[0]).getByRole('button', { name: 'Save as preset: Serial' }));
  expect(JSON.parse(localStorage.getItem('msa_decoder_presets')!)[0]).toMatchObject({ decoder_id: 'uart' });
  expect(toast).toHaveBeenCalledWith('success', 'Preset saved \u2014 apply it from Apply preset');
  fireEvent.click(within(cards[0]).getByRole('button', { name: 'Remove decoder Serial' }));
  await waitFor(() => expect(api.deleteDecoder).toHaveBeenCalledWith('s', 'run'));
  expect(annotations).toHaveBeenCalledWith(0);

  const annotationCalls = annotations.mock.calls.length;
  expect(intervalCallback).toBeTypeOf('function');
  await intervalCallback!();
  expect(annotations.mock.calls.length).toBeGreaterThan(annotationCalls);
  useApp.setState({ activeSession: session('s', { decoders: [decoder('done')] }) });
  await intervalCallback?.(); expect(clearInterval).toHaveBeenCalledWith(42);
  useApp.setState({ activeSession: null }); await intervalCallback?.();

  vi.mocked(api.runDecoder).mockRejectedValueOnce(new Error('run failed'));
  useApp.setState({ activeSession: session('s', { channels: [channel('d0', 'digital')], decoders }) });
  await waitFor(() => expect(screen.getAllByText(/events/)).toHaveLength(2));
  const freshCard = screen.getAllByText(/events/)[1].closest('.decoder-card') as HTMLElement;
  fireEvent.click(within(freshCard).getByRole('button', { name: 'Run decoder UART' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'run failed'));
});

it('adds a single-input decoder with typed settings and resets the form', async () => {
  waveformView.selectionStart = 9.9; waveformView.selectionEnd = 2.1;
  const refreshActiveSession = vi.fn().mockResolvedValue(undefined); const toast = vi.fn();
  useApp.setState({ activeSession: session('s', { channels: [channel('d0', 'digital'), channel('a0', 'analog')] }),
    decoderTypes: [uart, multi, stacked], refreshActiveSession, toast });
  render(<DecoderPanel />);
  fireEvent.click(screen.getByRole('button', { name: '+ Add decoder' }));
  expect(screen.getByText('a0 (A0, threshold)')).toBeTruthy();
  const selects = screen.getAllByRole('combobox');
  fireEvent.change(selects[2], { target: { value: 'auto' } });
  fireEvent.click(screen.getByRole('checkbox', { name: 'Invert' }));
  fireEvent.change(screen.getByRole('textbox', { name: 'Label' }), { target: { value: 'console' } });
  fireEvent.change(screen.getByRole('spinbutton', { name: 'Bits' }), { target: { value: '7' } });
  fireEvent.click(screen.getByRole('button', { name: 'Add & run on selection' }));
  await waitFor(() => expect(api.addDecoder).toHaveBeenCalledWith('s', {
    decoder_id: 'uart', channels: { rx: 'd0' }, settings: { baud: 'auto', invert: true, label: 'console', bits: 7 }, region: [2, 10],
  }));
  expect(screen.getByRole('button', { name: '+ Add decoder' })).toBeTruthy();
  expect(toast).not.toHaveBeenCalledWith('error', expect.anything());
});

it('validates multi-channel assignments, supports stacked decoders, and reports add failures', async () => {
  const user = userEvent.setup();
  const toast = vi.fn(); useApp.setState({ activeSession: session('s', { channels: [channel('d0', 'digital')] }),
    decoderTypes: [uart, multi, stacked], refreshActiveSession: vi.fn(), toast });
  render(<DecoderPanel />); fireEvent.click(screen.getByRole('button', { name: '+ Add decoder' }));
  const type = screen.getAllByRole('combobox')[0];
  fireEvent.change(type, { target: { value: 'multi' } });
  expect(screen.queryByText('Bit 8')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Add & run' }));
  expect(toast).toHaveBeenCalledWith('warning', 'Assign channels: Bit 0, Bit 1');
  await user.selectOptions(screen.getByRole('combobox', { name: 'Bit 0 *' }), 'd0');
  await user.selectOptions(screen.getByRole('combobox', { name: 'Bit 1 *' }), 'd0');
  vi.mocked(api.addDecoder).mockRejectedValueOnce(new Error('add failed'));
  fireEvent.click(screen.getByRole('button', { name: 'Add & run' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'add failed'));
  fireEvent.change(type, { target: { value: 'stacked' } });
  expect(screen.getByText(/needs a completed 'uart'/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Add & run' }));
  await waitFor(() => expect(api.addDecoder).toHaveBeenLastCalledWith('s', {
    decoder_id: 'stacked', channels: {}, settings: {}, region: undefined,
  }));
});

it('cancels add and ignores a preset request after its decoder disappears', () => {
  useApp.setState({ activeSession: session('s', { decoders: [decoder('gone')] }), decoderTypes: [uart] });
  const { rerender } = render(<DecoderPanel />);
  useApp.setState({ activeSession: session('s', { decoders: [] }) }); rerender(<DecoderPanel />);
  fireEvent.click(screen.getByRole('button', { name: '+ Add decoder' }));
  fireEvent.click(screen.getByRole('button', { name: 'Cancel adding decoder' }));
  expect(screen.getByRole('button', { name: '+ Add decoder' })).toBeTruthy();
});

it('handles disappearing decoder/catalog entries and an enum catalog with no options', async () => {
  const active = session('s', { decoders: [decoder('transient')] });
  const toast = vi.fn(); useApp.setState({ activeSession: active, decoderTypes: [uart, custom],
    refreshActiveSession: vi.fn(), toast });
  render(<DecoderPanel />);
  const preset = screen.getByRole('button', { name: 'Save as preset: UART' });
  active.decoders.splice(0);
  fireEvent.click(preset);
  expect(localStorage.getItem('msa_decoder_presets')).toBeNull();

  fireEvent.click(screen.getByRole('button', { name: '+ Add decoder' }));
  const type = screen.getByRole('combobox', { name: 'Decoder' });
  fireEvent.change(type, { target: { value: 'custom' } });
  expect((screen.getByRole('textbox', { name: 'Note' }) as HTMLInputElement).value).toBe('');
  fireEvent.change(screen.getByRole('combobox', { name: 'Mode' }), { target: { value: 'legacy-v2' } });
  fireEvent.click(screen.getByRole('button', { name: 'Add & run' }));
  await waitFor(() => expect(api.addDecoder).toHaveBeenCalledWith('s', {
    decoder_id: 'custom', channels: {}, settings: { mode: '' }, region: undefined,
  }));

  fireEvent.click(screen.getByRole('button', { name: '+ Add decoder' }));
  fireEvent.change(screen.getByRole('combobox', { name: 'Decoder' }), { target: { value: 'missing' } });
  fireEvent.click(screen.getByRole('button', { name: 'Add & run' }));
  expect(api.addDecoder).toHaveBeenCalledTimes(1);
});

it('falls back to the decoder type name and labels each card control with it', () => {
  useApp.setState({ activeSession: session('s', { channels: [channel('d0', 'digital')],
    decoders: [decoder('u', { channels: { rx: 'd0', tx: 'd1' }, region: [4, 9] })] }), decoderTypes: [uart] });
  render(<DecoderPanel />);
  expect(screen.getByText('UART')).toBeTruthy();          // not the raw id "uart"
  expect(screen.getByRole('checkbox', { name: 'Enable UART' })).toBeTruthy();
  expect(screen.getByText('rx = d0 · tx = d1 · samples 4–9')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Save as preset: UART' }));
  expect(screen.getByRole('button', { name: 'Remove decoder UART' }).className).toContain('danger');
  expect(screen.getByRole('button', { name: 'Run decoder UART' }).className).toContain('primary');
  fireEvent.click(screen.getByRole('button', { name: '+ Add decoder' }));
  expect(screen.getByRole('heading', { name: 'Add decoder' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Cancel adding decoder' }));
  expect(screen.queryByRole('heading', { name: 'Add decoder' })).toBeNull();
});

it('falls back to the raw decoder id when the catalog does not know the type', () => {
  useApp.setState({ activeSession: session('s', { decoders: [decoder('x', { decoder_id: 'mystery' })] }),
    decoderTypes: [] });
  render(<DecoderPanel />);
  expect(screen.getByText('mystery')).toBeTruthy();
});

it('names a saved preset by decoder name, channels and baud', async () => {
  const spi: DecoderDescription = { ...uart, id: 'spi', name: 'SPI', settings: [] };
  const insts = [
    decoder('a', { channels: { rx: 'd3', tx: '' }, settings: { baud: 9600 } }),
    decoder('b', { decoder_id: 'spi', channels: { sclk: 'd0', mosi: 'd1' } }),
    decoder('c', { decoder_id: 'mystery', channels: {}, settings: { baud: null } }),
  ];
  useApp.setState({ activeSession: session('s', { decoders: insts }), decoderTypes: [uart, spi], toast: vi.fn() });
  render(<DecoderPanel />);
  fireEvent.click(screen.getByRole('button', { name: 'Save as preset: UART' }));
  fireEvent.click(screen.getByRole('button', { name: 'Save as preset: SPI' }));
  fireEvent.click(screen.getByRole('button', { name: 'Save as preset: mystery' }));
  expect(JSON.parse(localStorage.getItem('msa_decoder_presets')!).map((p: { name: string }) => p.name))
    .toEqual(['UART \u00b7 rx=d3 \u00b7 9600 Bd', 'SPI \u00b7 sclk=d0, mosi=d1', 'mystery']);
});

it('hides Apply preset when none are saved and applies one, dropping channels this capture lacks', async () => {
  localStorage.setItem('msa_decoder_presets', JSON.stringify([
    { name: 'UART \u00b7 rx=d3', decoder_id: 'uart', channels: { rx: 'd3' }, settings: { baud: 9600 } },
    { name: 'UART \u00b7 rx=d0', decoder_id: 'uart', channels: { rx: 'd0' }, settings: { baud: 9600 } },
    { name: 'Bare', decoder_id: 'custom' },
    { name: 'Two lost', decoder_id: 'multi', channels: { bit0: 'd8', bit1: 'd9' }, settings: {} },
  ]));
  const empty = localStorage.getItem('msa_decoder_presets')!;
  localStorage.removeItem('msa_decoder_presets');
  useApp.setState({ activeSession: session('s', { channels: [channel('d0', 'digital'), channel('d1', 'digital')] }),
    decoderTypes: [uart, custom, multi] });
  render(<DecoderPanel />);
  fireEvent.click(screen.getByRole('button', { name: '+ Add decoder' }));
  expect(screen.queryByRole('combobox', { name: 'Apply preset' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Cancel adding decoder' }));
  localStorage.setItem('msa_decoder_presets', empty);

  fireEvent.click(screen.getByRole('button', { name: '+ Add decoder' }));
  const picker = screen.getByRole('combobox', { name: 'Apply preset' });
  fireEvent.change(picker, { target: { value: '' } });
  expect((screen.getByRole('combobox', { name: 'Decoder' }) as HTMLSelectElement).value).toBe('uart');
  fireEvent.change(picker, { target: { value: '0' } });
  expect(screen.getByText("Channel d3 isn't in this capture \u2014 pick one.")).toBeTruthy();
  expect(picker).toHaveProperty('value', '');
  fireEvent.change(picker, { target: { value: '1' } });
  expect(screen.queryByText(/isn't in this capture/)).toBeNull();
  expect((screen.getByRole('combobox', { name: 'RX *' }) as HTMLSelectElement).value).toBe('d0');
  fireEvent.change(picker, { target: { value: '2' } });
  expect((screen.getByRole('combobox', { name: 'Decoder' }) as HTMLSelectElement).value).toBe('custom');
  fireEvent.change(picker, { target: { value: '3' } });
  expect(screen.getByText("Channel d8, Channel d9 aren't in this capture \u2014 pick others.")).toBeTruthy();
  fireEvent.change(screen.getByRole('combobox', { name: 'Decoder' }), { target: { value: 'uart' } });
  expect(screen.queryByText(/aren't in this capture/)).toBeNull();
  fireEvent.change(picker, { target: { value: '0' } });
  fireEvent.change(picker, { target: { value: '1' } });
  fireEvent.click(screen.getByRole('button', { name: 'Add & run' }));
  await waitFor(() => expect(api.addDecoder).toHaveBeenCalledWith('s', {
    decoder_id: 'uart', channels: { rx: 'd0' }, settings: { baud: 9600 }, region: undefined }));
});
