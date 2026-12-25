// Trigger configuration with explicit hardware / post-capture / unavailable
// labeling driven by the device capability matrix.
import { useApp } from '../state/appStore';
import { api } from '../api/client';
import { waveformView } from '../state/waveformStore';
import { SequenceEditor } from './SequenceEditor';

const EXEC_BADGE: Record<string, { label: string; cls: string }> = {
  hardware: { label: 'HW', cls: 'badge-hw' },
  post_capture: { label: 'post-capture', cls: 'badge-soft' },
  unavailable: { label: 'unavailable', cls: 'badge-na' },
};

export const TRIGGER_LABELS: Record<string, string> = {
  none: 'Immediately',
  pattern: 'Digital pattern',
  generic_pattern: 'Protocol pattern',
  bus_value: 'Bus value',
  uart_byte: 'UART byte',
  spi_byte: 'SPI byte',
  i2c_address: 'I²C address',
  i2c_nack: 'I²C NACK',
  pulse_wider: 'Pulse longer than',
  pulse_narrower: 'Pulse shorter than',
  timeout: 'No activity for',
  glitch: 'Glitch detected',
  sequence: 'Event sequence',
  decoder_error: 'Decoder error',
};

export function TriggerPanel() {
  const { capabilities, captureSettings, setCaptureSettings, activeSession, toast } = useApp();
  const trig = captureSettings.trigger;
  const matrix = capabilities?.trigger_matrix ?? [];

  const setTrig = (t: Partial<typeof trig>) =>
    setCaptureSettings({ trigger: { ...trig, ...t } });

  const exec = matrix.find((m) => m.type === trig.type)?.execution ?? 'unavailable';

  const needsChannels = !['none', 'timeout', 'sequence'].includes(trig.type);
  const needsValue = ['bus_value', 'uart_byte', 'spi_byte', 'i2c_address', 'generic_pattern'].includes(trig.type);
  const needsWidth = ['pulse_wider', 'pulse_narrower', 'timeout', 'glitch'].includes(trig.type);
  const needsPattern = trig.type === 'pattern';
  const needsBaud = trig.type === 'uart_byte';
  const needsOccurrence = ['uart_byte', 'i2c_address', 'i2c_nack', 'spi_byte', 'decoder_error'].includes(trig.type);
  const needsSequence = trig.type === 'sequence';
  const needsTimingQualifier = !['none', 'sequence', 'timeout'].includes(trig.type);
  const occurrence = Math.max(1, trig.occurrence ?? 1);
  // Backend mapping (software_trigger.py / hardware_support.py): character i of
  // the pattern applies to the i-th selected channel; with no channels selected
  // it applies to channel i.
  const patternChars = needsPattern ? String(trig.pattern ?? '').trim().toLowerCase().split('').filter(Boolean) : [];
  const patternLabel = (i: number): string =>
    trig.channels.length === 0 ? `D${i}` : i < trig.channels.length ? `D${trig.channels[i]}` : '?';
  const patternState = (bit: string) => bit === 'x' ? 'x' : bit === '1' ? '1' : '0';
  const patternMismatch = needsPattern && patternChars.length > 0 && trig.channels.length > 0
    && patternChars.length !== trig.channels.length;
  const setPatternBit = (i: number, value: string) => {
    const bits = String(trig.pattern ?? '').trim().toLowerCase().split('');
    while (bits.length <= i) bits.push('x');
    bits[i] = value;
    setTrig({ pattern: bits.join('') });
  };
  const previewSteps: { state: string; text: string }[] = trig.type === 'sequence'
    ? (Array.isArray(trig.sequence_steps) ? trig.sequence_steps : [])
      .map((step) => ({ state: '', text: String(step?.type ?? '?') }))
    : needsPattern
      ? patternChars.map((bit, i) => ({ state: patternState(bit), text: `${patternLabel(i)}=${patternState(bit)}` }))
      : [{ state: '', text: trig.type.replace(/_/g, ' ') }];
  const searchExisting = async (occurrence: number) => {
    try {
      const query = { ...trig, occurrence };
      const r = await api.triggerSearch(activeSession!.id, query, undefined, true);
      if (r.sample == null) toast('warning', `No match for occurrence ${occurrence}`);
      else {
        setTrig({ occurrence });
        waveformView.jumpTo(r.sample);
        const scope = r.scopes?.[0];
        if (scope) waveformView.setView(scope.start_sample, scope.end_sample);
        toast('success', scope
          ? `Match ${occurrence}; scoped decoder to ${scope.event_count} event(s)`
          : `Match ${occurrence} at sample ${r.sample}`);
      }
    } catch (e: any) { toast('error', e.message); }
  };

  return (
    <div className="panel-body">
      <label className="field">
        <span>Start capture when</span>
        <select value={trig.type} onChange={(e) => {
          const t = e.target.value;
          const ex = matrix.find((m) => m.type === t)?.execution ?? 'unavailable';
          setTrig({ type: t, execution: ex as any });
        }}>
          {matrix.map((m) => (
            <option key={m.type} value={m.type} disabled={m.execution === 'unavailable'}>
              {TRIGGER_LABELS[m.type] ?? m.type.replace(/_/g, ' ')}
            </option>
          ))}
        </select>
      </label>
      {trig.type !== 'none' && (
        <div className={`badge ${EXEC_BADGE[exec].cls}`}>
          {exec === 'hardware' ? 'Supported in hardware'
            : exec === 'post_capture' ? 'Post-capture only (software search)'
            : 'Unavailable on this device'}
        </div>
      )}
      {trig.type !== 'none' && (
        <div className="trigger-preview" aria-label="Trigger preview">
          <span className="trigger-preview-title">Preview</span>
          <div className="trigger-preview-track">
            {previewSteps.slice(0, 16).map((step, index: number) => (
              <span key={`${step.text}-${index}`} title={step.text}
                className={`trigger-preview-step ${step.state === '1' ? 'high' : step.state === '0' ? 'low' : ''}`}>
                {step.state || '•'}
              </span>
            ))}
          </div>
          <span className="hint">{previewSteps.length > 16
            ? `${previewSteps.length} steps; first 16 shown`
            : previewSteps.map((step) => step.text).join(needsPattern ? ' · ' : ' → ')}</span>
        </div>
      )}
      {patternMismatch && (
        <div className="finding warning compact">
          The pattern has {patternChars.length} bit{patternChars.length === 1 ? '' : 's'} but {trig.channels.length} channel{trig.channels.length === 1 ? ' is' : 's are'} selected.
          Bits pair with the selected channels in order (D{trig.channels.join(', D')}).
        </div>
      )}
      {trig.type !== 'none' && (
        <h4 className="panel-step">What to match</h4>
      )}
      {needsChannels && (
        <div className="field">
          <span>{trig.type === 'generic_pattern' ? 'Input lines for this protocol' : 'Input channels'}</span>
          <div className="bus-members">
            {Array.from({ length: capabilities?.digital_channels ?? 16 }, (_, i) => (
              <label key={i} className="chip">
                <input type="checkbox" checked={trig.channels.includes(i)} aria-label={`Trigger on D${i}`}
                  disabled={trig.type === 'generic_pattern' && !trig.channels.includes(i) && trig.channels.length >= (capabilities?.digital_channels ?? 16)}
                  onChange={(e) => setTrig({
                    channels: e.target.checked
                      ? [...trig.channels, i].sort((a, b) => a - b)
                      : trig.channels.filter((c) => c !== i),
                  })} />
                D{i}
              </label>
            ))}
          </div>
          {trig.type === 'generic_pattern' && (
            <div className="hint">All selected lines are refined in software.</div>
          )}
        </div>
      )}
      {needsPattern && (
        <div className="field">
          <span>Pattern bits (1, 0 or x per selected channel)</span>
          {trig.channels.length > 0 ? (
            <div className="pattern-toggles">
              {trig.channels.map((ch, i) => {
                const bit = patternState(patternChars[i] ?? 'x');
                return (
                  <div key={ch} className="pattern-toggle-row">
                    <span className="mono">D{ch}</span>
                    <div className="seg-toggle" role="group" aria-label={`Pattern bit for D${ch}`}>
                      {([['1', 'high'], ['0', 'low'], ['x', "don't care"]] as const).map(([v, word]) => (
                        <button key={v} type="button" className={`seg ${bit === v ? 'active' : ''}`}
                          aria-pressed={bit === v} aria-label={`D${ch} ${word}`}
                          onClick={() => setPatternBit(i, v)}>{v}</button>
                      ))}
                    </div>
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="hint">No input channels selected: bit n applies to channel Dn. Select channels above to set each one.</div>
          )}
          <details className="advanced-options">
            <summary>Edit pattern as text</summary>
            <div className="advanced-options-body">
              <label className="field">
                <span>Bit pattern (1, 0, or x per channel)</span>
                <input value={trig.pattern ?? ''} placeholder="1x0x"
                  onChange={(e) => setTrig({ pattern: e.target.value })} />
              </label>
            </div>
          </details>
        </div>
      )}
      {needsValue && (
          <label className="field">
            <span>Value to match (hex)</span>
          <input value={trig.value != null ? trig.value.toString(16) : ''}
            placeholder="3c"
            onChange={(e) => setTrig({ value: parseInt(e.target.value, 16) || 0 })} />
        </label>
      )}
      {needsWidth && (
          <label className="field">
            <span>Pulse width (µs)</span>
          <input type="number" step="0.1"
            value={trig.width_s != null ? trig.width_s * 1e6 : 1}
            onChange={(e) => setTrig({ width_s: Number(e.target.value) / 1e6 })} />
        </label>
      )}
      {needsBaud && (
        <label className="field">
          <span>Baud</span>
          <input type="number" value={trig.baud ?? 115200}
            onChange={(e) => setTrig({ baud: Number(e.target.value) })} />
        </label>
      )}
      {trig.type === 'generic_pattern' && (
        <details className="advanced-options">
          <summary>Advanced protocol matching</summary>
          <div className="advanced-options-body">
          <label className="field">
            <span>Protocol preset</span>
            <select value={trig.clock_source === 'internal_baud' ? 'uart' : trig.start_mode === 'none' ? 'parallel' : 'spi'}
              onChange={(e) => {
                const preset = e.target.value;
                if (preset === 'uart') setTrig({ clock_source: 'internal_baud', start_mode: 'edge_on_channel', clock_edge: 'rising', frame_width: 8, bit_order: 'lsb_first' });
                else if (preset === 'spi') setTrig({ clock_source: 'external_edge', start_mode: 'edge_on_channel', clock_edge: 'rising', frame_width: 8, bit_order: 'msb_first' });
                else setTrig({ clock_source: 'external_edge', start_mode: 'none', frame_width: 16, bit_order: 'msb_first' });
              }}>
              <option value="uart">UART</option><option value="spi">SPI</option><option value="parallel">Parallel bus</option>
            </select>
          </label>
          <label className="field"><span>Clock channel</span><input type="number" min={0} max={15} value={trig.clock_channel ?? 0} onChange={(e) => setTrig({ clock_channel: Number(e.target.value) })} /></label>
          <label className="field"><span>Clock source</span><select value={trig.clock_source ?? 'external_edge'} onChange={(e) => setTrig({ clock_source: e.target.value as any })}><option value="internal_baud">Internal baud</option><option value="external_edge">External edge</option></select></label>
          <label className="field"><span>Clock edge</span><select value={trig.clock_edge ?? 'rising'} onChange={(e) => setTrig({ clock_edge: e.target.value as any })}><option value="rising">Rising</option><option value="falling">Falling</option></select></label>
          <label className="field"><span>Baud</span><input type="number" min={1} value={trig.baud ?? 115200} onChange={(e) => setTrig({ baud: Number(e.target.value) })} /></label>
          <label className="field"><span>Frame width (bits)</span><input type="number" min={1} max={32} value={trig.frame_width ?? 8} onChange={(e) => setTrig({ frame_width: Math.max(1, Math.min(32, Number(e.target.value))) })} /></label>
          <label className="field"><span>Match mask (hex)</span><input value={(trig.match_mask ?? 0xFFFFFFFF).toString(16)} onChange={(e) => setTrig({ match_mask: parseInt(e.target.value, 16) || 0 })} /></label>
          <label className="field"><span>Bit order</span><select value={trig.bit_order ?? 'lsb_first'} onChange={(e) => setTrig({ bit_order: e.target.value as any })}><option value="lsb_first">LSB first</option><option value="msb_first">MSB first</option></select></label>
          <label className="field"><span>Start channel</span><input type="number" min={0} max={15} value={trig.start_channel ?? 0} onChange={(e) => setTrig({ start_channel: Number(e.target.value) })} /></label>
          <label className="field"><span>Start condition</span><select value={trig.start_mode ?? 'edge_on_channel'} onChange={(e) => setTrig({ start_mode: e.target.value as any })}><option value="edge_on_channel">Edge on channel</option><option value="none">None</option></select></label>
          <label className="field"><span>Start polarity</span><select value={trig.start_polarity ?? 0} onChange={(e) => setTrig({ start_polarity: Number(e.target.value) })}><option value={0}>Falling / low</option><option value={1}>Rising / high</option></select></label>
          </div>
        </details>
      )}
      {needsOccurrence && (
        <label className="field">
          <span>Match occurrence</span>
          <input type="number" min={1} step={1} value={trig.occurrence ?? 1}
            onChange={(e) => setTrig({ occurrence: Math.max(1, Number(e.target.value)) })} />
        </label>
      )}
      {capabilities && !capabilities.supports_pre_trigger && trig.type !== 'none' && (
        <div className="hint">The capture starts at the trigger.</div>
      )}
      {capabilities?.supports_pre_trigger && trig.type !== 'none' && (
        <>
          <label className="field">
            <span>Trigger position: {trig.position_pct.toFixed(0)} %</span>
            <input type="range" min={0} max={90} value={trig.position_pct}
              onChange={(e) => {
                const pct = Number(e.target.value);
                setTrig({
                  position_pct: pct,
                  pre_trigger_samples: Math.floor(captureSettings.num_samples * pct / 100),
                });
              }} />
          </label>
          <div className="hint">
            pre-trigger {trig.pre_trigger_samples.toLocaleString()} samples /
            post-trigger {(captureSettings.num_samples - trig.pre_trigger_samples).toLocaleString()}
          </div>
        </>
      )}
      {needsTimingQualifier && <details className="advanced-options">
        <summary>Timing and repeat rules</summary>
        <div className="advanced-options-body">
        <label className="field">
          <span>Minimum duration (µs)</span>
          <input type="number" min={0} step={0.1}
            value={trig.min_duration_s != null ? trig.min_duration_s * 1e6 : ''}
            onChange={(e) => setTrig({ min_duration_s: e.target.value ? Number(e.target.value) / 1e6 : null })} />
        </label>
        <label className="field">
          <span>Maximum duration (µs)</span>
          <input type="number" min={0} step={0.1}
            value={trig.max_duration_s != null ? trig.max_duration_s * 1e6 : ''}
            onChange={(e) => setTrig({ max_duration_s: e.target.value ? Number(e.target.value) / 1e6 : null })} />
        </label>
        <label className="field">
          <span>Consecutive matching samples</span>
          <input type="number" min={1} step={1} value={trig.consecutive ?? 1}
            onChange={(e) => setTrig({ consecutive: Math.max(1, Number(e.target.value)) })} />
        </label>
        <label className="field">
          <span>Holdoff after match (µs)</span>
          <input type="number" min={0} step={0.1}
            value={trig.holdoff_s != null ? trig.holdoff_s * 1e6 : ''}
            onChange={(e) => setTrig({ holdoff_s: e.target.value ? Number(e.target.value) / 1e6 : null })} />
        </label>
        <label className="field checkbox">
          <input type="checkbox" checked={Boolean(trig.rearm)}
            onChange={(e) => setTrig({ rearm: e.target.checked })} />
          <span>Re-arm for repeated captures</span>
        </label>
        </div>
      </details>}
      {needsSequence && (
        <div className="field">
          <div className="hint">
            Not a hardware trigger: the capture does not wait for the sequence. After a
            capture in a one-shot mode, the trigger marker is put on the first place the
            steps occur in order, once a decoder on that capture has finished. Live modes
            do not apply it.
          </div>
          <SequenceEditor steps={trig.sequence_steps}
            onChange={(sequence_steps) => setTrig({ sequence_steps })} />
          <label className="field">
            <span>Sequence window (us)</span>
            <input type="number" min={0} step={0.1}
              value={(trig.window_s ?? 0) * 1e6}
              onChange={(e) => setTrig({ window_s: Number(e.target.value) / 1e6 })} />
          </label>
          <div className="hint">Every step must start within this time of the first; 0 means no limit.</div>
        </div>
      )}
      {activeSession && exec === 'post_capture' && (
        <>
        <h4 className="panel-step">Test on loaded capture</h4>
        <div className="button-row wrap">
          {!needsSequence && <button onClick={() => searchExisting(Math.max(1, occurrence - 1))}
            disabled={occurrence <= 1}>Previous match</button>}
          <button onClick={() => searchExisting(occurrence)}>Search existing capture</button>
          {!needsSequence && <button onClick={() => searchExisting(occurrence + 1)}>Next match</button>}
        </div>
        </>
      )}
    </div>
  );
}
