// Canvas waveform viewer: zoom/pan (wheel, drag, pinch), cursors, selection,
// minimap. Renders straight from the WaveformView store on rAF — no React
// re-render per frame.
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import type { ChannelInfo } from '../api/types';
import { useApp } from '../state/appStore';
import { waveformView, WaveformView } from '../state/waveformStore';
import { persistCursor, setCursor } from '../state/cursors';
import { Minimap } from './minimap';
import { describePulse, measurePulse, needsEdges, refinePulse, scanPulse } from './pulse';
import { annotationAt, buildLayout, fmtFreq, fmtTime, render, RenderLayout, RowLayout, sampleToX, xToSample } from './renderer';

interface Props {
  channels: ChannelInfo[];
  onSelectRegion?: (start: number, end: number) => void;
}

export function WaveformCanvas({ channels, onSelectRegion }: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const layoutRef = useRef<RenderLayout | null>(null);
  const [, setTick] = useState(0);
  const [hoverInfo, setHoverInfo] = useState<string>('');
  const [viewMenu, setViewMenu] = useState(false);
  const [liveFollow, setLiveFollow] = useState(waveformView.liveFollow);
  const activeSession = useApp((s) => s.activeSession);
  const toast = useApp((s) => s.toast);
  // Latest-wins guard and debounce for the backend lookup that completes a
  // pulse measurement whose edges lie outside the loaded window.
  const hoverToken = useRef(0);
  const hoverTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const labelWidth = window.innerWidth < 700 ? 70 : 110;

  const draw = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const wrap = wrapRef.current!;
    const dpr = window.devicePixelRatio || 1;
    const layout = buildLayout(channels, waveformView, labelWidth);
    layoutRef.current = layout;
    const cssW = wrap.clientWidth;
    const cssH = Math.max(layout.totalHeight, wrap.clientHeight - 64);
    // Canvas dimensions are integers. Comparing them with an unrounded DPR
    // product (for example at 125% Windows scaling) made this branch run on
    // every live frame, clearing the backing buffer before each redraw and
    // producing a very visible flash.
    const pixelW = Math.max(1, Math.round(cssW * dpr));
    const pixelH = Math.max(1, Math.round(cssH * dpr));
    if (canvas.width !== pixelW || canvas.height !== pixelH) {
      canvas.width = pixelW;
      canvas.height = pixelH;
      canvas.style.width = `${cssW}px`;
      canvas.style.height = `${cssH}px`;
    }
    const ctx = canvas.getContext('2d')!;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    render(ctx, waveformView, layout, cssW, cssH);
  }, [channels, labelWidth]);

  const jumpEdge = useCallback(async (direction: 1 | -1) => {
    if (!activeSession) return;
    const channel = channels.find((c) => c.type === 'digital' || c.type === 'derived');
    if (!channel) return;
    try {
      // Ask for the single nearest edge on the requested side of the view
      // centre; fetching "the first 50k edges" made jumps dead past edge 50k.
      const centre = waveformView.start + waveformView.span() / 2;
      const { edges } = await (direction > 0
        ? api.edges(activeSession.id, channel.id, 'any', Math.floor(centre) + 2, -1, 1)
        : api.edges(activeSession.id, channel.id, 'any', 0, Math.ceil(centre) - 1, 1, true));
      if (edges.length) waveformView.jumpTo(edges[0]);
    } catch (e: any) { toast('error', e.message); }
  }, [activeSession?.id, activeSession?.num_samples, channels, toast]);

  const jumpError = useCallback((direction: 1 | -1) => {
    const errors = waveformView.annotations.filter((event) => event.severity === 'error');
    const centre = waveformView.start + waveformView.span() / 2;
    const event = direction > 0
      ? errors.find((item) => item.start_sample > centre + 1)
      : [...errors].reverse().find((item) => item.start_sample < centre - 1);
    if (event) waveformView.jumpTo(event.start_sample);
  }, []);

  // redraw on store changes + element resize
  useEffect(() => {
    let raf = 0;
    const schedule = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => { draw(); setTick((t) => t + 1); });
    };
    const unsub = waveformView.subscribe(schedule);
    const ro = new ResizeObserver(schedule);
    ro.observe(wrapRef.current!);
    schedule();
    return () => { unsub(); ro.disconnect(); cancelAnimationFrame(raf); };
  }, [draw]);

  // ── pointer interaction ────────────────────────────────────────────
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const drag = useRef<{ startX: number; viewStart: number; mode: 'pan' | 'select' } | null>(null);
  const pinch = useRef<{ dist: number; center: number } | null>(null);
  // height-resize / row-select drag started in the label gutter
  const labelDrag = useRef<{
    rowId: string; startY: number; startHeight: number;
    affected: string[]; startScales: Map<string, number>;
    ctrl: boolean; moved: boolean;
  } | null>(null);

  const widthOf = () => canvasRef.current!.clientWidth;

  const rowAt = (y: number): RowLayout | undefined =>
    layoutRef.current?.rows.find((r) => y >= r.y && y < r.y + r.height);

  const onPointerDown = (e: React.PointerEvent) => {
    (e.target as Element).setPointerCapture(e.pointerId);
    // Label gutter: click to (multi-)select a row, drag to resize its height.
    if (e.nativeEvent.offsetX < (layoutRef.current?.labelWidth ?? labelWidth)) {
      const row = rowAt(e.nativeEvent.offsetY);
      if (row) {
        const v = waveformView;
        const ctrl = e.ctrlKey || e.metaKey;
        const inGroup = ctrl ? false
          : v.selectedRows.has(row.channel.id) && v.selectedRows.size > 1;
        const affected = inGroup ? [...v.selectedRows] : [row.channel.id];
        const startScales = new Map(affected.map((id) => [id, v.rowScale(id)]));
        labelDrag.current = {
          rowId: row.channel.id, startY: e.nativeEvent.offsetY,
          startHeight: row.height, affected, startScales, ctrl, moved: false,
        };
      }
      return;
    }
    pointers.current.set(e.pointerId, { x: e.nativeEvent.offsetX, y: e.nativeEvent.offsetY });
    if (pointers.current.size === 2) {
      const [p1, p2] = [...pointers.current.values()];
      const layout = layoutRef.current!;
      pinch.current = {
        dist: Math.abs(p1.x - p2.x) || 1,
        center: xToSample(waveformView, layout, widthOf(), (p1.x + p2.x) / 2),
      };
      drag.current = null;
      return;
    }
    drag.current = {
      startX: e.nativeEvent.offsetX,
      viewStart: waveformView.start,
      mode: e.shiftKey ? 'select' : 'pan',
    };
    if (e.shiftKey) {
      const layout = layoutRef.current!;
      const s = xToSample(waveformView, layout, widthOf(), e.nativeEvent.offsetX);
      waveformView.selectionStart = s;
      waveformView.selectionEnd = s;
    }
  };

  const onPointerMove = (e: React.PointerEvent) => {
    const layout = layoutRef.current;
    if (!layout) return;
    const x = e.nativeEvent.offsetX;
    if (labelDrag.current) {
      const ld = labelDrag.current;
      const dy = e.nativeEvent.offsetY - ld.startY;
      if (Math.abs(dy) > 4) ld.moved = true;
      if (ld.moved) {
        const ratio = (ld.startHeight + dy) / ld.startHeight;
        for (const id of ld.affected) {
          const s = ld.startScales.get(id)! * ratio;
          waveformView.heightScale.set(id,
            Math.max(WaveformView.MIN_SCALE, Math.min(WaveformView.MAX_SCALE, s)));
        }
        waveformView.notify();
      }
      return;
    }
    const box = annotationAt(waveformView, layout, widthOf(), x, e.nativeEvent.offsetY);
    waveformView.setHoverEvent(box?.id ?? null);
    canvasRef.current!.style.cursor = x < layout.labelWidth ? 'ns-resize' : box ? 'pointer' : 'crosshair';
    if (pointers.current.has(e.pointerId)) {
      pointers.current.set(e.pointerId, { x, y: e.nativeEvent.offsetY });
    }
    if (pinch.current && pointers.current.size === 2) {
      const [p1, p2] = [...pointers.current.values()];
      const dist = Math.abs(p1.x - p2.x) || 1;
      const factor = pinch.current.dist / dist;
      waveformView.zoomAround(pinch.current.center, factor);
      pinch.current.dist = dist;
      return;
    }
    const sample = xToSample(waveformView, layout, widthOf(), x);
    waveformView.hoverSample = Math.max(0, Math.min(waveformView.numSamples - 1, sample));
    waveformView.hoverY = e.nativeEvent.offsetY;
    updateHoverInfo(Math.round(waveformView.hoverSample), e.nativeEvent.offsetY, x);
    if (drag.current) {
      if (drag.current.mode === 'pan') {
        const dx = x - drag.current.startX;
        const spp = waveformView.span() / Math.max(1, widthOf() - layout.labelWidth);
        waveformView.setView(drag.current.viewStart - dx * spp,
          drag.current.viewStart - dx * spp + waveformView.span());
        return;
      }
      waveformView.selectionEnd = sample;
    }
    waveformView.notify();
  };

  const onPointerUp = (e: React.PointerEvent) => {
    if (labelDrag.current) {
      const ld = labelDrag.current;
      labelDrag.current = null;
      if (!ld.moved) waveformView.selectRow(ld.rowId, ld.ctrl);
      else waveformView.commitRowHeights(ld.affected);
      return;
    }
    pointers.current.delete(e.pointerId);
    if (pointers.current.size < 2) pinch.current = null;
    // A click (not a drag) on a decoder box selects its packet.
    if (drag.current?.mode === 'pan' && layoutRef.current
        && Math.abs(e.nativeEvent.offsetX - drag.current.startX) < 4) {
      const box = annotationAt(waveformView, layoutRef.current, widthOf(),
        e.nativeEvent.offsetX, e.nativeEvent.offsetY);
      if (box) waveformView.setHighlight(box);
    }
    if (drag.current?.mode === 'select' && waveformView.selectionStart !== null
        && waveformView.selectionEnd !== null) {
      const a = Math.min(waveformView.selectionStart, waveformView.selectionEnd);
      const b = Math.max(waveformView.selectionStart, waveformView.selectionEnd);
      if (b - a > 2) onSelectRegion?.(Math.floor(a), Math.ceil(b));
      else { waveformView.selectionStart = waveformView.selectionEnd = null; }
    }
    drag.current = null;
    waveformView.notify();
  };

  const onWheel = (e: React.WheelEvent) => {
    const layout = layoutRef.current;
    if (!layout) return;
    if (e.ctrlKey || !e.shiftKey) {
      const sample = xToSample(waveformView, layout, widthOf(), e.nativeEvent.offsetX);
      const factor = e.deltaY > 0 ? 1.25 : 0.8;
      waveformView.zoomAround(sample, factor);
    } else {
      waveformView.pan(Math.sign(e.deltaY) * waveformView.span() * 0.1);
    }
  };

  const onDoubleClick = async (e: React.MouseEvent) => {
    // double-click: place cursor A (with alt: B), snapped to the nearest edge
    const layout = layoutRef.current;
    if (!layout || !activeSession) return;
    if (e.nativeEvent.offsetX < layout.labelWidth) return; // label gutter
    let sample = Math.round(xToSample(waveformView, layout, widthOf(), e.nativeEvent.offsetX));
    sample = Math.max(0, Math.min(waveformView.numSamples - 1, sample));
    sample = await snapToEdge(sample);
    placeCursor(e.altKey ? 'b' : 'a', sample);
  };

  const snapToEdge = async (sample: number): Promise<number> => {
    // snap to nearest digital edge of the first enabled channel within 12 px
    const layout = layoutRef.current!;
    const ch = channels.find((c) => c.enabled && (c.type === 'digital' || c.type === 'derived'));
    if (!ch || !activeSession) return sample;
    const spp = waveformView.span() / Math.max(1, widthOf() - layout.labelWidth);
    const tol = Math.max(1, Math.round(spp * 12));
    try {
      const r = await api.edges(activeSession.id, ch.id, 'any',
        Math.max(0, sample - tol), sample + tol, 64);
      if (r.edges.length) {
        let best = r.edges[0];
        for (const ed of r.edges) {
          if (Math.abs(ed - sample) < Math.abs(best - sample)) best = ed;
        }
        return best;
      }
    } catch { /* no snap */ }
    return sample;
  };

  const placeCursor = useCallback((which: 'a' | 'b', sample: number) => {
    setCursor(which, sample);
    if (activeSession) void persistCursor(activeSession.id, which, sample, toast);
  }, [activeSession, toast]);

  const updateHoverInfo = (sample: number, y: number, x: number) => {
    const v = waveformView;
    const t = sample / v.sampleRate;
    let rel = '';
    if (v.cursorA !== null) {
      rel = `  ΔA ${fmtTime((sample - v.cursorA) / v.sampleRate)}`;
    }
    const base = `#${sample}  ${fmtTime(t)}${rel}`;
    const token = ++hoverToken.current;
    clearTimeout(hoverTimer.current);
    const ch = x >= layoutRef.current!.labelWidth ? rowAt(y)?.channel : undefined;
    if (!ch || (ch.type !== 'digital' && ch.type !== 'derived')) {
      v.setHoverMeasure(null);
      setHoverInfo(base);
      return;
    }
    const scan = scanPulse(v.payload, ch, sample, v.numSamples);
    const lookup = !!scan && !!activeSession && needsEdges(scan);
    const text = describePulse(ch.id, measurePulse(scan), v.sampleRate, lookup);
    v.setHoverMeasure(text || null);
    setHoverInfo(text ? `${base}  ${text}` : base);
    // Edges beyond the loaded window, or hidden inside reduced bins: ask the
    // backend once the pointer rests.
    if (scan && activeSession && lookup) {
      hoverTimer.current = setTimeout(async () => {
        try {
          const refined = await refinePulse(scan, sample, v.numSamples, async (s, e, n, last) =>
            (await api.edges(activeSession.id, ch.id, 'any', s, e, n, last)).edges,
          async () => ((await api.valueAt(activeSession.id, sample, [ch.id])).values[ch.id] ? 1 : 0));
          if (token !== hoverToken.current) return;
          const full = describePulse(ch.id, measurePulse(refined), v.sampleRate);
          v.setHoverMeasure(full);
          setHoverInfo(`${base}  ${full}`);
        } catch {
          if (token !== hoverToken.current) return;
          const text = describePulse(ch.id, measurePulse(scan), v.sampleRate);
          v.setHoverMeasure(text);
          setHoverInfo(`${base}  ${text}`);
        }
      }, 120);
    }
  };

  useEffect(() => () => clearTimeout(hoverTimer.current), []);

  // A different session must not keep the previous capture's measurement.
  const sessionId = activeSession?.id;
  useEffect(() => {
    hoverToken.current++;
    clearTimeout(hoverTimer.current);
    waveformView.setHoverMeasure(null);
    setHoverInfo('');
  }, [sessionId]);

  // keyboard shortcuts
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).tagName === 'INPUT'
        || (e.target as HTMLElement).tagName === 'TEXTAREA'
        || (e.target as HTMLElement).tagName === 'SELECT') return;
      const v = waveformView;
      switch (e.key) {
        case 'f': v.fit(); break;
        case 't': if (v.trigSample !== null) v.jumpTo(v.trigSample); break;
        case 'a': if (v.hoverSample !== null) placeCursor('a', Math.round(v.hoverSample)); break;
        case 'b': if (v.hoverSample !== null) placeCursor('b', Math.round(v.hoverSample)); break;
        case 'ArrowLeft': v.pan(-v.span() * 0.15); break;
        case 'ArrowRight': v.pan(v.span() * 0.15); break;
        case '+': case '=': v.zoomAround(v.start + v.span() / 2, 0.7); break;
        case '-': v.zoomAround(v.start + v.span() / 2, 1.4); break;
        case 'n': jumpAnnotation(1); break;
        case 'p': jumpAnnotation(-1); break;
        case 'e': void jumpEdge(1); break;
        case 'E': void jumpEdge(-1); break;
        case 'r': jumpError(1); break;
        case 'R': jumpError(-1); break;
        default: return;
      }
      e.preventDefault();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [placeCursor, jumpEdge, jumpError]);

  const jumpAnnotation = (dir: 1 | -1) => {
    const v = waveformView;
    const centre = v.start + v.span() / 2;
    const evs = v.annotations;
    if (!evs.length) return;
    const next = dir > 0
      ? evs.find((ev) => ev.start_sample > centre + 1)
      : [...evs].reverse().find((ev) => ev.start_sample < centre - 1);
    if (next) v.jumpTo(next.start_sample);
  };

  const cursorReadout = () => {
    const v = waveformView;
    if (v.cursorA === null || v.cursorB === null) return null;
    const dt = Math.abs(v.cursorB - v.cursorA) / v.sampleRate;
    return (
      <span className="cursor-readout">
        |A−B| {fmtTime(dt)} ({Math.abs(v.cursorB - v.cursorA)} smp)
        {dt > 0 && <> · 1/Δt {fmtFreq(1 / dt)}</>}
      </span>
    );
  };

  const idleHidden = layoutRef.current?.idleHidden ?? 0;

  return (
    <div className="waveform-wrap" ref={wrapRef}>
      <div className="waveform-toolbar">
        <button onClick={() => waveformView.fit()} title="Fit capture (f)">Fit</button>
        <button onClick={() => waveformView.zoomAround(waveformView.start + waveformView.span() / 2, 0.6)} title="Zoom in (+)">+</button>
        <button onClick={() => waveformView.zoomAround(waveformView.start + waveformView.span() / 2, 1.6)} title="Zoom out (-)">−</button>
        {waveformView.trigSample !== null && (
          <button onClick={() => waveformView.jumpTo(waveformView.trigSample!)} title="Jump to trigger (t)">⭢T</button>
        )}
        {waveformView.cursorA !== null && (
          <button onClick={() => waveformView.jumpTo(waveformView.cursorA!)}>⭢A</button>
        )}
        {waveformView.cursorB !== null && (
          <button onClick={() => waveformView.jumpTo(waveformView.cursorB!)}>⭢B</button>
        )}
        <button onClick={() => jumpAnnotation(-1)} title="Previous event (p)">⟨ ev</button>
        <button onClick={() => jumpAnnotation(1)} title="Next event (n)">ev ⟩</button>
        <button
          className={liveFollow && waveformView.liveRolling ? 'active live-follow' : 'live-follow'}
          onClick={() => {
            const next = !waveformView.liveFollow;
            waveformView.setLiveFollow(next);
            setLiveFollow(next);
          }}
          title="Follow rolling live captures"
        >
          Live
        </button>
        <div className="view-menu">
          <button
            onClick={() => setViewMenu((o) => !o)}
            title="Row height presets"
            className={viewMenu ? 'active' : ''}
          >
            ↕ View ▾
          </button>
          {viewMenu && (
            <div className="view-menu-pop" onPointerLeave={() => setViewMenu(false)}>
              <label className="menu-check">
                <input type="checkbox" checked={waveformView.hideIdle}
                  onChange={(e) => waveformView.setHideIdle(e.target.checked)} />
                Show only active lines
              </label>
              <div className="menu-title">Snap all rows</div>
              {[1, 2, 3, 4].map((m) => (
                <button key={m} className="slim"
                  onClick={() => {
                    waveformView.setAllScales(m);
                    waveformView.commitRowHeights(waveformView.knownRowIds);
                    setViewMenu(false);
                  }}>
                  {m === 1 ? 'Default (1×)' : `${m}×`}
                </button>
              ))}
              {waveformView.selectedRows.size > 0 && (
                <>
                  <div className="menu-title">
                    Selected ({waveformView.selectedRows.size})
                  </div>
                  {[1, 2, 3].map((m) => (
                    <button key={m} className="slim"
                      onClick={() => {
                        const ids = [...waveformView.selectedRows];
                        waveformView.setRowScales(ids, m);
                        waveformView.commitRowHeights(ids);
                        setViewMenu(false);
                      }}>
                      {m === 1 ? 'Reset' : `${m}×`}
                    </button>
                  ))}
                </>
              )}
              <div className="menu-hint">
                Drag a row label to resize · Ctrl/⌘-click to multi-select
              </div>
            </div>
          )}
        </div>
        {idleHidden > 0 && (
          <span className="idle-note">
            {idleHidden} idle {idleHidden === 1 ? 'line' : 'lines'} hidden
            {' · '}
            <button className="slim" aria-label="Show idle lines"
              onClick={() => waveformView.setHideIdle(false)}>Show</button>
          </span>
        )}
        <span className="hover-info">{hoverInfo}</span>
        {cursorReadout()}
        {waveformView.error && <span className="wave-error">{waveformView.error}</span>}
      </div>
      <Minimap />
      <div className="waveform-scroll">
        <canvas
          ref={canvasRef}
          className="waveform-canvas"
          aria-label={`Waveform for ${activeSession?.name ?? 'no session'}`}
          aria-busy={waveformView.loading || waveformView.payload === null}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
          onPointerLeave={() => {
            hoverToken.current++;
            clearTimeout(hoverTimer.current);
            waveformView.setHoverMeasure(null);
            waveformView.setHoverEvent(null);
          }}
          onWheel={onWheel}
          onDoubleClick={onDoubleClick}
        />
      </div>
    </div>
  );
}
