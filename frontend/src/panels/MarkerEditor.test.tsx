// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MarkerPanel } from './MarkerPanel';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { session } from '../test/session';
import type { Marker } from '../api/types';

let marker: Marker;
let patches: unknown[];
let refuse = false;
const toast = vi.fn();

beforeEach(async () => {
  patches = []; refuse = false; toast.mockClear();
  marker = { id: 'm', sample: 100, label: 'start', note: 'n', kind: 'manual', color: '#ff0000' };
  useApp.setState(useApp.getInitialState(), true);
  await waveformView.load('', 1000, 1000, null);
  waveformView.sessionId = 's';
  waveformView.markers = [marker];
  vi.stubGlobal('fetch', vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === 'PATCH') {
      if (refuse) return Response.json({ detail: 'sample 5000 is outside the capture' }, { status: 422 });
      const body = JSON.parse(String(init.body));
      patches.push(body);
      marker = { ...marker, ...body };
      return Response.json(marker);
    }
    return Response.json({ markers: [marker] });
  }));
  useApp.setState({ activeSession: session('s'), toast });
  render(<MarkerPanel />);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const edit = () => fireEvent.click(screen.getByRole('button', { name: /Edit marker/ }));
const field = (name: string | RegExp) => screen.getByLabelText(name) as HTMLInputElement;
const set = (name: string | RegExp, value: string) => fireEvent.change(field(name), { target: { value } });
const save = () => fireEvent.click(screen.getByRole('button', { name: 'Save marker' }));
const form = () => screen.queryByRole('form');

it('sends only what changed', async () => {
  edit();
  set('Label', 'stop');
  set('Kind', 'glitch');
  save();
  await waitFor(() => expect(form()).toBeNull());
  expect(patches).toEqual([{ label: 'stop', kind: 'glitch' }]);
  expect(await screen.findByText('stop')).toBeTruthy();
});

it('clears label, note and colour', async () => {
  edit();
  set('Label', '');
  set('Note', '');
  fireEvent.click(screen.getByRole('button', { name: 'Default colour' }));
  expect(screen.getByText('Colour (default)')).toBeTruthy();
  save();
  await waitFor(() => expect(patches).toEqual([{ label: '', note: '', color: null }]));
});

it('picks a colour', async () => {
  edit();
  set(/^Colour/, '#00ff00');
  save();
  await waitFor(() => expect(patches).toEqual([{ color: '#00ff00' }]));
});

it('moves a marker by time or by sample, keeping the two in step', async () => {
  edit();
  expect(field('Time (s)').value).toBe('0.1');
  set('Time (s)', '0.25');
  expect(field('Sample').value).toBe('250');
  set('Sample', '500');
  expect(field('Time (s)').value).toBe('0.5');
  save();
  await waitFor(() => expect(patches).toEqual([{ sample: 500 }]));
});

it('will not save a blank or fractional position', () => {
  edit();
  set('Sample', '');
  expect(field('Time (s)').value).toBe('');
  expect((screen.getByRole('button', { name: 'Save marker' }) as HTMLButtonElement).disabled).toBe(true);
  set('Time (s)', '1');
  set('Time (s)', '');
  expect(screen.getByRole('alert')).toBeTruthy();
  set('Sample', '1.5');
  fireEvent.submit(form()!);
  expect(patches).toEqual([]);
});

it('keeps the form open with the reason when the server refuses', async () => {
  edit();
  refuse = true;
  set('Sample', '5000');
  save();
  await waitFor(() => expect(toast).toHaveBeenCalledWith('error', 'sample 5000 is outside the capture'));
  expect(form()).toBeTruthy();
});

it('closes without a request on Cancel, Escape, Edit again, or nothing changed', () => {
  edit();
  set('Label', 'x');
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(form()).toBeNull();
  edit();
  expect(field('Label').value).toBe('start');
  fireEvent.keyDown(field('Label'), { key: 'a' });
  fireEvent.keyDown(field('Label'), { key: 'Escape' });
  expect(form()).toBeNull();
  edit();
  save();
  expect(form()).toBeNull();
  edit();
  edit();
  expect(form()).toBeNull();
  expect(patches).toEqual([]);
});

it('keeps a kind it does not know and shows the default colour for none', () => {
  cleanup();
  waveformView.markers = [{ id: 'old', sample: 1, label: '', note: '', kind: 'bookmark' }];
  render(<MarkerPanel />);
  edit();
  expect((screen.getByLabelText('Kind') as HTMLSelectElement).value).toBe('bookmark');
  expect(screen.getByText('Colour (default)')).toBeTruthy();
});

it('leaves the colour alone on a marker that never had one', async () => {
  cleanup();
  marker = { id: 'm', sample: 1, label: 'a', note: '', kind: 'manual' };
  waveformView.markers = [marker];
  render(<MarkerPanel />);
  edit();
  set('Label', 'b');
  save();
  await waitFor(() => expect(patches).toEqual([{ label: 'b' }]));
});
