// Leading + trailing throttle for refreshes driven by high-rate events.
//
// A Live stream publishes capture_complete and waveform_ready once per chunk
// (about 20 a second). Refetching the status, the whole session list and the
// session JSON for every one of them made the backend serve ~50 requests a
// second, and that work delayed the USB reader enough for the SDRAM ring to
// overrun (Live lost 5-20% of its samples while the app was open).

export interface Throttled {
  (): void;
  cancel(): void;
}

/** Run `fn` at most once per `ms`. The first call runs at once; calls inside
 * the window collapse into one run at its end, so the final state is never
 * missed. */
export function throttle(fn: () => void, ms: number): Throttled {
  let last = -Infinity;
  let timer: ReturnType<typeof setTimeout> | null = null;
  const run = () => {
    timer = null;
    last = Date.now();
    fn();
  };
  const call = (() => {
    if (timer) return;
    const wait = last + ms - Date.now();
    if (wait <= 0) run();
    else timer = setTimeout(run, wait);
  }) as Throttled;
  call.cancel = () => {
    if (timer) clearTimeout(timer);
    timer = null;
  };
  return call;
}
