// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { CaptureControls } from './CaptureControls';
import { api } from '../api/client';
import { defaultCaptureSettings, type CaptureSettings } from '../api/types';
import { useApp } from '../state/appStore';
import { session } from '../test/session';

const status = (overrides = {}) => ({
  device_connected: true, device_kind: 'hardware', capture_state: 'idle',
  capture_progress: { samples_read: 0, samples_total: 0, message: '' }, ...overrides,
});

function settings(overrides: Partial<CaptureSettings> = {}): CaptureSettings {
  return { ...defaultCaptureSettings(), ...overrides };
}

beforeEach(() => {
  localStorage.clear(); useApp.setState(useApp.getInitialState(), true);
  useApp.setState({ status: status() as never, captureSettings: settings(), controlMode: true });
  vi.spyOn(api, 'validateSettings').mockResolvedValue({ valid: true, findings: [] } as never);
  vi.spyOn(api, 'milAccelerometerStatus').mockResolvedValue({ running: false } as never);
});

afterEach(() => {
  cleanup(); vi.restoreAllMocks(); vi.useRealTimers();
});

it('maps every hardware source across single and live acquisition', () => {
  render(<CaptureControls />);
  expect(screen.getByText(/full 16-channel probe pool/)).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: 'Live' }));
  expect(useApp.getState().captureSettings).toMatchObject({ mode: 'rolling', auto_rearm: true, sample_rate: 1.5e6 });
  expect(screen.getByText(/SDRAM ring/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Single' }));
  expect(useApp.getState().captureSettings.mode).toBe('single');

  fireEvent.click(screen.getByRole('button', { name: /High-speed few channels/ }));
  expect(useApp.getState().captureSettings).toMatchObject({
    mode: 'digital_narrow_single', auto_rearm: false, enabled_digital: [0], sample_rate: 200e6 });
  expect(screen.getByText(/captures 1, 2, 4 or 8 adjacent lines once/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Live' }));
  expect(useApp.getState().captureSettings).toMatchObject({
    mode: 'digital_narrow', auto_rearm: true, enabled_digital: [0], sample_rate: 24e6 });

  fireEvent.click(screen.getByRole('button', { name: /Digital \+ analog/ }));
  expect(useApp.getState().captureSettings.mode).toBe('mixed_continuous');
  expect(screen.getByText(/16 digital bits plus ADC1\/AIN3 and ADC2\/AIN1/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Single' }));
  expect(useApp.getState().captureSettings).toMatchObject({ mode: 'mixed', analog_enabled: true, readback_compression: 'raw' });

  fireEvent.click(screen.getByRole('button', { name: /Analog — one channel/ }));
  expect(useApp.getState().captureSettings).toMatchObject({ mode: 'analog_fast', enabled_digital: [] });
  fireEvent.click(screen.getByRole('button', { name: 'Live' }));
  expect(useApp.getState().captureSettings.mode).toBe('analog_continuous');

  fireEvent.click(screen.getByRole('button', { name: /Analog — four channels/ }));
  expect(useApp.getState().captureSettings.mode).toBe('analog_all_continuous');
  fireEvent.click(screen.getByRole('button', { name: 'Single' }));
  expect(useApp.getState().captureSettings.mode).toBe('analog_all');
  expect(screen.getByText(/physical MAX1000 analog profile/)).toBeTruthy();
});

it('offers RLE, then delta RLE, then uncompressed digital readback', () => {
  useApp.setState({ captureSettings: settings({ mode: 'single', readback_compression: 'rle' }) });
  render(<CaptureControls />);
  fireEvent.click(screen.getByText('More options'));
  const buttons = within(screen.getByRole('group', { name: 'Digital readback compression' }))
    .getAllByRole('button');
  expect(buttons.map((button) => button.textContent)).toEqual(['RLE', 'Delta + RLE', 'Uncompressed']);
  expect(buttons[0].getAttribute('title')).toBe('Run-length encoding: fastest for logic signals (recommended)');
  expect(buttons[1].getAttribute('title')).toBe('Delta + RLE: only for numeric buses that change in small steps, e.g. counters or parallel ADC data');
  expect(buttons[2].getAttribute('title')).toBe('No compression');
  expect(buttons[0].className).toContain('active');
});

it('updates rates, live windows, depth, compression, packing, repeat and name', () => {
  useApp.setState({ captureSettings: settings({ mode: 'rolling', sample_rate: 10e3,
    num_samples: 1, auto_rearm: true, readback_compression: 'delta_rle' }) });
  render(<CaptureControls />);
  fireEvent.click(screen.getByText('More options'));
  expect(screen.getByRole('option', { name: /^5 s / })).toBeTruthy();
  expect(screen.getByRole('option', { name: /100 us/ })).toBeTruthy();
  fireEvent.change(screen.getByLabelText('Sample rate'), { target: { value: '100000' } });
  expect(useApp.getState().captureSettings.sample_rate).toBe(100e3);
  fireEvent.change(screen.getByLabelText('Window duration'), { target: { value: '0.01' } });
  expect(useApp.getState().captureSettings.num_samples).toBe(1000);
  fireEvent.click(screen.getByRole('checkbox', { name: /Use packed rolling transfer/ }));
  expect(screen.getByText(/packed Live view repeats short captures/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText('Capture name'), { target: { value: 'bench run' } });

  fireEvent.click(screen.getByRole('button', { name: /Digital capture/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Single' }));
  // Single keeps the codec choice that Live ignored.
  expect(useApp.getState().captureSettings.readback_compression).toBe('delta_rle');
  fireEvent.click(screen.getByRole('button', { name: 'Uncompressed' }));
  expect(useApp.getState().captureSettings.readback_compression).toBe('raw');
  fireEvent.click(screen.getByRole('button', { name: 'RLE' }));
  expect(useApp.getState().captureSettings.readback_compression).toBe('rle');
  fireEvent.click(screen.getByRole('button', { name: 'Delta + RLE' }));
  expect(useApp.getState().captureSettings.readback_compression).toBe('delta_rle');
  fireEvent.change(screen.getByLabelText('Sample rate'), { target: { value: '100000000' } });
  fireEvent.change(screen.getByLabelText('Capture length'), { target: { value: '1024' } });
  fireEvent.change(screen.getByLabelText('Repeat N'), { target: { value: '0' } });
  expect(useApp.getState().captureSettings).toMatchObject({ num_samples: 1024, repeat_count: 1 });
});

it('loads mock scenarios, validates settings, and blocks invalid/read-only capture', async () => {
  vi.useFakeTimers();
  vi.spyOn(api, 'mockScenarios').mockResolvedValue({ scenarios: [
    { id: 'demo_mixed', name: 'Mixed demo' }, { id: 'uart', name: 'UART demo' },
  ] } as never);
  vi.mocked(api.validateSettings).mockResolvedValue({ valid: false, findings: [
    { level: 'warning', message: 'slow readback' }, { level: 'error', message: 'unsupported rate' },
  ] } as never);
  useApp.setState({ status: status({ device_kind: 'mock' }) as never });
  render(<CaptureControls />);
  fireEvent.click(screen.getByText('More options'));
  await act(async () => { await Promise.resolve(); });
  expect(screen.getByRole('option', { name: 'UART demo' })).toBeTruthy();
  fireEvent.change(screen.getByLabelText('Mock scenario'), { target: { value: 'uart' } });
  await act(async () => { await vi.advanceTimersByTimeAsync(300); });
  expect(screen.getByText('slow readback')).toBeTruthy();
  // The footer says why Capture is off; the list does not repeat it.
  expect(screen.getAllByText('unsupported rate')).toHaveLength(1);
  expect(screen.getByRole('status').textContent).toBe('unsupported rate');
  expect(screen.getByRole('button', { name: 'Capture' }).hasAttribute('disabled')).toBe(true);
  expect(screen.getByRole('button', { name: 'Run in background' }).hasAttribute('disabled')).toBe(true);

  act(() => useApp.setState({ controlMode: false }));
  expect(screen.getByRole('button', { name: 'Uncompressed' }).hasAttribute('disabled')).toBe(true);
  expect(screen.getByRole('checkbox', { name: /Use packed rolling transfer/ }).hasAttribute('disabled')).toBe(true);
});

it('shows persisted out-of-profile options and the default mock scenario', async () => {
  const setCaptureSettings = vi.fn();
  vi.spyOn(api, 'mockScenarios').mockResolvedValue({ scenarios: [
    { id: 'demo_mixed', name: 'Mixed demo' },
  ] } as never);
  useApp.setState({ captureSettings: settings({ sample_rate: 12345, mock_scenario: null }),
    setCaptureSettings, status: status({ device_kind: 'mock' }) as never });
  render(<CaptureControls />);
  expect(screen.getByRole('option', { name: '12.345 kHz' })).toBeTruthy();
  await waitFor(() => expect(screen.getByLabelText('Mock scenario')).toHaveProperty('value', 'demo_mixed'));
  fireEvent.change(screen.getByLabelText('Mock scenario'), { target: { value: 'demo_mixed' } });
  expect(setCaptureSettings).toHaveBeenCalledWith({ mock_scenario: 'demo_mixed' });
});

it('starts and stops captures and reports both failures', async () => {
  const start = vi.spyOn(api, 'startCapture').mockResolvedValue({} as never);
  const stop = vi.spyOn(api, 'stopCapture').mockResolvedValue({} as never);
  const toast = vi.fn(); useApp.setState({ toast });
  const { rerender } = render(<CaptureControls />);
  fireEvent.change(screen.getByLabelText('Capture name'), { target: { value: 'named' } });
  fireEvent.click(screen.getByRole('button', { name: 'Capture' }));
  await waitFor(() => expect(start).toHaveBeenCalledWith(useApp.getState().captureSettings, 'named', {}));

  useApp.setState({ status: status({ capture_state: 'armed' }) as never }); rerender(<CaptureControls />);
  fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
  await waitFor(() => expect(stop).toHaveBeenCalledOnce());
  stop.mockRejectedValueOnce(new Error('stop failed'));
  fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'stop failed'));

  useApp.setState({ status: status() as never }); rerender(<CaptureControls />);
  start.mockRejectedValueOnce(new Error('start failed'));
  fireEvent.click(screen.getByRole('button', { name: 'Capture' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'start failed'));
});

it('explains and starts the MIL-backed live digital path', async () => {
  vi.spyOn(api, 'milStatus').mockResolvedValue({ running: true } as never);
  const start = vi.spyOn(api, 'startCapture').mockResolvedValue({} as never);
  useApp.setState({ captureSettings: settings({ mode: 'rolling', auto_rearm: true }) });
  render(<CaptureControls />);

  expect((await screen.findByRole('status')).textContent).toContain(
    'MIL emulator is running — Capture will open a live RX/TX digital waveform fed by MIL transactions',
  );
  fireEvent.click(screen.getByRole('button', { name: 'Capture' }));
  await waitFor(() => expect(start).toHaveBeenCalledWith(
    expect.objectContaining({ mode: 'rolling', auto_rearm: true }), '', {},
  ));
});

it('explains accelerometer bus precedence over MIL live RX/TX', async () => {
  vi.spyOn(api, 'milStatus').mockResolvedValue({ running: true } as never);
  vi.mocked(api.milAccelerometerStatus).mockResolvedValue({ running: true } as never);
  useApp.setState({ captureSettings: settings({ mode: 'rolling', auto_rearm: true }) });
  render(<CaptureControls />);

  expect((await screen.findByRole('status')).textContent).toContain(
    'Accelerometer tracking is active — Capture will open a live LIS3DH I²C bus waveform on CH13/CH14/CH15',
  );
  expect(screen.queryByText(/MIL emulator is running/)).toBeNull();
});

it('quietly falls back when MIL status polling is unavailable', async () => {
  const milStatus = vi.spyOn(api, 'milStatus').mockRejectedValue('status unavailable');
  useApp.setState({ captureSettings: settings({ mode: 'rolling', auto_rearm: true }) });
  render(<CaptureControls />);

  await waitFor(() => expect(milStatus).toHaveBeenCalled());
  expect(screen.queryByRole('status')).toBeNull();
});

it('quietly falls back when accelerometer status polling is unavailable', async () => {
  let rejectStatus!: (reason?: unknown) => void;
  const accelerometerStatus = vi.mocked(api.milAccelerometerStatus).mockImplementation(
    () => new Promise((_resolve, reject) => { rejectStatus = reject; }) as never,
  );
  useApp.setState({ captureSettings: settings({ mode: 'rolling', auto_rearm: true }) });
  render(<CaptureControls />);

  await waitFor(() => expect(accelerometerStatus).toHaveBeenCalled());
  await act(async () => {
    rejectStatus('accelerometer status unavailable');
    await Promise.resolve();
  });
  expect(screen.queryByRole('status')).toBeNull();
});

it('ignores a late accelerometer status failure after the panel unmounts', async () => {
  let rejectStatus!: (reason?: unknown) => void;
  const accelerometerStatus = vi.mocked(api.milAccelerometerStatus).mockImplementation(
    () => new Promise((_resolve, reject) => { rejectStatus = reject; }) as never,
  );
  const { unmount } = render(<CaptureControls />);
  expect(accelerometerStatus).toHaveBeenCalled();
  unmount();
  await act(async () => rejectStatus('accelerometer status unavailable'));
});

it('ignores a late MIL status response after the panel unmounts', async () => {
  let resolveStatus!: (value: any) => void;
  vi.spyOn(api, 'milStatus').mockImplementation(
    () => new Promise((resolve) => { resolveStatus = resolve; }) as never,
  );
  const { unmount } = render(<CaptureControls />);
  expect(resolveStatus).toBeTypeOf('function');
  unmount();
  await act(async () => resolveStatus({ running: true }));
});

it('ignores a late MIL status failure after the panel unmounts', async () => {
  let rejectStatus!: (reason?: unknown) => void;
  vi.spyOn(api, 'milStatus').mockImplementation(
    () => new Promise((_resolve, reject) => { rejectStatus = reject; }) as never,
  );
  const { unmount } = render(<CaptureControls />);
  expect(rejectStatus).toBeTypeOf('function');
  unmount();
  await act(async () => rejectStatus('status unavailable'));
});

it('polls queued jobs through running, done and error displays', async () => {
  vi.useFakeTimers();
  const submit = vi.spyOn(api, 'submitCaptureJob')
    .mockResolvedValueOnce({ id: 'j1', state: 'queued' } as never)
    .mockResolvedValueOnce({ id: 'j2', state: 'error', error: 'worker died' } as never);
  vi.spyOn(api, 'captureJob')
    .mockResolvedValueOnce({ id: 'j1', state: 'running' } as never)
    .mockResolvedValueOnce({ id: 'j1', state: 'done', session_id: 's2' } as never);
  const { rerender } = render(<CaptureControls />);
  fireEvent.click(screen.getByRole('button', { name: 'Run in background' }));
  await act(async () => { await Promise.resolve(); });
  expect(screen.getByText('Headless job queued')).toBeTruthy();
  await act(async () => { await vi.advanceTimersByTimeAsync(100); });
  expect(screen.getByText('Headless job running')).toBeTruthy();
  await act(async () => { await vi.advanceTimersByTimeAsync(400); });
  expect(screen.getByText(/Headless job done/).parentElement?.textContent).toContain('session s2');

  rerender(<CaptureControls />);
  fireEvent.click(screen.getByRole('button', { name: 'Run in background' }));
  await act(async () => { await Promise.resolve(); });
  expect(screen.getByText(/Headless job error/).parentElement?.textContent).toContain('worker died');
  expect(submit).toHaveBeenCalledTimes(2);
});


it('clears its pending poll on unmount and skips the update when already gone', async () => {
  vi.useFakeTimers();
  vi.spyOn(api, 'submitCaptureJob')
    .mockResolvedValue({ id: 'j1', state: 'queued' } as never);
  let resolveJob!: (value: unknown) => void;
  vi.spyOn(api, 'captureJob').mockImplementationOnce(
    () => new Promise((resolve) => { resolveJob = resolve; }) as never);
  const view = render(<CaptureControls />);
  fireEvent.click(screen.getByRole('button', { name: 'Run in background' }));
  await act(async () => { await Promise.resolve(); });
  await act(async () => { await vi.advanceTimersByTimeAsync(100); });
  view.unmount();
  await act(async () => { resolveJob({ id: 'j1', state: 'running' }); });
  expect(api.captureJob).toHaveBeenCalledOnce();
  expect(screen.queryByText('Headless job running')).toBeNull();
});

it('reports queue errors and tolerates scenario/validation service failures', async () => {
  vi.useFakeTimers();
  vi.spyOn(api, 'mockScenarios').mockRejectedValue(new Error('catalog down'));
  vi.mocked(api.validateSettings).mockRejectedValue(new Error('validator down'));
  vi.spyOn(api, 'submitCaptureJob').mockRejectedValue(new Error('queue down'));
  const toast = vi.fn(); useApp.setState({ toast, status: status({ device_kind: 'mock' }) as never });
  render(<CaptureControls />);
  await act(async () => { await vi.advanceTimersByTimeAsync(300); });
  fireEvent.click(screen.getByRole('button', { name: 'Run in background' }));
  await act(async () => { await Promise.resolve(); });
  expect(toast).toHaveBeenCalledWith('error', 'queue down');
  expect(screen.queryByText('validator down')).toBeNull();
});

it('describes legacy modes', () => {
  const { rerender } = render(<CaptureControls />);
  useApp.setState({ captureSettings: settings({ mode: 'continuous', sample_rate: 1e6,
    num_samples: 100_000, auto_rearm: true }) }); rerender(<CaptureControls />);
  expect(screen.getByText(/keeps every sample, up to 1.5 MHz on 16 channels/)).toBeTruthy();

  useApp.setState({ captureSettings: settings({ mode: 'triggered' }) }); rerender(<CaptureControls />);
  expect(screen.getByText('This mode is selected by the MAX1000 hardware profile.')).toBeTruthy();
  useApp.setState({ captureSettings: settings({ mode: 'analog' }) }); rerender(<CaptureControls />);
  expect(screen.getByText(/High-speed analog/)).toBeTruthy();
});

it('shows live dropped samples, gaps and observed share without alarming at zero', () => {
  const health = (overrides: Record<string, unknown> = {}) => ({
    active: true, mode: 'rolling', dropped_samples: 12, gaps: 2,
    truncated_captures: 0,
    observed_seconds: 0.1, elapsed_seconds: 1.0, observed_fraction: 0.1, ...overrides,
  });
  useApp.setState({
    captureSettings: settings({
      mode: 'rolling', sample_rate: 1e6, num_samples: 1_000_000, auto_rearm: true,
    }),
    status: status({ capture_state: 'capturing', capture_health: health() }) as never,
  });
  const { rerender } = render(<CaptureControls />);
  expect(screen.getByText(/Dropped samples: 12/)).toBeTruthy();
  expect(screen.getByText(/Truncated captures: 0/)).toBeTruthy();
  expect(screen.getByText(/Flagged gaps: 2/)).toBeTruthy();
  expect(screen.getByText(/10.0% of real time/)).toBeTruthy();
  expect(screen.queryByText(/Sampling slowed/)).toBeNull();
    expect(screen.getByText(/Live keeps every sample: 16 channels up to 1.5 MHz; 8, 4, 2 or 1 packed channels up to 3, 6, 12 or 24 MHz/)).toBeTruthy();
  expect(screen.queryByText(/host receives about/)).toBeNull();
  expect(screen.getByRole('status').className).toContain('finding warning');

  useApp.setState({ status: status({
    capture_state: 'capturing', capture_health: health({ dropped_samples: 0xFFFF }),
  }) as never });
  rerender(<CaptureControls />);
  expect(screen.getByText(/Dropped samples: 65535\+/)).toBeTruthy();

  // A truncated capture is a health problem of its own: it must be counted
  // next to the dropped samples and raise the warning even with zero drops.
  useApp.setState({ status: status({
    capture_state: 'capturing',
    capture_health: health({ dropped_samples: 0, gaps: 0, truncated_captures: 3 }),
  }) as never });
  rerender(<CaptureControls />);
  expect(screen.getByText(/Truncated captures: 3/)).toBeTruthy();
  expect(screen.getByText(/Dropped samples: 0/)).toBeTruthy();
  expect(screen.getByRole('status').className).toContain('finding warning');

  // Fast Live that slowed down says what the board really samples at
  useApp.setState({ status: status({
    capture_state: 'capturing', capture_health: health({ gaps: 0, held_from_rate: 1_250_000 }),
  }) as never });
  rerender(<CaptureControls />);
  expect(screen.getByText(/Sampling slowed to 1.25 MHz/)).toBeTruthy();

  useApp.setState({ status: status({
    capture_state: 'capturing',
    capture_health: health({ dropped_samples: null, gaps: 0, observed_fraction: null }),
  }) as never });
  rerender(<CaptureControls />);
  expect(screen.getByText(/Dropped samples: unknown/)).toBeTruthy();
  expect(screen.queryByText(/of real time/)).toBeNull();
  expect(screen.getByRole('status').className).toContain('finding info');

  useApp.setState({ status: status({
    capture_state: 'capturing',
    capture_health: health({ dropped_samples: 0, gaps: 0, observed_fraction: 0 }),
  }) as never });
  rerender(<CaptureControls />);
  expect(screen.getByText(/Dropped samples: 0/)).toBeTruthy();
  expect(screen.getByRole('status').className).toContain('finding info');

  useApp.setState({
    captureSettings: settings({ mode: 'single' }),
    status: status({ capture_state: 'capturing', capture_health: health() }) as never,
  });
  rerender(<CaptureControls />);
  expect(screen.queryByText('Live capture health')).toBeNull();
  expect(screen.queryByText(/Live keeps every sample/)).toBeNull();

  useApp.setState({
    captureSettings: settings({ mode: 'rolling', auto_rearm: true }),
    status: status({ capture_state: 'capturing' }) as never,
  });
  rerender(<CaptureControls />);
  expect(screen.queryByText('Live capture health')).toBeNull();
});

it('keeps a capture failure visible until the error state clears', () => {
  useApp.setState({ status: status({
    capture_state: 'error',
    last_error: 'capture is over-driven: lower the sample rate',
  }) as never });
  const { rerender } = render(<CaptureControls />);
  expect(screen.getByRole('alert').textContent).toContain('capture is over-driven');
  useApp.setState({ status: status({ capture_state: 'error', last_error: null }) as never });
  rerender(<CaptureControls />);
  expect(screen.queryByText(/capture is over-driven/)).toBeNull();
});

it('does not apply validation findings from superseded settings', async () => {
  vi.useFakeTimers();
  let resolveOld!: (value: any) => void;
  let resolveNew!: (value: any) => void;
  vi.mocked(api.validateSettings)
    .mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve; }))
    .mockImplementationOnce(() => new Promise((resolve) => { resolveNew = resolve; }));
  render(<CaptureControls />);
  await act(async () => { await vi.advanceTimersByTimeAsync(300); });
  fireEvent.change(screen.getByLabelText('Repeat N'), { target: { value: '2' } });
  await act(async () => { await vi.advanceTimersByTimeAsync(300); });
  await act(async () => resolveNew({ valid: true, findings: [{ level: 'warning', message: 'current finding' }] }));
  expect(screen.getByText('current finding')).toBeTruthy();
  await act(async () => resolveOld({ valid: false, findings: [{ level: 'error', message: 'stale finding' }] }));
  expect(screen.queryByText('stale finding')).toBeNull();
  expect(screen.getByText('current finding')).toBeTruthy();
});

it('lists a blocking error itself while a capture runs and the footer line is hidden', async () => {
  vi.useFakeTimers();
  vi.mocked(api.validateSettings).mockResolvedValue({ valid: false,
    findings: [{ level: 'error', message: 'bad rate' }, { level: 'error', message: 'bad length' }] } as never);
  useApp.setState({ status: status({ capture_state: 'capturing' }) as never });
  render(<CaptureControls />);
  await act(async () => { await vi.advanceTimersByTimeAsync(300); });
  expect(screen.getAllByText('bad rate')).toHaveLength(1);
  expect(screen.getAllByText('bad length')).toHaveLength(1);
});

it('lists the other findings but not the one the footer shows', async () => {
  vi.useFakeTimers();
  vi.mocked(api.validateSettings).mockResolvedValue({ valid: false,
    findings: [{ level: 'error', message: 'bad rate' }, { level: 'error', message: 'bad length' }] } as never);
  render(<CaptureControls />);
  await act(async () => { await vi.advanceTimersByTimeAsync(300); });
  expect(screen.getAllByText('bad rate')).toHaveLength(1);
  expect(screen.getByRole('status').textContent).toBe('bad rate');
  expect(screen.getAllByText('bad length')).toHaveLength(1);
});

it('normalizes every invalid hardware-setting dimension and clears findings on disconnect', async () => {
  vi.useFakeTimers();
  vi.mocked(api.validateSettings).mockResolvedValue({ valid: false,
    findings: [{ level: 'error', message: 'connected error' }] } as never);
  const { rerender } = render(<CaptureControls />);
  await act(async () => { await vi.advanceTimersByTimeAsync(300); });
  expect(screen.getAllByText('connected error').length).toBeGreaterThan(0);
  act(() => useApp.setState({ status: status({ device_connected: false }) as never }));
  expect(screen.queryByText('connected error')).toBeNull();

  act(() => useApp.setState({ status: status() as never, captureSettings: settings({
    mode: 'single', analog_enabled: true, readback_compression: 'delta_rle',
  }) }));
  expect(useApp.getState().captureSettings).toMatchObject({ analog_enabled: false,
    sample_rate: 1e6, num_samples: 100_000, readback_compression: 'delta_rle' });

  act(() => useApp.setState({ captureSettings: settings({ mode: 'rolling', sample_rate: 50e6,
    num_samples: 10_000_000, enabled_digital: [], auto_rearm: true,
  }) }));
  expect(useApp.getState().captureSettings.num_samples).toBeLessThanOrEqual(4_194_304);
  expect(useApp.getState().captureSettings.enabled_digital).toHaveLength(16);
  // a saved 50 MHz live rate is no longer offered and snaps to the 1.5 MHz ceiling
  expect(useApp.getState().captureSettings.sample_rate).toBe(1.5e6);

  act(() => useApp.setState({ captureSettings: settings({ mode: 'single', num_samples: 12_345 }) }));
  expect(useApp.getState().captureSettings.num_samples).toBe(10_000);

  act(() => useApp.setState({ captureSettings: settings({ mode: 'analog_fast', analog_enabled: false,
    sample_rate: 12_345, num_samples: 12_345, enabled_digital: [1], readback_compression: 'delta_rle',
  }) }));
  expect(useApp.getState().captureSettings).toMatchObject({ analog_enabled: true,
    sample_rate: 99.4e3, num_samples: 10_000, enabled_digital: [], readback_compression: 'raw' });

  act(() => useApp.setState({ captureSettings: settings({ mode: 'mixed', analog_enabled: false,
    sample_rate: 125e3, num_samples: 100_000, readback_compression: 'delta_rle',
  }) }));
  expect(useApp.getState().captureSettings).toMatchObject({
    sample_rate: 49.7e3, readback_compression: 'raw' });
  rerender(<CaptureControls />);
});

const rateLabels = () => screen.getAllByRole('option')
  .filter((option) => option.parentElement === screen.getByLabelText('Sample rate'))
  .map((option) => option.textContent);

it('offers only lossless rates in live digital modes and every rate for one capture', () => {
  useApp.setState({ captureSettings: settings({ mode: 'rolling', auto_rearm: true, sample_rate: 1e6 }) });
  const { rerender } = render(<CaptureControls />);
  expect(rateLabels()).toEqual(['10 kHz', '100 kHz', '500 kHz', '1 MHz', '1.25 MHz', '1.5 MHz']);

  useApp.setState({ captureSettings: settings({ mode: 'continuous', auto_rearm: true, sample_rate: 1e6 }) });
  rerender(<CaptureControls />);
  expect(rateLabels()).toEqual(['10 kHz', '100 kHz', '500 kHz', '1 MHz', '1.25 MHz', '1.5 MHz']);

  useApp.setState({ captureSettings: settings({
    mode: 'digital_narrow', auto_rearm: true, sample_rate: 10e6, enabled_digital: [0] }) });
  rerender(<CaptureControls />);
  expect(rateLabels()).toEqual([
    '10 kHz', '100 kHz', '500 kHz', '1 MHz', '1.25 MHz', '1.5 MHz', '2 MHz', '2.5 MHz', '3 MHz',
    '5 MHz', '6 MHz', '10 MHz', '12 MHz', '12.5 MHz', '20 MHz', '24 MHz']);

  useApp.setState({ captureSettings: settings({ mode: 'single', sample_rate: 200e6 }) });
  rerender(<CaptureControls />);
  expect(rateLabels()).toEqual([
    '10 kHz', '100 kHz', '500 kHz', '1 MHz', '1.25 MHz', '2 MHz', '2.5 MHz', '5 MHz', '10 MHz',
    '12.5 MHz', '20 MHz', '50 MHz', '100 MHz', '200 MHz']);
});

it('unlocks compressed Live up to 5 MHz only when fast Live is ticked', () => {
  render(<CaptureControls />);
  expect(screen.queryByLabelText(/Fast Live/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Live' }));
  const seconds = () => {
    const s = useApp.getState().captureSettings;
    return s.num_samples / s.sample_rate;
  };
  const before = seconds();
  const box = () => screen.getByLabelText(/Fast Live/) as HTMLInputElement;
  expect(box().checked).toBe(false);

  fireEvent.click(box());
  expect(useApp.getState().captureSettings).toMatchObject({ fast_live: true, sample_rate: 5e6 });
  expect(seconds()).toBeCloseTo(before);
  expect(rateLabels()).toEqual([
    '10 kHz', '100 kHz', '500 kHz', '1 MHz', '1.25 MHz', '1.5 MHz', '2 MHz', '2.5 MHz', '3 MHz',
    '4 MHz', '5 MHz']);
  expect(screen.getByText(/Fast Live streams the SDRAM ring compressed/)).toBeTruthy();
  expect(screen.getByText(/sampling slows to 1.25 to 1.5 MHz without a gap/)).toBeTruthy();
  expect(screen.getByText(/Fast Live reads back run-length compressed/)).toBeTruthy();

  // at a rate uncompressed readback can carry, nothing is compressed
  fireEvent.change(screen.getByLabelText('Sample rate'), { target: { value: '1000000' } });
  expect(useApp.getState().captureSettings.fast_live).toBe(true);
  expect(screen.getByText(/uncompressed and keeps every sample/)).toBeTruthy();

  fireEvent.change(screen.getByLabelText('Sample rate'), { target: { value: '5000000' } });
  fireEvent.click(box());
  expect(useApp.getState().captureSettings).toMatchObject({ fast_live: false, sample_rate: 1.5e6 });
  expect(rateLabels()).not.toContain('5 MHz');

  // choosing a mode afresh goes back to the Live that keeps every sample
  fireEvent.click(box());
  fireEvent.click(screen.getByRole('button', { name: 'Single' }));
  fireEvent.click(screen.getByRole('button', { name: 'Live' }));
  expect(useApp.getState().captureSettings).toMatchObject({ fast_live: false, sample_rate: 1.5e6 });
});

it('turns fast Live off when packed transfer is chosen', () => {
  useApp.setState({ captureSettings: settings({
    mode: 'rolling', auto_rearm: true, fast_live: true, sample_rate: 5e6, num_samples: 500_000 }) });
  render(<CaptureControls />);
  fireEvent.click(screen.getByLabelText('Use packed rolling transfer'));
  expect(useApp.getState().captureSettings).toMatchObject({
    packed_mode: true, fast_live: false, sample_rate: 1.5e6, num_samples: 150_000 });
  expect((screen.getByLabelText(/Fast Live/) as HTMLInputElement).disabled).toBe(true);
  fireEvent.click(screen.getByLabelText('Use packed rolling transfer'));
  expect(useApp.getState().captureSettings.packed_mode).toBe(false);
});

it('offers only the measured ADC frame rates for one-channel analog and mixed', () => {
  const { rerender } = render(<CaptureControls />);
  const cases: [Partial<CaptureSettings>, string][] = [
    [{ mode: 'analog_fast', analog_enabled: true, enabled_digital: [] }, '99.4 kHz'],
    [{ mode: 'analog_continuous', analog_enabled: true, enabled_digital: [], auto_rearm: true }, '99.4 kHz'],
    [{ mode: 'mixed', analog_enabled: true }, '49.7 kHz'],
    [{ mode: 'mixed_continuous', analog_enabled: true, auto_rearm: true }, '49.7 kHz'],
  ];
  for (const [overrides, label] of cases) {
    useApp.setState({ captureSettings: settings({ sample_rate: 1e6, ...overrides }) });
    rerender(<CaptureControls />);
    expect(rateLabels()).toEqual([label]);
    expect(screen.getByLabelText('Sample rate')).toHaveProperty('value', String(parseFloat(label) * 1e3));
    expect(useApp.getState().captureSettings.sample_rate).toBe(parseFloat(label) * 1e3);
  }
});

it('hides the codec choice in live modes and sends uncompressed readback', async () => {
  const start = vi.spyOn(api, 'startCapture').mockResolvedValue({} as never);
  const submit = vi.spyOn(api, 'submitCaptureJob').mockResolvedValue({ id: 'j1', state: 'done' } as never);
  vi.spyOn(api, 'captureJob').mockResolvedValue({ id: 'j1', state: 'done' } as never);
  useApp.setState({ captureSettings: settings({
    mode: 'rolling', auto_rearm: true, sample_rate: 1e6, readback_compression: 'delta_rle' }) });
  const { rerender } = render(<CaptureControls />);
  fireEvent.click(screen.getByText('More options'));
  expect(screen.queryByRole('group', { name: 'Digital readback compression' })).toBeNull();
  expect(screen.getByText(/Live view reads back uncompressed/)).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: 'Capture' }));
  await waitFor(() => expect(start).toHaveBeenCalledWith(
    expect.objectContaining({ mode: 'rolling', readback_compression: 'raw' }), '', {}));
  fireEvent.click(screen.getByRole('button', { name: 'Run in background' }));
  await waitFor(() => expect(submit).toHaveBeenCalledWith(
    expect.objectContaining({ readback_compression: 'raw' }), 'Queued capture', {}));
  await waitFor(() => expect(api.validateSettings).toHaveBeenCalledWith(
    expect.objectContaining({ mode: 'rolling', readback_compression: 'raw' })));
  // the stored Single choice is untouched
  expect(useApp.getState().captureSettings.readback_compression).toBe('delta_rle');

  // already-raw live settings are sent as they are
  useApp.setState({ captureSettings: settings({
    mode: 'digital_narrow', auto_rearm: true, sample_rate: 10e6, enabled_digital: [0],
    readback_compression: 'raw' }) });
  rerender(<CaptureControls />);
  fireEvent.click(screen.getByRole('button', { name: 'Capture' }));
  await waitFor(() => expect(start).toHaveBeenLastCalledWith(
    expect.objectContaining({ mode: 'digital_narrow', readback_compression: 'raw' }), '', {}));

  // Single sends the chosen codec
  useApp.setState({ captureSettings: settings({ mode: 'single', readback_compression: 'rle' }) });
  rerender(<CaptureControls />);
  fireEvent.click(screen.getByRole('button', { name: 'Capture' }));
  await waitFor(() => expect(start).toHaveBeenLastCalledWith(
    expect.objectContaining({ mode: 'single', readback_compression: 'rle' }), '', {}));
});

it('explains what Live keeps per source', () => {
  useApp.setState({ captureSettings: settings({ mode: 'rolling', auto_rearm: true, sample_rate: 1e6 }) });
  const { rerender } = render(<CaptureControls />);
  expect(screen.getByText(/Live keeps every sample: 16 channels up to 1.5 MHz; 8, 4, 2 or 1 packed channels up to 3, 6, 12 or 24 MHz\. Use Single for faster rates\./)).toBeTruthy();

  useApp.setState({ captureSettings: settings({
    mode: 'analog_continuous', analog_enabled: true, enabled_digital: [], auto_rearm: true }) });
  rerender(<CaptureControls />);
  expect(screen.getByText(/Live keeps every ADC frame at/).textContent)
    .toContain('99.4 kHz');
  expect(screen.queryByText(/16 channels up to 1.5 MHz/)).toBeNull();
  expect(screen.getByText(/captures the chosen analog input/)).toBeTruthy();

  useApp.setState({ captureSettings: settings({
    mode: 'mixed_continuous', analog_enabled: true, auto_rearm: true }) });
  rerender(<CaptureControls />);
  expect(screen.getByText(/Live keeps every ADC frame at/).textContent)
    .toContain('49.7 kHz');

  useApp.setState({ captureSettings: settings({
    mode: 'analog_all_continuous', analog_enabled: true, enabled_digital: [], auto_rearm: true }) });
  rerender(<CaptureControls />);
  expect(screen.getByText('Live view has gaps')).toBeTruthy();
  expect(screen.getByText(/repeats short captures and misses the time/, { selector: '.finding' }))
    .toBeTruthy();
  expect(screen.getAllByText(/misses the time between them/).length).toBeGreaterThan(1);
  expect(screen.queryByText(/Live keeps every ADC frame/)).toBeNull();

  useApp.setState({ captureSettings: settings({
    mode: 'analog_all', analog_enabled: true, enabled_digital: [] }) });
  rerender(<CaptureControls />);
  expect(screen.queryByText('Live view has gaps')).toBeNull();

  useApp.setState({ captureSettings: settings({ mode: 'single' }) });
  rerender(<CaptureControls />);
  expect(screen.queryByText(/Live keeps every sample/)).toBeNull();
});

it('describes the narrow live ceiling in the mode summary', () => {
  useApp.setState({ captureSettings: settings({
    mode: 'digital_narrow', auto_rearm: true, sample_rate: 10e6, enabled_digital: [0] }) });
  render(<CaptureControls />);
  expect(screen.getByText(/streams 1, 2, 4 or 8 adjacent lines live without gaps, up to 24, 12, 6 or 3 MHz/))
    .toBeTruthy();
});

const packedSelect = () => screen.getByLabelText('Packed channels') as HTMLSelectElement;

it('picks a packed narrow group and caps the live rate by its lane count', () => {
  useApp.setState({ captureSettings: settings({
    mode: 'digital_narrow', auto_rearm: true, sample_rate: 24e6, enabled_digital: [0],
    num_samples: 24_000 }) });
  render(<CaptureControls />);
  expect(packedSelect().value).toBe('0:1');
  // every aligned group is offered: 16 + 8 + 4 + 2
  expect(within(packedSelect()).getAllByRole('option')).toHaveLength(30);
  expect(within(packedSelect()).getByRole('option', { name: 'D8–D15' })).toBeTruthy();
  expect(screen.getByRole('group', { name: '4 channels, live up to 6 MHz' })).toBeTruthy();

  // four lanes: 24 MHz is no longer gap-free, so the rate drops to 6 MHz
  fireEvent.change(packedSelect(), { target: { value: '4:4' } });
  expect(useApp.getState().captureSettings).toMatchObject({
    enabled_digital: [4, 5, 6, 7], sample_rate: 6e6, num_samples: 6_000 });
  expect(rateLabels()).toEqual(['10 kHz', '100 kHz', '500 kHz', '1 MHz', '1.25 MHz', '1.5 MHz',
    '2 MHz', '2.5 MHz', '3 MHz', '5 MHz', '6 MHz']);
  expect(packedSelect().value).toBe('4:4');

  // a lower rate the new group still allows is kept
  fireEvent.change(screen.getByLabelText('Sample rate'), { target: { value: String(1e6) } });
  fireEvent.change(packedSelect(), { target: { value: '8:8' } });
  expect(useApp.getState().captureSettings).toMatchObject({
    enabled_digital: [8, 9, 10, 11, 12, 13, 14, 15], sample_rate: 1e6 });
  expect(rateLabels().slice(-1)).toEqual(['3 MHz']);
});

it.each([[[3, 12]], [[]]])('falls back to D0 when the narrow selection is %j', (enabled) => {
  useApp.setState({ captureSettings: settings({
    mode: 'digital_narrow', auto_rearm: true, sample_rate: 20e6, enabled_digital: enabled }) });
  render(<CaptureControls />);
  expect(useApp.getState().captureSettings.enabled_digital).toEqual([0]);
  expect(packedSelect().value).toBe('0:1');
});

const lengths = () => within(screen.getByLabelText('Capture length') as HTMLElement)
  .getAllByRole('option').map((option) => Number((option as HTMLOptionElement).value));

const narrowSingle = (overrides: Partial<CaptureSettings> = {}) => settings({
  mode: 'digital_narrow_single', sample_rate: 200e6, enabled_digital: [0], num_samples: 10_000, ...overrides });

it('offers single narrow captures every single rate and a depth that follows the lanes', () => {
  useApp.setState({ captureSettings: narrowSingle({ num_samples: 67_108_864 }) });
  render(<CaptureControls />);
  expect(rateLabels()).toEqual([
    '10 kHz', '100 kHz', '500 kHz', '1 MHz', '1.25 MHz', '2 MHz', '2.5 MHz', '5 MHz', '10 MHz',
    '12.5 MHz', '20 MHz', '50 MHz', '100 MHz', '200 MHz']);
  expect(lengths().slice(-5)).toEqual([4_194_304, 8_388_608, 16_777_216, 33_554_432, 67_108_864]);
  expect(screen.getByRole('group', { name: '4 channels, up to 16,777,216 samples' })).toBeTruthy();
  expect((screen.getByLabelText('Use packed rolling transfer') as HTMLInputElement).disabled).toBe(true);
  expect(screen.getByLabelText('Repeat N')).toBeTruthy();

  // more lanes: the depth no longer fits, so it becomes the new deepest
  fireEvent.change(packedSelect(), { target: { value: '4:4' } });
  expect(useApp.getState().captureSettings).toMatchObject({
    enabled_digital: [4, 5, 6, 7], sample_rate: 200e6, num_samples: 16_777_216 });
  expect(lengths().slice(-1)).toEqual([16_777_216]);
  // fewer lanes keep a depth that still fits
  fireEvent.change(packedSelect(), { target: { value: '0:1' } });
  expect(useApp.getState().captureSettings.num_samples).toBe(16_777_216);
  fireEvent.change(packedSelect(), { target: { value: '8:8' } });
  expect(useApp.getState().captureSettings.num_samples).toBe(8_388_608);
  expect(lengths().slice(-2)).toEqual([4_194_304, 8_388_608]);
});

it('keeps the packed group and clamps rate and depth across Single and Live', () => {
  useApp.setState({ captureSettings: narrowSingle({
    enabled_digital: [4, 5, 6, 7], num_samples: 16_777_216 }) });
  render(<CaptureControls />);
  fireEvent.click(screen.getByRole('button', { name: 'Live' }));
  let next = useApp.getState().captureSettings;
  expect(next).toMatchObject({
    mode: 'digital_narrow', auto_rearm: true, enabled_digital: [4, 5, 6, 7], sample_rate: 6e6 });
  expect(next.num_samples).toBeLessThanOrEqual(16_777_216);

  // a rate both offer is kept; a Live window rounds up to the next depth
  fireEvent.change(screen.getByLabelText('Sample rate'), { target: { value: '1000000' } });
  const window = useApp.getState().captureSettings.num_samples;
  fireEvent.click(screen.getByRole('button', { name: 'Single' }));
  next = useApp.getState().captureSettings;
  expect(next).toMatchObject({
    mode: 'digital_narrow_single', auto_rearm: false, enabled_digital: [4, 5, 6, 7], sample_rate: 1e6 });
  expect(next.num_samples).toBeGreaterThanOrEqual(window);
  expect(next.num_samples).toBeLessThan(4_194_304);
});

it.each([[100_000_000, 67_108_864], [30_000, 50_000]])(
  'clamps a saved narrow depth of %i to an offered one', (saved, expected) => {
    useApp.setState({ captureSettings: narrowSingle({ num_samples: saved }) });
    render(<CaptureControls />);
    expect(useApp.getState().captureSettings.num_samples).toBe(expected);
  });

it('enters the narrow source from another with D0 and its own rates', () => {
  useApp.setState({ captureSettings: settings({ mode: 'single', num_samples: 4_194_304 }) });
  render(<CaptureControls />);
  fireEvent.click(screen.getByRole('button', { name: /High-speed few channels/ }));
  expect(useApp.getState().captureSettings).toMatchObject({
    mode: 'digital_narrow_single', enabled_digital: [0], sample_rate: 200e6, num_samples: 4_194_304,
    packed_mode: false });
});

it('rounds a narrow Live window up to the next listed depth for Single', () => {
  useApp.setState({ captureSettings: settings({
    mode: 'digital_narrow', auto_rearm: true, sample_rate: 24e6, enabled_digital: [2],
    num_samples: 24_000 }) });
  render(<CaptureControls />);
  fireEvent.click(screen.getByRole('button', { name: 'Single' }));
  expect(useApp.getState().captureSettings).toMatchObject({
    mode: 'digital_narrow_single', enabled_digital: [2], sample_rate: 200e6, num_samples: 50_000 });
});

it('still takes the deepest capture when a 16-channel Live window goes back to Single', () => {
  useApp.setState({ captureSettings: settings({
    mode: 'rolling', auto_rearm: true, sample_rate: 1.5e6, num_samples: 150_000 }) });
  render(<CaptureControls />);
  fireEvent.click(screen.getByRole('button', { name: 'Single' }));
  expect(useApp.getState().captureSettings).toMatchObject({ mode: 'single', num_samples: 4_194_304 });
});

it('shows a partial narrow selection as its enclosing group', () => {
  useApp.setState({ captureSettings: settings({
    mode: 'digital_narrow', auto_rearm: true, sample_rate: 5e6, enabled_digital: [9, 10] }) });
  render(<CaptureControls />);
  expect(packedSelect().value).toBe('8:4');
  expect(useApp.getState().captureSettings).toMatchObject({ enabled_digital: [9, 10], sample_rate: 5e6 });
});

it('defaults missing status to disconnected and ignores a stale validation rejection', async () => {
  vi.useFakeTimers();
  let rejectOld!: (error: Error) => void;
  vi.mocked(api.validateSettings)
    .mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectOld = reject; }))
    .mockResolvedValueOnce({ valid: true, findings: [] } as never);
  useApp.setState({ status: null });
  const { rerender } = render(<CaptureControls />);
  expect(screen.getByRole('button', { name: 'Capture' }).hasAttribute('disabled')).toBe(true);

  act(() => useApp.setState({ status: status() as never })); rerender(<CaptureControls />);
  await act(async () => { await vi.advanceTimersByTimeAsync(300); });
  fireEvent.change(screen.getByLabelText('Repeat N'), { target: { value: '2' } });
  await act(async () => { await vi.advanceTimersByTimeAsync(300); });
  await act(async () => rejectOld(new Error('obsolete validator failure')));
  expect(screen.queryByText('obsolete validator failure')).toBeNull();
  expect(screen.getByRole('button', { name: 'Capture' }).hasAttribute('disabled')).toBe(false);
});


