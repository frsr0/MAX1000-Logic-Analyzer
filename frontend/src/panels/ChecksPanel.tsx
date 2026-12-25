// Checks (assertions) on the decoded events: rules as a form, run on the server.
import { useState } from 'react';
import { api } from '../api/client';
import type { CheckResult, Verdict } from '../api/types';
import { EVENT_TYPES } from '../decoders/eventTypes';
import { kindLabel } from '../decoders/labels';
import { plural } from '../format/plural';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { buildSpec, loadForm, saveForm, type CheckForm } from './checkSpec';
import { NoSession } from './NoSession';

const VERDICT: Record<Verdict, { text: string; cls: string }> = {
  passed: { text: 'Passed', cls: 'success' },
  failed: { text: 'Failed', cls: 'error' },
  not_checked: { text: 'Not checked (this is not a pass)', cls: 'warning' },
};
const RULE_WORD: Record<Verdict, string> = { passed: 'PASS', failed: 'FAIL', not_checked: 'NOT CHECKED' };

export function ChecksPanel() {
  const { activeSession, decoderTypes, toast } = useApp();
  const [form, setForm] = useState<CheckForm>(loadForm);
  const [chosen, setChosen] = useState('');
  const [answer, setAnswer] = useState<{ key: string; result: CheckResult } | null>(null);
  const [running, setRunning] = useState(false);
  const [copied, setCopied] = useState<{ text: string; ok: boolean } | null>(null);
  if (!activeSession) return <NoSession />;

  const decoders = activeSession.decoders;
  const decoder = decoders.some((d) => d.id === chosen) ? chosen : '';
  const { spec, errors } = buildSpec(form);
  // An answer is shown only while what it was asked about is unchanged.
  const key = JSON.stringify([activeSession.id, decoder, spec,
    decoders.map((d) => [d.id, d.status, d.event_count])]);
  const result = answer?.key === key ? answer.result : null;

  const change = (next: Partial<CheckForm>) => {
    const updated = { ...form, ...next };
    saveForm(updated);
    setForm(updated);
    setCopied(null);
  };
  const row = <T,>(rows: T[], i: number, next: Partial<T>) =>
    rows.map((old, at) => (at === i ? { ...old, ...next } : old));

  const run = async () => {
    setRunning(true);
    try {
      const reply = await api.validateSession(activeSession.id,
        { spec, ...(decoder ? { decoder_instance: decoder } : {}), junit: true });
      setAnswer({ key, result: reply });
    } catch (e: any) { toast('error', `Check failed to run: ${e.message}`); }
    setRunning(false);
  };

  const download = (xml: string) => {
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([xml], { type: 'application/xml' }));
    link.download = `${activeSession.name.replace(/\W+/g, '_')}-checks.xml`;
    link.click();
    URL.revokeObjectURL(link.href);
  };

  const copy = async () => {
    const text = JSON.stringify(spec, null, 2);
    try {
      // not available on a plain http LAN address: show the text instead
      await navigator.clipboard.writeText(text);
      setCopied({ text, ok: true });
    } catch {
      setCopied({ text, ok: false });
    }
  };

  return (
    <div className="panel-body">
      <div className="hint">Rules about the decoded events of this capture. Kept in this browser.</div>
      <datalist id="check-event-types">
        {EVENT_TYPES.map((type) => <option key={type} value={type} />)}
      </datalist>
      <label className="field">
        <span>Decoder to check</span>
        <select aria-label="Decoder to check" value={decoder} onChange={(e) => setChosen(e.target.value)}>
          <option value="">All decoders</option>
          {decoders.map((d) => (
            <option key={d.id} value={d.id}>
              {d.name || decoderTypes.find((t) => t.id === d.decoder_id)?.name || d.decoder_id} ({d.status})
            </option>
          ))}
        </select>
      </label>
      {!decoders.length && <div className="finding warning compact">No decoder yet: add one on the Decoders tab. Without one nothing can be checked.</div>}
      <div className="field-pair">
        <label className="field"><span>Most error events</span>
          <input type="number" min={0} step={1} placeholder="0" value={form.maxErrors}
            onChange={(e) => change({ maxErrors: e.target.value })} /></label>
        <label className="field"><span>Fewest events</span>
          <input type="number" min={0} step={1} placeholder="no rule" value={form.minEvents}
            onChange={(e) => change({ minEvents: e.target.value })} /></label>
      </div>

      <h4>Events that must occur</h4>
      <div className="check-rows">
        {form.expected.map((item, i) => (
          <div key={i} className="check-row">
            <label className="field wide"><span>Event type</span>
              <input list="check-event-types" aria-label={`Event type of expected event ${i + 1}`} value={item.type}
                onChange={(e) => change({ expected: row(form.expected, i, { type: e.target.value }) })} /></label>
            <label className="field wide"><span>Fields (name=value, …)</span>
              <input aria-label={`Fields of expected event ${i + 1}`} placeholder="byte=0x55" value={item.fields}
                onChange={(e) => change({ expected: row(form.expected, i, { fields: e.target.value }) })} /></label>
            <button type="button" className="slim" aria-label={`Remove expected event ${i + 1}`}
              onClick={() => change({ expected: form.expected.filter((_, at) => at !== i) })}>Remove</button>
          </div>
        ))}
      </div>
      <div className="button-row">
        <button type="button" onClick={() => change({ expected: [...form.expected, { type: 'uart_byte', fields: '' }] })}>Add expected event</button>
      </div>

      <h4>How long events may last</h4>
      <div className="check-rows">
        {form.durations.map((item, i) => (
          <div key={i} className="check-row">
            <label className="field wide"><span>Event type</span>
              <input list="check-event-types" aria-label={`Event type of duration rule ${i + 1}`} value={item.type}
                onChange={(e) => change({ durations: row(form.durations, i, { type: e.target.value }) })} /></label>
            <label className="field"><span>Shortest (µs)</span>
              <input type="number" step="any" aria-label={`Shortest of duration rule ${i + 1}`} value={item.min}
                onChange={(e) => change({ durations: row(form.durations, i, { min: e.target.value }) })} /></label>
            <label className="field"><span>Longest (µs)</span>
              <input type="number" step="any" aria-label={`Longest of duration rule ${i + 1}`} value={item.max}
                onChange={(e) => change({ durations: row(form.durations, i, { max: e.target.value }) })} /></label>
            <button type="button" className="slim" aria-label={`Remove duration rule ${i + 1}`}
              onClick={() => change({ durations: form.durations.filter((_, at) => at !== i) })}>Remove</button>
          </div>
        ))}
      </div>
      <div className="button-row">
        <button type="button" onClick={() => change({ durations: [...form.durations, { type: 'uart_byte', min: '', max: '' }] })}>Add duration rule</button>
      </div>

      {errors.map((error) => <div key={error} role="alert" className="finding error compact">{error}</div>)}
      <div className="button-row wrap">
        <button type="button" className="primary" disabled={running || errors.length > 0}
          onClick={() => void run()}>{running ? 'Checking…' : 'Run checks'}</button>
        <button type="button" disabled={errors.length > 0} onClick={() => void copy()}>Copy spec as JSON</button>
      </div>
      {copied && (copied.ok
        ? <span className="hint">Copied. POST it as "spec" to /api/sessions/{activeSession.id}/validate.</span>
        : <textarea className="check-spec" rows={6} aria-label="Spec as JSON" readOnly value={copied.text}
            onFocus={(e) => e.currentTarget.select()} />)}

      {result && (
        <section aria-label="Check results">
          <div role="status" className={`finding ${VERDICT[result.verdict].cls}`}>
            <strong>{VERDICT[result.verdict].text}</strong>{' · '}
            {plural(result.event_count, 'event')}, {plural(result.error_count, 'error')}
          </div>
          {[...result.problems, ...result.warnings].map((text) => (
            <div key={text} className="finding warning compact">{text}</div>
          ))}
          <ul className="check-results" aria-label="Rule results">
            {result.rules.map((rule) => (
              <li key={`${rule.rule}-${rule.index}`}>
                <strong>{RULE_WORD[rule.status]}</strong>
                <span>{rule.label.replace(/a (\w+_\w+) event/, (_, type) => `a ${kindLabel(type)} event`)}</span>
                {rule.sample !== null && (
                  <button type="button" className="slim" aria-label={`Go to the event of: ${rule.label}`}
                    onClick={() => waveformView.jumpTo(rule.sample!)}>Go to event</button>
                )}
                <span className="hint">{rule.reason}</span>
              </li>
            ))}
          </ul>
          <div className="button-row">
            <button type="button" onClick={() => download(result.junit_xml!)}>Download JUnit XML</button>
          </div>
        </section>
      )}
    </div>
  );
}
