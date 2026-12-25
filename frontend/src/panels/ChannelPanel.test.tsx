// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { ChannelInfo } from '../api/types';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { session } from '../test/session';
import { ChannelPanel } from './ChannelPanel';

const channel = (id: string, type: ChannelInfo['type'], extra: Partial<ChannelInfo> = {}): ChannelInfo => ({
  id, name: id.toUpperCase(), type, enabled: true, color: null, units: type === 'analog' ? 'V' : '',
  volts_per_div: 1, offset: 0, probe_attenuation: 1, cal_gain: 1, cal_offset: 0,
  threshold: 1.5, coupling: 'DC', members: [], display_base: 'hex', ...extra,
});
const channels = [channel('d0', 'digital', { header: 'J1.1', fpga_pin: 'A1' }), channel('d1', 'digital'),
  channel('a0', 'analog', { enabled: false }), channel('f0', 'derived')];

beforeEach(() => {
  localStorage.clear(); useApp.setState(useApp.getInitialState(), true);
  vi.spyOn(api, 'patchSession').mockResolvedValue(session('s'));
  vi.spyOn(api, 'addDerivedChannel').mockResolvedValue({} as never);
  vi.spyOn(api, 'addBus').mockResolvedValue({} as never);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it('renders the empty state and performs channel visibility, editing, ordering and error handling', async () => {
  const empty = render(<ChannelPanel />);
  expect(screen.getByText('No session open.')).toBeTruthy(); empty.unmount();
  const refreshActiveSession = vi.fn().mockResolvedValue(undefined); const toast = vi.fn();
  useApp.setState({ activeSession: session('s', { channels }), refreshActiveSession, toast });
  const fetch = vi.spyOn(waveformView, 'requestFetch').mockResolvedValue();
  const notify = vi.spyOn(waveformView, 'notify');
  const { container } = render(<ChannelPanel />);
  expect(screen.getByText('J1.1 · A1').getAttribute('title')).toBe('J1.1 · A1');
  const rows = () => Array.from(container.querySelectorAll('.channel-row')) as HTMLElement[];
  expect(rows()).toHaveLength(4);

  fireEvent.click(screen.getByRole('button', { name: 'Show all' }));
  fireEvent.click(screen.getByRole('button', { name: 'Digital only' }));
  fireEvent.click(screen.getByRole('button', { name: 'Analog only' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Show d0' }));
  fireEvent.change(screen.getByLabelText('Colour of d0'), { target: { value: '#123456' } });
  const name = screen.getByLabelText('Name of d0');
  fireEvent.blur(name); fireEvent.change(name, { target: { value: 'CLK' } }); fireEvent.blur(name);
  fireEvent.click(screen.getByRole('button', { name: 'Solo d0' }));
  fireEvent.click(screen.getByRole('button', { name: 'Move d1 up' }));
  fireEvent.click(screen.getByRole('button', { name: 'Move d0 down' }));
  fireEvent.dragStart(rows()[0]); fireEvent.dragOver(rows()[1]); fireEvent.drop(rows()[1]);
  fireEvent.drop(rows()[2]);
  fireEvent.dragStart(rows()[2]); fireEvent.drop(rows()[2]);
  fireEvent.change(screen.getByLabelText('Volts per division for a0'), { target: { value: '2' } });
  await waitFor(() => expect(refreshActiveSession).toHaveBeenCalled());
  expect(fetch).toHaveBeenCalledWith(0); expect(notify).toHaveBeenCalled();
  expect(api.patchSession).toHaveBeenCalledWith('s', { channels: [{ id: 'd0', name: 'CLK' }] });

  vi.mocked(api.patchSession).mockRejectedValueOnce(new Error('patch failed'));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Show d0' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'patch failed'));
});

it('groups channels by type with counts and shows or hides only that group', async () => {
  useApp.setState({ activeSession: session('s', { channels }), refreshActiveSession: vi.fn() });
  render(<ChannelPanel />);
  expect(screen.getByRole('heading', { name: /Digital\s*\(2\)/ })).toBeTruthy();
  expect(screen.getByRole('heading', { name: /Analog\s*\(1\)/ })).toBeTruthy();
  expect(screen.getByRole('heading', { name: /Filtered\s*\(1\)/ })).toBeTruthy();
  expect(screen.queryByRole('heading', { name: /Bus/ })).toBeNull();
  // all digital channels are visible -> the toggle hides them, and only them
  fireEvent.click(screen.getByRole('button', { name: 'Hide all digital channels' }));
  await waitFor(() => expect(api.patchSession).toHaveBeenLastCalledWith('s',
    { channels: [{ id: 'd0', enabled: false }, { id: 'd1', enabled: false }] }));
  // a0 is hidden -> the analog toggle shows it
  fireEvent.click(screen.getByRole('button', { name: 'Show all analog channels' }));
  await waitFor(() => expect(api.patchSession).toHaveBeenLastCalledWith('s',
    { channels: [{ id: 'a0', enabled: true }] }));
  fireEvent.click(screen.getByRole('button', { name: 'Hide all filtered channels' }));
  await waitFor(() => expect(api.patchSession).toHaveBeenLastCalledWith('s',
    { channels: [{ id: 'f0', enabled: false }] }));
});

it('shows a bus group and gives every row button a channel-specific accessible name', () => {
  useApp.setState({ activeSession: session('s', { channels: [...channels, channel('bus0', 'bus')] }) });
  render(<ChannelPanel />);
  expect(screen.getByRole('heading', { name: /Bus\s*\(1\)/ })).toBeTruthy();
  for (const id of ['d0', 'd1', 'a0', 'f0', 'bus0']) {
    for (const label of [`Show ${id}`, `Colour of ${id}`, `Name of ${id}`, `Solo ${id}`, `Move ${id} up`, `Move ${id} down`]) {
      expect(screen.getAllByLabelText(label)).toHaveLength(1);
    }
  }
  expect(screen.getByLabelText('Volts per division for a0')).toBeTruthy();
  // group edges cannot move further
  expect((screen.getByRole('button', { name: 'Move d0 up' }) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole('button', { name: 'Move d1 down' }) as HTMLButtonElement).disabled).toBe(true);
});

it('reorders within a group and sends a valid full channel order', async () => {
  const mixed = [channel('d0', 'digital'), channel('a0', 'analog'), channel('d1', 'digital'), channel('f0', 'derived')];
  useApp.setState({ activeSession: session('s', { channels: mixed }), refreshActiveSession: vi.fn() });
  render(<ChannelPanel />);
  fireEvent.click(screen.getByRole('button', { name: 'Move d0 down' }));
  await waitFor(() => expect(api.patchSession).toHaveBeenLastCalledWith('s',
    { channels: [{ id: 'd1' }, { id: 'a0' }, { id: 'd0' }, { id: 'f0' }] }));
  fireEvent.click(screen.getByRole('button', { name: 'Move d1 up' }));
  await waitFor(() => expect(api.patchSession).toHaveBeenLastCalledWith('s',
    { channels: [{ id: 'd1' }, { id: 'a0' }, { id: 'd0' }, { id: 'f0' }] }));
});

it('puts the channel tools above the list as folded sections', () => {
  useApp.setState({ activeSession: session('s', { channels }) });
  const { container } = render(<ChannelPanel />);
  const first = container.querySelector('.channel-row')!;
  for (const title of ['Add filtered channel', 'Group channels as a bus', 'Saved layouts']) {
    const summary = screen.getByText(title, { selector: 'summary' });
    expect(summary.closest('details')!.hasAttribute('open')).toBe(false);
    expect(summary.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  }
});

it('saves layouts, offers them in a picker, applies and deletes them', async () => {
  const toast = vi.fn(); const refreshActiveSession = vi.fn().mockResolvedValue(undefined);
  const bus = channel('bus_1', 'bus', { name: 'ADDR', members: ['d0', 'd1'], color: '#aed581' });
  useApp.setState({ activeSession: session('s', { channels: [...channels, bus] }), refreshActiveSession, toast });
  const { unmount } = render(<ChannelPanel />);
  // nothing saved yet: no picker
  expect(screen.queryByLabelText('Apply layout')).toBeNull();
  const name = screen.getByLabelText('Channel layout name');
  fireEvent.change(name, { target: { value: '' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save layout' }));
  expect(toast).toHaveBeenCalledWith('success', "Channel layout 'default' saved");
  fireEvent.change(name, { target: { value: 'bench' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save layout' }));
  expect(toast).toHaveBeenCalledWith('success', "Channel layout 'bench' saved");
  fireEvent.click(screen.getByRole('button', { name: 'Save layout' }));
  expect(toast).toHaveBeenLastCalledWith('success', "Layout 'bench' updated");

  const saved = JSON.parse(localStorage.getItem('msa_channel_layouts')!);
  expect(Object.keys(saved)).toEqual(['default', 'bench']);
  expect(saved.bench.buses).toEqual([{ name: 'ADDR', members: ['d0', 'd1'], display_base: 'hex' }]);
  expect(saved.bench.channels.map((c: { id: string }) => c.id)).toEqual(['d0', 'd1', 'a0', 'f0']);

  const picker = screen.getByLabelText('Apply layout') as HTMLSelectElement;
  expect(Array.from(picker.options).map((o) => o.text)).toEqual(['Choose a saved layout', 'default', 'bench']);
  // choosing the placeholder applies nothing
  fireEvent.change(picker, { target: { value: '' } });
  expect(api.patchSession).not.toHaveBeenCalled();
  expect(screen.queryByRole('button', { name: /Delete layout/ })).toBeNull();
  // the bus already exists, so only the channels are patched
  fireEvent.change(picker, { target: { value: 'default' } });
  await waitFor(() => expect(api.patchSession).toHaveBeenCalledWith('s', { channels: [
    { id: 'd0', enabled: true, color: null, name: 'D0' }, { id: 'd1', enabled: true, color: null, name: 'D1' },
    { id: 'a0', enabled: false, color: null, name: 'A0' }, { id: 'f0', enabled: true, color: null, name: 'F0' }] }));
  expect(api.addBus).not.toHaveBeenCalled();

  // it survives a reload
  unmount();
  render(<ChannelPanel />);
  expect(screen.getByLabelText('Apply layout')).toBeTruthy();
  fireEvent.change(screen.getByLabelText('Apply layout'), { target: { value: 'bench' } });
  fireEvent.click(screen.getByRole('button', { name: 'Delete layout bench' }));
  expect(toast).toHaveBeenLastCalledWith('success', "Layout 'bench' deleted");
  expect(Object.keys(JSON.parse(localStorage.getItem('msa_channel_layouts')!))).toEqual(['default']);
  expect(screen.queryByRole('button', { name: /Delete layout/ })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Save layout' }));
  fireEvent.click(screen.getByRole('button', { name: 'Delete layout default' }));
  expect(screen.queryByLabelText('Apply layout')).toBeNull();
});

it('applies an older layout and re-creates its buses where the members exist', async () => {
  const toast = vi.fn(); const refreshActiveSession = vi.fn().mockResolvedValue(undefined);
  localStorage.setItem('msa_channel_layouts', JSON.stringify({
    old: [{ id: 'd0', enabled: false, color: '#111111', name: 'RX' }, { id: 'gone', enabled: true, name: 'x' }],
    buses: {
      channels: [],
      buses: [{ name: 'OK', members: ['d0', 'd1'], display_base: 'bin' },
        { name: 'SKIP', members: ['d0', 'd9'], display_base: 'hex' },
        { name: 'ADDR', members: ['d0', 'd1'], display_base: 'hex' }],
    },
  }));
  useApp.setState({ activeSession: session('s', { channels: [...channels,
    channel('bus_1', 'bus', { name: 'ADDR', members: ['d0', 'd1'] }),
    channel('bus_2', 'bus', { name: 'ADDR', members: ['d1', 'd0'] })] }), refreshActiveSession, toast });
  render(<ChannelPanel />);
  fireEvent.change(screen.getByLabelText('Apply layout'), { target: { value: 'old' } });
  await waitFor(() => expect(api.patchSession).toHaveBeenCalledWith('s',
    { channels: [{ id: 'd0', enabled: false, color: '#111111', name: 'RX' }] }));
  expect(api.addBus).not.toHaveBeenCalled();

  fireEvent.change(screen.getByLabelText('Apply layout'), { target: { value: 'buses' } });
  await waitFor(() => expect(api.addBus).toHaveBeenCalledTimes(1));
  expect(api.addBus).toHaveBeenCalledWith('s', 'OK', ['d0', 'd1'], 'bin');
  await waitFor(() => expect(refreshActiveSession).toHaveBeenCalled());

  vi.mocked(api.addBus).mockRejectedValueOnce(new Error('bus refused'));
  fireEvent.change(screen.getByLabelText('Apply layout'), { target: { value: 'buses' } });
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'bus refused'));
});

it('adds every derived-filter shape and reports failures', async () => {
  const toast = vi.fn(); useApp.setState({ activeSession: session('s', { channels }), refreshActiveSession: vi.fn(), toast });
  render(<ChannelPanel />);
  const source = screen.getByLabelText('Source'); const filter = screen.getByLabelText('Filter');
  fireEvent.change(source, { target: { value: 'a0' } });
  for (const [kind, key] of [
    ['debounce', 'hold'], ['min_pulse', 'min_width'], ['glitch_suppress', 'max_glitch'],
    ['threshold', 'level'], ['moving_average', 'window'], ['median', 'window'],
    ['lowpass', 'cutoff_hz'], ['highpass', 'cutoff_hz'],
  ]) {
    fireEvent.change(filter, { target: { value: kind } });
    fireEvent.change(screen.getByRole('spinbutton'), { target: { value: '7' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add filtered channel' }));
    await waitFor(() => expect(api.addDerivedChannel).toHaveBeenCalledWith('s', 'a0', { kind, [key]: 7 }));
  }
  fireEvent.change(filter, { target: { value: 'majority3' } });
  expect(screen.queryByRole('spinbutton')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Add filtered channel' }));
  await waitFor(() => expect(api.addDerivedChannel).toHaveBeenCalledWith('s', 'a0', { kind: 'majority3' }));
  expect(toast).toHaveBeenCalledWith('success', 'Derived channel added (raw data unchanged)');
  vi.mocked(api.addDerivedChannel).mockRejectedValueOnce(new Error('derive failed'));
  fireEvent.click(screen.getByRole('button', { name: 'Add filtered channel' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'derive failed'));
});

it('requires two bus members, supports removal, and handles bus success and failure', async () => {
  const toast = vi.fn(); useApp.setState({ activeSession: session('s', { channels }), refreshActiveSession: vi.fn(), toast });
  const notify = vi.spyOn(waveformView, 'notify');
  render(<ChannelPanel />);
  fireEvent.click(screen.getByRole('button', { name: 'Create bus' }));
  expect(toast).toHaveBeenCalledWith('warning', 'Pick 2 or more members (bit 0 first)');
  const members = [screen.getByRole('checkbox', { name: 'd0' }), screen.getByRole('checkbox', { name: 'd1' })];
  fireEvent.click(members[0]); fireEvent.click(members[1]); fireEvent.click(members[1]);
  fireEvent.click(screen.getByRole('button', { name: 'Create bus' }));
  expect(api.addBus).not.toHaveBeenCalled();
  fireEvent.click(members[1]);
  const busName = screen.getByLabelText('Bus name');
  fireEvent.change(busName, { target: { value: 'ADDR' } });
  fireEvent.click(screen.getByRole('button', { name: 'Create bus' }));
  await waitFor(() => expect(api.addBus).toHaveBeenCalledWith('s', 'ADDR', ['d0', 'd1']));
  expect(notify).toHaveBeenCalled(); expect(toast).toHaveBeenCalledWith('success', 'Bus ADDR added');
  vi.mocked(api.addBus).mockRejectedValueOnce(new Error('bus failed'));
  fireEvent.click(screen.getByRole('button', { name: 'Create bus' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'bus failed'));
});

it('tags digital lines that never change as idle, and keeps the tag current as data arrives', async () => {
  useApp.setState({ activeSession: session('s', { channels }) });
  Object.assign(waveformView, { activeMask: 0, activityKnown: false });
  const { container, rerender } = render(<ChannelPanel />);
  expect(container.querySelector('.ch-idle')).toBeNull();
  await act(async () => {
    waveformView.noteActivity({ header: {}, arrays: new Map([['digital', Uint16Array.from([0, 1])]]) } as never, true);
    waveformView.notify();
  });
  const tags = Array.from(container.querySelectorAll('.channel-row')).filter((row) => row.querySelector('.ch-idle'));
  expect(tags).toHaveLength(1);
  expect(tags[0].querySelector('.ch-name')).toHaveProperty('defaultValue', 'D1');
  expect(screen.getByText('idle').getAttribute('title')).toBe('d1 never changes level in this capture');
  // a new channel list is picked up without waiting for a view change
  useApp.setState({ activeSession: session('s', { channels: [channel('d1', 'digital')] }) });
  rerender(<ChannelPanel />);
  expect(container.querySelectorAll('.ch-idle')).toHaveLength(1);
  useApp.setState({ activeSession: null });
  rerender(<ChannelPanel />);
  expect(container.querySelector('.ch-idle')).toBeNull();
  Object.assign(waveformView, { activeMask: 0, activityKnown: false });
});

const inputs = [channel('a1', 'analog', { name: 'AIN3' }), channel('a2', 'analog', { name: 'AIN1' }),
  channel('a3', 'analog', { name: 'AIN4' })];
const picked = (label: string) => (screen.getByLabelText(label) as HTMLSelectElement).value;
const choices = (label: string) =>
  Array.from((screen.getByLabelText(label) as HTMLSelectElement).options).map((o) => o.value);

it('says why math is unavailable with fewer than two analog channels', () => {
  useApp.setState({ activeSession: session('s', { channels: [channel('a1', 'analog')] }) });
  render(<ChannelPanel />);
  expect(screen.getByText('Math needs two analog inputs.')).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Add math channel' })).toBeNull();
});

it('adds a math channel from two different analog channels', async () => {
  const refreshActiveSession = vi.fn().mockResolvedValue(undefined); const toast = vi.fn();
  useApp.setState({ activeSession: session('s', { channels: inputs }), refreshActiveSession, toast });
  const fetch = vi.spyOn(waveformView, 'requestFetch').mockResolvedValue();
  render(<ChannelPanel />);
  expect([picked('Channel A'), picked('Channel B')]).toEqual(['a1', 'a2']);
  expect(choices('Channel B')).toEqual(['a2', 'a3']);
  const add = screen.getByRole('button', { name: 'Add math channel' });
  fireEvent.click(add);
  await waitFor(() => expect(toast).toHaveBeenCalledWith('success', 'Math channel added (raw data unchanged)'));
  expect(api.addDerivedChannel).toHaveBeenLastCalledWith('s', 'a1',
    { kind: 'subtract', source2: 'a2', gain: 1, units: 'V' }, undefined);
  expect(refreshActiveSession).toHaveBeenCalled(); expect(fetch).toHaveBeenCalledWith(0);

  // A moves onto what B was: B moves on, so the two can never be the same
  fireEvent.change(screen.getByLabelText('Channel A'), { target: { value: 'a2' } });
  expect(picked('Channel B')).toBe('a1');
  fireEvent.change(screen.getByLabelText('Channel B'), { target: { value: 'a3' } });
  fireEvent.change(screen.getByLabelText('Operation'), { target: { value: 'add' } });
  fireEvent.change(screen.getByLabelText('Gain'), { target: { value: '' } });
  fireEvent.change(screen.getByLabelText('Units'), { target: { value: ' ' } });
  fireEvent.change(screen.getByLabelText('Math channel name'), { target: { value: ' shunt ' } });
  fireEvent.click(add);
  await waitFor(() => expect(api.addDerivedChannel).toHaveBeenLastCalledWith('s', 'a2',
    { kind: 'add', source2: 'a3' }, 'shunt'));
  await waitFor(() => expect((screen.getByLabelText('Math channel name') as HTMLInputElement).value).toBe(''));

  vi.mocked(api.addDerivedChannel).mockRejectedValueOnce(new Error('gain must be a finite number'));
  fireEvent.click(add);
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'gain must be a finite number'));
});

it('offers the scale and units a math channel was given', () => {
  useApp.setState({ activeSession: session('s', { channels: [
    channel('x1', 'analog', { units: 'A', volts_per_div: 5 }), channel('x2', 'analog', { units: '' })] }) });
  render(<ChannelPanel />);
  const scale = screen.getByLabelText('Volts per division for x1') as HTMLSelectElement;
  expect(Array.from(scale.options).map((o) => o.textContent)).toEqual(
    ['0.1 A/div', '0.2 A/div', '0.5 A/div', '1 A/div', '2 A/div', '5 A/div']);
  expect(screen.getByLabelText('Volts per division for x2').textContent).toContain('1 V/div');
});
