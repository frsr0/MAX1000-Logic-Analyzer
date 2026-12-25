// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

vi.mock('../panels/CaptureControls', () => ({
  CaptureControls: ({ onEditTrigger }: { onEditTrigger?: () => void }) => (
    <div>capture controls<button onClick={onEditTrigger}>Edit trigger</button></div>
  ),
}));
vi.mock('../panels/ChannelPanel', () => ({ ChannelPanel: () => <div>channel panel</div> }));
vi.mock('../panels/TriggerPanel', () => ({ TriggerPanel: () => <div>trigger panel</div> }));
vi.mock('../panels/DecoderPanel', () => ({ DecoderPanel: () => <div>decoder panel</div> }));
vi.mock('../panels/MeasurementPanel', () => ({ MeasurementPanel: () => <div>measurement panel</div> }));
vi.mock('../panels/AnalogPanel', () => ({ AnalogPanel: () => <div>analog panel</div> }));
vi.mock('../panels/MarkerPanel', () => ({ MarkerPanel: () => <div>marker panel</div> }));
vi.mock('../panels/ExportPanel', () => ({ ExportPanel: () => <div>export panel</div> }));
vi.mock('../panels/RawInspector', () => ({ RawInspector: () => <div>raw inspector</div> }));
vi.mock('../panels/ReplayPanel', () => ({ ReplayPanel: () => <div>replay panel</div> }));
vi.mock('../panels/DashboardPanel', () => ({ DashboardPanel: () => <div>dashboard panel</div> }));
vi.mock('../panels/ChecksPanel', () => ({ ChecksPanel: () => <div>checks panel</div> }));
vi.mock('../panels/EyePanel', () => ({ EyePanel: () => <div>eye panel</div> }));
vi.mock('../panels/PersistencePanel', () => ({ PersistencePanel: () => <div>persistence panel</div> }));
vi.mock('../panels/PersistenceView', () => ({ PersistenceView: () => <div>persistence picture</div> }));
vi.mock('../decoders/DecoderTable', () => ({ DecoderTable: () => <div>decoder table</div> }));
vi.mock('../waveform/WaveformCanvas', () => ({
  WaveformCanvas: ({ onSelectRegion }: { onSelectRegion: () => void }) => (
    <button onClick={onSelectRegion}>waveform canvas</button>
  ),
}));

import { CapturePage } from './CapturePage';
import { api } from '../api/client';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { useSuggestions } from '../state/decoderSuggestions';
import { useAnalysisViews, type AnalysisView } from '../state/analysisViews';
import { session } from '../test/session';
import { viewMeta } from '../test/viewMeta';
import { handleUiCommand, type UiControl } from '../api/uiControl';

function setWidth(width: number) {
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: width });
}

