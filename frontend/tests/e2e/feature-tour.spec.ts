import { expect, test, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { screenshotsDir } from './mockApp';
import { THEMES } from '../../src/state/themes';

// Documentation screenshots of every feature, taken on the attached MAX1000:
// each colour theme, the Hardware lab apps, the sessions page, an MCP agent
// at work and the phone layout. Opt-in (PLAYWRIGHT_FEATURE_TOUR=1) because it
// drives a GP8600 DAC wired as docs/wiki/gp8600.md describes: SDA PIO_01,
// SCL PIO_02, OUT to AIN3 through the divider, the 150 ohm shunt OUT. Run
// hardware.spec.ts live first: the theme pictures open its LIS3DH session.
// Apps whose device is not wired (MCP4725) are shown on the mock device,
// where they say SIMULATED.

const enabled = process.env.PLAYWRIGHT_FEATURE_TOUR === '1';
const clientId = process.env.PLAYWRIGHT_LIVE_CLIENT_ID ?? 'web_o0v91tvupd';
const shots = path.resolve(process.cwd(), screenshotsDir());
// Real I2C traffic to the on-board LIS3DH, decoded: hardware.spec.ts records it.
const themeSession = 'LIS3DH WHO_AM_I live';
const gp8600Route = {
  address: 0x58, sda_pin: 15, scl_pin: 16, adc_channel: 1, mode: '10v', shunt_fitted: false,
};

test.describe.configure({ mode: 'serial' });
test.skip(!enabled, 'set PLAYWRIGHT_FEATURE_TOUR=1 (drives the GP8600 on the attached board)');

async function shot(page: Page, name: string, fullPage = true) {
  await page.waitForTimeout(200);
  for (let attempt = 0; ; attempt += 1) {
    try {
      // Finish CSS transitions first: a theme switch fades over 120 ms.
      await page.screenshot({ path: path.join(shots, name), fullPage, animations: 'disabled' });
      return;
    } catch (err) {
      // Windows Defender briefly locks freshly written PNGs.
      if (attempt >= 2 || !/UNKNOWN/.test(String(err))) throw err;
      await page.waitForTimeout(300 * (attempt + 1));
    }
  }
}

/** Call the backend as this client, from the page (it holds the pairing cookie). */
async function api(page: Page, method: string, url: string, body?: unknown) {
  return page.evaluate(async ({ method, url, body }) => {
    const res = await fetch(url, {
      method,
      headers: {
        'Content-Type': 'application/json',
        'X-Client-Id': localStorage.getItem('msa_client_id') ?? '',
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const text = await res.text();
    if (!res.ok) throw new Error(`${method} ${url}: ${res.status} ${text}`);
    return text ? JSON.parse(text) : null;
  }, { method, url, body });
}

async function connect(page: Page, device: 'hardware' | 'mock') {
  await api(page, 'POST', '/api/control/acquire', { name: 'playwright', force: true });
  const status = await api(page, 'GET', '/api/status');
  if (!(status.device_connected && status.device_kind === device)) {
    await api(page, 'POST', '/api/connect', { device_id: device });
  }
  await page.reload();
  await expect.poll(async () => {
    const now = await api(page, 'GET', '/api/status');
    return `${now.control?.holder_name} ${now.device_connected} ${now.device_kind}`;
  }, { timeout: 15_000 }).toBe(`playwright true ${device}`);
}

/** Leave the GP8600 idle at zero whatever happened: a loop ends its pass first. */
async function gp8600Off(page: Page) {
  await api(page, 'POST', '/api/mil/gp8600/pattern/stop', gp8600Route).catch(() => {});
  await api(page, 'POST', '/api/mil/gp8600/run',
    { ...gp8600Route, value: 0, read_back: false, action: 'off' }).catch(() => {});
}

async function openApp(page: Page, id: string) {
  await page.getByRole('button', { name: 'Hardware lab' }).click();
  if (await page.locator(`[data-app="${id}"]`).isVisible()) return;
  const back = page.getByRole('button', { name: 'Apps', exact: true });
  if (await back.isVisible()) await back.click();
  await page.locator(`button.mil-tile[data-app-id="${id}"]`).click();
  await expect(page.locator(`[data-app="${id}"]`)).toBeVisible();
}

async function openSession(page: Page, name: string) {
  await page.getByRole('button', { name: 'Sessions', exact: true }).click();
  await page.getByLabel('Search sessions').fill(name);
  const row = page.locator(`button.session-name[title="${name}"]`).first().locator('xpath=ancestor::tr');
  await expect(row).toBeVisible({ timeout: 15_000 });
  await row.getByRole('button', { name: 'Open' }).click({ force: true });
  const canvas = page.getByLabel(`Waveform for ${name}`);
  await expect(canvas).toHaveAttribute('aria-busy', 'false', { timeout: 15_000 });
}

/** One MCP tool call, as an agent would make it (the server is stateless). */
async function mcpCall(name: string, args: Record<string, unknown>) {
  const headers = {
    Authorization: `Bearer ${process.env.MSA_TOKEN ?? ''}`,
    'Content-Type': 'application/json',
    Accept: 'application/json, text/event-stream',
  };
  const post = (body: unknown) => fetch('http://127.0.0.1:8000/mcp/', {
    method: 'POST', headers, body: JSON.stringify(body),
  });
  await post({ jsonrpc: '2.0', id: 1, method: 'initialize', params: {
    protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'feature-tour', version: '1' },
  } });
  const res = await post({ jsonrpc: '2.0', id: 2, method: 'tools/call', params: { name, arguments: args } });
  expect(res.ok, `MCP ${name}`).toBeTruthy();
  const { result } = await res.json();
  const text = result.content[0].text;
  expect(result.isError ?? false, text).toBe(false);
  return JSON.parse(text);
}

test.beforeEach(async ({ page }) => {
  fs.mkdirSync(shots, { recursive: true });
  await page.addInitScript((id) => {
    localStorage.setItem('msa_client_id', id);
    // The live suites open their own "HW validated ..." sessions by name: list every session.
    if (!localStorage.getItem('msa_sessions_filters')) {
      localStorage.setItem('msa_sessions_filters', JSON.stringify({ hideTests: false, hideMock: false }));
    }
  }, clientId);
  await page.goto('/');
  await connect(page, 'hardware');
});

test('every colour theme on a live decoded session', async ({ page }) => {
  test.setTimeout(180_000);
  await page.setViewportSize({ width: 1440, height: 1100 });
  await openSession(page, themeSession);
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  const radios = page.getByRole('radiogroup', { name: 'Theme' }).getByRole('radio');
  await expect(radios).toHaveCount(THEMES.length);
  const count = THEMES.length;
  try {
    for (let i = 0; i < count; i += 1) {
      await page.getByRole('button', { name: 'Settings', exact: true }).click();
      await radios.nth(i).click();
      const theme = await page.locator('html').getAttribute('data-theme') ?? 'dark';
      await page.locator('.sidebar button[title="Capture"]').click();
      await expect(page.getByLabel(`Waveform for ${themeSession}`))
        .toHaveAttribute('aria-busy', 'false', { timeout: 15_000 });
      await shot(page, `theme-${theme}.png`, false);
    }
  } finally {
    await page.getByRole('button', { name: 'Settings', exact: true }).click();
    await radios.first().click();
  }
});

test('GP8600 app sets, sweeps and loops the DAC with a live view', async ({ page }) => {
  test.setTimeout(240_000);
  try {
    await openApp(page, 'gp8600');
    const app = page.locator('[data-app="gp8600"]');
    const result = app.getByRole('status').filter({ hasText: /^(HARDWARE|SIMULATED) (OK|FAIL)/ });
    // Only drive the bus the module is wired to; gp8600Off uses the same route.
    // A wrapped <select> takes its chosen option into its name.
    await expect(app.getByRole('combobox', { name: /^I²C address/ })).toHaveValue(String(gp8600Route.address));
    await expect(app.getByRole('combobox', { name: /^SDA pin/ })).toHaveValue(String(gp8600Route.sda_pin));
    await expect(app.getByRole('combobox', { name: /^SCL pin/ })).toHaveValue(String(gp8600Route.scl_pin));
    await expect(app.getByRole('combobox', { name: /^Divider analog input/ })).toHaveValue(String(gp8600Route.adc_channel));
    await app.getByLabel('Output range').selectOption('10v');
    await expect(app.getByLabel(/150 Ω shunt is fitted/)).not.toBeChecked();
    await app.getByRole('button', { name: 'Check module' }).click();
    await expect(result).toContainText('HARDWARE OK · 0x58 · module answered', { timeout: 20_000 });

    await app.getByLabel(/^Output \(V, 0–10\)/).fill('7.5');
    await app.getByRole('button', { name: 'Set output' }).click();
    await expect(result).toContainText('HARDWARE OK', { timeout: 20_000 });
    await expect(result).toContainText('output is ON');
    await shot(page, 'gp8600-set.png');

    await app.getByLabel('Time across').selectOption('10');
    await app.getByRole('button', { name: 'Start live view' }).click();
    await app.getByRole('button', { name: 'Sweep and check' }).click();
    await expect(result.locator('tbody tr')).toHaveCount(5, { timeout: 60_000 });
    await expect(result).toContainText('HARDWARE OK');
    await shot(page, 'gp8600-sweep.png');

    // A wrapped <select> takes its chosen option into its name: "Preset Sine".
    await app.getByRole('combobox', { name: /^Preset/ }).selectOption('sine');
    await app.getByLabel('Preset low (V)').fill('0');
    await app.getByLabel('Preset high (V)').fill('10');
    await app.getByRole('button', { name: 'Fill the six values' }).click();
    await app.getByLabel('Pattern frequency (Hz)').fill('1');
    await app.getByRole('button', { name: 'Start loop' }).click();
    await expect(app.getByText('HARDWARE LOOPING')).toBeVisible({ timeout: 20_000 });
    await page.waitForTimeout(11_000);   // fill the 10 s live history
    await shot(page, 'gp8600-loop.png');

    // The launchpad says what keeps running while the app is closed.
    await page.getByRole('button', { name: 'Apps', exact: true }).click();
    await expect(page.locator('button.mil-tile[data-app-id="gp8600"] .mil-tile-badge'))
      .toHaveText('looping', { timeout: 10_000 });
    await shot(page, 'mil-launchpad.png');

    await openApp(page, 'gp8600');
    await app.getByRole('button', { name: 'Stop loop' }).click();
    await expect(app.getByRole('button', { name: 'Start loop' })).toBeVisible({ timeout: 20_000 });
    await app.getByRole('button', { name: 'Stop live view' }).click();
  } finally {
    await gp8600Off(page);
  }
});

test('LIS3DH accelerometer app tracks the board live', async ({ page }) => {
  test.setTimeout(120_000);
  await openApp(page, 'accelerometer');
  const app = page.locator('[data-app="accelerometer"]');
  try {
    await app.getByRole('button', { name: 'Start tracking' }).click();
    await expect(app.getByRole('button', { name: 'Stop tracking' })).toBeVisible({ timeout: 20_000 });
    await page.waitForTimeout(5_000);
    await shot(page, 'accelerometer-live.png');
  } finally {
    const stop = app.getByRole('button', { name: 'Stop tracking' });
    if (await stop.isVisible()) await stop.click();
  }
});

test('sessions page lists and searches saved captures', async ({ page }) => {
  await page.getByRole('button', { name: 'Sessions', exact: true }).click();
  await page.getByLabel('Search sessions').fill('HW validated Analog');
  await expect(page.locator('button.session-name').first()).toBeVisible({ timeout: 15_000 });
  await shot(page, 'sessions-page.png', false);
});

test('an MCP agent capture shows in the banner and opens as a session', async ({ page }) => {
  test.setTimeout(120_000);
  await page.locator('.sidebar button[title="Capture"]').click();
  // The page holds the control lock; the agent takes it, as the banner shows.
  const job = await mcpCall('capture', {
    sample_rate: 1_000_000, num_samples: 20_000, name: 'Agent capture (MCP)', force_control: true,
  });
  await mcpCall('wait_for_capture', { job_id: job.id });
  await expect(page.locator('.agent-banner')).toBeVisible({ timeout: 20_000 });
  await expect(page.getByLabel('Waveform for Agent capture (MCP)'))
    .toHaveAttribute('aria-busy', 'false', { timeout: 30_000 });
  await shot(page, 'mcp-agent-capture.png', false);
});

test('phone layout: capture and Hardware lab', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openSession(page, themeSession);
  await page.locator('.sidebar button[title="Capture"], button[aria-label="Capture"]').first().click();
  await shot(page, 'phone-capture.png', false);
  await page.getByRole('button', { name: 'Hardware lab' }).click();
  const back = page.getByRole('button', { name: 'Apps', exact: true });
  if (await back.isVisible()) await back.click();
  await expect(page.locator('button.mil-tile').first()).toBeVisible();
  await shot(page, 'phone-hardware-lab.png', false);
});

test('MCP4725 app on the mock device (no DAC wired on this bench)', async ({ page }) => {
  test.setTimeout(120_000);
  try {
    await connect(page, 'mock');
    await openApp(page, 'mcp4725');
    const app = page.locator('[data-app="mcp4725"]');
    await app.getByRole('button', { name: 'Run three-point test' }).click();
    await expect(app.getByText('SIMULATED').first()).toBeVisible({ timeout: 30_000 });
    await app.getByRole('button', { name: 'Run waveform and save trace' }).click();
    await expect(app.getByRole('button', { name: 'Open scope trace' })).toBeVisible({ timeout: 60_000 });
    await shot(page, 'mcp4725-simulated.png');
  } finally {
    await connect(page, 'hardware');
  }
});
