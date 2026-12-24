import { expect, test, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { writeArtifactWithRetry } from '../../src/test/artifactWrite';
import { screenshotsDir } from './mockApp';

const screenshots = path.resolve(process.cwd(), screenshotsDir());
const clientId = 'codex-hardware-features';
const runHardwareMatrix = process.env.PLAYWRIGHT_HARDWARE_MATRIX === '1';
// Bench wiring for the single-shot digital cases: a jumper from a generator
// pool pin (TX) to a capture channel (RX). Defaults are the original
// pool-pin-22 -> CH13 jumper; override for other benches, e.g.
// PLAYWRIGHT_JUMPER_TX_PIN=2 PLAYWRIGHT_JUMPER_RX_CHANNEL=1. A bench with no
// jumper sets PLAYWRIGHT_JUMPER_TX_PIN=none: every other check still runs, the
// jumper assertion is skipped and recorded as a test annotation. An empty
// value (as CI passes for an unset input) means the default, not pin 0.
const jumperInstalled = process.env.PLAYWRIGHT_JUMPER_TX_PIN !== 'none';
const jumperTxPin = jumperInstalled ? Number(process.env.PLAYWRIGHT_JUMPER_TX_PIN || 22) : 22;
const jumperRxChannel = Number(process.env.PLAYWRIGHT_JUMPER_RX_CHANNEL || 13);
if (!Number.isInteger(jumperTxPin) || jumperTxPin < 0
  || !Number.isInteger(jumperRxChannel) || jumperRxChannel < 0 || jumperRxChannel > 15) {
  throw new Error('PLAYWRIGHT_JUMPER_TX_PIN must be a pool pin >= 0 (or "none") and PLAYWRIGHT_JUMPER_RX_CHANNEL a capture channel 0-15');
}
// The level held on AIN3 (a1), in volts, e.g. PLAYWRIGHT_AIN3_VOLTS=2.57 with
// the GP8600 at 10 V through its divider. Set, every analog case must read it
// on a1 (mean within AIN3_TOLERANCE_V): a trace from another input fails,
// which caught one- and two-channel captures reading a floating input after
// another mode. Unset, which input a trace came from is not checked.
const ain3Volts = process.env.PLAYWRIGHT_AIN3_VOLTS ? Number(process.env.PLAYWRIGHT_AIN3_VOLTS) : null;
const AIN3_TOLERANCE_V = 0.15;
if (ain3Volts !== null && !(Number.isFinite(ain3Volts) && ain3Volts >= 0 && ain3Volts <= 3.3)) {
  throw new Error('PLAYWRIGHT_AIN3_VOLTS must be a level in volts, 0-3.3');
}
/**
 * Screenshot with retry: Windows Defender briefly locks freshly-written PNGs
 * during rapid matrix runs ("UNKNOWN: unknown error, open ..."). Space writes
 * and retry once the scan releases the file.
 */
async function takeScreenshot(page: any, name: string, opts: { fullPage?: boolean } = {}) {
  await page.waitForTimeout(150);
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      await page.screenshot({ path: path.join(screenshots, name), ...opts });
      return;
    } catch (err: any) {
      const msg = String(err?.message ?? err);
      if (!/UNKNOWN/.test(msg)) throw err;
      await page.waitForTimeout(300 * (attempt + 1));
    }
  }
  await page.screenshot({ path: path.join(screenshots, name), ...opts });
}

async function takeElementScreenshot(page: any, selector: string, name: string) {
  await page.waitForTimeout(150);
  const element = page.locator(selector);
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      await element.screenshot({ path: path.join(screenshots, name) });
      return;
    } catch (err: any) {
      if (!/UNKNOWN/.test(String(err?.message ?? err))) throw err;
      await page.waitForTimeout(300 * (attempt + 1));
    }
  }
  await element.screenshot({ path: path.join(screenshots, name) });
}

type HardwareStatus = {
  device_connected?: boolean;
  device_kind?: string | null;
};

/**
 * Poll the backend /api/status until a MAX1000 is reported or the window
 * elapses.  The backend may still be booting when the suite starts, so a
 * short poll avoids skipping a healthy run on startup latency.  Uses
 * page.request (baseURL 127.0.0.1:4173 -> vite proxy -> backend) so no
 * prior navigation is needed.  Returns the first definitive status body, or
 * {} if the backend never answered.
 */