it('shows four-channel analog Live as gap-free on an image that streams it', () => {
  useApp.setState({
    captureSettings: settings({
      mode: 'analog_all_continuous', analog_enabled: true, enabled_digital: [], auto_rearm: true,
      sample_rate: 24.85e3 }),
    capabilities: { image_features: { packed_analog_stream: true } } as never,
  });
  render(<CaptureControls />);
  expect(screen.queryByText('Live view has gaps')).toBeNull();
  expect(screen.getByText(/streams all four lanes without gaps/)).toBeTruthy();
  expect(screen.getByText(/Live keeps every ADC frame at/).textContent)
    .toContain('24.85 kHz per lane');
  expect(rateLabels()).toEqual(['24.85 kHz']);
});


it('offers decimated analog rates on an image with the 992 kS/s ADC', () => {
  const fast = { image_features: { fast_adc: true, packed_analog_stream: true } } as never;
  useApp.setState({
    captureSettings: settings({ mode: 'analog_fast', analog_enabled: true, enabled_digital: [],
      sample_rate: 992_080 }),
    capabilities: fast,
  });
  const { rerender } = render(<CaptureControls />);
  expect(rateLabels()).toEqual(['99.208 kHz', '248.02 kHz', '496.04 kHz', '992.08 kHz']);

  useApp.setState({ captureSettings: settings({ mode: 'mixed', analog_enabled: true,
    sample_rate: 496_040 }) });
  rerender(<CaptureControls />);
  expect(rateLabels()).toEqual(['49.604 kHz', '124.01 kHz', '248.02 kHz', '496.04 kHz']);

  // Live mixed keeps up with the full scan rate too
  useApp.setState({ captureSettings: settings({ mode: 'mixed_continuous', analog_enabled: true,
    auto_rearm: true, sample_rate: 496_040 }) });
  rerender(<CaptureControls />);
  expect(rateLabels()).toEqual(['49.604 kHz', '124.01 kHz', '248.02 kHz', '496.04 kHz']);
  expect(useApp.getState().captureSettings.sample_rate).toBe(992_080 / 2);

  useApp.setState({ captureSettings: settings({ mode: 'analog_all_continuous', analog_enabled: true,
    enabled_digital: [], auto_rearm: true, sample_rate: 248_020 }) });
  rerender(<CaptureControls />);
  expect(rateLabels()).toEqual(['248.02 kHz']);
});


