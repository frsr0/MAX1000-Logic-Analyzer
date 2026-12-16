// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from './client';
import { handleUiCommand, type UiCommand, type UiControl } from './uiControl';

const PAGE = `
<main>
  <section><h3>Panel</h3>
    <label><span>Time across</span><select><option value="1">1 s</option><option value="10">10 s</option></select></label>
    <label><span>Value</span><input type="number" value="1"></label>
    <label><input type="checkbox"> Shunt</label>
    <label><input type="radio" name="only-a-name"></label>
    <textarea placeholder="Notes"></textarea>
    <button>Start live view</button>
    <button aria-label="Close">x</button>
    <button title="Zoom in"></button>
    <button disabled>Stop loop</button>
    <button hidden>Secret</button>
    <input type="password" value="token"><input type="file"><a href="/connect">QR code page</a>
  </section>
  <fieldset><legend>Markers</legend><table><tbody><tr class="clickable"><td>M1</td></tr></tbody></table></fieldset>
  <div role="button"></div>
</main>`;

let replies: { result?: any; error?: string }[];
beforeEach(() => {
  document.body.innerHTML = PAGE;
  replies = [];
  vi.spyOn(api, 'uiClaim').mockResolvedValue({ yours: true });
  vi.spyOn(api, 'uiReply').mockImplementation(async (_id, body) => { replies.push(body); return { ok: true }; });
});
afterEach(() => { vi.restoreAllMocks(); document.body.innerHTML = ''; });

async function send(command: Omit<UiCommand, 'id'>) {
  await handleUiCommand({ id: 'r1', ...command });
  return replies[replies.length - 1];
}
const controls = async (search?: string): Promise<UiControl[]> =>
  (await send({ action: 'list', search })).result.controls;
const find = async (label: string) => (await controls()).find((c) => c.label === label)!;
const act = async (label: string, value?: unknown) =>
  send({ action: 'act', control: (await find(label)).id, value });

it('lists the controls on screen, without links, secrets or hidden ones', async () => {
  const all = await controls();
  expect(all.map((c) => c.label)).toEqual(['Time across', 'Value', 'Shunt', 'only-a-name', 'Notes',
    'Start live view', 'Close', 'Zoom in', 'Stop loop', 'M1', 'div']);
  expect(all[0]).toMatchObject({ type: 'select', value: '1', options: ['1 s', '10 s'], section: 'Panel' });
  expect(all[2]).toMatchObject({ type: 'checkbox', checked: false });
  expect(all[8].disabled).toBe(true);
  expect(all[9]).toMatchObject({ type: 'button', section: 'Markers' });
  expect(all[10].section).toBeUndefined();
  expect((await controls('markers')).map((c) => c.label)).toEqual(['M1']);
  expect((await controls())[0].id).toBe(all[0].id);
  expect((await send({ action: 'list' })).result.text).toContain('Time across');
});

it('works without a main element and prefers the text as drawn', async () => {
  document.body.innerHTML = '<button>Go</button>';
  Object.defineProperty(document.body, 'innerText', { value: 'drawn', configurable: true });
  expect((await send({ action: 'list' })).result.text).toBe('drawn');
  delete (document.body as any).innerText;
});

it('leaves aria-hidden badges and glyphs out of a name', async () => {
  document.body.innerHTML = '<button>Decoders<span aria-hidden="true">2</span></button>'
    + '<label><span aria-hidden="true">*</span>Baud<input type="number" value="9600"></label>';
  expect((await controls()).map((c) => c.label)).toEqual(['Decoders', 'Baud']);
});

it('falls back to the tag of a control with no name at all', async () => {
  document.body.innerHTML = '<select><option>a</option></select>';
  expect((await controls())[0].label).toBe('select');
});

it('leaves out what the browser says is not visible', async () => {
  (HTMLElement.prototype as any).checkVisibility = function check(this: HTMLElement) {
    return this.textContent !== 'Start live view';
  };
  try {
    expect((await controls()).map((c) => c.label)).not.toContain('Start live view');
  } finally {
    delete (HTMLElement.prototype as any).checkVisibility;
  }
});

it('clicks, picks, types and toggles as the user would', async () => {
  const seen: string[] = [];
  for (const type of ['input', 'change', 'click']) {
    document.body.addEventListener(type, (e) => seen.push(`${type}:${(e.target as Element).tagName}`));
  }
  const select = document.querySelector('select')!;
  select.scrollIntoView = vi.fn();
  expect((await act('Time across', '10 s')).result.value).toBe('10');
  expect(select.scrollIntoView).toHaveBeenCalled();
  expect((await act('Time across', 1)).result.value).toBe('1');
  expect((await act('Value', 4.5)).result.value).toBe('4.5');
  expect((await act('Shunt', true)).result.checked).toBe(true);
  seen.length = 0;
  expect((await act('Shunt', true)).result.checked).toBe(true);
  expect(seen).toEqual([]);
  await act('Start live view', null);
  expect(seen).toEqual(['click:BUTTON']);
});

it('reads a pressed button, and says when a click removed it', async () => {
  const button = document.querySelector('button')!;
  button.setAttribute('aria-pressed', 'false');
  button.onclick = () => button.setAttribute('aria-pressed', 'true');
  expect((await act('Start live view')).result.checked).toBe(true);
  button.onclick = () => button.remove();
  expect((await act('Start live view')).result.gone).toBe(true);
});

it('reads whether a tab is selected', async () => {
  document.body.innerHTML = '<div role="tablist"><button role="tab" aria-selected="true">Waveform</button>'
    + '<button role="tab" aria-selected="false">Eye: d0</button><button aria-label="Close Eye: d0">x</button></div>';
  expect((await controls()).map((c) => [c.label, c.checked])).toEqual([
    ['Waveform', true], ['Eye: d0', false], ['Close Eye: d0', undefined]]);
  document.querySelectorAll('button')[1].onclick = () => {
    document.querySelectorAll('button')[0].setAttribute('aria-selected', 'false');
    document.querySelectorAll('button')[1].setAttribute('aria-selected', 'true');
  };
  expect((await act('Eye: d0')).result.checked).toBe(true);
});

it('says why it could not', async () => {
  expect((await send({ action: 'act', control: 'c999' })).error).toContain('No control c999');
  expect((await act('Stop loop')).error).toBe('"Stop loop" is disabled');
  expect((await act('Time across', '2 s')).error).toBe('"Time across" has no option 2 s: 1 s, 10 s');
  expect((await act('Close', 'x')).error).toBe('"Close" takes no value');
});

it('presses a key for the keyboard shortcuts', async () => {
  const keys: string[] = [];
  document.body.addEventListener('keydown', (e) => keys.push(e.key));
  expect((await send({ action: 'key', key: 'f' })).result).toEqual({ pressed: 'f' });
  expect(keys).toEqual(['f']);
});

it('leaves a request another window took, and survives a lost backend', async () => {
  vi.mocked(api.uiClaim).mockResolvedValueOnce({ yours: false });
  await handleUiCommand({ id: 'r2', action: 'list' });
  vi.mocked(api.uiClaim).mockRejectedValueOnce(new Error('offline'));
  await handleUiCommand({ id: 'r3', action: 'list' });
  expect(replies).toEqual([]);
});

it('lets a window on screen answer before a hidden one', async () => {
  vi.useFakeTimers();
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
  const done = handleUiCommand({ id: 'r4', action: 'list' });
  await vi.advanceTimersByTimeAsync(400);
  expect(api.uiClaim).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(200);
  await done;
  expect(replies).toHaveLength(1);
  vi.useRealTimers();
});