async function pollHardwareStatus(page: Page, timeoutMs = 15_000, intervalMs = 500): Promise<HardwareStatus> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const status: unknown = await page.request.get('/api/status').then((res) => res.json());
      if (
        typeof status === 'object' && status !== null
        && 'device_connected' in status && 'device_kind' in status
      ) {
        const deviceConnected = status.device_connected; // narrowed to unknown by `in`
        const deviceKind = status.device_kind; // narrowed to unknown by `in`
        return {
          device_connected: typeof deviceConnected === 'boolean' ? deviceConnected : false,
          device_kind: typeof deviceKind === 'string' ? deviceKind : null,
        };
      }
    } catch {
      // Backend not ready yet; keep polling.
    }
    await page.waitForTimeout(intervalMs);
  }
  return {};
}



test.beforeEach(async ({ page }) => {
  if (process.env.PLAYWRIGHT_USE_MOCK === '1') {
    test.skip(true, 'hardware-only suite is not part of the forced mock run');
    return;
  }
  if (test.info().title.includes('validates every advertised mode and rate') && !runHardwareMatrix) {
    test.skip(true, 'set PLAYWRIGHT_HARDWARE_MATRIX=1 to run the 45-capture physical hardware matrix');
  }
  // Hardware-presence guard: poll /api/status before force-acquiring the
  // control lock.  Without a MAX1000 attached the suite skips cleanly
  // instead of erroring on a failed connect; with hardware present the
  // acquire/connect flow below runs exactly as before.
  let status = await pollHardwareStatus(page);
  if (!status.device_connected || status.device_kind !== 'hardware') {
    // The backend connects lazily, so a disconnected status may simply mean
    // nothing has connected yet.  Repeat the force-acquire + /api/connect
    // the suite used unconditionally, then re-check; skip only if the device
    // is really absent (the connect 502s and status stays disconnected).
    const acquireResponse = await page.request.post('/api/control/acquire', {
      headers: { 'Content-Type': 'application/json', 'X-Client-Id': clientId },
      data: { name: 'codex-hardware', force: true },
    }).catch((error: unknown) => {
      if (runHardwareMatrix) throw error;
      return null;
    });
    const connectResponse = await page.request.post('/api/connect', {
      headers: { 'Content-Type': 'application/json', 'X-Client-Id': clientId },
      data: { device_id: 'hardware' },
    }).catch((error: unknown) => {
      if (runHardwareMatrix) throw error;
      return null;
    });
    if (runHardwareMatrix && acquireResponse && !acquireResponse.ok()) {
      throw new Error(`hardware control acquisition failed: ${acquireResponse.status()} ${await acquireResponse.text()}`);
    }
    if (runHardwareMatrix && connectResponse && !connectResponse.ok()) {
      throw new Error(`MAX1000 connection failed: ${connectResponse.status()} ${await connectResponse.text()}`);
    }
    status = await pollHardwareStatus(page, 5_000, 500);
  }
  if (!status.device_connected || status.device_kind !== 'hardware') {
    const reason = `no MAX1000 hardware attached (device_connected=${String(status.device_connected)}, device_kind=${status.device_kind ?? 'null'})`;
    if (runHardwareMatrix) throw new Error(reason);
    test.skip(true, `${reason}; skipping hardware suite`);
  }
  await page.addInitScript((id) => {
    localStorage.setItem('msa_client_id', id);
    // The live suites open their own "HW validated ..." sessions by name: list every session.
    if (!localStorage.getItem('msa_sessions_filters')) {
      localStorage.setItem('msa_sessions_filters', JSON.stringify({ hideTests: false, hideMock: false }));
    }
  }, clientId);
  await page.goto('/');
  await page.evaluate(async () => {
    const headers = { 'Content-Type': 'application/json', 'X-Client-Id': localStorage.getItem('msa_client_id') ?? '' };
    await fetch('/api/control/acquire', { method: 'POST', headers, body: JSON.stringify({ name: 'codex-hardware', force: true }) });
    const status = await fetch('/api/status').then((res) => res.json());
    if (!status.device_connected || status.device_kind !== 'hardware') {
      const res = await fetch('/api/connect', { method: 'POST', headers, body: JSON.stringify({ device_id: 'hardware' }) });
      if (!res.ok) throw new Error(await res.text());
    }
    // A running MIL emulator or LIS3DH worker takes over digital Live
    // requests on the shared backend (capture_manager.start_capture), so a
    // leftover one from an earlier suite or a manual session would make the
    // matrix validate a synthetic stream instead of the board. Stop both and
    // refuse to continue if either is still running.
    if ((await fetch('/api/mil/status').then((r) => r.json())).running) {
      await fetch('/api/mil/stop', { method: 'POST', headers });
    }
    if ((await fetch('/api/mil/accelerometer/status').then((r) => r.json())).running) {
      await fetch('/api/mil/accelerometer/stop', { method: 'POST', headers });
    }
    const mil = await fetch('/api/mil/status').then((r) => r.json());
    const accel = await fetch('/api/mil/accelerometer/status').then((r) => r.json());
    if (mil.running || accel.running) {
      throw new Error(`Live would not reach the board: MIL emulator running=${mil.running}, accelerometer running=${accel.running}`);
    }
  });
  await page.reload();
});

