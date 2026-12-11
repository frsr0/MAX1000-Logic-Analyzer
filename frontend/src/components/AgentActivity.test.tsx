// @vitest-environment jsdom
// An MCP agent's actions on screen: the banner, its RS-485 scope and the live RO trace.
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { AgentActivity, Rs485Result, Rs485Trace as Trace } from '../api/types';
import { AgentBanner } from '../layout/AgentBanner';
import { useApp } from '../state/appStore';
import { MilRs485Card } from './MilRs485Card';
import { Rs485Trace, roPath } from './Rs485Trace';

const activity = (extra: Partial<AgentActivity> = {}): AgentActivity => (
  { id: 1, tool: 'rs485_send', label: 'Sending on RS-485', page: 'mil', app: 'rs485', state: 'running', ...extra });
const trace: Trace = {
  source: 'bridge', baud: 9600, data_bits: 8, version: 1, length_ms: 10, level: 1,
  edges: [[2, 0], [4, 1]],
  bytes: [{ start_ms: 2, end_ms: 6, byte: 0x41, error: false, sent: true },
    { start_ms: 6, end_ms: 8, byte: 0x42, error: true, sent: false },
    { start_ms: 8, end_ms: 8.01, byte: 0x43, error: false, sent: false }],
};
const scope: Rs485Result = {
  mock: false, session_id: null, capture_id: 'agent1', action: 'exchange', sample_rate: 100_000, baud: 9600,
  polarity: 'A>B is 1', a_v: Array.from({ length: 400 }, () => 3), b_v: Array.from({ length: 400 }, () => 2),
  ro: null, bytes: [{ start_s: 0.001, end_s: 0.002, byte: 0x4d, error: false }], ro_bytes: null, frames: null,
  sent_hex: '4d', passed: true, warnings: [], reply: [], reply_after_ms: null,
};

beforeEach(() => {
  window.localStorage.clear();
  useApp.setState({ controlMode: true, agent: null, agentCapture: null, toasts: [] });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

it('says what the agent is doing, and fades once it is done', () => {
  vi.useFakeTimers();
  render(<AgentBanner />);
  expect(screen.queryByRole('status')).toBeNull();
  act(() => useApp.getState().setAgent(activity()));
  expect(screen.getByRole('status').textContent).toContain('Sending on RS-485…');
  act(() => { vi.advanceTimersByTime(60_000); });
  expect(screen.getByRole('status')).toBeTruthy();
  act(() => useApp.getState().setAgent(activity({ state: 'done' })));
  expect(screen.getByRole('status').textContent).toContain('done');
  act(() => { vi.advanceTimersByTime(6000); });
  expect(screen.queryByRole('status')).toBeNull();
  act(() => useApp.getState().setAgent(activity({ state: 'error', error: 'bus busy' })));
  expect(screen.getByRole('status').textContent).toContain('failed. bus busy');
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
  expect(screen.queryByRole('status')).toBeNull();
});

it('draws the latest burst on RO and keeps it after the bus closes', async () => {
  const read = vi.spyOn(api, 'milRs485Trace').mockResolvedValue(trace);
  const { rerender } = render(<Rs485Trace active kind="hex" />);
  await act(async () => {});
  expect(screen.getByRole('img', { name: 'RS-485 live RO waveform' })).toBeTruthy();
  expect(screen.getByText('41')).toBeTruthy();
  expect(roPath(trace, 14, 46)).toMatch(/^M48 14H.*V46H.*V14H/);
  rerender(<Rs485Trace active={false} kind="hex" />);
  await act(async () => {});
  expect(screen.getByRole('img', { name: 'RS-485 live RO waveform' })).toBeTruthy();
  expect(read).toHaveBeenCalled();
});

it('polls while active, skips an unchanged waveform and tolerates a failed read', async () => {
  vi.useFakeTimers();
  const read = vi.spyOn(api, 'milRs485Trace').mockResolvedValueOnce({ ...trace, version: 0, edges: [], bytes: [] })
    .mockRejectedValueOnce(new Error('down')).mockResolvedValue(trace);
  render(<Rs485Trace active kind="hex" />);
  await act(async () => {});
  expect(screen.getByText(/appears here with the first traffic/)).toBeTruthy();
  await act(async () => { await vi.advanceTimersByTimeAsync(500); });
  await act(async () => { await vi.advanceTimersByTimeAsync(500); });
  await act(async () => { await vi.advanceTimersByTimeAsync(500); });
  expect(read.mock.calls.length).toBeGreaterThan(2);
  expect(screen.getByRole('img', { name: 'RS-485 live RO waveform' })).toBeTruthy();
  cleanup();
});

it('redraws when another source has the same version', async () => {
  vi.useFakeTimers();
  vi.spyOn(api, 'milRs485Trace').mockResolvedValueOnce(trace)
    .mockResolvedValueOnce({ ...trace, version: 2 })
    .mockResolvedValue({ ...trace, version: 2, source: 'monitor', bytes: [] });
  render(<Rs485Trace active kind="hex" />);
  await act(async () => {});
  expect(screen.getByText('41')).toBeTruthy();
  await act(async () => { await vi.advanceTimersByTimeAsync(500); });
  expect(screen.getByText('41')).toBeTruthy();
  await act(async () => { await vi.advanceTimersByTimeAsync(500); });
  expect(screen.queryByText('41')).toBeNull();
});

it('does not start a read while one is still out', async () => {
  vi.useFakeTimers();
  const read = vi.spyOn(api, 'milRs485Trace').mockImplementation(() => new Promise(() => {}));
  render(<Rs485Trace active kind="hex" />);
  await act(async () => { await vi.advanceTimersByTimeAsync(1600); });
  expect(read).toHaveBeenCalledTimes(1);
});

it('drops a read that finishes after the panel has gone', async () => {
  let finish!: (value: Trace) => void;
  vi.spyOn(api, 'milRs485Trace').mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
  const { unmount } = render(<Rs485Trace active kind="hex" />);
  unmount();
  await act(async () => { finish(trace); });
});

it('says nothing about RO before there has been traffic on a closed bus', async () => {
  vi.spyOn(api, 'milRs485Trace').mockResolvedValue({ ...trace, edges: [], bytes: [] });
  const { container } = render(<Rs485Trace active={false} kind="hex" />);
  await act(async () => {});
  expect(container.textContent).toBe('');
});

it('shows the scope an agent made, and says when it cannot be fetched', async () => {
  const last = vi.spyOn(api, 'milRs485Last').mockResolvedValueOnce(scope).mockRejectedValue(new Error('gone'));
  vi.spyOn(api, 'milRs485Trace').mockResolvedValue(trace);
  vi.spyOn(api, 'milRs485MonitorLog').mockRejectedValue(new Error('x'));
  render(<MilRs485Card />);
  await act(async () => { useApp.setState({ agentCapture: 'agent1' }); });
  expect(last).toHaveBeenCalledTimes(1);
  expect(screen.getByText(/HARDWARE PASS/)).toBeTruthy();
  expect(screen.getByRole('img', { name: /RS-485 scope/ })).toBeTruthy();
  await act(async () => { useApp.setState({ agentCapture: 'agent2' }); });
  expect(useApp.getState().toasts.map((toast) => toast.message)).toEqual(['gone']);
});
