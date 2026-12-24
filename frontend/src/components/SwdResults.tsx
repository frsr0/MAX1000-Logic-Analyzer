import type { SwdReport, SwdReportRow } from '../api/types';
import { hex } from './swd';

const good = (row: SwdReportRow) => row.status === 'ok' && row.complete && row.parity_ok !== false;

const STUCK_LOW = 'SWDIO stays low: pull-up missing or line held';

function headline({ rows }: SwdReport): string {
  if (rows.some((row) => row.status === 'stuck_low')) return `${STUCK_LOW}.`;
  const ok = rows.filter(good).length;
  if (ok === rows.length) return `All ${rows.length} requests were acknowledged OK.`;
  if (rows.every((row) => row.status === 'no_answer')) return 'No target answered.';
  return `${ok} of ${rows.length} requests were acknowledged OK.`;
}

function answer(row: SwdReportRow): string {
  switch (row.status) {
    case 'wait': return 'WAIT';
    case 'fault': return 'FAULT';
    case 'no_answer':
      return !row.ap && !row.read && row.addr === 0xc
        ? 'no target answered (normal: a TARGETSEL write is never acknowledged)' : 'no target answered';
    case 'stuck_low': return STUCK_LOW;
    case 'bad_ack': return `invalid ACK ${hex(row.ack!, 1)}`;
    case 'not_decoded': return 'not in the capture';
    default:
      if (!row.complete) return 'OK, but the capture ended before the data did';
      if (!row.read) return 'OK';
      return `OK, value ${hex(row.value!, 8)}, parity ${row.parity_ok ? 'OK' : 'ERROR'}`;
  }
}

/** One line per request: what was asked and what came back. */
export function SwdResults({ report, passed, detail }: { report: SwdReport; passed: boolean; detail: string }) {
  const allGood = report.rows.every(good);
  const missing = report.rows.filter((row) => row.status === 'not_decoded').length;
  return (
    <div className={`finding swd-results ${!passed ? 'error' : allGood ? 'info' : 'warning'}`} role="status">
      <strong>{report.simulated && 'SIMULATED · '}{headline(report)}</strong>
      <ol>
        {report.rows.map((row, index) => (
          <li key={index}>
            {row.read ? 'Read' : 'Write'} {row.ap ? 'AP' : 'DP'} {hex(row.addr, 1)} {row.register}
            {!row.read && <> = <code>{hex(row.data!, 8)}</code></>}: <strong>{answer(row)}</strong>
            {row.dpidr && (
              <div className="hint">
                Designer {hex(row.dpidr.designer, 3)}{row.dpidr.designer_name && ` (${row.dpidr.designer_name})`},
                {' '}part {hex(row.dpidr.part, 2)}, version {row.dpidr.version}, revision {row.dpidr.revision}
              </div>
            )}
          </li>
        ))}
      </ol>
      {missing > 0 && (
        <div>
          {missing} of {report.requests} requests are not in the capture: it is too short for them all, or they
          could not be decoded.
        </div>
      )}
      <div className="hint">{detail}</div>
    </div>
  );
}