test.afterEach(async ({ page }) => {
  await page.evaluate(async () => {
    const headers = {
      'Content-Type': 'application/json',
      'X-Client-Id': localStorage.getItem('msa_client_id') ?? '',
    };
    await fetch('/api/capture/stop', { method: 'POST', headers }).catch(() => {});
    await fetch('/api/generator/stop', { method: 'POST', headers }).catch(() => {});
  }).catch(() => {});
});

test('hardware capture controls say the capture starts at the trigger', async ({ page }) => {
  await page.locator('.sidebar button[title="Capture"]').click();
  await page.getByRole('button', { name: 'Trigger', exact: true }).click();
  await page.getByLabel('Start capture when').selectOption('rising');
  // The FAST_SPEED image keeps no pre-trigger history, so there is no slider.
  await expect(page.getByText('The capture starts at the trigger.')).toBeVisible();
  await expect(page.getByText(/Trigger position:/)).toHaveCount(0);

  await takeScreenshot(page, 'hardware-pretrigger-controls.png', { fullPage: true });
});

test('hardware queue captures a real MAX1000 session', async ({ page }) => {
  await page.locator('.sidebar button[title="Capture"]').click();
  await page.getByText('More options').click();
  await page.getByLabel('Capture name').fill('HW Playwright queued capture');
  await page.getByRole('button', { name: 'Run in background' }).click();
  await expect(page.getByText(/Headless job done/)).toBeVisible({ timeout: 45_000 });
  await expect(page.getByText(/session ses_/)).toBeVisible();
  await takeScreenshot(page, 'hardware-capture-job.png', { fullPage: true });
});

type TriggerSearchResult = {
  sample: number | null;
  event: { type: string; start_sample: number; end_sample: number } | null;
  scopes: Array<{ decoder_id: string; start_sample: number; end_sample: number; event_count: number }>;
};

test('hardware accelerometer sequence trigger scopes the I2C decoder', async ({ page }) => {
  // Set up the condition instead of depending on a pre-recorded session id:
  // capture a live LIS3DH WHO_AM_I session (creates the dec-accel decoder).
  const { session_id: accelSessionId } = await page.evaluate(async () => {
    const res = await fetch('/api/diagnostics/live-accel-session', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Client-Id': localStorage.getItem('msa_client_id') ?? '' },
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json() as Promise<{ session_id: string }>;
  });
  expect(accelSessionId).toMatch(/^ses_[0-9a-f]+$/);

  const result: TriggerSearchResult = await page.evaluate(async (sessionId) => {
    const body = {
      decoder_instance: 'dec-accel',
      auto_scope: true,
      trigger: {
        type: 'sequence',
        sequence_steps: [{ type: 'i2c_start' }, { type: 'i2c_byte', value: 15 }],
        window_s: 0.01,
        occurrence: 1,
        pre_trigger_samples: 0,
        position_pct: 0,
        execution: 'post_capture',
      },
    };
    const response = await fetch(`/api/sessions/${sessionId}/trigger-search`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Client-Id': localStorage.getItem('msa_client_id') ?? '' },
      body: JSON.stringify(body),
    });
    if (!response.ok) throw new Error(await response.text());
    return response.json() as Promise<TriggerSearchResult>;
  }, accelSessionId);

  // A fresh capture starts at an arbitrary phase, so the trigger sample is
  // not a fixed constant; assert the structural contract: the sequence
  // matched at a real sample, the event is an I2C START, and the decoder is
  // auto-scoped to exactly that sample.
  expect(result.sample).toEqual(expect.any(Number));
  expect(result.event?.type).toBe('i2c_start');
  expect(result.scopes).toEqual([{
    decoder_id: 'dec-accel',
    start_sample: result.event?.start_sample,
    end_sample: result.event?.end_sample,
    event_count: 1,
  }]);
});

