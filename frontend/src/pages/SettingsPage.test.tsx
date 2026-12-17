// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api, clientId } from '../api/client';
import { useApp } from '../state/appStore';
import { SettingsPage } from './SettingsPage';


beforeEach(() => {
  localStorage.clear();
  useApp.setState(useApp.getInitialState(), true);
  document.documentElement.removeAttribute('data-theme');
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it('identifies another lock holder', async () => {
  useApp.setState({ status: { device_connected: true, control: {
    held: true, holder: 'other-client', holder_name: 'Alice', expires_at: null,
  } } as never });
  render(<SettingsPage />);
  expect(screen.getByText(/held by/).textContent).toBe('Lock: held by Alice');
});

it('updates appearance/defaults, lock ownership and decoder presets', async () => {
  localStorage.setItem('msa_decoder_presets', JSON.stringify([{ name: 'UART lab' }, { name: 'SPI lab' }]));
  const setViewerSettings = vi.fn(); const setCaptureSettings = vi.fn();
  const setControlMode = vi.fn(); const refreshStatus = vi.fn(); const toast = vi.fn();
  useApp.setState({ setViewerSettings, setCaptureSettings, setControlMode, refreshStatus, toast,
    controlMode: true, status: { device_connected: false, control: {
      held: true, holder: clientId(), holder_name: 'me', expires_at: null,
    } } as never });
  vi.spyOn(api, 'acquireControl')
    .mockResolvedValueOnce({ acquired: true } as never)
    .mockResolvedValueOnce({ acquired: false } as never)
    .mockResolvedValue({ acquired: true } as never);
  vi.spyOn(api, 'releaseControl').mockResolvedValue({ released: true } as never);
  render(<SettingsPage />);
  expect(screen.getByText(/held by/).textContent).toContain('(you)');
  expect(screen.getByText(/no device is connected/i)).toBeTruthy();

  const numbers = screen.getAllByRole('spinbutton');
  fireEvent.change(numbers[0], { target: { value: '25000000' } });
  fireEvent.change(numbers[1], { target: { value: '4096' } });
  expect(setViewerSettings).toHaveBeenCalledWith({ defaultSampleRate: 25_000_000 });
  expect(setViewerSettings).toHaveBeenCalledWith({ defaultNumSamples: 4096 });
  fireEvent.click(screen.getByRole('button', { name: 'Apply now' }));
  expect(setCaptureSettings).toHaveBeenCalledWith(expect.objectContaining({ sample_rate: expect.any(Number), num_samples: expect.any(Number) }));
  expect(toast).toHaveBeenCalledWith('success', 'Applied defaults to capture settings');
  fireEvent.click(screen.getByRole('checkbox', { name: 'Control mode' }));
  expect(setControlMode).toHaveBeenCalledWith(false);

  fireEvent.click(screen.getByRole('button', { name: 'Acquire control' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('success', 'Control acquired'));
  fireEvent.click(screen.getByRole('button', { name: 'Acquire control' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('warning', 'Another client holds control'));
  // You already hold the lock, so there is nothing to force.
  expect((screen.getByRole('button', { name: 'Force take' }) as HTMLButtonElement).disabled).toBe(true);
  act(() => useApp.setState({ controlMode: true, status: { device_connected: false, control: {
    held: true, holder: 'other', holder_name: 'Alice', expires_at: null } } as never }));
  fireEvent.click(screen.getByRole('button', { name: 'Force take' }));
  await waitFor(() => expect(api.acquireControl).toHaveBeenCalledWith('me', true));
  expect(toast).toHaveBeenCalledWith('success', 'Control taken. Connect a device on the Hardware page.');
  fireEvent.click(screen.getByRole('button', { name: 'Release' }));
  await waitFor(() => expect(api.releaseControl).toHaveBeenCalledOnce());
  expect(refreshStatus).toHaveBeenCalledTimes(4);

  expect(screen.getByText('UART lab')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Delete preset UART lab' }));
  expect(screen.queryByText('UART lab')).toBeNull();
  expect(JSON.parse(localStorage.getItem('msa_decoder_presets')!)).toEqual([{ name: 'SPI lab' }]);
});

it('shows every theme, marks the active one and switches themes', () => {
  render(<SettingsPage />);
  const group = screen.getByRole('radiogroup', { name: 'Theme' });
  const tiles = within(group).getAllByRole('radio');
  expect(tiles.map((t) => t.querySelector('.theme-name')!.textContent).slice(0, 2))
    .toEqual(['Original dark', 'Original light']);
  expect(tiles.length).toBeGreaterThanOrEqual(8);
  expect(within(group).getByRole('radio', { name: /Original dark/ }).getAttribute('aria-checked')).toBe('true');
  fireEvent.click(within(group).getByRole('radio', { name: /Amber terminal/ }));
  expect(useApp.getState().viewerSettings.theme).toBe('amber');
  expect(document.documentElement.dataset.theme).toBe('amber');
  expect(JSON.parse(localStorage.getItem('msa_viewer_settings')!).theme).toBe('amber');
});

it('moves the theme choice with the arrow keys, wrapping, with a single tab stop', () => {
  render(<SettingsPage />);
  const radios = () => within(screen.getByRole('radiogroup', { name: 'Theme' })).getAllByRole('radio');
  expect(radios().filter((r) => r.tabIndex === 0)).toHaveLength(1);
  fireEvent.keyDown(radios()[0], { key: 'ArrowLeft' });
  expect(useApp.getState().viewerSettings.theme).toBe('contrast');
  expect(document.activeElement).toBe(radios()[radios().length - 1]);
  fireEvent.keyDown(radios()[radios().length - 1], { key: 'ArrowRight' });
  expect(useApp.getState().viewerSettings.theme).toBe('dark');
  fireEvent.keyDown(radios()[0], { key: 'ArrowDown' });
  expect(useApp.getState().viewerSettings.theme).toBe('light');
  fireEvent.keyDown(radios()[1], { key: 'ArrowUp' });
  expect(useApp.getState().viewerSettings.theme).toBe('dark');
  fireEvent.keyDown(radios()[0], { key: 'a' });
  expect(useApp.getState().viewerSettings.theme).toBe('dark');
});

it('reports a failed lock change and refuses to apply zero defaults', async () => {
  const toast = vi.fn(); const setCaptureSettings = vi.fn();
  useApp.setState({ toast, setCaptureSettings });
  vi.spyOn(api, 'releaseControl').mockRejectedValue(new Error('not paired'));
  render(<SettingsPage />);
  fireEvent.click(screen.getByRole('button', { name: 'Release' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'not paired'));
  fireEvent.change(screen.getAllByRole('spinbutton')[1], { target: { value: '' } });
  fireEvent.click(screen.getByRole('button', { name: 'Apply now' }));
  expect(toast).toHaveBeenCalledWith('error', 'Sample rate and samples must be above zero');
  expect(setCaptureSettings).not.toHaveBeenCalled();
});

it('can follow the system scheme and says what it is showing', () => {
  vi.stubGlobal('matchMedia', () => ({ matches: false }));
  render(<SettingsPage />);
  fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Theme' })).getByRole('radio', { name: /Amber/ }));
  fireEvent.click(screen.getByRole('checkbox', { name: /Match the system/ }));
  expect(useApp.getState().viewerSettings.followSystem).toBe(true);
  expect(document.documentElement.dataset.theme).toBe('light');
  expect(screen.getByText(/Showing Original light to match the system/)).toBeTruthy();
  vi.unstubAllGlobals();
});

it('changes behaviour settings and resets them to defaults', () => {
  render(<SettingsPage />);
  fireEvent.click(screen.getByRole('checkbox', { name: /Reduce motion/ }));
  expect(document.documentElement.dataset.motion).toBe('reduced');
  fireEvent.change(screen.getByRole('combobox', { name: 'Open on' }), { target: { value: 'device' } });
  fireEvent.change(screen.getByRole('combobox', { name: 'Notification time' }), { target: { value: '0' } });
  expect(useApp.getState().viewerSettings).toMatchObject({
    reduceMotion: true, startPage: 'device', toastSeconds: 0 });
  fireEvent.click(screen.getByRole('button', { name: 'Reset viewer settings' }));
  expect(useApp.getState().viewerSettings).toMatchObject({
    theme: 'dark', reduceMotion: false, startPage: 'capture', toastSeconds: 4 });
  expect(document.documentElement.dataset.motion).toBe('full');
});
