import { beforeEach, expect, it } from 'vitest';
import { useAnalysisViews, type AnalysisView } from './analysisViews';
import { viewMeta } from '../test/viewMeta';

const eye = (id: string, sessionId = 's', title = id): AnalysisView => ({
  id, title, sessionId, ...viewMeta, kind: 'eye', data: { channel: 'd0', baud: 9600, unit_samples: 1, traces: 1, grid: [] } });
const state = () => useAnalysisViews.getState();

beforeEach(() => state().clear());

it('starts on the waveform with no views', () => {
  expect([state().views, state().active]).toEqual([[], 'waveform']);
});

it('adds a view and activates it, and replaces a view with the same id in place', () => {
  const before = state().shownCount;
  state().show(eye('eye:a'));
  state().show(eye('eye:b'));
  expect(state().views.map((v) => v.id)).toEqual(['eye:a', 'eye:b']);
  state().show({ ...eye('eye:a'), summary: ['again'] });
  expect(state().views.map((v) => v.id)).toEqual(['eye:a', 'eye:b']);
  expect(state().views[0].summary).toEqual(['again']);
  expect(state().active).toBe('eye:a');
  // every show() is counted, even one that replaces the active view
  expect(state().shownCount - before).toBe(3);
});

it('closing the active tab selects its left neighbour, or the waveform', () => {
  for (const id of ['eye:a', 'eye:b', 'eye:c']) state().show(eye(id));
  state().close('eye:c');
  expect(state().active).toBe('eye:b');
  state().setActive('eye:a');
  state().close('eye:a');
  expect(state().active).toBe('waveform');
  expect(state().views.map((v) => v.id)).toEqual(['eye:b']);
});

it('closing a tab that is not active keeps the active one; unknown ids are ignored', () => {
  state().show(eye('eye:a')); state().show(eye('eye:b'));
  state().close('eye:a');
  expect(state().active).toBe('eye:b');
  const before = state();
  state().close('missing');
  expect(state()).toBe(before);
});

it('setActive accepts the waveform and existing views only', () => {
  state().show(eye('eye:a'));
  state().setActive('waveform');
  expect(state().active).toBe('waveform');
  state().setActive('nope');
  expect(state().active).toBe('waveform');
  state().setActive('eye:a');
  expect(state().active).toBe('eye:a');
});

it('clearForSession drops that session only and falls back when the active view went', () => {
  state().show(eye('eye:a', 's1')); state().show(eye('eye:b', 's2'));
  state().clearForSession('s1');
  expect(state().views.map((v) => v.id)).toEqual(['eye:b']);
  expect(state().active).toBe('eye:b');
  state().clearForSession('s2');
  expect(state().active).toBe('waveform');
});

it('clear removes everything', () => {
  state().show(eye('eye:a'));
  state().clear();
  expect([state().views, state().active]).toEqual([[], 'waveform']);
});

it('keeps a zoom per view, drops it when the view is recomputed, closed or cleared', () => {
  state().show(eye('eye:a'));
  state().show(eye('eye:b', 't'));
  state().setZoom('eye:a', { x: { lo: 0, hi: 1 } });
  state().setZoom('eye:b', { x: { lo: 2, hi: 3 } });
  state().setActive('eye:b');
  expect(state().zooms['eye:a']).toEqual({ x: { lo: 0, hi: 1 } });
  state().setZoom('eye:a', null);
  expect(state().zooms).toEqual({ 'eye:b': { x: { lo: 2, hi: 3 } } });
  const before = state().zooms;
  state().setZoom('eye:a', null);
  expect(state().zooms).toBe(before);
  state().show(eye('eye:b', 't'));
  expect(state().zooms).toEqual({});
  state().setZoom('eye:a', { x: { lo: 0, hi: 1 } });
  state().setZoom('eye:b', { x: { lo: 0, hi: 1 } });
  state().close('eye:a');
  expect(Object.keys(state().zooms)).toEqual(['eye:b']);
  state().clearForSession('t');
  expect(state().zooms).toEqual({});
  state().setZoom('eye:b', { x: { lo: 0, hi: 1 } });
  state().clear();
  expect(state().zooms).toEqual({});
});

it('replace swaps the data of an open tab, unzoomed, without switching tabs or reopening a closed one', () => {
  state().show(eye('eye:a')); state().show(eye('eye:b'));
  state().setActive('eye:a');
  state().setZoom('eye:a', { x: { lo: 0, hi: 1 } });
  const shown = state().shownCount;
  state().replace({ ...eye('eye:a'), summary: ['fresh'] });
  expect(state().views.map((v) => [v.id, v.summary])).toEqual([['eye:a', ['fresh']], ['eye:b', undefined]]);
  expect(state().active).toBe('eye:a');
  expect(state().zooms).toEqual({});
  expect(state().shownCount).toBe(shown);
  state().close('eye:a');
  const before = state();
  state().replace(eye('eye:a'));
  expect(state()).toBe(before);
});
