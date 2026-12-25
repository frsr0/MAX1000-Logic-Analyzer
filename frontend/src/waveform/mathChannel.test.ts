// A math channel on the canvas and in the analysis charts: its own units,
// values either side of zero and beyond the ADC range.
import { expect, it } from 'vitest';
import type { ChannelInfo } from '../api/types';
import type { WaveformPayload } from '../api/binary';
import { eventCorrelationView, envelopeView, eyeSummary } from '../panels/charts/analogViews';
import { formatVolts } from '../panels/charts/common';
import { drawEnvelope, drawXY } from '../panels/charts/drawAnalog';
import { describeZoom } from '../panels/charts/zoom';
import { WaveformView } from '../state/waveformStore';
import { buildLayout, render } from './renderer';

function recorder() {
  const calls: [string, ...unknown[]][] = [];
  const ctx = new Proxy({ canvas: { height: 500 } } as Record<string, unknown>, {
    get(object, property) { return object[property as string] ?? ((...args: unknown[]) => calls.push([String(property), ...args])); },
    set(object, property, value) { object[property as string] = value; return true; },
  }) as unknown as CanvasRenderingContext2D;
  return { ctx, calls, texts: () => calls.filter(([m]) => m === 'fillText').map(([, t]) => String(t)) };
}

const channel = (kind: string): ChannelInfo => ({
  id: 'x1', name: 'diff', type: 'analog', enabled: true, units: 'A', volts_per_div: 5,
  offset: 0, probe_attenuation: 1, cal_gain: 1, cal_offset: 0, threshold: 0,
  coupling: 'unavailable', members: [], display_base: 'hex', derive: { kind },
});

it('labels a math row in its units and draws its zero line', () => {
  for (const kind of ['subtract', 'add']) {
    const view = new WaveformView();
    view.start = 0; view.end = 2; view.sampleRate = 1000;
    view.payload = {
      header: { session_id: 's', start: 0, end: 2, num_samples: 2, sample_rate: 1000,
        mode: 'raw', samples_per_bin: 1, arrays: [] },
      arrays: new Map([['analog:x1', new Float32Array([-16.5, 16.5])]]),
    } as WaveformPayload;
    const { ctx, calls, texts } = recorder();
    const layout = buildLayout([channel(kind)], view, 120);
    render(ctx, view, layout, 920, 500);
    expect(texts()).toContain('5 A/div');
    const mid = layout.rows[0].y + layout.rows[0].height / 2;
    // the dashed level at 0 and the zero line over it
    expect(calls.filter(([m, x, y]) => m === 'moveTo' && x === 120 && y === mid)).toHaveLength(2);
    // -16.5 lies below the zero line, 16.5 above it
    // the trace: the points inside the row, off the zero line, at the two samples
    const row = layout.rows[0];
    const trace = [120, 520].map((at) => calls.filter(([m, x, y]) => (m === 'moveTo' || m === 'lineTo')
      && x === at && y !== mid && (y as number) > row.y && (y as number) < row.y + row.height).map(([, , y]) => y as number));
    expect(trace[0]).toEqual([expect.closeTo(mid + 3.3 * row.height / 8)]);
    expect(trace[1]).toEqual([expect.closeTo(mid - 3.3 * row.height / 8)]);
  }
});

it('shows other units than volts on the analysis charts', () => {
  expect([formatVolts(-2), formatVolts(-2, 'A')]).toEqual(['-2 V', '-2 A']);
  const session = { id: 's', sample_rate: 1000 };
  const envelope = { min: [-2, -1], max: [1, 2], duration_s: 1, units: 'A' };
  expect(envelopeView(session, 'x1', envelope).summary![0]).toContain('-2.000 A to 2.000 A');
  const first = recorder();
  drawEnvelope(first.ctx, envelope, 800, 400);
  expect(first.texts()).toEqual(expect.arrayContaining(['value (A)', '-2 A']));
  const second = recorder();
  drawXY(second.ctx, { x: new Float32Array([-1, 1]), y: new Float32Array([-4, 4]), xName: 'x1', yName: 'a1',
    xUnits: 'A', yUnits: 'V' }, 800, 400);
  expect(second.texts()).toEqual(expect.arrayContaining(['-1 A', '-4 V']));
  expect(eventCorrelationView(session, { pairs: [], threshold: 0, units: 'A', analogName: 'x1', digitalName: 'd0' })
    .summary).toContain('Threshold: 0.0000 A');
  expect(eyeSummary({ channel: 'x1', baud: 1, unit_samples: 1, traces: 0, grid: [], kind: 'analog',
    units: 'A', eye_height_v: 1.5 }).join()).toContain('Eye height: 1.50 A');
  expect(describeZoom('xy', { x: { lo: 0, hi: 1 }, y: { lo: -1, hi: 0 } }, { x: 'A' }))
    .toBe('Zoom x 0 A–1 A · y -1 V–0 V');
});
