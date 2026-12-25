// The timing-margin sweep's axes, values, summary lines and CSV.
import type { GeneratorConfig, SweepAxis, SweepCell, SweepField, SweepStatus } from '../api/types';

export const MAX_CELLS = 256;
export const MAX_RUNS = 2000;
const DECODED = ['uart', 'rs485', 'i2c', 'spi', 'swd'];

export type ValueMode = 'linear' | 'factor2' | 'list';
export interface AxisForm {
  field: SweepField | '';
  mode: ValueMode;
  from: number;
  to: number;
  steps: number;
  list: string;
}
export interface SweepForm {
  x: AxisForm;
  y: AxisForm;
  repeats: number;
  keep: 'failures' | 'all' | 'none';
  rate: string;          // capture rate in Hz; blank: chosen per cell
}

export const axis = (field: SweepField | '', rest: Partial<AxisForm> = {}): AxisForm => ({
  field, mode: 'linear', from: 0, to: 0, steps: 5, list: '', ...rest,
});

export function baudName(protocol: string): string {
  if (protocol === 'spi') return 'SPI clock (Hz)';
  if (protocol === 'i2c') return 'I2C speed (Hz)';
  if (protocol === 'swd') return 'SWCLK (Hz)';
  return 'Sender baud';
}

export function fieldName(field: SweepField, protocol: string): string {
  if (field === 'baud') return baudName(protocol);
  if (field === 'rx_error_pct') return 'Receiver baud error (%)';
  if (field === 'capture_rate') return 'Capture rate (Hz)';
  return field === 'data_len' ? 'Payload length (bytes)' : 'Payload pattern (hex)';
}

/** The axes that have an effect on a protocol; none when it cannot be judged. */
export function sweepFields(protocol: string, mock: boolean): SweepField[] {
  if (!DECODED.includes(protocol)) return [];
  const fields: SweepField[] = ['baud'];
  if (protocol === 'uart' || protocol === 'rs485') fields.push('rx_error_pct');
  fields.push('capture_rate');
  // On hardware an I2C loopback reads the sensor, whatever the payload is.
  if (protocol !== 'swd' && (protocol !== 'i2c' || mock)) fields.push('data_len', 'data_hex');
  return fields;
}

/** Values an axis starts with when its field is picked. */
export function axisFor(field: SweepField | '', cfg: GeneratorConfig): AxisForm {
  if (field === 'rx_error_pct') return axis(field, { from: -6, to: 6, steps: 13 });
  if (field === 'baud') {
    return axis(field, { mode: 'factor2', from: Math.round(cfg.baud / 2), to: cfg.baud * 4 });
  }
  if (field === 'capture_rate') return axis(field, { mode: 'factor2', from: 1_000_000, to: 8_000_000 });
  if (field === 'data_len') return axis(field, { from: 1, to: 16, steps: 4 });
  if (field === 'data_hex') return axis(field, { mode: 'list', list: '55, 00, ff' });
  return axis(field);
}

export function defaultForm(cfg: GeneratorConfig): SweepForm {
  const serial = cfg.protocol === 'uart' || cfg.protocol === 'rs485';
  return {
    x: axisFor(serial ? 'rx_error_pct' : 'baud', cfg),
    y: axisFor(serial ? 'baud' : '', cfg),
    repeats: 5, keep: 'failures', rate: '',
  };
}

/** The values an axis stands for, or what is wrong with it. */
export function axisValues(form: AxisForm): { values: (number | string)[]; problem: string } {
  const bad = (problem: string) => ({ values: [], problem });
  if (form.field === 'data_hex') {
    const values = form.list.split(',').map((item) => item.replace(/\s/g, '').toLowerCase()).filter(Boolean);
    if (!values.length || values.some((v) => !/^([0-9a-f]{2})+$/.test(v))) return bad('Type patterns as hex bytes, such as 55, a5a5');
    return { values, problem: '' };
  }
  const round = (v: number) => (form.field === 'rx_error_pct' ? Math.round(v * 100) / 100 : Math.round(v));
  let values: number[] = [];
  if (form.mode === 'list') {
    values = form.list.split(/[,;\s]+/).filter(Boolean).map(Number);
    if (!values.length || values.some((v) => !Number.isFinite(v))) return bad('Type numbers separated by commas');
  } else if (form.mode === 'factor2') {
    if (!(form.from > 0) || !(form.to >= form.from)) return bad('Factor of two needs 0 < from <= to');
    for (let v = form.from; v <= form.to * 1.001 && values.length <= MAX_CELLS; v *= 2) values.push(v);
  } else {
    if (!Number.isInteger(form.steps) || form.steps < 1 || form.steps > MAX_CELLS) return bad(`Steps: 1 to ${MAX_CELLS}`);
    values = Array.from({ length: form.steps }, (_, i) => (
      form.steps === 1 ? form.from : form.from + (form.to - form.from) * i / (form.steps - 1)));
  }
  return { values: [...new Set(values.map(round))], problem: '' };
}

export interface SweepPlan { axes: SweepAxis[]; cells: number; captures: number; problem: string }