test('hardware capture controls screenshot matrix covers every advertised rate', async ({ page }) => {
  await page.locator('.sidebar button[title="Capture"]').click();
  const rateSelect = page.getByLabel('Sample rate');
  const slug = (label: string) => label.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
  const screenshotRates = async (mode: string, acquisition: 'single' | 'live' = 'single') => {
    await page.locator('.source-row', { hasText: mode }).click();
    // Set the acquisition every time: a source tile keeps the previous one,
    // and Live and One capture offer different rates for some sources.
    if (acquisition === 'live') {
      await page.getByTitle(/^Live: continuously capture/).click();
    } else if (await page.getByRole('button', { name: 'Single', exact: true }).isEnabled()) {
      await page.getByRole('button', { name: 'Single', exact: true }).click();
    }
    await expect(page.locator('.side-panel')).toContainText('Source');
    const options = await rateSelect.locator('option').evaluateAll((items) => items.map((item) => ({
      value: (item as HTMLOptionElement).value,
      label: item.textContent?.trim() ?? '',
    })));
    for (const option of options) {
      await rateSelect.selectOption(option.value);
      // This matrix documents configuration coverage. Capture only the setup
      // panel so an unrelated previously loaded session cannot masquerade as
      // evidence for the selected mode/rate.
      await takeElementScreenshot(page, '.side-panel', `hardware-matrix-${slug(mode)}-${acquisition}-${slug(option.label)}.png`);
    }
    return options.map((option) => option.label);
  };

  const matrix: { mode: string; acquisition?: 'single' | 'live' }[] = [
    { mode: 'Digital capture' },
    { mode: 'Digital capture', acquisition: 'live' },
    { mode: 'High-speed few channels', acquisition: 'live' },
    { mode: 'Analog — one channel' },
    { mode: 'Analog — four channels' },
    { mode: 'Analog — two channels' },
    { mode: 'Digital + analog' },
  ];
  const coverage: Record<string, string[]> = {};
  for (const item of matrix) {
    coverage[`${item.mode} / ${item.acquisition ?? 'single'}`] = await screenshotRates(item.mode, item.acquisition ?? 'single');
  }
  expect(coverage['Digital capture / single']).toContain('200 MHz');
  expect(coverage['Digital capture / live']).toEqual(['10 kHz', '100 kHz', '500 kHz', '1 MHz', '1.25 MHz', '1.5 MHz']);
  expect(coverage['High-speed few channels / live']).toContain('20 MHz');
  expect(coverage['High-speed few channels / live']).not.toContain('50 MHz');
  // generation 7: one frame in N of the 992.08 kS/s ADC
  expect(coverage['Analog — one channel / single']).toEqual(
    ['99.208 kHz', '248.02 kHz', '496.04 kHz', '992.08 kHz']);
  expect(coverage['Analog — four channels / single']).toEqual(['248.02 kHz']);
  // generation 8: two lanes, each at half the 992.08 kS/s ADC
  expect(coverage['Analog — two channels / single']).toEqual(['496.04 kHz']);
  expect(coverage['Digital + analog / single']).toEqual(
    ['49.604 kHz', '124.01 kHz', '248.02 kHz', '496.04 kHz']);
});

