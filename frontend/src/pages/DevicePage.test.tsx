// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { DevicePage } from './DevicePage';
import { useApp } from '../state/appStore';
import { clientId } from '../api/client';

const devices = [
  { id: 'hardware', name: 'MAX1000', driver: 'ftdi', connection: 'USB', available: true, mock: false, detail: 'attached' },
  { id: 'offline', name: 'Offline', driver: 'none', connection: 'none', available: false, mock: false, detail: '' },
  { id: 'mock', name: 'Synthetic', driver: 'mock', connection: 'memory', available: true, mock: true, detail: 'preview' },
];
const meta = { driver: 'ftdi', device_name: 'MAX1000', connection: 'USB', port: 'B',
  firmware_version: '3', protocol_version: 'unknown', sys_clk_hz: 100_000, sample_clk_hz: 200_000_000, mock: false, extra: {} };
const status = { app_version: '3', uptime_s: 12.9, device_connected: true, device_kind: 'hardware', device: meta,
  capture_state: 'idle', capture_progress: {}, last_session_id: null, last_error: null,
  control: { held: true, holder: 'c', holder_name: 'Browser', acquired_at: 0 }, ws_clients: 2, session_count: 0 };
const caps = { digital_channels: 16, analog_channels: 8, max_sample_rate: 200_000_000,
  min_sample_rate: 10_000, max_samples: 4_194_304, bram_samples: 4096,
  generator_protocols: ['uart', 'spi'], notes: ['exact board metadata'], analog_rate_note: '',
  triggers: [
    { type: 'edge', execution: 'hardware', description: 'FPGA' },
    { type: 'uart', execution: 'post_capture', description: 'software' },
    { type: 'missing', execution: 'unavailable', description: 'none' },
  ], analog_pin_map: [
    { board_label: 'AIN0', adc_channel: 0, current_rtl_stream: true, header: 'P1', fpga_pin: 'A1' },
    { board_label: 'AIN1', available: true }, { board_label: 'AIN2', available: false },
  ], digital_pin_map: [{ pin_index: 0, board_label: 'D0' }],
};

beforeEach(() => { localStorage.clear(); useApp.setState(useApp.getInitialState(), true); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('scans and presents available, offline and mock devices in read-only mode', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({ devices })));
  useApp.setState({ controlMode: false });
  render(<DevicePage />);
  expect(await screen.findByText('MAX1000')).toBeTruthy();
  expect(screen.getByText('Synthetic (mock)')).toBeTruthy();
  expect(screen.getByText('offline')).toBeTruthy();
  expect(screen.getAllByRole('button', { name: 'Connect' }).every((button) => button.hasAttribute('disabled'))).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: 'Rescan' }));
});

it('shows FPGA image generation and flags, warning only when read compensation is active', () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({ devices })));
  const imageFeatures = {
    has_true_read_data: false, has_drop_counter: false, rle_flush_fixed: false,
    continuous_no_host_loss: false, narrow_no_loss: false,
    gen_capture_unlimited: false,
  };
  useApp.setState({
    status: status as never,
    capabilities: {
      ...caps, image_generation: 0, read_compensation_active: true,
      image_features: imageFeatures,
    } as never,
  });
  const { rerender } = render(<DevicePage />);
  expect(screen.getByText('generation 0')).toBeTruthy();
  expect(screen.getByRole('alert').textContent).toMatch(/needs host-side SDRAM read compensation/);
  expect(screen.getByText('True read data').className).toContain('badge-na');
  expect(screen.getByText('Unlimited gen capture').className).toContain('badge-na');

  // A generation-0 build that already has the fix: the host applies no
  // compensation, so the warning must be gone while the identity stays visible.
  useApp.setState({
    capabilities: {
      ...caps, image_generation: 0, read_compensation_active: false,
      image_features: imageFeatures,
    } as never,
  });
  rerender(<DevicePage />);
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByText('generation 0')).toBeTruthy();

  useApp.setState({
    capabilities: {
      ...caps, image_generation: 4, read_compensation_active: false,
      image_features: {
        has_true_read_data: true, has_drop_counter: true, rle_flush_fixed: true,
        continuous_no_host_loss: true, narrow_no_loss: true,
        gen_capture_unlimited: true,
      },
    } as never,
  });
  rerender(<DevicePage />);
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByText('generation 4')).toBeTruthy();
  expect(screen.getByText('True read data').className).toContain('badge-hw');
  expect(screen.getByText('Unlimited gen capture').className).toContain('badge-hw');
});

