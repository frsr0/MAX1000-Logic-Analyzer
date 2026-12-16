// The bookkeeping every analysis view carries (rate, range, request), for tests that build views by hand.
import type { AnalysisRequest } from '../state/analysisViews';

export const viewMeta = { sampleRate: 1000, range: null, request: { kind: 'spectrum', channel: 'a0' } as AnalysisRequest };
