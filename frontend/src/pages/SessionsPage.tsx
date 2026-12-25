// Session library: open, rename, duplicate, delete, tag, compare, import.
import { useEffect, useRef, useState } from 'react';
import { api, ApiError, type SessionCounts, type SessionFilters } from '../api/client';
import type { SessionSummary } from '../api/types';
import { modeLabel } from '../state/captureModes';
import { useApp } from '../state/appStore';
import { ConfirmButton } from '../components/ConfirmButton';
import { TypedConfirmDialog } from '../components/TypedConfirmDialog';
import { useAnalysisViews } from '../state/analysisViews';
import { plural } from '../format/plural';
import { SessionNotes } from './SessionNotes';

function formatRate(rate: number) {
  return rate >= 1e6 ? `${(rate / 1e6).toFixed(1)} MHz` : `${(rate / 1e3).toFixed(1)} kHz`;
}

const FILTER_KEY = 'msa_sessions_filters';

/** Test and mock runs are hidden until the user says otherwise. */
function loadToggles(): { hideTests: boolean; hideMock: boolean } {
  try {
    const saved = JSON.parse(localStorage.getItem(FILTER_KEY) ?? '{}');
    return { hideTests: saved.hideTests !== false, hideMock: saved.hideMock !== false };
  } catch {
    return { hideTests: true, hideMock: true };
  }
}

function toFilters(toggles: { hideTests: boolean; hideMock: boolean }, mode: string): SessionFilters {
  return {
    ...(toggles.hideTests ? { hide_tests: true } : {}),
    ...(toggles.hideMock ? { hide_mock: true } : {}),
    ...(mode ? { mode } : {}),
  };
}

/** Mode choices with how many sessions ran in each; modes that share a label keep their own name. */
function modeOptions(counts: SessionCounts | null, selected: string) {
  const modes = { ...(counts?.modes ?? {}) };
  if (selected && !(selected in modes)) modes[selected] = 0;
  const names = Object.keys(modes).sort();
  const labels = names.map((m) => modeLabel(m));
  return names.map((m, i) => ({
    value: m,
    text: `${labels.filter((l) => l === labels[i]).length > 1 ? `${labels[i]} — ${m}` : labels[i]} (${modes[m].toLocaleString()})`,
  }));
}