it('renders exact connected-board metadata, capability maps and successful diagnostics', async () => {
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url === '/api/devices') return Response.json({ devices });
    if (url === '/api/device/debug') return Response.json({ raw_status: { ok: true } });
    if (url === '/api/device/self-test') return Response.json({ passed: true, message: 'healthy', checks: [
      { passed: true, name: 'SPI', detail: 'ok' }, { passed: false, name: 'ADC', detail: 'fixture absent' },
    ] });
    return Response.json({});
  });
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ status: status as never, capabilities: caps as never });
  render(<DevicePage />);
  expect(await screen.findByText('200.0 MHz sample clock')).toBeTruthy();
  expect(screen.getByText('100 kHz system clock')).toBeTruthy();
  expect(screen.getByText('protocol unknown')).toBeTruthy();
  expect(screen.getByText('4,194,304 samples')).toBeTruthy();
  expect(screen.getByText('Analog capture available')).toBeTruthy();
  expect(screen.getByText('captured')).toBeTruthy();
  expect(screen.getByText('board pin')).toBeTruthy();
  expect(screen.getByText('not input')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Raw debug inspector' }));
  expect(await screen.findByText(/raw_status/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Run self-test' }));
  expect(await screen.findByText('PASS')).toBeTruthy();
  expect(screen.getByText(/FAIL ADC: fixture absent/)).toBeTruthy();
});

it('connects and disconnects devices, refreshing public state around the transition', async () => {
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url === '/api/devices') return Response.json({ devices });
    if (url === '/api/status') return Response.json(status);
    if (url === '/api/device/capabilities') return Response.json(caps);
    return Response.json({ connected: true });
  });
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ status: { ...status, device_connected: false, device: null } as never });
  render(<DevicePage />);
  fireEvent.click((await screen.findAllByRole('button', { name: 'Connect' }))[0]);
  await waitFor(() => expect(useApp.getState().toasts.some((toast) => toast.message === 'Device connected')).toBe(true));
  useApp.setState({ status: status as never });
  fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }));
  await waitFor(() => expect(fetcher.mock.calls.some(([url]) => String(url) === '/api/disconnect')).toBe(true));
});

it('reports connect, debug and self-test failures and tolerates scan/disconnect failures', async () => {
  let scans = 0;
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    if (String(input) === '/api/devices' && ++scans === 1) return Response.json({ devices });
    throw new Error('transport lost');
  });
  vi.stubGlobal('fetch', fetcher);
  const { rerender } = render(<DevicePage />);
  await screen.findByText('MAX1000');
  fireEvent.click(screen.getByRole('button', { name: 'Rescan' }));
  useApp.setState({ status: status as never }); rerender(<DevicePage />);
  fireEvent.click(screen.getByRole('button', { name: 'Raw debug inspector' }));
  fireEvent.click(screen.getByRole('button', { name: 'Run self-test' }));
  fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }));
  await waitFor(() => expect(useApp.getState().toasts.filter((toast) => toast.message === 'transport lost').length).toBe(1));
  useApp.setState({ status: { ...status, device_connected: false, device: null } as never });
  rerender(<DevicePage />);
  fireEvent.click((await screen.findAllByRole('button', { name: 'Connect' }))[0]);
  await waitFor(() => expect(useApp.getState().toasts.some((toast) => toast.level === 'error')).toBe(true));
});

it('renders mock/known-protocol/free-control metadata and a failed self-test', async () => {
  const mockStatus = { ...status, device: { ...meta, mock: true, protocol_version: '3' },
    control: { ...status.control, held: false } };
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    if (String(input) === '/api/devices') return Response.json({ devices });
    if (String(input) === '/api/device/self-test') return Response.json({ passed: false, message: 'loopback absent', checks: [] });
    return Response.json({});
  });
  vi.stubGlobal('fetch', fetcher);
  useApp.setState({ status: mockStatus as never, capabilities: { ...caps, generator_protocols: [] } as never });
  render(<DevicePage />);
  expect(await screen.findByText('MAX1000 (mock)')).toBeTruthy();
  expect(screen.getByText('protocol v3')).toBeTruthy();
  expect(screen.getAllByText('none')).toHaveLength(2);
  expect(screen.getByText('Free')).toBeTruthy();
  expect(screen.getByText(/Only the mock device is connected/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Run self-test' }));
  expect(await screen.findByText('FAIL')).toBeTruthy();
  expect(screen.getByText(/loopback absent/)).toBeTruthy();
});