it('defaults analog sources to their fastest rate on a fast-ADC image', () => {
  useApp.setState({ capabilities: { image_features: { fast_adc: true } } as never });
  render(<CaptureControls />);
  fireEvent.click(screen.getByRole('button', { name: /Analog — one channel/ }));
  expect(useApp.getState().captureSettings.sample_rate).toBe(992_080);
  fireEvent.click(screen.getByRole('button', { name: /Digital \+ analog/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Single' }));
  expect(useApp.getState().captureSettings).toMatchObject({ mode: 'mixed', sample_rate: 496_040 });
});


it('offers two-channel analog only on an image with the pair sweep', () => {
  const { rerender } = render(<CaptureControls />);
  expect(screen.queryByRole('button', { name: /Analog — two channels/ })).toBeNull();

  useApp.setState({ capabilities: { image_features: { fast_adc: true, packed_pair: true } } as never });
  rerender(<CaptureControls />);
  fireEvent.click(screen.getByRole('button', { name: /Analog — two channels/ }));
  expect(useApp.getState().captureSettings).toMatchObject({
    mode: 'analog_pair', analog_enabled: true, enabled_digital: [], sample_rate: 496_040,
    readback_compression: 'raw' });
  expect(rateLabels()).toEqual(['496.04 kHz']);
  expect(screen.getByText(/converts the two chosen inputs alternately/)).toBeTruthy();
  expect(screen.getByLabelText('Repeat N')).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: 'Live' }));
  expect(useApp.getState().captureSettings).toMatchObject({
    mode: 'analog_pair_continuous', auto_rearm: true });
  expect(screen.getByText(/Live keeps every ADC frame at/).textContent)
    .toContain('496.04 kHz per channel');
});


