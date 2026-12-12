// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ConnectBoard, ControlHere, useHeldElsewhere } from './ConnectBoard';
import { api, ApiError, clientId } from '../api/client';
import { useApp } from '../state/appStore';

beforeEach(() => useApp.setState(useApp.getInitialState(), true));
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it('connects the real board in one press and refreshes the app', async () => {
  const connect = vi.spyOn(api, 'connect').mockResolvedValue({} as never);
  const refreshStatus = vi.fn();
  const refreshCapabilities = vi.fn();
  useApp.setState({ refreshStatus, refreshCapabilities });
  render(<ConnectBoard />);

  expect(screen.queryByRole('button', { name: 'Try without a board' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Connect MAX1000' }));
  expect((screen.getByRole('button', { name: 'Connecting…' }) as HTMLButtonElement).disabled).toBe(true);
  await waitFor(() => expect(refreshCapabilities).toHaveBeenCalled());
  expect(connect).toHaveBeenCalledWith('hardware');
  expect(refreshStatus).toHaveBeenCalled();
});

it('says why a connect failed and lets the user try again', async () => {
  vi.spyOn(api, 'connect').mockRejectedValue(new Error('no FTDI device'));
  const toast = vi.fn();
  useApp.setState({ toast });
  render(<ConnectBoard label="Connect" />);

  fireEvent.click(screen.getByRole('button', { name: 'Connect' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'Could not connect: no FTDI device'));
  expect((screen.getByRole('button', { name: 'Connect' }) as HTMLButtonElement).disabled).toBe(false);
});

it('turns a driver failure into one plain sentence and keeps the detail in the console', async () => {
  vi.spyOn(api, 'connect').mockRejectedValue(new ApiError(502, 'FTDI channel B could not be opened'));
  const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
  const toast = vi.fn();
  useApp.setState({ toast });
  render(<ConnectBoard />);

  fireEvent.click(screen.getByRole('button', { name: 'Connect MAX1000' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error',
    'No MAX1000 found. Plug in its USB cable and close other programs using it.'));
  expect(warn).toHaveBeenCalledWith('FTDI channel B could not be opened');
});

it('uses the mock device only when the user asks for it', async () => {
  const connect = vi.spyOn(api, 'connect').mockResolvedValue({} as never);
  useApp.setState({ refreshStatus: vi.fn(), refreshCapabilities: vi.fn() });
  render(<ConnectBoard demo />);

  fireEvent.click(screen.getByRole('button', { name: 'Try without a board' }));
  await waitFor(() => expect(connect).toHaveBeenCalledWith('mock'));
});

it('takes control from another screen in one press', async () => {
  const acquire = vi.spyOn(api, 'acquireControl').mockResolvedValue({ acquired: true });
  const refreshStatus = vi.fn();
  useApp.setState({ refreshStatus });
  render(<ControlHere />);

  fireEvent.click(screen.getByRole('button', { name: 'Control from here' }));
  await waitFor(() => expect(refreshStatus).toHaveBeenCalled());
  expect(acquire).toHaveBeenCalledWith('me', true);
});

it('reports a refused or failed handoff', async () => {
  const toast = vi.fn();
  useApp.setState({ toast, refreshStatus: vi.fn() });
  const acquire = vi.spyOn(api, 'acquireControl').mockResolvedValueOnce({ acquired: false });
  render(<ControlHere />);
  fireEvent.click(screen.getByRole('button', { name: 'Control from here' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('warning', 'Another client is using the device'));

  acquire.mockRejectedValueOnce(new Error('backend down'));
  await waitFor(() => expect((screen.getByRole('button') as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByRole('button', { name: 'Control from here' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'backend down'));
});

it('knows when another screen holds control', () => {
  function Holder() { return <p>{useHeldElsewhere() ?? 'mine'}</p>; }
  useApp.setState({ status: { control: { held: true, holder: 'other', holder_name: 'Phone' } } as never });
  const { rerender } = render(<Holder />);
  expect(screen.getByText('Phone')).toBeTruthy();

  useApp.setState({ status: { control: { held: true, holder: clientId(), holder_name: 'Me' } } as never });
  rerender(<Holder />);
  expect(screen.getByText('mine')).toBeTruthy();
});

it('turns a lock refusal into plain words and tells the app to refresh', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json(
    { detail: "Hardware is controlled by another client ('web_ab'). Acquire control first" },
    { status: 409 })));
  const lost = vi.fn();
  window.addEventListener('msa:control-lost', lost);

  await expect(api.connect('hardware')).rejects.toThrow('Another device is in control.');
  expect(lost).toHaveBeenCalled();
  window.removeEventListener('msa:control-lost', lost);
  vi.unstubAllGlobals();
});