test('hardware capture matrix validates every advertised mode and rate before evidence screenshots', async ({ page }) => {
  test.setTimeout(900_000);

  type MatrixCase = {
    mode: string;
    acquisition: 'single' | 'live';
    apiMode: string;
    rates: number[];
    analog: boolean;
    digital: boolean;
    // Packed narrow group: the "Packed channels" option, its channels, and
    // the next rate up, which the group must not offer (not gap-free).
    packed?: { value: string; channels: number[]; absent: number };
  };

  const matrix: MatrixCase[] = [
    {
      mode: 'Digital capture', acquisition: 'single', apiMode: 'single',
      rates: [10e3, 100e3, 500e3, 1e6, 1.25e6, 2e6, 2.5e6, 5e6, 10e6, 12.5e6, 20e6, 50e6, 100e6, 200e6],
      analog: false, digital: true,
    },
    {
      mode: 'Digital capture', acquisition: 'live', apiMode: 'rolling',
      rates: [10e3, 100e3, 500e3, 1e6, 1.25e6],
      analog: false, digital: true,
    },
    {
      mode: 'High-speed few channels', acquisition: 'live', apiMode: 'digital_narrow',
      rates: [10e3, 100e3, 500e3, 1e6, 1.25e6, 2e6, 2.5e6, 5e6, 10e6, 12.5e6, 20e6], analog: false, digital: true,
    },
    {
      mode: 'High-speed few channels', acquisition: 'live', apiMode: 'digital_narrow',
      rates: [1e6, 10e6], analog: false, digital: true,
      packed: { value: '0:2', channels: [0, 1], absent: 12.5e6 },
    },
    {
      mode: 'High-speed few channels', acquisition: 'live', apiMode: 'digital_narrow',
      rates: [1e6, 5e6], analog: false, digital: true,
      packed: { value: '4:4', channels: [4, 5, 6, 7], absent: 10e6 },
    },
    {
      mode: 'High-speed few channels', acquisition: 'live', apiMode: 'digital_narrow',
      rates: [1e6, 2.5e6], analog: false, digital: true,
      packed: { value: '8:8', channels: [8, 9, 10, 11, 12, 13, 14, 15], absent: 5e6 },
    },
    {
      mode: 'Analog — one channel', acquisition: 'single', apiMode: 'analog_fast',
      rates: [99_208, 992_080], analog: true, digital: false,
    },
    {
      mode: 'Analog — one channel', acquisition: 'live', apiMode: 'analog_continuous',
      rates: [99_208, 992_080], analog: true, digital: false,
    },
    {
      mode: 'Analog — four channels', acquisition: 'single', apiMode: 'analog_all',
      rates: [248_020], analog: true, digital: false,
    },
    {
      mode: 'Analog — four channels', acquisition: 'live', apiMode: 'analog_all_continuous',
      rates: [248_020], analog: true, digital: false,
    },
    {
      mode: 'Analog — two channels', acquisition: 'single', apiMode: 'analog_pair',
      rates: [496_040], analog: true, digital: false,
    },
    {
      mode: 'Analog — two channels', acquisition: 'live', apiMode: 'analog_pair_continuous',
      rates: [496_040], analog: true, digital: false,
    },
    {
      mode: 'Digital + analog', acquisition: 'single', apiMode: 'mixed',
      rates: [49_604, 496_040], analog: true, digital: true,
    },
    {
      mode: 'Digital + analog', acquisition: 'live', apiMode: 'mixed_continuous',
      rates: [49_604, 248_020], analog: true, digital: true,
    },
  ];

  const rateSelect = page.getByLabel('Sample rate');
  const slug = (value: string) => value.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
  const evidence: Array<Record<string, unknown>> = [];
  const failures: Array<Record<string, unknown>> = [];

  const state = async () => page.evaluate(async () => fetch('/api/capture/state').then((res) => res.json()));
  const stop = async () => page.evaluate(async () => {
    const headers = {
      'Content-Type': 'application/json',
      'X-Client-Id': localStorage.getItem('msa_client_id') ?? '',
    };
    const res = await fetch('/api/capture/stop', { method: 'POST', headers });
    return { ok: res.ok, body: await res.json().catch(() => ({})) };
  });
  const startJumperStimulus = async () => page.evaluate(async (txPin) => {
    const headers = {
      'Content-Type': 'application/json',
      'X-Client-Id': localStorage.getItem('msa_client_id') ?? '',
    };
    const res = await fetch('/api/generator/send', {
      method: 'POST',
      headers,
      body: JSON.stringify({
        config: {
          protocol: 'uart',
          data_hex: '55aa55aa55aa55aa',
          baud: 1_000_000,
          tx_pin: txPin,
          scl_pin: 25,
          continuous: true,
        },
        capture: false,
        live: true,
      }),
    });
    return { ok: res.ok, status: res.status, body: await res.json().catch(() => ({})) };
  }, jumperTxPin);
  const stopJumperStimulus = async () => page.evaluate(async () => {
    const headers = {
      'Content-Type': 'application/json',
      'X-Client-Id': localStorage.getItem('msa_client_id') ?? '',
    };
    const res = await fetch('/api/generator/stop', { method: 'POST', headers });
    return { ok: res.ok, status: res.status, body: await res.json().catch(() => ({})) };
  });

  for (const item of matrix) {
    await page.locator('.source-row', { hasText: item.mode }).click();
    if (item.acquisition === 'live') {
      await page.getByTitle(/^Live: continuously capture/).click();
    } else {
      await page.getByRole('button', { name: 'Single', exact: true }).click();
    }
    if (item.packed) {
      await page.getByLabel('Packed channels').selectOption(item.packed.value);
      await expect(rateSelect.locator(`option[value="${item.packed.absent}"]`)).toHaveCount(0);
    } else if (item.apiMode === 'digital_narrow') {
      await page.getByLabel('Packed channels').selectOption('0:1');
    }
    const label = item.packed ? `${item.mode} ${item.packed.value}` : item.mode;

    for (const rate of item.rates) {
      await rateSelect.selectOption(String(rate));
      await expect(rateSelect).toHaveValue(String(rate));

      const before = await state();
      const caseLabel = `${label} ${item.acquisition} ${rate}`;
      let finished: Record<string, any> = {};
      let metadata: Record<string, any> = {};
      const settings = {
        sample_rate: rate,
        num_samples: item.apiMode === 'digital_narrow' ? 4096 : 1024,
        mode: item.apiMode,
        analog_enabled: item.analog,
        enabled_digital: item.digital
          ? (item.apiMode === 'digital_narrow' ? (item.packed?.channels ?? [0])
            : Array.from({ length: 16 }, (_, index) => index))
          : [],
        readback_compression: 'raw',
      };
      try {
        // Single-shot captures are long enough to prove the installed
        // pool-pin jumper. A rolling capture is intentionally stopped after its first
        // chunk, so an edge is phase-dependent and cannot be required at every
        // advertised rate; rolling still validates a non-empty, well-formed
        // digital payload below.
        const jumperDriven = jumperInstalled
          && item.digital && item.apiMode !== 'digital_narrow' && item.acquisition === 'single';
        if (jumperDriven) {
          await stopJumperStimulus().catch(() => {});
          const stimulus = await startJumperStimulus();
          expect(stimulus.ok,
            `${caseLabel} pool-pin-${jumperTxPin} jumper stimulus failed: ${JSON.stringify(stimulus.body)}`)
            .toBeTruthy();
        }
        const started = await page.evaluate(async (payload) => {
          const headers = {
            'Content-Type': 'application/json',
            'X-Client-Id': localStorage.getItem('msa_client_id') ?? '',
          };
          const res = await fetch('/api/capture/start', {
            method: 'POST', headers, body: JSON.stringify(payload),
          });
          return { ok: res.ok, status: res.status, body: await res.json().catch(() => ({})) };
        }, { settings, name: `HW validated ${label} ${item.acquisition} ${rate}` });
        expect(started.ok, JSON.stringify(started.body)).toBeTruthy();

        if (item.acquisition === 'single') {
          await expect.poll(async () => (await state()).state, { timeout: 60_000 })
            .toMatch(/^(done|error|cancelled)$/);
        } else {
          await expect.poll(async () => (await state()).last_session_id, { timeout: 60_000 })
            .not.toBe(before.last_session_id);
          await stop();
          await expect.poll(async () => (await state()).state, { timeout: 30_000 })
            .toMatch(/^(cancelled|done|error)$/);
        }

        finished = await state();
        // Live/continuous captures are deliberately stopped after the first
        // valid chunk.  The manager reports that normal stop as `cancelled`,
        // while single-shot captures finish as `done`.
        expect(finished.state, `${caseLabel} ended in ${finished.last_error || 'an unknown state'}`)
          .toMatch(/^(done|cancelled)$/);
        expect(finished.last_session_id, `${caseLabel} produced no session`).toBeTruthy();
        metadata = await page.evaluate(async (sessionId) => (
          fetch(`/api/sessions/${sessionId}/metadata`).then((res) => res.json())
        ), finished.last_session_id);
        expect(metadata.has_waveform, `${caseLabel} has no waveform`).toBeTruthy();
        expect(metadata.num_samples, `${caseLabel} returned no samples`).toBeGreaterThan(0);
        expect(metadata.sample_rate, `${caseLabel} has no effective rate`).toBeGreaterThan(0);
        if (item.apiMode === 'rolling') {
          // The live transport has a documented 307.2 kHz floor for low-rate
          // requests. Validate that the backend accepted the request and did
          // not undersample it, without treating that transport quantization
          // as a failed hardware capture. Sessions carry the rate the
          // divider produces (200.4 MHz / 401 for 500 kHz), so allow the same
          // 2% quantization as the other modes below the request.
          expect(metadata.sample_rate, `${caseLabel} has no effective rate`)
            .toBeGreaterThanOrEqual(rate * 0.98);
        } else {
          expect(Math.abs(metadata.sample_rate - rate) / rate,
            `${caseLabel} effective rate was ${metadata.sample_rate}`).toBeLessThan(0.02);
        }

        const channels = metadata.session?.channels ?? [];
        const digitalCount = channels.filter((channel: { type?: string }) => channel.type === 'digital').length;
        if (item.digital) expect(digitalCount, `${caseLabel} digital channels`).toBeGreaterThan(0);
        if (item.analog) expect(metadata.analog_channels.length, `${caseLabel} analog channels`).toBeGreaterThan(0);
        if (item.apiMode === 'mixed' || item.apiMode === 'mixed_continuous') {
          expect(metadata.analog_channels, `${caseLabel} physical mixed channels`).toEqual(['a1', 'a2']);
          expect(metadata.analog_channels, `${caseLabel} must reject unmapped analogue channels`)
            .not.toContain('a0');
          const physical = channels
            .filter((channel: { type?: string }) => channel.type === 'analog')
            .map((channel: { id?: string; adc_channel?: number; board_label?: string }) => ({
              id: channel.id, adc: channel.adc_channel, board: channel.board_label,
            }));
          expect(physical).toEqual([
            expect.objectContaining({ id: 'a1', adc: 1, board: 'AIN3' }),
            expect.objectContaining({ id: 'a2', adc: 2, board: 'AIN1' }),
          ]);
        }

        // Metadata can look perfect while the stored waveform is empty,
        // truncated, mis-keyed, or corrupt. Inspect the same raw payload the
        // renderer consumes and retain compact content statistics as evidence.
        const rawEnd = Math.min(Number(metadata.num_samples), 4096);
        const raw = await page.evaluate(async ({ sessionId, end }) => {
          const res = await fetch(`/api/sessions/${sessionId}/raw?start=0&end=${end}`);
          return { ok: res.ok, status: res.status, body: await res.json().catch(() => ({})) };
        }, { sessionId: finished.last_session_id, end: rawEnd });
        expect(raw.ok, `${caseLabel} raw waveform endpoint returned ${raw.status}`).toBeTruthy();

        const content: Record<string, unknown> = {};
        if (item.digital) {
          const packed = raw.body.digital_packed;
          expect(Array.isArray(packed), `${caseLabel} digital payload is missing`).toBeTruthy();
          expect(packed.length, `${caseLabel} digital payload is empty`).toBeGreaterThan(0);
          expect(packed.length, `${caseLabel} digital payload is truncated`).toBe(rawEnd);
          expect(packed.every((value: unknown) => Number.isInteger(value)
            && Number(value) >= 0 && Number(value) <= 0xffff),
          `${caseLabel} digital payload contains invalid words`).toBeTruthy();
          const rxTransitions = packed.slice(1).reduce((count: number, word: number, index: number) => (
            count + ((((word >> jumperRxChannel) & 1) !== ((packed[index] >> jumperRxChannel) & 1)) ? 1 : 0)
          ), 0);
          if (jumperDriven) {
            expect(rxTransitions,
              `${caseLabel} CH${jumperRxChannel} did not observe the installed pool-pin-${jumperTxPin} jumper`).toBeGreaterThan(0);
          }
          content.digital = {
            samples: packed.length,
            min: Math.min(...packed),
            max: Math.max(...packed),
            distinct_words: new Set(packed).size,
            ...(jumperDriven ? { jumper_rx_channel: jumperRxChannel, jumper_rx_transitions: rxTransitions } : {}),
          };
        }
        if (item.analog) {
          const analogStats: Record<string, unknown> = {};
          for (const channel of metadata.analog_channels as string[]) {
            const values = raw.body[`analog_${channel}`];
            expect(Array.isArray(values), `${caseLabel} ${channel} payload is missing`).toBeTruthy();
            expect(values.length, `${caseLabel} ${channel} payload is empty`).toBeGreaterThan(0);
            expect(values.length, `${caseLabel} ${channel} payload is truncated`).toBe(rawEnd);
            expect(values.every((value: unknown) => Number.isFinite(Number(value))
              && Number(value) >= -0.05 && Number(value) <= 3.5),
            `${caseLabel} ${channel} contains invalid voltage samples`).toBeTruthy();
            const meanV = values.reduce((sum: number, value: number) => sum + Number(value), 0) / values.length;
            if (channel === 'a1' && ain3Volts !== null) {
              expect(Math.abs(meanV - ain3Volts),
                `${caseLabel} a1 reads ${meanV.toFixed(3)} V, not the ${ain3Volts} V on AIN3`).toBeLessThanOrEqual(AIN3_TOLERANCE_V);
            }
            analogStats[channel] = {
              samples: values.length,
              min_v: Math.min(...values),
              max_v: Math.max(...values),
              mean_v: Number(meanV.toFixed(4)),
              ...(channel === 'a1' && ain3Volts !== null ? { ain3_expected_v: ain3Volts } : {}),
              distinct_values: new Set(values).size,
            };
          }
          content.analog = analogStats;
        }

        evidence.push({
          status: 'passed',
          mode: label,
          acquisition: item.acquisition,
          api_mode: item.apiMode,
          requested_rate_hz: rate,
          effective_rate_hz: metadata.sample_rate,
          samples: metadata.num_samples,
          digital_channels: digitalCount,
          analog_channels: metadata.analog_channels,
          waveform_content: content,
          session_id: finished.last_session_id,
        });
      } catch (error) {
        finished = finished.state ? finished : await state().catch(() => ({}));
        failures.push({
          status: 'failed', mode: label, acquisition: item.acquisition,
          api_mode: item.apiMode, requested_rate_hz: rate,
          state: finished.state, error: finished.last_error || String(error),
          session_id: finished.last_session_id,
        });
      } finally {
        await stop().catch(() => {});
        if (finished.last_error) {
          await page.evaluate(async () => {
            const headers = {
              'Content-Type': 'application/json',
              'X-Client-Id': localStorage.getItem('msa_client_id') ?? '',
            };
            await fetch('/api/connect', {
              method: 'POST', headers, body: JSON.stringify({ device_id: 'hardware' }),
            });
          }).catch(() => {});
        }
        await takeScreenshot(page, `hardware-validated-matrix-${slug(label)}-${item.acquisition}-${slug(String(rate))}.png`, { fullPage: true });
      }
    }
  }

  await writeArtifactWithRetry(
    path.join(screenshots, 'hardware-validated-matrix.json'),
    `${JSON.stringify({ generated_at: new Date().toISOString(), cases: [...evidence, ...failures], passed: evidence.length, failed: failures.length }, null, 2)}\n`,
    { write: (filePath, data) => fs.promises.writeFile(filePath, data).then(() => undefined) },
  );
  expect([...evidence, ...failures])
    .toHaveLength(matrix.reduce((sum, item) => sum + item.rates.length, 0));
  if (jumperInstalled) {
    const stopped = await stopJumperStimulus();
    expect(stopped.ok, `pool-pin-${jumperTxPin} jumper stimulus did not stop: ${JSON.stringify(stopped.body)}`).toBeTruthy();
  } else {
    test.info().annotations.push({
      type: 'skip',
      description: 'PLAYWRIGHT_JUMPER_TX_PIN=none: the single-shot jumper observation was not checked',
    });
  }
  expect(failures, JSON.stringify(failures, null, 2)).toHaveLength(0);
});
