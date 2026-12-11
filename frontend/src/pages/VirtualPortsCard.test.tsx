// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import { useApp } from '../state/appStore';
import { VirtualPortsCard } from './VirtualPortsCard';

const unavailable = { running: false, transport: null, app_port: null, tcp_endpoint: null,
  driver: { available: false, setup_path: null, error: null } };
const available = { running: false, transport: null, app_port: null, tcp_endpoint: null,
  driver: { available: true, setup_path: 'setupc.exe', error: 'elevation required' } };

beforeEach(() => {
  localStorage.clear();
  useApp.setState(useApp.getInitialState(), true);
  vi.spyOn(api, 'virtualSerialStatus').mockResolvedValue(unavailable as never);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it('runs, refreshes and stops the driver-free TCP bridge, including errors', async () => {
  const running = { ...unavailable, running: true, transport: 'tcp', tcp_endpoint: '127.0.0.1:9000' };
  vi.spyOn(api, 'startVirtualBridge').mockResolvedValue(running as never);
  vi.spyOn(api, 'stopVirtualBridge').mockResolvedValue(unavailable as never);
  const toast = vi.fn(); useApp.setState({ toast });
  const { rerender } = render(<VirtualPortsCard />);
  expect(screen.getByText(/Checking virtual-port support/)).toBeTruthy();
  await screen.findByText(/No com0com driver/);
  fireEvent.click(screen.getByRole('button', { name: 'Start SWD bridge' }));
  await screen.findByText(/Endpoint:/);
  expect(api.startVirtualBridge).toHaveBeenCalledWith({ transport: 'tcp', app_port: '' });
  expect(toast).toHaveBeenCalledWith('success', 'Bridge listening at 127.0.0.1:9000');
  fireEvent.click(screen.getByRole('button', { name: 'Stop bridge' }));
  await waitFor(() => expect(api.stopVirtualBridge).toHaveBeenCalledOnce());
  expect(toast).toHaveBeenCalledWith('success', 'SWD bridge stopped');
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
  await waitFor(() => expect(api.virtualSerialStatus).toHaveBeenCalledTimes(2));

  vi.mocked(api.startVirtualBridge).mockRejectedValueOnce(new Error('start failed'));
  fireEvent.click(screen.getByRole('button', { name: 'Start SWD bridge' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'start failed'));
  useApp.setState({ status: useApp.getState().status }); rerender(<VirtualPortsCard />);
});

it('creates and uses a virtual COM pair and handles pair/bridge failures', async () => {
  vi.mocked(api.virtualSerialStatus).mockResolvedValue(available as never);
  vi.spyOn(api, 'createVirtualComPair')
    .mockResolvedValueOnce({ port_a: 'COM30', port_b: 'COM31' } as never)
    .mockRejectedValueOnce(new Error('pair failed'));
  vi.spyOn(api, 'startVirtualBridge')
    .mockResolvedValueOnce({ ...available, running: true, transport: 'com', app_port: 'COM30' } as never)
    .mockRejectedValueOnce(new Error('bridge failed'));
  vi.spyOn(api, 'stopVirtualBridge').mockRejectedValueOnce(new Error('stop failed'));
  const toast = vi.fn(); useApp.setState({ toast });
  render(<VirtualPortsCard />);
  await screen.findByText(/elevation to enumerate/);
  expect(screen.getByText(/setupc.exe/)).toBeTruthy();
  const combobox = screen.getByRole('combobox', { name: 'Bridge transport' });
  fireEvent.change(combobox, { target: { value: 'com' } });
  const endpoints = screen.getAllByPlaceholderText('COM20');
  fireEvent.change(endpoints[0], { target: { value: 'COM30' } });
  fireEvent.change(screen.getByPlaceholderText('COM21'), { target: { value: 'COM31' } });
  fireEvent.click(screen.getByRole('button', { name: 'Make COM pair' }));
  await waitFor(() => expect(api.createVirtualComPair).toHaveBeenCalledWith('COM30', 'COM31'));
  expect(toast).toHaveBeenCalledWith('success', 'Created COM30 ↔ COM31');
  fireEvent.change(screen.getByRole('textbox', { name: 'App-side COM endpoint' }), { target: { value: 'COM32' } });
  fireEvent.click(screen.getByRole('button', { name: 'Start SWD bridge' }));
  await waitFor(() => expect(api.startVirtualBridge).toHaveBeenCalledWith({ transport: 'com', app_port: 'COM32' }));
  expect(toast).toHaveBeenCalledWith('success', 'Bridge opened COM30');

  fireEvent.click(screen.getByRole('button', { name: 'Stop bridge' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'stop failed'));
  fireEvent.click(screen.getByRole('button', { name: 'Make COM pair' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'pair failed'));
  fireEvent.click(screen.getByRole('button', { name: 'Stop bridge' }));
  await waitFor(() => expect(api.stopVirtualBridge).toHaveBeenCalledTimes(2));
});

it('survives a virtual-status failure', async () => {
  vi.mocked(api.virtualSerialStatus).mockRejectedValueOnce(new Error('offline'));
  render(<VirtualPortsCard />);
  await waitFor(() => expect(api.virtualSerialStatus).toHaveBeenCalledOnce());
  fireEvent.change(screen.getByRole('combobox', { name: 'Bridge transport' }), { target: { value: 'tcp' } });
});