const sectionOf = (id: string) => document.querySelector(`details[data-section="${id}"]`) as HTMLDetailsElement;
const pinCaps = { ...caps, digital_pin_map: [
  { pin_index: 3, board_label: 'D3', header: 'J1 / 12', fpga_pin: 'PIN_H4' },
  { pin_index: 13, board_label: 'D13', header: 'J2 / 8', fpga_pin: 'PIN_H13' },
  { pin_index: 15, board_label: 'PIO_01' },
], capture_channel_pins: [3, 13], pin_map_fixed: true };

function renderConnected(extra: Record<string, unknown> = {}, statusPatch: Record<string, unknown> = {}) {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({ devices })));
  useApp.setState({ status: { ...status, ...statusPatch } as never, capabilities: { ...pinCaps, ...extra } as never });
  return render(<DevicePage />);
}

it('opens with an at-a-glance summary in plain words, ahead of the reference sections', () => {
  renderConnected({ image_generation: 11 }, { uptime_s: 3725 });
  const glance = document.querySelector('.at-a-glance')!;
  const fact = (label: string) => screen.getByText(label, { selector: '.fact span' }).nextElementSibling!.textContent;
  expect(glance.textContent).toContain('At a glance');
  expect(fact('Board')).toBe('MAX1000');
  expect(fact('Firmware')).toBe('3');
  expect(fact('FPGA image')).toBe('generation 11');
  expect(fact('Control')).toBe('Held by Browser');
  expect(fact('Open windows')).toBe('2');
  expect(fact('Live connections')).toBe('2 of 64');
  expect(fact('Backend uptime')).toBe('1 h 2 min');
  expect(fact('Digital inputs')).toBe('16');
  expect(fact('Analog inputs')).toBe('8');
  expect(fact('Max sample rate')).toBe('200.0 MHz');
  expect(fact('Capture depth')).toBe('4,194,304 samples');
  expect(screen.queryByText(/Only the mock device/)).toBeNull();
  // The device cards stay first and the glance comes straight after them.
  expect(document.querySelector('.device-grid')!.nextElementSibling).toBe(glance);
});

it('says who holds control and formats short uptimes', () => {
  const { rerender } = renderConnected({}, { control: { ...status.control, holder: clientId() }, uptime_s: 125 });
  const fact = (label: string) => screen.getByText(label, { selector: '.fact span' }).nextElementSibling!.textContent;
  expect(fact('Control')).toBe('You have control');
  expect(fact('Backend uptime')).toBe('2 min 5 s');
  useApp.setState({ status: { ...status, control: undefined, uptime_s: 12.9 } as never });
  rerender(<DevicePage />);
  expect(fact('Control')).toBe('Free');
  expect(fact('Backend uptime')).toBe('12 s');
  useApp.setState({ capabilities: null });
  rerender(<DevicePage />);
  expect(screen.queryByText('Digital inputs')).toBeNull();
  expect(fact('Board')).toBe('MAX1000');
});

it('keeps the long reference material in closed sections with counts in the summaries', () => {
  renderConnected({ image_features: { has_true_read_data: true } });
  const titles = Array.from(document.querySelectorAll('details.hw-section > summary')).map((el) => el.textContent);
  expect(titles).toEqual(['Capabilities (9)', 'Trigger types (3)', 'More specs', 'Board notes (1)',
    'Analog inputs (3)', 'Digital pin map (3 pins)']);
  expect(Array.from(document.querySelectorAll('details.hw-section')).every((d) => !(d as HTMLDetailsElement).open)).toBe(true);
  // Nothing was removed: the content is still on the page for the MCP agent and tests.
  expect(screen.getByText('True read data').className).toContain('badge-hw');
  expect(screen.getByText('exact board metadata')).toBeTruthy();
  expect(screen.getByText('BRAM fast depth')).toBeTruthy();
});

