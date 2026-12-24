// Pure helpers for the Modbus request form and the guard against repeating a write.
import type { ModbusRequest } from '../api/types';

export const FUNCTIONS = [
  { code: 1, label: '01 Read coils' },
  { code: 2, label: '02 Read discrete inputs' },
  { code: 3, label: '03 Read holding registers' },
  { code: 4, label: '04 Read input registers' },
  { code: 5, label: '05 Write single coil (changes the device)' },
  { code: 6, label: '06 Write single register (changes the device)' },
  { code: 15, label: '0F Write multiple coils (changes the device)' },
  { code: 16, label: '10 Write multiple registers (changes the device)' },
];

/** A whole number typed in decimal or as 0x hex, or null. */
export function wholeNumber(text: string): number | null {
  const trimmed = text.trim();
  return /^(\d+|0x[0-9a-f]+)$/i.test(trimmed) ? Number(trimmed) : null;
}

export interface ModbusFields {
  unit: string;
  function: number;
  address: string;
  quantity: string;
  coil: number;
  register: string;
  values: string;
}

export const DEFAULT_FIELDS: ModbusFields = {
  unit: '1', function: 3, address: '0', quantity: '1', coil: 1, register: '0', values: '',
};

/** The request the boxes describe, or what is wrong with them. The limits of the protocol are the backend's. */
export function requestFrom(fields: ModbusFields): ModbusRequest | string {
  const unit = wholeNumber(fields.unit);
  const address = wholeNumber(fields.address);
  if (unit === null || address === null) return 'Unit id and address are whole numbers, decimal or 0x hex.';
  const base = { unit, function: fields.function, address };
  if (fields.function <= 4) {
    const quantity = wholeNumber(fields.quantity);
    return quantity === null ? 'Enter how many to read.' : { ...base, quantity };
  }
  if (fields.function === 5) return { ...base, value: fields.coil };
  if (fields.function === 6) {
    const value = wholeNumber(fields.register);
    return value === null ? 'Enter the value to write, decimal or 0x hex.' : { ...base, value };
  }
  const values = fields.values.split(/[\s,]+/).filter(Boolean).map(wholeNumber);
  if (!values.length || values.includes(null)) {
    return 'Enter the values to write, separated by spaces or commas.';
  }
  return { ...base, values: values as number[] };
}

/**
 * Whether these bytes are shaped as a Modbus write (05, 06, 0F or 10). The CRC
 * is not checked: this only decides whether to ask before sending them again.
 */
export function isModbusWrite(bytes: number[] | null): boolean {
  if (!bytes || bytes.length < 8 || bytes[0] > 247) return false;
  if (bytes[1] === 5 || bytes[1] === 6) return bytes.length === 8;
  return (bytes[1] === 15 || bytes[1] === 16) && bytes.length === 9 + bytes[6];
}