it('picks two different inputs for two-channel analog, swapping on a clash', () => {
  useApp.setState({
    captureSettings: settings({ mode: 'analog_pair', analog_enabled: true, enabled_digital: [],
      sample_rate: 496_040 }),
    capabilities: { image_features: { fast_adc: true, packed_pair: true } } as never,
  });
  render(<CaptureControls />);
  const first = screen.getByLabelText('First analog input') as HTMLSelectElement;
  const second = screen.getByLabelText('Second analog input') as HTMLSelectElement;
  expect([first.value, second.value]).toEqual(['1', '2']);
  fireEvent.change(first, { target: { value: '3' } });
  expect(useApp.getState().captureSettings.analog_pair).toEqual([3, 2]);
  fireEvent.change(second, { target: { value: '3' } });
  expect(useApp.getState().captureSettings.analog_pair).toEqual([2, 3]);
  fireEvent.change(second, { target: { value: '4' } });
  expect(useApp.getState().captureSettings.analog_pair).toEqual([2, 4]);
});


it('picks the input of one-channel analog, single and Live, and persists it', () => {
  render(<CaptureControls />);
  expect(screen.queryByLabelText('Analog input')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /Analog — one channel/ }));
  const input = () => screen.getByLabelText('Analog input') as HTMLSelectElement;
  expect(input().value).toBe('1');
  expect([...input().options].map((option) => option.text))
    .toEqual(['a1 · AIN3', 'a2 · AIN1', 'a3 · AIN4', 'a4 · AIN6']);
  fireEvent.change(input(), { target: { value: '3' } });
  expect(useApp.getState().captureSettings.analog_channel).toBe(3);
  expect(JSON.parse(localStorage.getItem('msa_capture_settings')!).analog_channel).toBe(3);
  fireEvent.click(screen.getByRole('button', { name: 'Live' }));
  expect(useApp.getState().captureSettings).toMatchObject({
    mode: 'analog_continuous', analog_channel: 3 });
  expect(input().value).toBe('3');
});

