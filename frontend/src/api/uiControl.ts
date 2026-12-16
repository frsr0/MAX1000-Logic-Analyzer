/**
 * Lets an MCP agent use the controls on screen (app_ui / app_ui_act), so that
 * nothing the window can do is out of its reach.
 */
import { api } from './client';

export interface UiCommand {
  id: string;
  action: 'list' | 'act' | 'key';
  search?: string;
  control?: string;
  value?: unknown;
  key?: string;
}

export interface UiControl {
  id: string;
  type: string;
  label: string;
  section?: string;
  value?: string;
  checked?: boolean;
  options?: string[];
  disabled?: boolean;
}

/* Links are left out: navigation is show_app_page, and one of them leads to
 * the pairing QR code, which carries the access token. */
const CONTROLS = 'button, input, select, textarea, summary, [role="button"], [role="tab"], .clickable';
const SKIPPED_TYPES = ['hidden', 'file', 'password'];
const TEXT_LIMIT = 6000;
/** A hidden window waits, so that one on screen answers first. */
const HIDDEN_DELAY_MS = 500;
/** Time for the page to redraw before the control is described again. */
const SETTLE_MS = 150;

const refs = new WeakMap<Element, string>();
let nextRef = 1;

const clean = (text: string | null | undefined) => (text ?? '').replace(/\s+/g, ' ').trim();
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

function shown(el: HTMLElement): boolean {
  if (el.closest('[hidden]')) return false;
  return el.checkVisibility ? el.checkVisibility() : true;
}

function elements(): HTMLElement[] {
  return [...document.querySelectorAll<HTMLElement>(CONTROLS)].filter(
    (el) => shown(el) && !SKIPPED_TYPES.includes((el as HTMLInputElement).type));
}

// Text of a node as a screen reader names it: parts marked aria-hidden (count
// badges, decorative glyphs) are left out, so a tab reads "Decoders", not "Decoders2".
function namedText(node: HTMLElement, drop = ''): string {
  const copy = node.cloneNode(true) as HTMLElement;
  copy.querySelectorAll(`[aria-hidden="true"]${drop ? `, ${drop}` : ''}`).forEach((n) => n.remove());
  return clean(copy.textContent);
}

function labelOf(el: HTMLElement): string {
  const aria = el.getAttribute('aria-label');
  if (aria) return aria;
  const wrap = el.tagName === 'BUTTON' ? undefined : (el as HTMLInputElement).labels?.[0];
  if (wrap) {
    const text = namedText(wrap, 'select, input, textarea');
    if (text) return text;
  }
  const own = el.tagName === 'SELECT' ? '' : namedText(el);
  return own || el.getAttribute('title') || el.getAttribute('placeholder')
    || el.getAttribute('name') || el.tagName.toLowerCase();
}

function describe(el: HTMLElement): UiControl {
  let id = refs.get(el);
  if (!id) {
    id = `c${nextRef++}`;
    refs.set(el, id);
  }
  const field = el as HTMLInputElement;
  const tag = el.tagName.toLowerCase();
  const toggle = field.type === 'checkbox' || field.type === 'radio';
  const control: UiControl = {
    id, type: tag === 'input' ? field.type : tag === 'select' || tag === 'textarea' ? tag : 'button',
    label: labelOf(el),
  };
  const section = clean(el.closest('fieldset')?.querySelector('legend')?.textContent
    || el.closest('section, .panel')?.querySelector('h2, h3, h4')?.textContent);
  if (section) control.section = section;
  if (toggle) control.checked = field.checked;
  else if (['input', 'select', 'textarea'].includes(tag)) control.value = field.value;
  if (tag === 'select') {
    control.options = [...(el as HTMLSelectElement).options].map((option) => clean(option.text));
  }
  // Toggle buttons say "pressed"; tabs say "selected".
  const pressed = el.getAttribute('aria-pressed') ?? el.getAttribute('aria-selected');
  if (pressed) control.checked = pressed === 'true';
  if (field.disabled) control.disabled = true;
  return control;
}

function list(search = '') {
  const want = search.toLowerCase();
  const controls = elements().map(describe).filter(
    (c) => `${c.label} ${c.section ?? ''}`.toLowerCase().includes(want));
  const page = document.querySelector<HTMLElement>('main') ?? document.body;
  return { controls, text: (page.innerText ?? page.textContent!).slice(0, TEXT_LIMIT) };
}

/** Set a field the way typing does, so that React sees the change. */
function fill(el: HTMLElement, value: string): void {
  const proto = Object.getPrototypeOf(el);
  Object.getOwnPropertyDescriptor(proto, 'value')!.set!.call(el, value);
  el.dispatchEvent(new Event('input', { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
}

async function act(control: string, value: unknown) {
  const el = elements().find((candidate) => refs.get(candidate) === control);
  if (!el) throw new Error(`No control ${control} on screen now: list them again`);
  const before = describe(el);
  if (before.disabled) throw new Error(`"${before.label}" is disabled`);
  el.scrollIntoView?.({ block: 'center' });
  const given = value !== null && value !== undefined;
  if (given && before.type === 'select') {
    const option = [...(el as HTMLSelectElement).options].find(
      (o) => o.value === String(value) || clean(o.text) === String(value));
    if (!option) {
      throw new Error(`"${before.label}" has no option ${String(value)}: ${before.options!.join(', ')}`);
    }
    fill(el, option.value);
  } else if (given && before.checked !== undefined) {
    if (before.checked !== Boolean(value)) el.click();
  } else if (given) {
    if (before.type === 'button') throw new Error(`"${before.label}" takes no value`);
    fill(el, String(value));
  } else {
    el.click();
  }
  await sleep(SETTLE_MS);
  return el.isConnected ? describe(el) : { ...before, gone: true };
}

async function run(command: UiCommand) {
  if (command.action === 'list') return list(command.search);
  if (command.action === 'act') return act(command.control!, command.value);
  document.body.dispatchEvent(new KeyboardEvent('keydown', { key: command.key, bubbles: true }));
  return { pressed: command.key };
}

export async function handleUiCommand(command: UiCommand): Promise<void> {
  try {
    if (document.visibilityState === 'hidden') await sleep(HIDDEN_DELAY_MS);
    if (!(await api.uiClaim(command.id)).yours) return;
    try {
      await api.uiReply(command.id, { result: await run(command) });
    } catch (error: any) {
      await api.uiReply(command.id, { error: error.message });
    }
  } catch {
    // the backend is gone; it gives up on the request by itself
  }
}