it('leaves out capabilities and notes the board does not report', () => {
  renderConnected({ notes: [] });
  const titles = Array.from(document.querySelectorAll('details.hw-section > summary')).map((el) => el.textContent);
  expect(titles).not.toContain('Capabilities (9)');
  expect(titles.some((t) => t!.startsWith('Board notes'))).toBe(false);
});

it('hides the pin finder and the sections whose count is zero', () => {
  renderConnected({ triggers: [], analog_pin_map: [], digital_pin_map: [] });
  const titles = Array.from(document.querySelectorAll('details.hw-section > summary')).map((el) => el.textContent);
  expect(titles).toEqual(['More specs', 'Board notes (1)']);
  expect(screen.queryByLabelText('Find a pin')).toBeNull();
});

it('remembers which sections are open, per section', () => {
  const view = renderConnected();
  const triggers = sectionOf('triggers');
  expect(triggers.open).toBe(false);
  triggers.open = true; fireEvent(triggers, new Event('toggle'));
  expect(JSON.parse(localStorage.getItem('max1000.hardware.sections')!)).toEqual({ triggers: true });
  const analog = sectionOf('analog');
  analog.open = true; fireEvent(analog, new Event('toggle'));
  triggers.open = false; fireEvent(triggers, new Event('toggle'));
  expect(JSON.parse(localStorage.getItem('max1000.hardware.sections')!)).toEqual({ triggers: false, analog: true });
  view.unmount();
  render(<DevicePage />);
  expect(sectionOf('triggers').open).toBe(false);
  expect(sectionOf('analog').open).toBe(true);
  expect(sectionOf('pins').open).toBe(false);
});

it('survives unreadable or unwritable section storage', () => {
  localStorage.setItem('max1000.hardware.sections', '{not json');
  const view = renderConnected();
  expect(sectionOf('analog').open).toBe(false);
  view.unmount();
  localStorage.setItem('max1000.hardware.sections', 'null');
  const second = renderConnected();
  expect(sectionOf('analog').open).toBe(false);
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('full'); });
  const analog = sectionOf('analog');
  analog.open = true; fireEvent(analog, new Event('toggle'));
  expect(sectionOf('analog').open).toBe(true);
  second.unmount();
  vi.restoreAllMocks();
});

it('finds a pin by number, board input, header or FPGA pin and opens the pin map while filtering', () => {
  renderConnected();
  const find = screen.getByLabelText('Find a pin') as HTMLInputElement;
  const rows = () => Array.from(document.querySelectorAll('details[data-section="pins"] tbody tr')).map((r) => r.textContent);
  expect(rows()).toHaveLength(3);
  fireEvent.change(find, { target: { value: 'd3' } });
  expect(sectionOf('pins').open).toBe(true);
  expect(sectionOf('pins').querySelector('summary')!.textContent).toBe('Digital pin map (1 of 3 pins)');
  expect(rows()).toEqual(['CH0D3J1 / 12PIN_H4captured; generator can drive']);
  fireEvent.change(find, { target: { value: ' j2 / 8 ' } });
  expect(rows()).toEqual(['CH1D13J2 / 8PIN_H13captured; generator can drive']);
  fireEvent.change(find, { target: { value: 'pin_h4' } });
  expect(rows()).toEqual(['CH0D3J1 / 12PIN_H4captured; generator can drive']);
  fireEvent.change(find, { target: { value: '15' } });
  expect(rows()).toEqual(['—PIO_01——generator can drive; not captured directly']);
  fireEvent.change(find, { target: { value: 'zzz' } });
  expect(rows()).toEqual(['No pin matches "zzz".']);
  // Closing it while a filter is typed is not remembered; clearing the filter closes it again.
  const pins = sectionOf('pins');
  pins.open = false; fireEvent(pins, new Event('toggle'));
  expect(localStorage.getItem('max1000.hardware.sections')).toBeNull();
  fireEvent.change(find, { target: { value: '' } });
  expect(sectionOf('pins').open).toBe(false);
});

it('says whether the channel mapping is fixed, changeable or unknown', () => {
  const note = () => sectionOf('pins').querySelector('.hint')!.textContent;
  const view = renderConnected();
  expect(note()).toContain('fixed in this FPGA image');
  view.unmount();
  const changeable = renderConnected({ pin_map_fixed: false });
  expect(note()).toContain('can change it at run time');
  changeable.unmount();
  renderConnected({ capture_channel_pins: undefined });
  expect(note()).toBe('The channel mapping is not reported.');
});