export function SessionsPage() {
  const { refreshSessions, refreshActiveSession, openSession, setPage, toast, activeSession } = useApp();
  const [compareWith, setCompareWith] = useState<string | null>(null);
  const [compareResult, setCompareResult] = useState<any>(null);
  const [alignmentOffset, setAlignmentOffset] = useState('');
  const [search, setSearch] = useState('');
  const [page, setPageNumber] = useState(0);
  const [total, setTotal] = useState(0);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [counts, setCounts] = useState<SessionCounts | null>(null);
  // The session whose name is being edited (a name is a button that opens it otherwise).
  const [renaming, setRenaming] = useState<string | null>(null);
  const [toggles, setToggles] = useState(loadToggles);
  const [mode, setMode] = useState('');
  const filters = toFilters(toggles, mode);
  // The search and filters that produced `total`: bulk delete acts on what
  // is listed, not on what is still being typed or toggled.
  const [listed, setListed] = useState<{ search: string; filters: SessionFilters }>({ search: '', filters: {} });
  const fileRef = useRef<HTMLInputElement>(null);

  const reload = () => api.sessions(search, page * 100, 100, filters).then((r) => {
    setTotal(r.total ?? r.sessions.length);
    setCounts(r.counts ?? null);
    setListed({ search, filters });
    setSessions(r.sessions);
  }).catch(() => {});

  useEffect(() => { void reload(); }, [search, page, toggles, mode]);

  const changeToggles = (next: { hideTests: boolean; hideMock: boolean }) => {
    localStorage.setItem(FILTER_KEY, JSON.stringify(next));
    setToggles(next);
    setPageNumber(0);
  };
  const hidden = counts ? Math.max(0, counts.all - total) : 0;
  const listedNow = JSON.stringify(listed) === JSON.stringify({ search, filters });
  // What a bulk delete would remove: everything listed, once a search or a mode picks it.
  // The hide switches alone don't count: they narrow the list to the real captures.
  const [bulkAsk, setBulkAsk] = useState<{ count: number; details: string[] } | null>(null);
  const filtered = listed.search.trim() !== '' || Boolean(listed.filters.mode);

  const askBulkDelete = () => {
    const f = listed.filters;
    const applied = [f.hide_tests && 'hide test runs', f.hide_mock && 'hide mock runs',
      f.mode && `mode ${modeLabel(f.mode)} (${f.mode})`].filter(Boolean);
    setBulkAsk({
      count: total,
      details: [
        `${plural(total, 'session')} will be deleted: every one in the list, on all pages.`,
        listed.search.trim() ? `Search: "${listed.search}" (in names, ids, tags and notes)` : 'Search: none',
        `Filters: ${applied.length ? applied.join(', ') : 'none'}`,
      ],
    });
  };

  const deleteMatching = async () => {
    setBulkAsk(null);
    try {
      const { deleted } = await api.deleteMatchingSessions(listed.search, total, listed.filters);
      toast('success', `Deleted ${plural(deleted, 'session')}`);
      setPageNumber(0);
    } catch (e: any) {
      toast('error', e.message);
    }
    await dropViewsOfMissingSessions();
    await refreshSessions();
    await reload();
  };

  // A bulk delete does not say which sessions it removed: ask about the ones that have analysis tabs.
  const dropViewsOfMissingSessions = async () => {
    for (const id of useAnalysisViews.getState().sessionsWithViews()) {
      try { await api.session(id); } catch (e) {
        if (e instanceof ApiError && e.status === 404) useAnalysisViews.getState().forget(id);
      }
    }
  };

  const open = async (id: string) => {
    try {
      await openSession(id);
      setPage('capture');
    } catch (e: any) {
      toast('error', e.message);
    }
  };

  const rename = async (id: string, name: string) => {
    setRenaming(null);
    await api.patchSession(id, { name });
    reload();
  };

  const setTags = async (id: string, raw: string) => {
    await api.patchSession(id, { tags: raw.split(',').map((t) => t.trim()).filter(Boolean) });
    reload();
  };

  const compare = async (a: string, b: string, offset = alignmentOffset) => {
    try {
      setCompareResult(await api.compareSessions(a, b, offset === '' ? undefined : Number(offset)));
    } catch (e: any) {
      toast('error', e.message);
    }
    setCompareWith(null);
  };

  const importJson = async (file: File) => {
    try {
      const text = await file.text();
      const lower = file.name.toLowerCase();
      const s = lower.endsWith('.csv')
        ? await api.importWaveform(text, 'csv')
        : lower.endsWith('.vcd')
          ? await api.importWaveform(text, 'vcd')
          : await api.importSession(text);
      toast('success', `Imported ${s.name}`);
      reload();
    } catch (e: any) {
      toast('error', `Import failed: ${e.message}`);
    }
  };

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h2>Sessions</h2>
          <p className="hint">Saved captures stay tied to the hardware metadata that produced them, including analog channels when present.</p>
        </div>
        <button onClick={() => fileRef.current?.click()}>Import JSON / CSV / VCD</button>
        <input ref={fileRef} type="file" accept=".json,.csv,.vcd" hidden
          onChange={(e) => e.target.files?.[0] && importJson(e.target.files[0])} />
      </div>

      <div className="button-row" style={{ marginBottom: 12 }}>
        <label className="field compact">
          <span>Search sessions</span>
          <input aria-label="Search sessions" value={search}
            onChange={(e) => { setSearch(e.target.value); setPageNumber(0); }}
            placeholder="name, id, tag, or notes" />
        </label>
      </div>

      <div className="button-row wrap session-filters" style={{ marginBottom: 12 }}>
        <label className="field checkbox"><input type="checkbox" aria-label="Hide test runs" checked={toggles.hideTests}
          onChange={(e) => changeToggles({ ...toggles, hideTests: e.target.checked })} />
          <span>Hide test runs{counts ? ` (${counts.tests.toLocaleString()})` : ''}</span></label>
        <label className="field checkbox"><input type="checkbox" aria-label="Hide mock runs" checked={toggles.hideMock}
          onChange={(e) => changeToggles({ ...toggles, hideMock: e.target.checked })} />
          <span>Hide mock runs{counts ? ` (${counts.mock.toLocaleString()})` : ''}</span></label>
        <label className="field compact">
          <span>Mode</span>
          <select aria-label="Filter by mode" value={mode}
            onChange={(e) => { setMode(e.target.value); setPageNumber(0); }}>
            <option value="">All modes</option>
            {modeOptions(counts, mode).map((o) => <option key={o.value} value={o.value}>{o.text}</option>)}
          </select>
        </label>
      </div>
      <p className="hint">
        Showing {total.toLocaleString()} of {plural(counts?.all ?? total, 'session')}
        {hidden > 0 && <>
          {' · '}{hidden.toLocaleString()} hidden by filters{' '}
          <button className="link-button" onClick={() => { changeToggles({ hideTests: false, hideMock: false }); setMode(''); }}>Show all</button>
        </>}
      </p>

      <div className="sessions-scroll">
      <table className="data-table sessions-table">
        <thead>
          <tr>
            <th>name</th><th>created</th><th>samples</th><th>rate</th>
            <th>duration</th><th>decoders</th><th>tags</th><th>device</th><th>actions</th>
          </tr>
        </thead>
        <tbody>
          {sessions.map((s) => (
            <tr key={s.id} className={s.id === activeSession?.id ? 'selected' : ''}>
              <td className="session-name-cell">
                {renaming === s.id ? (
                  <input className="ch-name" defaultValue={s.name} autoFocus aria-label={`New name for ${s.name}`}
                    onBlur={(e) => e.target.value !== s.name ? rename(s.id, e.target.value) : setRenaming(null)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') e.currentTarget.blur();
                      if (e.key === 'Escape') { e.currentTarget.value = s.name; e.currentTarget.blur(); }
                    }} />
                ) : (
                  <span className="session-name-row">
                    <button className="link-button session-name" title={s.name}
                      onClick={() => open(s.id)}>{s.name}</button>
                    <button className="slim" aria-label={`Rename ${s.name}`} title="Rename this session"
                      onClick={() => setRenaming(s.id)}>Rename</button>
                  </span>
                )}
                <SessionNotes session={s} onSaved={() => {
                  // The open capture holds its own copy of the session.
                  if (s.id === activeSession?.id) void refreshActiveSession();
                  void reload();
                }} />
              </td>
              <td className="session-created" data-label="created">{new Date(s.created_at * 1000).toLocaleString()}</td>
              <td className="mono session-samples">{s.num_samples.toLocaleString()}</td>
              <td className="mono session-rate">{formatRate(s.sample_rate)}</td>
              <td className="mono session-duration">{s.duration_s >= 1 ? `${s.duration_s.toFixed(2)} s` : `${(s.duration_s * 1e3).toFixed(1)} ms`}</td>
              <td className="session-decoders">{s.decoder_count}</td>
              <td className="session-tags">
                <input className="ch-name" defaultValue={s.tags.join(', ')} placeholder="tags..." aria-label={`Tags of ${s.name}`}
                  onBlur={(e) => setTags(s.id, e.target.value)} />
              </td>
              <td className="session-device">{s.device}{s.mock ? ' (mock)' : ''}{s.has_analog ? ' ∿' : ''}</td>
              <td className="button-row session-actions">
                <button className="primary slim" onClick={() => open(s.id)}>Open</button>
                <button className="slim" onClick={async () => {
                  await api.duplicateSession(s.id);
                  reload();
                }}>Dup</button>
                {compareWith === null ? (
                  <button className="slim" onClick={() => setCompareWith(s.id)}>Cmp...</button>
                ) : compareWith === s.id ? (
                  <button className="slim" onClick={() => setCompareWith(null)}>x</button>
                ) : (
                  <button className="slim warning" onClick={() => compare(compareWith, s.id)}>Cmp!</button>
                )}
                <ConfirmButton label="Del" question={`Delete session "${s.name}"?`} confirmLabel="Delete"
                  className="slim" onConfirm={async () => {
                    await api.deleteSession(s.id);
                    useAnalysisViews.getState().forget(s.id);
                    reload();
                  }} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
      {total > 100 && <div className="button-row" style={{ marginTop: 12 }}>
        <button className="slim" disabled={page === 0} onClick={() => setPageNumber((p) => p - 1)}>Previous</button>
        <span className="hint">Page {page + 1} of {Math.ceil(total / 100)}</span>
        <button className="slim" disabled={(page + 1) * 100 >= total} onClick={() => setPageNumber((p) => p + 1)}>Next</button>
      </div>}
      {filtered && total > 0 && listedNow && (
        <section className="bulk-actions" aria-label="Bulk actions">
          <h3>Bulk actions</h3>
          <p className="hint">Acts on {total === 1 ? `the ${plural(total, 'listed session')}` : `all ${plural(total, 'listed session')}`}{total === 1 ? '.' : ', not only this page.'}</p>
          <button className="danger" onClick={askBulkDelete}>{total === 1 ? 'Delete the 1 matching session' : `Delete all ${total.toLocaleString()} matching`}</button>
        </section>
      )}
      {bulkAsk && (
        <TypedConfirmDialog title={`Delete ${plural(bulkAsk.count, 'session')}?`}
          details={bulkAsk.details} phrase={String(bulkAsk.count)}
          confirmLabel={`Delete ${plural(bulkAsk.count, 'session')}`}
          onConfirm={() => void deleteMatching()} onCancel={() => setBulkAsk(null)} />
      )}
      {compareWith && <div className="hint">Pick the second session to compare with...</div>}
      {compareResult && (
        <div className="compare-result">
          <h3>
            Compare: {compareResult.a.name} vs {compareResult.b.name}
            <button className="slim" onClick={() => setCompareResult(null)} style={{ marginLeft: 12 }}>x</button>
          </h3>
          <p>
            Digital data identical: <strong>{compareResult.identical_digital ? 'yes' : 'no'}</strong>
            {' · '}sample count delta {compareResult.sample_count_diff}
          </p>
          <div className="button-row">
            <label className="field compact">
              <span>Alignment offset</span>
              <input
                type="number"
                value={alignmentOffset}
                onChange={(e) => setAlignmentOffset(e.target.value)}
                placeholder="auto"
              />
            </label>
            <button className="slim" onClick={() => compare(compareResult.a.id, compareResult.b.id)}>
              Recompare
            </button>
          </div>
          <p className="hint">
            Applied alignment: {compareResult.alignment_offset} samples ·{' '}
            {compareResult.first_divergence
              ? `first divergence A ${compareResult.first_divergence.a} / B ${compareResult.first_divergence.b}`
              : 'no digital divergence in the overlapping region'}
          </p>
          {compareResult.timing_deltas?.length > 0 && <>
            <h4>Timing deltas</h4>
            <table className="data-table"><thead><tr><th>channel</th><th>first edge Δ</th><th>mean period Δ</th><th>median period Δ</th></tr></thead>
              <tbody>{compareResult.timing_deltas.map((d: any) => <tr key={d.channel}>
                <td>{d.channel}</td><td className="mono">{d.first_edge_delta_samples ?? '—'}</td>
                <td className="mono">{Number(d.mean_period_delta_samples).toFixed(2)}</td>
                <td className="mono">{Number(d.median_period_delta_samples).toFixed(2)}</td>
              </tr>)}</tbody></table>
          </>}
          {Object.keys(compareResult.settings_diff).length > 0 && (
            <>
              <h4>Settings differences</h4>
              <table className="data-table">
                <thead><tr><th>setting</th><th>A</th><th>B</th></tr></thead>
                <tbody>
                  {Object.entries(compareResult.settings_diff).map(([k, v]: [string, any]) => (
                    <tr key={k}><td>{k}</td>
                      <td className="mono">{JSON.stringify(v.a)}</td>
                      <td className="mono">{JSON.stringify(v.b)}</td></tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
          {compareResult.channel_diffs.length > 0 && (
            <>
              <h4>Channel differences</h4>
              <table className="data-table">
                <thead><tr><th>channel</th><th>A</th><th>B</th></tr></thead>
                <tbody>
                  {compareResult.channel_diffs.map((d: any) => (
                    <tr key={d.channel}>
                      <td>{d.channel}</td>
                      <td className="mono">{d.a ? `${d.a.edges} / ${(d.a.duty * 100).toFixed(1)}%` : '—'}</td>
                      <td className="mono">{d.b ? `${d.b.edges} / ${(d.b.duty * 100).toFixed(1)}%` : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </div>
      )}
    </div>
  );
}