it('keeps a persisted two-channel source visible on an image without the sweep', () => {
  useApp.setState({
    captureSettings: settings({ mode: 'analog_pair_continuous', analog_enabled: true,
      enabled_digital: [], auto_rearm: true, sample_rate: 496_040 }),
  });
  render(<CaptureControls />);
  expect(screen.getByRole('button', { name: /Analog — two channels/ })).toBeTruthy();
});

it('treats a mode it does not know as plain digital capture instead of crashing', () => {
  useApp.setState({ captureSettings: settings({ mode: 'from-another-tool' as never }) });
  render(<CaptureControls />);
  expect(screen.getByRole('button', { name: /^Digital capture|16 inputs/ }).className).toContain('active');
});

it('says why Capture is blocked: disconnected, read-only, or the first error finding', async () => {
  vi.useFakeTimers();
  useApp.setState({ status: status({ device_connected: false }) as never });
  const { rerender } = render(<CaptureControls />);
  expect(screen.getByRole('status').textContent).toBe('Connect a board to capture.');
  expect(screen.getByRole('button', { name: 'Capture' }).hasAttribute('disabled')).toBe(true);

  useApp.setState({ status: status() as never, controlMode: false });
  rerender(<CaptureControls />);
  expect(screen.getByRole('status').textContent)
    .toBe('Read-only mode is on. Turn on control mode in Settings to capture.');

  vi.mocked(api.validateSettings).mockResolvedValue({ valid: false, findings: [
    { level: 'warning', message: 'just a warning' }, { level: 'error', message: 'first bad' },
    { level: 'error', message: 'second bad' },
  ] } as never);
  useApp.setState({ controlMode: true });
  rerender(<CaptureControls />);
  await act(async () => { await vi.advanceTimersByTimeAsync(300); });
  expect(screen.getByRole('status').textContent).toBe('first bad');
});

