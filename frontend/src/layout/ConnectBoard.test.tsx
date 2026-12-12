// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ConnectBoard } from './ConnectBoard';
import { api, ApiError } from '../api/client';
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
