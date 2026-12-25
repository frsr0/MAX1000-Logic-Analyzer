import type { Persistence } from '../api/client';
import type { PersistenceSettings } from '../panels/charts/persistenceData';

export const settings = (extra: Partial<PersistenceSettings> = {}): PersistenceSettings => ({ channel: 'a0',
  trigger: '', edge: 'rising', beforeMs: '', afterMs: '', level: '', fade: '5', ...extra });

export const answer = (extra: Partial<Persistence> = {}): Persistence => ({ channel: 'a0', trigger: 'a0', edge: 'rising',
  kind: 'analog', units: 'V', trigger_units: 'V', before_s: 0.001, after_s: 0.002, period_s: 0.001, bins_x: 2, bins_y: 2,
  v_min: -1, v_max: 1, level: 0, hysteresis: 0.1, triggers: 2, passes: 2, skipped: 0, grid: [[2, 2], [0, 0]],
  clipped_low: 0, clipped_high: 0, data_min: -0.5, data_max: 0.5, too_short: false, data_s: 10, next: 50, armed: false,
  gap: false, restarted: false, tracked: true, stream_gaps: null, ...extra });
