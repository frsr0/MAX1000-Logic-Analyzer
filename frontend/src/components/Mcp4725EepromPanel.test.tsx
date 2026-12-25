// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { Mcp4725Eeprom } from '../api/types';
import { Mcp4725EepromPanel } from './Mcp4725EepromPanel';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const reply = (extra: Partial<Mcp4725Eeprom> = {}): Mcp4725Eeprom => ({
  mock: false, address: 0x60, ready: true,
  dac: { code: 100, power_down: 'normal', voltage_v: 0.0806 },
  eeprom: { code: 2048, power_down: 'normal', voltage_v: 1.65 }, ...extra,
});
const panel = <Mcp4725EepromPanel address={0x60} sdaPin={5} sclPin={4} disabled={false} />;
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;

async function click(name: string) {
  await act(async () => { fireEvent.click(button(name)); });
}

it('shows the stored value and forgets it when the device changes', async () => {
  const read = vi.spyOn(api, 'milMcp4725EepromRead').mockResolvedValueOnce(reply())
    .mockResolvedValue(reply({
      mock: true, ready: false,
      eeprom: { code: 5, power_down: '100k', voltage_v: 0 },
    }));
  const view = render(panel);
  await click('Read stored value');
  expect(read).toHaveBeenCalledWith({ address: 0x60, sda_pin: 5, scl_pin: 4 });
  expect(screen.getByRole('status').textContent).toContain('at power-up: code 2048, 1.650 V');
  await click('Read stored value');
  expect(screen.getByRole('status').textContent).toContain('SIMULATED Stored');
  expect(screen.getByRole('status').textContent).toContain('output off with 100 kΩ to ground');
  expect(screen.getByRole('status').textContent).toContain('still writing');
  view.rerender(<Mcp4725EepromPanel address={0x61} sdaPin={5} sclPin={4} disabled={false} />);
  expect(screen.queryByRole('status')).toBeNull();
});

it('writes once, only after the word is typed', async () => {
  const write = vi.spyOn(api, 'milMcp4725EepromWrite').mockResolvedValue(reply());
  render(panel);
  fireEvent.change(screen.getByRole('spinbutton'), { target: { value: '1024' } });
  fireEvent.change(screen.getByRole('combobox'), { target: { value: 'normal' } });
  await click('Save to EEPROM…');
  const dialog = screen.getByRole('dialog');
  expect(dialog.textContent).toContain('code 1024, 0.825 V');
  expect(dialog.textContent).toContain('every power-up');
  expect(dialog.textContent).toContain('1 million writes');
  await click('Cancel');
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(write).not.toHaveBeenCalled();
  await click('Save to EEPROM…');
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'delete' } });
  expect(button('Save to EEPROM').disabled).toBe(true);
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'store' } });
  await click('Save to EEPROM');
  expect(write).toHaveBeenCalledOnce();
  expect(write).toHaveBeenCalledWith({
    address: 0x60, sda_pin: 5, scl_pin: 4, code: 1024, power_down: 'normal', confirm: true,
  });
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.getByRole('status').textContent).toContain('Saved');
});

it('reports a failed write without repeating it, and guards the buttons', async () => {
  const write = vi.spyOn(api, 'milMcp4725EepromWrite').mockRejectedValue(new Error('still busy'));
  const view = render(panel);
  await click('Save to EEPROM…');
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'store' } });
  await click('Save to EEPROM');
  expect(screen.getByRole('alert').textContent).toBe('still busy');
  expect(screen.queryByRole('status')).toBeNull();
  expect(write).toHaveBeenCalledOnce();
  fireEvent.change(screen.getByRole('spinbutton'), { target: { value: '4096' } });
  expect(button('Save to EEPROM…').disabled).toBe(true);
  view.rerender(<Mcp4725EepromPanel address={0x60} sdaPin={5} sclPin={4} disabled />);
  expect(button('Read stored value').disabled).toBe(true);
});

it('cannot be asked again while a write is under way', async () => {
  let finish!: (value: Mcp4725Eeprom) => void;
  vi.spyOn(api, 'milMcp4725EepromWrite')
    .mockReturnValue(new Promise((resolve) => { finish = resolve; }));
  render(panel);
  await click('Save to EEPROM…');
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'store' } });
  await click('Save to EEPROM');
  expect(button('Working…').disabled).toBe(true);
  expect(button('Read stored value').disabled).toBe(true);
  await act(async () => { finish(reply()); });
});