export function planSweep(form: SweepForm): SweepPlan {
  const used = [form.x, form.y].filter((a) => a.field);
  const made = used.map((a) => ({ field: a.field as SweepField, ...axisValues(a) }));
  const cells = made.reduce((n, a) => n * a.values.length, 1);
  // Cells that differ only in the receiver's error share their captures.
  const captures = made.reduce((n, a) => (a.field === 'rx_error_pct' ? n : n * a.values.length), 1) * form.repeats;
  let problem = made.find((a) => a.problem)?.problem ?? '';
  if (!problem && !used.length) problem = 'Choose an axis';
  else if (!problem && used.length === 2 && used[0].field === used[1].field) problem = 'The two axes must differ';
  else if (!problem && cells > MAX_CELLS) problem = `${cells} cells: the limit is ${MAX_CELLS}`;
  else if (!problem && !(Number.isInteger(form.repeats) && form.repeats >= 1 && form.repeats <= 20)) problem = 'Repeats: 1 to 20';
  else if (!problem && cells * form.repeats > MAX_RUNS) problem = `${cells * form.repeats} runs: the limit is ${MAX_RUNS}`;
  else if (!problem && form.rate && !(Number(form.rate) > 0)) problem = 'Capture rate: a number of Hz, or blank';
  return { axes: made.map(({ field, values }) => ({ field, values })), cells, captures, problem };
}

export function valueText(field: SweepField, value: number | string): string {
  if (field === 'rx_error_pct') return `${Number(value) > 0 ? '+' : ''}${value} %`;
  if (field === 'data_len') return `${value} B`;
  if (field === 'data_hex') return String(value).length > 12 ? `${String(value).slice(0, 12)}…` : String(value);
  return Number(value).toLocaleString('en-US');
}

export function cellText(cell: SweepCell): string {
  if (cell.status === 'not_possible') return 'n/a';
  if (!cell.runs) return '–';
  return `${cell.passes}/${cell.runs}${cell.errors ? ' !' : ''}`;
}

const STATUS_WORDS: Record<SweepCell['status'], string> = {
  ok: 'passed', marginal: 'marginal', fail: 'failed', error: 'error', not_possible: 'not possible', not_run: 'not run',
};

export function cellLabel(sweep: SweepStatus, cell: SweepCell): string {
  const where = sweep.axes.map((a, i) => (
    `${fieldName(a.field, sweep.protocol)} ${valueText(a.field, a.values[i ? cell.y : cell.x])}`)).join(', ');
  const runs = cell.runs ? `, ${cell.passes} of ${cell.runs} passed` : '';
  return `${where}: ${STATUS_WORDS[cell.status]}${runs}`;
}

/** What the grid says: the receiver error each row works over, or how many cells passed. */
export function summaryLines(sweep: SweepStatus): string[] {
  const at = sweep.axes.findIndex((a) => a.field === 'rx_error_pct');
  const measured = sweep.cells.filter((c) => c.runs > 0);
  if (!measured.length) return [];
  if (at < 0) {
    return [`${measured.filter((c) => c.status === 'ok').length} of ${measured.length} cells passed every run`];
  }
  const other = sweep.axes[1 - at];
  const errors = sweep.axes[at].values.map(Number);
  return (other ? other.values : [null]).flatMap((value, index) => {
    const row = measured.filter((c) => !other || (at ? c.x : c.y) === index)
      .sort((a, b) => a.requested.rx_error_pct - b.requested.rx_error_pct);
    if (!row.length) return [];
    const name = !other ? '' : other.field === 'baud'
      ? `${Number(value).toLocaleString('en-US')} ${sweep.protocol === 'uart' || sweep.protocol === 'rs485' ? 'baud' : 'Hz'}: `
      : `${valueText(other.field, value as number | string)}: `;
    // The unbroken run of passing cells around the one nearest no error.
    const closest = row.reduce((best, c) => (
      Math.abs(c.requested.rx_error_pct) < Math.abs(row[best].requested.rx_error_pct) ? row.indexOf(c) : best), 0);
    if (row[closest].status !== 'ok') {
      return [`${name}does not pass every run at ${valueText('rx_error_pct', row[closest].requested.rx_error_pct)}`];
    }
    let low = closest;
    let high = closest;
    while (row[low - 1]?.status === 'ok') low -= 1;
    while (row[high + 1]?.status === 'ok') high += 1;
    const from = row[low].requested.rx_error_pct;
    const to = row[high].requested.rx_error_pct;
    // A limit at the end of what was tested is not a limit found.
    const open = [from === Math.min(...errors) ? 'lower' : '', to === Math.max(...errors) ? 'upper' : ''].filter(Boolean);
    const edge = open.length ? ` (no ${open.join(' or ')} limit found)` : '';
    return [`${name}works from ${valueText('rx_error_pct', from)} to ${valueText('rx_error_pct', to)}${edge}`];
  });
}

export function sweepCsv(sweep: SweepStatus): string {
  const quote = (v: unknown) => {
    const text = v === null || v === undefined ? '' : String(v);
    return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  const head = [...sweep.axes.map((a) => a.field), 'requested_baud', 'actual_baud', 'rx_error_pct', 'rx_baud',
    'requested_capture_rate', 'actual_capture_rate', 'data_len', 'runs', 'passes', 'errors', 'status', 'detail', 'session_id'];
  // The two axis columns are named apart from the rate columns they may repeat.
  const rows = sweep.cells.map((c) => [
    ...sweep.axes.map((a, i) => a.values[i ? c.y : c.x]),
    c.requested.baud, c.actual.baud, c.requested.rx_error_pct, c.actual.rx_baud,
    c.requested.capture_rate, c.actual.capture_rate, c.requested.data_len,
    c.runs, c.passes, c.errors, c.status, c.detail, c.session_id]);
  const titles = head.map((h, i) => (i < sweep.axes.length ? `axis_${h}` : h));
  return [titles, ...rows].map((row) => row.map(quote).join(',')).join('\n') + '\n';
}