it('shows no blocked-reason line when Capture is enabled', () => {
  render(<CaptureControls />);
  expect(screen.queryByRole('status')).toBeNull();
  expect(screen.getByRole('button', { name: 'Capture' }).hasAttribute('disabled')).toBe(false);
  expect(screen.getByText(/^Digital capture · .* MHz · .* · digital only$/)).toBeTruthy();
});

it('keeps the capture name inside More options and shows source rows as pressed', () => {
  render(<CaptureControls />);
  const details = screen.getByText('More options').closest('details')!;
  expect(details.hasAttribute('open')).toBe(false);
  expect(within(details).getByLabelText('Capture name')).toBeTruthy();
  const rows = screen.getAllByRole('button', { name: /D0-D15/ });
  expect(rows[0].getAttribute('aria-pressed')).toBe('true');
  expect(screen.getByRole('button', { name: /High-speed few channels/ }).getAttribute('aria-pressed'))
    .toBe('false');
  expect(screen.getByRole('button', { name: /High-speed few channels/ }).getAttribute('title'))
    .toContain('packed for faster');
});

it('shows the trigger label and calls onEditTrigger', () => {
  const onEdit = vi.fn();
  render(<CaptureControls onEditTrigger={onEdit} />);
  expect(screen.getByText('Immediately')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Edit trigger' }));
  expect(onEdit).toHaveBeenCalledOnce();
});

it('hides the Edit trigger button without a handler', () => {
  render(<CaptureControls />);
  expect(screen.queryByRole('button', { name: 'Edit trigger' })).toBeNull();
});

it('falls back to the raw trigger type when it has no label', () => {
  useApp.setState({ captureSettings: settings({
    trigger: { ...defaultCaptureSettings().trigger, type: 'future_trigger' as never },
  }) });
  render(<CaptureControls />);
  expect(screen.getByText('future_trigger')).toBeTruthy();
});

it('keeps decoders for the next capture: default on, remembered, sent to Capture and Run in background', async () => {
  const start = vi.spyOn(api, 'startCapture').mockResolvedValue({} as never);
  const submit = vi.spyOn(api, 'submitCaptureJob').mockResolvedValue({ id: 'j1', state: 'done' } as never);
  vi.spyOn(api, 'captureJob').mockResolvedValue({ id: 'j1', state: 'done' } as never);
  const dec = (id: string) => ({ id, decoder_id: 'uart', name: '', enabled: true, channels: {}, settings: {},
    status: 'done', event_count: 0, warning_count: 0 }) as never;
  const open = (decoders: unknown[]) => useApp.setState({ activeSession: session('open1', { decoders: decoders as never }) });

  // nothing to keep: no mention, nothing sent
  open([]);
  const { unmount } = render(<CaptureControls />);
  fireEvent.click(screen.getByText('More options'));
  const keep = screen.getByRole('checkbox', { name: 'Keep decoders for the next capture' }) as HTMLInputElement;
  expect(keep.checked).toBe(true);
  expect(screen.queryByText(/· keeps \d/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Capture' }));
  await waitFor(() => expect(start).toHaveBeenLastCalledWith(expect.anything(), '', { channelsFrom: 'open1' }));
  unmount();

  open([dec('a')]);
  const view = render(<CaptureControls />);
  expect(screen.getByText(/· keeps 1 decoder$/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Capture' }));
  await waitFor(() => expect(start).toHaveBeenLastCalledWith(expect.anything(), '',
    { decodersFrom: 'open1', channelsFrom: 'open1' }));
  fireEvent.click(screen.getByRole('button', { name: 'Run in background' }));
  await waitFor(() => expect(submit).toHaveBeenLastCalledWith(expect.anything(), 'Queued capture',
    { decodersFrom: 'open1', channelsFrom: 'open1' }));
  view.unmount();

  open([dec('a'), dec('b')]);
  const again = render(<CaptureControls />);
  expect(screen.getByText(/· keeps 2 decoders$/)).toBeTruthy();
  fireEvent.click(screen.getByText('More options'));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Keep decoders for the next capture' }));
  expect(localStorage.getItem('msa_keep_decoders')).toBe('off');
  expect(screen.queryByText(/· keeps \d/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Capture' }));
  await waitFor(() => expect(start).toHaveBeenLastCalledWith(expect.anything(), '', { channelsFrom: 'open1' }));
  again.unmount();

  // remembered across reloads; switching back on is remembered too
  render(<CaptureControls />);
  fireEvent.click(screen.getByText('More options'));
  const remembered = screen.getByRole('checkbox', { name: 'Keep decoders for the next capture' }) as HTMLInputElement;
  expect(remembered.checked).toBe(false);
  fireEvent.click(remembered);
  expect(localStorage.getItem('msa_keep_decoders')).toBe('on');
});

it('does not carry decoders into a Live capture', async () => {
  const start = vi.spyOn(api, 'startCapture').mockResolvedValue({} as never);
  useApp.setState({ captureSettings: settings({ mode: 'rolling', auto_rearm: true }),
    activeSession: session('open1', { decoders: [{ id: 'a', decoder_id: 'uart' }] as never }) });
  render(<CaptureControls />);
  expect(screen.queryByText(/· keeps \d/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Capture' }));
  // channel setup is carried into Live; decoders are not
  await waitFor(() => expect(start).toHaveBeenCalledWith(expect.anything(), '', { channelsFrom: 'open1' }));
});

it('keeps channel names and colours for the next capture: default on, remembered, every start path', async () => {
  const start = vi.spyOn(api, 'startCapture').mockResolvedValue({} as never);
  const submit = vi.spyOn(api, 'submitCaptureJob').mockResolvedValue({ id: 'j1', state: 'done' } as never);
  vi.spyOn(api, 'captureJob').mockResolvedValue({ id: 'j1', state: 'done' } as never);
  const renamed = [{ id: 'd3', name: 'RX', type: 'digital', enabled: true, color: '#4fc3f7' }] as never;

  // default setup: the box is on, nothing is announced, but the id is still sent
  useApp.setState({ activeSession: session('open1') });
  const first = render(<CaptureControls />);
  fireEvent.click(screen.getByText('More options'));
  const keep = screen.getByRole('checkbox', { name: 'Keep channel names and colours for the next capture' }) as HTMLInputElement;
  expect(keep.checked).toBe(true);
  expect(screen.queryByText(/keeps channel names/)).toBeNull();
  first.unmount();

  // a renamed line is announced and sent to Capture and Run in background
  useApp.setState({ activeSession: session('open1', { channels: renamed }) });
  const view = render(<CaptureControls />);
  expect(screen.getByText(/· keeps channel names$/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Capture' }));
  await waitFor(() => expect(start).toHaveBeenLastCalledWith(expect.anything(), '', { channelsFrom: 'open1' }));
  fireEvent.click(screen.getByRole('button', { name: 'Run in background' }));
  await waitFor(() => expect(submit).toHaveBeenLastCalledWith(expect.anything(), 'Queued capture', { channelsFrom: 'open1' }));

  // switching off is remembered and stops both the note and the request
  fireEvent.click(screen.getByText('More options'));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Keep channel names and colours for the next capture' }));
  expect(localStorage.getItem('msa_keep_channels')).toBe('off');
  expect(screen.queryByText(/keeps channel names/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Capture' }));
  await waitFor(() => expect(start).toHaveBeenLastCalledWith(expect.anything(), '', {}));
  view.unmount();

  render(<CaptureControls />);
  fireEvent.click(screen.getByText('More options'));
  const remembered = screen.getByRole('checkbox', { name: 'Keep channel names and colours for the next capture' }) as HTMLInputElement;
  expect(remembered.checked).toBe(false);
  fireEvent.click(remembered);
  expect(localStorage.getItem('msa_keep_channels')).toBe('on');
});

it('offers long analog single captures and shows the backend limit warning once', async () => {
  const message = 'Only about 5,191 of the 250,000 samples per input will be captured';
  vi.spyOn(api, 'validateSettings').mockResolvedValue({ findings: [{ level: 'warning', message }] } as never);
  useApp.setState({ captureSettings: settings({
    mode: 'analog_all', analog_enabled: true, enabled_digital: [], sample_rate: 24.85e3,
    num_samples: 250_000 }) });
  render(<CaptureControls />);
  const length = screen.getByLabelText('Capture length') as HTMLSelectElement;
  // four channels go as deep as the other analog sources
  expect(length.value).toBe('250000');
  expect(useApp.getState().captureSettings.num_samples).toBe(250_000);
  await waitFor(() => expect(screen.getAllByText(message)).toHaveLength(1));
  expect(screen.getByText(message).className).toBe('finding warning');
});