beforeEach(() => {
  localStorage.clear();
  useApp.setState(useApp.getInitialState(), true);
  useAnalysisViews.getState().clear();
  useSuggestions.setState({ bySession: {}, dismissed: {} });
  vi.spyOn(api, 'decoderSuggestions').mockResolvedValue({ suggestions: [] });
  setWidth(1200);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('renders an empty narrow capture and automatically opens the first saved session', async () => {
  setWidth(800);
  const openSession = vi.fn().mockRejectedValue(new Error('removed'));
  useApp.setState({ sessions: [{ id: 'first' }] as never[], openSession });
  render(<CapturePage />);

  expect(screen.getByRole('heading', { name: 'Connect your MAX1000' })).toBeTruthy();
  expect(screen.queryByText('capture controls')).toBeNull();
  await waitFor(() => expect(openSession).toHaveBeenCalledWith('first'));
});

it('groups the capture workflow and makes disconnected setup actionable', () => {
  setWidth(1200);
  useApp.setState({ status: { device_connected: false } as never });
  const { rerender } = render(<CapturePage />);

  expect(screen.getByText('Set up')).toBeTruthy();
  expect(screen.getByText('Analyze')).toBeTruthy();
  expect(screen.queryByText('Advanced')).toBeNull();
  expect(screen.getByRole('button', { name: 'Raw data' })).toBeTruthy();
  expect(screen.getByRole('heading', { name: 'Connect your MAX1000' })).toBeTruthy();
  // Connecting happens here; no trip to another page.
  expect(screen.getByRole('button', { name: 'Connect MAX1000' })).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Try without a board' })).toBeTruthy();
});

it('opens capture setup from the ready state on a narrow layout', () => {
  setWidth(800);
  useApp.setState({ status: { device_connected: true } as never, controlMode: true });
  render(<CapturePage />);

  expect(screen.queryByText('capture controls')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Open capture setup' }));
  expect(screen.getByText('capture controls')).toBeTruthy();
});

it('opens capture setup on a phone with no board connected', () => {
  setWidth(400);
  useApp.setState({ status: { device_connected: false } as never, controlMode: true });
  render(<CapturePage />);

  expect(screen.queryByText('capture controls')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Open capture setup' }));
  expect(screen.getByText('capture controls')).toBeTruthy();
  // No session row here, so the panel carries its own way back.
  fireEvent.click(screen.getByRole('button', { name: 'Hide setup' }));
  expect(screen.queryByText('capture controls')).toBeNull();
  expect(screen.getByRole('button', { name: 'Open capture setup' })).toBeTruthy();
});

it('points a read-only viewer to Settings and offers no dead buttons', () => {
  useApp.setState({ status: { device_connected: true } as never, controlMode: false });
  const { rerender } = render(<CapturePage />);

  expect(screen.getByRole('heading', { name: 'Read-only mode is on' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Open Settings' }));
  expect(useApp.getState().page).toBe('settings');

  useApp.setState({ controlMode: true });
  rerender(<CapturePage />);
  // The panel is already open here, so there is nothing for such a button to do.
  expect(screen.queryByRole('button', { name: 'Open capture setup' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Open saved sessions' }));
});

it('opens the backend capture for both active capture states and ignores unrelated status', async () => {
  const openSession = vi.fn().mockRejectedValue(new Error('not ready'));
  const active = session('old');
  const { rerender } = render(<CapturePage />);
  useApp.setState({ activeSession: active, openSession, status: {
    last_session_id: 'new', capture_state: 'done',
  } as never });
  rerender(<CapturePage />);
  await waitFor(() => expect(openSession).toHaveBeenCalledWith('new'));

  openSession.mockClear();
  useApp.setState({ status: { last_session_id: 'live', capture_state: 'capturing' } as never });
  rerender(<CapturePage />);
  await waitFor(() => expect(openSession).toHaveBeenCalledWith('live'));

  openSession.mockClear();
  useApp.setState({ status: { last_session_id: 'old', capture_state: 'idle' } as never });
  rerender(<CapturePage />);
  await Promise.resolve();
  expect(openSession).not.toHaveBeenCalled();
});

it('preserves a manually selected session until the backend reports a newer capture', async () => {
  const openSession = vi.fn().mockResolvedValue(undefined);
  useApp.setState({
    activeSession: session('manual'),
    openSession,
    status: { last_session_id: 'previous-latest', capture_state: 'done' } as never,
  });

  const { rerender } = render(<CapturePage />);
  await Promise.resolve();
  expect(openSession).not.toHaveBeenCalled();

  useApp.setState({
    status: { last_session_id: 'new-capture', capture_state: 'done' } as never,
  });
  rerender(<CapturePage />);
  await waitFor(() => expect(openSession).toHaveBeenCalledWith('new-capture'));
});

it('renders a loaded capture and exercises every side-panel tab', () => {
  const notify = vi.spyOn(waveformView, 'notify');
  useApp.setState({ activeSession: session('fast', {
    name: 'Fast capture', num_samples: 1_234_567, sample_rate: 2_500_000,
    channels: [{ id: 'd0', name: 'D0', type: 'digital' }] as never[],
  }) });
  render(<CapturePage />);

  // The session name lives in the top bar only; this row carries the summary.
  expect(screen.queryByText('Fast capture')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Session details' }));
  expect(screen.getByLabelText('Loaded session metadata')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Session details' }).getAttribute('aria-expanded')).toBe('true');
  fireEvent.click(screen.getByRole('button', { name: 'Session details' }));
  expect(screen.queryByLabelText('Loaded session metadata')).toBeNull();
  expect(screen.getByText(/1,234,567 samples @ 2.5 MHz · MOCK/)).toBeTruthy();
  expect(screen.getByText('fixture')).toBeTruthy();
  expect(screen.getByText('decoder table')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'waveform canvas' }));
  expect(notify).toHaveBeenCalledOnce();

  const tabs: [string, string][] = [
    ['Inputs', 'channel panel'], ['Trigger', 'trigger panel'],
    ['Decoders', 'decoder panel'], ['Measure', 'measurement panel'],
    ['Analog', 'analog panel'], ['Dashboard', 'dashboard panel'], ['Checks', 'checks panel'],
    ['Eye diagram', 'eye panel'], ['Persistence', 'persistence panel'], ['Markers', 'marker panel'],
    ['Export', 'export panel'], ['Replay', 'replay panel'], ['Raw data', 'raw inspector'],
    ['Capture setup', 'capture controls'],
  ];
  for (const [tab, content] of tabs) {
    fireEvent.click(screen.getByRole('button', { name: tab }));
    expect(screen.getByText(content)).toBeTruthy();
  }

  fireEvent.click(screen.getByRole('button', { name: 'Hide packets' }));
  expect(screen.queryByText('decoder table')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Show packets' }));
  expect(screen.getByText('decoder table')).toBeTruthy();
  const toggle = screen.getByRole('button', { name: 'Hide setup' });
  expect(toggle.getAttribute('aria-expanded')).toBe('true');
  fireEvent.click(toggle);
  expect(screen.queryByText('capture controls')).toBeNull();
  expect(screen.getByRole('button', { name: 'Show setup' }).getAttribute('aria-expanded')).toBe('false');
  fireEvent.click(screen.getByRole('button', { name: 'Show setup' }));
  expect(screen.getByText('capture controls')).toBeTruthy();
});

it('opens the Trigger tab from the capture setup Edit trigger button', () => {
  useApp.setState({ activeSession: session('fast') });
  render(<CapturePage />);
  expect(screen.queryByText('trigger panel')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Edit trigger' }));
  expect(screen.getByText('trigger panel')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Trigger' }).getAttribute('aria-pressed')).toBe('true');
});

it('shows setup on a narrow non-mock capture and formats a sub-MHz sample rate', () => {
  setWidth(800);
  useApp.setState({ activeSession: session('slow', {
    sample_rate: 25_000,
    device: { ...session().device, mock: false, device_name: '' },
  }) });
  render(<CapturePage />);

  expect(screen.getByText(/0 samples @ 25.0 kHz/)).toBeTruthy();
  expect(screen.queryByText(/MOCK/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Show setup' }));
  expect(screen.getByText('capture controls')).toBeTruthy();
});

it('formats sample rates below one kilohertz in hertz', () => {
  useApp.setState({ activeSession: session('very-slow', {
    sample_rate: 500,
  }) });
  render(<CapturePage />);

  expect(screen.getByText(/0 samples @ 500\.0 Hz/)).toBeTruthy();
});

it('closes the setup panel on a phone when a new capture arrives', () => {
  setWidth(400);
  useApp.setState({ status: { device_connected: true, last_session_id: 'a' } as never,
    openSession: vi.fn().mockResolvedValue(undefined) });
  render(<CapturePage />);
  fireEvent.click(screen.getByRole('button', { name: 'Open capture setup' }));
  expect(screen.getByText('capture controls')).toBeTruthy();

  act(() => { useApp.setState({ status: { device_connected: true, last_session_id: 'b', capture_state: 'done' } as never }); });
  expect(screen.queryByText('capture controls')).toBeNull();
});

it('badges tabs with counts, keeps their names, and dims tabs with nothing to show', () => {
  const ch = (id: string, type: string) => ({ id, name: id, type }) as never;
  useApp.setState({ activeSession: session('s', {
    channels: [ch('d0', 'digital')],
    decoders: [{ id: 'a' }, { id: 'b' }] as never[],
    measurements: [{ id: 'm' }] as never[],
    exports: [{ id: 'e', format: 'csv', filename: 'x', timestamp: 0 }],
  }) });
  waveformView.markers = [
    { id: 'c', sample: 1, label: '', note: '', kind: 'cursor_a' },
    { id: 'k', sample: 2, label: 'k', note: '', kind: 'bookmark' },
  ];
  render(<CapturePage />);
  // Names are exactly the tab label: the badge is aria-hidden.
  const decoders = screen.getByRole('button', { name: 'Decoders' });
  expect(decoders.title).toBe('Decoders: 2');
  expect(decoders.querySelector('.tab-badge')!.getAttribute('aria-hidden')).toBe('true');
  expect(screen.getByRole('button', { name: 'Measure' }).title).toBe('Measure: 1');
  expect(screen.getByRole('button', { name: 'Markers' }).title).toBe('Markers: 1');
  expect(screen.getByRole('button', { name: 'Export' }).title).toBe('Export: 1');
  expect(screen.getByRole('button', { name: 'Inputs' }).querySelector('.tab-badge')).toBeNull();
  // Nothing analog here; digital + decoders exist.
  const analog = screen.getByRole('button', { name: 'Analog' }) as HTMLButtonElement;
  expect(analog.className).toContain('tab-empty');
  expect(analog.title).toBe('No analog channels in this capture');
  expect(analog.disabled).toBe(false);
  expect(screen.getByRole('button', { name: 'Eye diagram' }).className).not.toContain('tab-empty');
  expect(screen.getByRole('button', { name: 'Dashboard' }).className).not.toContain('tab-empty');
  // A bookmark added later updates the badge through the waveform subscription.
  act(() => {
    waveformView.markers = [...waveformView.markers,
      { id: 'k2', sample: 3, label: 'k2', note: '', kind: 'bookmark' }];
    waveformView.notify();
  });
  expect(screen.getByRole('button', { name: 'Markers' }).title).toBe('Markers: 2');
  waveformView.markers = [];
});

it('dims Eye diagram without digital or analog channels and Dashboard without decoders', () => {
  useApp.setState({ activeSession: session('s2', {
    channels: [{ id: 'bus0', name: 'bus0', type: 'bus' }] as never[],
  }) });
  render(<CapturePage />);
  expect(screen.getByRole('button', { name: 'Eye diagram' }).className).toContain('tab-empty');
  expect(screen.getByRole('button', { name: 'Eye diagram' }).title).toContain('No digital or analog channels');
  cleanup();
  useApp.setState({ activeSession: session('s', {
    channels: [{ id: 'a0', name: 'a0', type: 'analog' }] as never[],
  }) });
  render(<CapturePage />);
  expect(screen.getByRole('button', { name: 'Eye diagram' }).className).not.toContain('tab-empty');
  expect(screen.getByRole('button', { name: 'Dashboard' }).className).toContain('tab-empty');
  expect(screen.getByRole('button', { name: 'Analog' }).className).not.toContain('tab-empty');
  fireEvent.click(screen.getByRole('button', { name: 'Dashboard' }));
  expect(screen.getByText('dashboard panel')).toBeTruthy();
});

const eyeView = (id: string, sessionId = 'v', title = `Eye: ${id.slice(4)}`): AnalysisView => ({
  id, title, sessionId, ...viewMeta, kind: 'eye', summary: [`${title} summary`],
  data: { channel: 'd0', baud: 9600, unit_samples: 5, traces: 3, grid: [[1]] } });

it('shows a Main view tab strip with the waveform selected, and no strip without a session', () => {
  const { unmount } = render(<CapturePage />);
  expect(screen.queryByRole('tablist', { name: 'Main view' })).toBeNull();
  unmount();
  useApp.setState({ activeSession: session('v') });
  render(<CapturePage />);
  const tabs = screen.getAllByRole('tab');
  expect(tabs.map((t) => t.textContent)).toEqual(['Waveform']);
  expect(screen.getByRole('tab', { name: 'Waveform' }).getAttribute('aria-selected')).toBe('true');
  expect(screen.getByRole('tablist', { name: 'Main view' })).toBeTruthy();
});

it('switches between the waveform and analysis tabs, keeping the waveform mounted but hidden', () => {
  useApp.setState({ activeSession: session('v') });
  render(<CapturePage />);
  const waveform = screen.getByRole('button', { name: 'waveform canvas', hidden: true });
  act(() => { useAnalysisViews.getState().show(eyeView('eye:d0')); });

  expect(screen.getByRole('tab', { name: 'Eye: d0' }).getAttribute('aria-selected')).toBe('true');
  expect(screen.getByRole('tab', { name: 'Waveform' }).getAttribute('aria-selected')).toBe('false');
  expect(screen.getByRole('region', { name: 'Eye: d0' })).toBeTruthy();
  expect(screen.getByText('Eye: d0 summary')).toBeTruthy();
  // The very same element is still there, only hidden, and so are the packets.
  expect(screen.getByRole('button', { name: 'waveform canvas', hidden: true })).toBe(waveform);
  expect(waveform.closest('[hidden]')).toBeTruthy();
  expect(screen.getByText('decoder table', { ignore: '' }).closest('[hidden]')).toBeTruthy();

  fireEvent.click(screen.getByRole('tab', { name: 'Waveform' }));
  expect(screen.getByRole('button', { name: 'waveform canvas' })).toBe(waveform);
  expect(waveform.closest('[hidden]')).toBeNull();
  expect(screen.queryByRole('region', { name: 'Eye: d0' })).toBeNull();

  fireEvent.click(screen.getByRole('tab', { name: 'Eye: d0' }));
  expect(waveform.closest('[hidden]')).toBeTruthy();
});

it('closes tabs with named close buttons and falls back to the neighbour or the waveform', () => {
  useApp.setState({ activeSession: session('v') });
  render(<CapturePage />);
  act(() => { useAnalysisViews.getState().show(eyeView('eye:a')); useAnalysisViews.getState().show(eyeView('eye:b')); });
  expect(screen.getAllByRole('button', { name: /^Close / }).map((b) => b.getAttribute('aria-label')))
    .toEqual(['Close Eye: a', 'Close Eye: b']);
  fireEvent.click(screen.getByRole('button', { name: 'Close Eye: b' }));
  expect(screen.getByRole('tab', { name: 'Eye: a' }).getAttribute('aria-selected')).toBe('true');
  fireEvent.click(screen.getByRole('button', { name: 'Close Eye: a' }));
  expect(screen.getByRole('tab', { name: 'Waveform' }).getAttribute('aria-selected')).toBe('true');
  expect(screen.getAllByRole('tab')).toHaveLength(1);
});

it('keeps each session\'s analysis tabs and brings them back when that session is active again', () => {
  useApp.setState({ activeSession: session('v') });
  render(<CapturePage />);
  act(() => { useAnalysisViews.getState().show(eyeView('eye:a')); useAnalysisViews.getState().show(eyeView('eye:b')); });
  act(() => { useAnalysisViews.getState().setActive('eye:a'); });
  expect(screen.getAllByRole('tab')).toHaveLength(3);
  act(() => { useApp.setState({ activeSession: session('other') }); });
  expect(screen.getAllByRole('tab')).toHaveLength(1);
  expect(useAnalysisViews.getState().active).toBe('waveform');
  act(() => { useAnalysisViews.getState().show(eyeView('eye:c', 'other')); });
  act(() => { useApp.setState({ activeSession: session('v') }); });
  expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual(['Waveform', 'Eye: a', 'Eye: b']);
  expect(screen.getByRole('tab', { name: 'Eye: a' }).getAttribute('aria-selected')).toBe('true');
  // leaving the capture page and coming back does not lose them either
  cleanup();
  render(<CapturePage />);
  expect(screen.getAllByRole('tab')).toHaveLength(3);
  act(() => { useApp.setState({ activeSession: session('other') }); });
  expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual(['Waveform', 'Eye: c']);
});

it('closes the setup panel on a phone when an analysis opens, and leaves it open on a wide screen', () => {
  setWidth(400);
  useApp.setState({ activeSession: session('v') });
  render(<CapturePage />);
  fireEvent.click(screen.getByRole('button', { name: 'Show setup' }));
  expect(screen.getByText('capture controls')).toBeTruthy();
  act(() => { useAnalysisViews.getState().show(eyeView('eye:a')); });
  expect(screen.queryByText('capture controls')).toBeNull();
  // recomputing the same view closes it again
  fireEvent.click(screen.getByRole('button', { name: 'Show setup' }));
  act(() => { useAnalysisViews.getState().show(eyeView('eye:a')); });
  expect(screen.queryByText('capture controls')).toBeNull();
  cleanup();
  useAnalysisViews.getState().clear();
  setWidth(1200);
  render(<CapturePage />);
  act(() => { useAnalysisViews.getState().show(eyeView('eye:a')); });
  expect(screen.getByText('capture controls')).toBeTruthy();
});

it('lists the main-view tabs and close buttons for an MCP agent, with the summary reachable as text', async () => {
  const replies: { result?: any }[] = [];
  vi.spyOn(api, 'uiClaim').mockResolvedValue({ yours: true });
  vi.spyOn(api, 'uiReply').mockImplementation(async (_id, body) => { replies.push(body); return { ok: true }; });
  useApp.setState({ activeSession: session('v') });
  render(<CapturePage />);
  act(() => {
    useAnalysisViews.getState().show(eyeView('eye:a'));
    useAnalysisViews.getState().show(eyeView('eye:b'));
  });
  await handleUiCommand({ id: 'l1', action: 'list' });
  const { controls, text } = replies[0].result as { controls: UiControl[]; text: string };
  const mine = controls.filter((c) => /^(Waveform|Eye: |Close Eye: )/.test(c.label));
  expect(mine.map((c) => [c.label, c.checked])).toEqual([
    ['Waveform', false], ['Eye: a', false], ['Close Eye: a', undefined], ['Eye: b', true], ['Close Eye: b', undefined]]);
  expect(new Set(controls.map((c) => c.label)).size).toBe(controls.length);
  expect(text).toContain('Eye: b summary');
  // The selected tab can be switched by name.
  const waveformTab = mine[0];
  await handleUiCommand({ id: 'a1', action: 'act', control: waveformTab.id });
  expect(screen.getByRole('tab', { name: 'Waveform' }).getAttribute('aria-selected')).toBe('true');
});

it('shows the suggestion banner above the waveform and More opens the Decoders tab', async () => {
  const suggestion = (decoder_id: string, name: string) => ({ decoder_id, name, channels: { rx: 'd3' },
    settings: { baud: 9600 }, confidence: 0.9, reason: 'because' });
  const lookup = vi.spyOn(api, 'decoderSuggestions').mockResolvedValue({
    suggestions: [suggestion('uart', 'UART'), suggestion('can', 'CAN')] });
  useApp.setState({ activeSession: session('cap', { num_samples: 1000,
    channels: [{ id: 'd3', name: 'CH3 D3', type: 'digital' }] as never[] }) });
  render(<CapturePage />);
  await waitFor(() => expect(lookup).toHaveBeenCalledWith('cap'));
  expect(await screen.findByText('Looks like UART at 9600 Bd on d3')).toBeTruthy();
  expect(screen.queryByText('decoder panel')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'More decoder suggestions' }));
  expect(screen.getByText('decoder panel')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss suggestion' }));
  expect(screen.queryByText(/Looks like/)).toBeNull();
});

it('hands the waveform the names of the open session\'s decoders', () => {
  useApp.setState({ decoderTypes: [{ id: 'uart', name: 'UART' } as never], activeSession: session('cap', {
    num_samples: 10, decoders: [{ id: 'dec1', decoder_id: 'uart', name: '' } as never,
      { id: 'dec2', decoder_id: 'uart', name: 'MIL link' } as never] }) });
  render(<CapturePage />);
  expect([...waveformView.decoderLabels]).toEqual([['dec1', 'UART'], ['dec2', 'MIL link']]);
  act(() => useApp.setState({ activeSession: null }));
  expect(waveformView.decoderLabels.size).toBe(0);
});

it('asks for suggestions when a capture finishes, not while it runs, and not for an empty session', async () => {
  const lookup = vi.spyOn(api, 'decoderSuggestions');
  useApp.setState({ activeSession: session('live', { num_samples: 1000 }),
    status: { capture_state: 'capturing' } as never });
  render(<CapturePage />);
  await act(async () => {});
  expect(lookup).not.toHaveBeenCalled();
  act(() => useApp.setState({ status: { capture_state: 'done' } as never }));
  await waitFor(() => expect(lookup).toHaveBeenCalledTimes(1));
  act(() => useApp.setState({ activeSession: session('empty', { num_samples: 0 }) }));
  await act(async () => {});
  expect(lookup).toHaveBeenCalledTimes(1);
});

it('shows a persistence tab with its own picture', () => {
  useApp.setState({ activeSession: session('v') });
  render(<CapturePage />);
  act(() => { useAnalysisViews.getState().show({ id: 'persistence', kind: 'persistence', title: 'Persistence: d0',
    sessionId: 'v', sampleRate: 1000, settings: { channel: 'd0', trigger: '', edge: 'rising', beforeMs: '', afterMs: '', level: '', fade: '5' } }); });
  expect(screen.getByRole('tab', { name: 'Persistence: d0' })).toBeTruthy();
  expect(screen.getByText('persistence picture')).toBeTruthy();
});
