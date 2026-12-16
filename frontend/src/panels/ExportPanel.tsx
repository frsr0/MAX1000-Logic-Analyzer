// Exports: CSV/JSON/VCD/NPZ/HTML report + PNG screenshot of the canvas.
import { useEffect, useState } from 'react';
import { downloadExport } from '../api/client';
import { useApp } from '../state/appStore';
import { waveformView } from '../state/waveformStore';
import { NoSession } from './NoSession';

export function ExportPanel() {
  const { activeSession, decoderTypes, toast } = useApp();
  const [, force] = useState(0);
  // The selection lives in waveformView, outside React: re-render so
  // "Selection CSV" enables as soon as a range is dragged.
  useEffect(() => waveformView.subscribe(() => force((n) => n + 1)), []);
  if (!activeSession) return <NoSession />;

  const dl = async (format: string, body: unknown = {}) => {
    try {
      await downloadExport(activeSession.id, format, body);
      toast('success', `${format.toUpperCase()} export downloaded`);
    } catch (e: any) {
      toast('error', `Export failed: ${e.message}`);
    }
  };

  const screenshot = () => {
    const canvas = document.querySelector<HTMLCanvasElement>('.waveform-canvas');
    if (!canvas) { toast('warning', 'No waveform canvas visible'); return; }
    canvas.toBlob((blob) => {
      if (!blob) return;
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `${activeSession.name.replace(/\W+/g, '_')}.png`;
      a.click();
      URL.revokeObjectURL(a.href);
    });
  };

  const sel = waveformView.selectionStart !== null && waveformView.selectionEnd !== null
    ? [Math.floor(Math.min(waveformView.selectionStart, waveformView.selectionEnd)),
       Math.ceil(Math.max(waveformView.selectionStart, waveformView.selectionEnd))]
    : null;
  const doneDecoders = activeSession.decoders.filter((d) => d.status === 'done');
  const history = [...activeSession.exports].reverse().slice(0, 12);

  return (
    <div className="panel-body">
      <h4 className="export-group-title">Data</h4>
      <div className="export-grid">
        <button onClick={() => dl('csv', { start: 0, end: -1 })}>Raw samples CSV</button>
        <button disabled={!sel}
          title={sel ? 'Export the selected range as CSV' : 'Select a range on the waveform first'}
          onClick={() => sel && dl('csv', { start: sel[0], end: sel[1] })}>Selection CSV</button>
        <button onClick={() => dl('json', { include_raw: true })}>JSON session</button>
        <button onClick={() => dl('npz')}>NumPy NPZ</button>
      </div>
      {!sel && <div className="hint">Select a range on the waveform first to export just that range.</div>}
      <h4 className="export-group-title">For other tools</h4>
      <div className="export-grid">
        <button onClick={() => dl('vcd', {})}>VCD (digital)</button>
        <button onClick={() => dl('pulseview', {})}>PulseView-compatible VCD</button>
      </div>
      <h4 className="export-group-title">Reports</h4>
      <div className="export-grid">
        <button onClick={() => dl('report')}>HTML report</button>
        <button onClick={() => dl('pdf')}>PDF report</button>
        <button onClick={screenshot}>PNG screenshot</button>
      </div>
      {doneDecoders.length > 0 && (
        <>
          <h4 className="export-group-title">Decoded</h4>
          <div className="export-grid">
            {doneDecoders.map((d) => (
              <button key={d.id}
                onClick={() => dl('csv', { decoder_instance: d.id })}>
                Decoded CSV: {d.name || decoderTypes.find((t) => t.id === d.decoder_id)?.name || d.decoder_id}
              </button>
            ))}
          </div>
        </>
      )}
      <h4>Export history</h4>
      {history.length === 0 ? (
        <div className="hint">No exports yet.</div>
      ) : (
        <table className="data-table">
          <thead><tr><th>when</th><th>format</th><th>file</th></tr></thead>
          <tbody>
            {history.map((e) => (
              <tr key={e.id}>
                <td>{new Date(e.timestamp * 1000).toLocaleTimeString()}</td>
                <td>{e.format}</td>
                <td className="mono">{e.filename}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
