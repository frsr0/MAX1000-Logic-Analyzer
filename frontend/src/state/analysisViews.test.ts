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

const ids = () => state().views.map((v) => v.id);

it('keeps each session\'s tabs, zooms and active tab, and brings them back when it is opened again', () => {
  state().switchSession('s1');
  state().show(eye('eye:a', 's1')); state().show(eye('eye:b', 's1'));
  state().setZoom('eye:a', { x: { lo: 0, hi: 1 } });
  state().setActive('eye:a');
  state().switchSession('s2');
  expect([ids(), state().active, state().zooms]).toEqual([[], 'waveform', {}]);
  state().show(eye('eye:c', 's2'));
  state().switchSession('s1');
  expect([ids(), state().active, state().zooms]).toEqual([['eye:a', 'eye:b'], 'eye:a', { 'eye:a': { x: { lo: 0, hi: 1 } } }]);
  expect(state().parked.map((p) => p.sessionId)).toEqual(['s2']);
  state().switchSession('s2');
  expect([ids(), state().active]).toEqual([['eye:c'], 'eye:c']);
  // opening the session that is already open changes nothing; a session without tabs leaves nothing parked
  const before = state();
  state().switchSession('s2');
  expect(state()).toBe(before);
  state().close('eye:c');
  state().switchSession('s3');
  expect(state().parked.map((p) => p.sessionId)).toEqual(['s1']);
  state().switchSession(null);
  expect(state().sessionId).toBeNull();
});

it('keeps the tabs of at most five sessions, dropping the least recently used', () => {
  for (let n = 1; n <= 6; n++) {
    state().switchSession(`s${n}`);
    state().show(eye(`eye:${n}`, `s${n}`));
  }
  // s6 is open; s1 was the least recently used of the six
  expect(state().sessionsWithViews()).toEqual(['s6', 's2', 's3', 's4', 's5']);
  state().switchSession('s2');
  expect(ids()).toEqual(['eye:2']);
  expect(state().sessionsWithViews()).toEqual(['s2', 's3', 's4', 's5', 's6']);
  // an open session without tabs takes no room, so five can be parked
  state().switchSession('empty');
  expect(state().sessionsWithViews()).toEqual(['s3', 's4', 's5', 's6', 's2']);
  state().show(eye('eye:new', 'empty'));
  expect(state().sessionsWithViews()).toEqual(['empty', 's4', 's5', 's6', 's2']);
});

it('forget drops the tabs of a parked or open session', () => {
  state().switchSession('s1'); state().show(eye('eye:a', 's1'));
  state().switchSession('s2'); state().show(eye('eye:b', 's2'));
  state().forget('s1');
  expect(state().sessionsWithViews()).toEqual(['s2']);
  state().forget('s2');
  expect([state().sessionsWithViews(), ids(), state().active]).toEqual([[], [], 'waveform']);
  state().forget('s2'); // already gone
  state().show(eye('eye:c', 's2'));
  state().forget('other');
  expect(ids()).toEqual(['eye:c']);
});

it('clear removes everything', () => {
  state().switchSession('s1');
  state().show(eye('eye:a'));
  state().switchSession('s2');
  state().show(eye('eye:b'));
  state().clear();
  expect([state().views, state().active, state().parked, state().sessionId]).toEqual([[], 'waveform', [], null]);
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
  state().close('eye:b');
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
