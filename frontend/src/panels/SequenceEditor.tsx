// The event-sequence trigger's steps as rows, with a JSON view for copy and paste.
// The backend (software_trigger.py) evaluates each step's "type" and "value"
// and nothing else; any other key is kept exactly as it was saved.
import { useState } from 'react';
import { EVENT_TYPES } from '../decoders/eventTypes';
import { waveformView } from '../state/waveformStore';

type Step = Record<string, unknown>;

const isStep = (value: unknown): value is Step =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

const valueText = (value: unknown): string =>
  value === null || value === undefined ? ''
    : Number.isInteger(value) && (value as number) >= 0 ? (value as number).toString(16)
      : JSON.stringify(value);

function parseSteps(text: string): { steps?: Step[]; error?: string } {
  let data: unknown;
  try { data = JSON.parse(text); } catch (e: any) { return { error: `Not JSON: ${e.message}` }; }
  if (!Array.isArray(data)) return { error: 'The steps must be a JSON list' };
  const bad = data.findIndex((step) => !isStep(step) || typeof step.type !== 'string' || !step.type);
  return bad < 0 ? { steps: data as Step[] }
    : { error: `Step ${bad + 1} needs a "type" (an event type)` };
}

/** Hex value of one step; text that is not hex stays in the box with an error. */
function StepValue({ step, index, onChange }: {
  step: Step; index: number; onChange: (value: number | null) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const bad = draft !== null && !/^(0x)?[0-9a-f]*$/i.test(draft);
  return (
    <label className="field sequence-value">
      <span>Value (hex)</span>
      <input aria-label={`Value of step ${index + 1}`} aria-invalid={bad} placeholder="any"
        value={draft ?? valueText(step.value)}
        onChange={(e) => {
          const text = e.target.value;
          setDraft(text);
          if (/^(0x)?[0-9a-f]+$/i.test(text)) onChange(parseInt(text, 16));
          else if (text === '') onChange(null);
        }}
        onBlur={() => { if (!bad) setDraft(null); }} />
      {bad && <span role="alert" className="field-error">Not hex: the step keeps {valueText(step.value) || 'any'}</span>}
    </label>
  );
}

export function SequenceEditor({ steps: saved, onChange }: {
  steps: unknown; onChange: (steps: never[]) => void;
}) {
  const steps: unknown[] = Array.isArray(saved) ? saved : [];
  // Rows are keyed by place; moving or removing one starts their boxes afresh.
  const [revision, setRevision] = useState(0);
  const [json, setJson] = useState<string | null>(null);
  const put = (next: unknown[]) => onChange(next as never[]);
  const edit = (next: unknown[]) => { setJson(null); put(next); };
  const reorder = (next: unknown[]) => { setRevision((n) => n + 1); edit(next); };
  const patch = (i: number, change: (step: Step) => Step) =>
    edit(steps.map((step, at) => (at === i ? change(step as Step) : step)));
  const swap = (i: number, j: number) => {
    const next = [...steps];
    [next[i], next[j]] = [next[j], next[i]];
    reorder(next);
  };
  const types = [...new Set([...EVENT_TYPES, ...waveformView.annotations.map((e) => e.type)])].sort();
  const error = json === null ? undefined : parseSteps(json).error;

  return (
    <div className="sequence-editor">
      <datalist id="sequence-event-types">
        {types.map((type) => <option key={type} value={type} />)}
      </datalist>
      {saved !== undefined && saved !== null && !Array.isArray(saved) && (
        <div className="finding warning compact">The saved steps are not a list, so none are shown. Adding a step replaces them.</div>
      )}
      <ol className="sequence-steps">
        {steps.map((step, i) => (
          <li key={`${revision}-${i}`} className="sequence-step">
            {isStep(step) ? (
              <>
                <label className="field sequence-type">
                  <span>Step {i + 1}: event type</span>
                  <input list="sequence-event-types" aria-label={`Event type of step ${i + 1}`}
                    value={String(step.type ?? '')}
                    onChange={(e) => patch(i, (old) => ({ ...old, type: e.target.value }))} />
                </label>
                <StepValue step={step} index={i} onChange={(value) => patch(i, (old) => {
                  const { value: _value, ...rest } = old;
                  return value === null ? rest : { ...rest, value };
                })} />
              </>
            ) : <div className="finding warning compact">Step {i + 1} is not an object: <code>{JSON.stringify(step)}</code></div>}
            <div className="button-row sequence-step-actions">
              <button type="button" className="slim" aria-label={`Move step ${i + 1} up`}
                disabled={i === 0} onClick={() => swap(i, i - 1)}>Up</button>
              <button type="button" className="slim" aria-label={`Move step ${i + 1} down`}
                disabled={i === steps.length - 1} onClick={() => swap(i, i + 1)}>Down</button>
              <button type="button" className="slim" aria-label={`Remove step ${i + 1}`}
                onClick={() => reorder(steps.filter((_, at) => at !== i))}>Remove</button>
            </div>
          </li>
        ))}
      </ol>
      {!steps.length && <div className="hint">No steps yet, so nothing matches.</div>}
      <div className="button-row">
        <button type="button" onClick={() => edit([...steps, { type: 'uart_byte' }])}>Add step</button>
      </div>
      <div className="hint">
        A value is compared with the event's byte, MOSI/MISO, address, value or word
        (the first it has). Blank matches any.
      </div>
      <details className="advanced-options">
        <summary>Steps as JSON</summary>
        <div className="advanced-options-body">
          <label className="field">
            <span>Copy or paste the steps</span>
            <textarea aria-label="Sequence steps JSON" rows={5} aria-invalid={Boolean(error)}
              value={json ?? JSON.stringify(steps, null, 1)}
              onChange={(e) => {
                setJson(e.target.value);
                const parsed = parseSteps(e.target.value);
                if (parsed.steps) { setRevision((n) => n + 1); put(parsed.steps); }
              }}
              onBlur={() => { if (!error) setJson(null); }} />
          </label>
          {error && <div role="alert" className="finding error compact">Not applied. {error}</div>}
        </div>
      </details>
    </div>
  );
}
