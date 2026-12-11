// @vitest-environment jsdom
// A run can be stopped from the screen that started it, and from anywhere that
// offers Stop; the wiring is shown until it has been seen once.
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { Rs485BridgeStatus, Rs485MonitorStatus } from '../api/types';
import { useApp } from '../state/appStore';
import { MilRs485Card } from './MilRs485Card';

let toast: ReturnType<typeof vi.fn>;
const wiring = () => screen.getByText('Wiring').closest('details') as HTMLDetailsElement;

beforeEach(() => {
  window.localStorage.clear();
  toast = vi.fn();
  useApp.setState({ controlMode: true, toast: toast as any, status: null });
  vi.spyOn(api, 'milRs485Bridge').mockResolvedValue({ running: false, tx_bytes: 0, rx_bytes: 0 } as Rs485BridgeStatus);
  vi.spyOn(api, 'milRs485MonitorLog').mockResolvedValue(
    { running: false, frames: [], next_since: 0 } as unknown as Rs485MonitorStatus & { frames: []; next_since: number });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const click = (name: string) => act(async () => { fireEvent.click(screen.getByRole('button', { name })); });

describe('stopping a run', () => {
  it('stops a waiting run without calling it a failure', async () => {
    let end: (error: Error) => void = () => {};
    vi.spyOn(api, 'milRs485Run').mockReturnValue(new Promise((_, reject) => { end = reject; }));
    const stop = vi.spyOn(api, 'stopCapture').mockResolvedValue({} as never);
    await act(async () => { render(<MilRs485Card />); });
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
    await click('Send and scope');
    expect(screen.getByText(/Waiting for a signal on the bus \(gives up after 10 s\)/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Give up after (s)'), { target: { value: '' } });
    expect(screen.getByText(/gives up after 0 s/)).toBeTruthy();
    await click('Stop');
    expect(stop).toHaveBeenCalled();
    await act(async () => { end(new Error('The RS-485 run was stopped')); });
    expect(toast).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
  });

  it('says it is capturing when there is no trigger to wait for', async () => {
    vi.spyOn(api, 'milRs485Run').mockReturnValue(new Promise(() => {}));
    await act(async () => { render(<MilRs485Card />); });
    fireEvent.change(screen.getByLabelText('Capture'), { target: { value: 'window' } });
    await click('Send and scope');
    expect(screen.getByText('Capturing.')).toBeTruthy();
  });

  it('offers Stop for a run this page did not start, and reports a failed stop', async () => {
    vi.spyOn(api, 'stopCapture').mockRejectedValue(new Error('no control'));
    useApp.setState({ status: { run_active: true } as never });
    await act(async () => { render(<MilRs485Card />); });
    expect(screen.getByText('A run started earlier is still going.')).toBeTruthy();
    expect((screen.getByRole('button', { name: 'Send and scope' }) as HTMLButtonElement).disabled).toBe(true);
    await click('Stop');
    expect(toast).toHaveBeenCalledWith('error', 'no control');
  });
});

describe('the settings folds', () => {
  it('shows the wiring on first use only, with a summary when shut', async () => {
    await act(async () => { render(<MilRs485Card />); });
    expect(wiring().open).toBe(true);
    cleanup();
    await act(async () => { render(<MilRs485Card />); });
    expect(wiring().open).toBe(false);
    expect(wiring().textContent).toMatch(/DI PIO_04 · RO PIO_01 · A AIN3 · B AIN1/);
    fireEvent.change(screen.getByLabelText('Bit order'), { target: { value: 'msb' } });
    fireEvent.change(screen.getByLabelText('Logic levels'), { target: { value: 'inverted' } });
    expect(screen.getByText('Serial format').parentElement?.textContent).toMatch(/8N1 · most significant first · inverted/);
  });

  it('opens the wiring when storage cannot be read', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('blocked'); });
    await act(async () => { render(<MilRs485Card />); });
    expect(wiring().open).toBe(true);
  });
});
