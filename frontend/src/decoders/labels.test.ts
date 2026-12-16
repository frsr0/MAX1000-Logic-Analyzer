import { expect, it } from 'vitest';
import { fieldLabel, kindLabel, rawSearchTerm } from './labels';

it('turns event kinds into readable names', () => {
  expect([kindLabel('rs485_byte'), kindLabel('i2c_address'), kindLabel('uart_byte'), kindLabel('adc_sample'), kindLabel('')])
    .toEqual(['RS-485 byte', 'I²C address', 'UART byte', 'ADC sample', '']);
});

it('turns field keys into readable column names', () => {
  expect([
    fieldLabel('framing_error'), fieldLabel('threshold_v'), fieldLabel('ten_bit'), fieldLabel('rw'),
    fieldLabel('ack'), fieldLabel('clock_hz'), fieldLabel('width_ns'), fieldLabel('t_s'), fieldLabel('v'), fieldLabel('_'),
    fieldLabel('ten_bit_v'),
  ]).toEqual(['Framing error', 'Threshold (V)', '10-bit', 'R/W', 'ACK', 'Clock (Hz)', 'Width (ns)', 'T (s)', 'V', '_', '10-bit (V)']);
});

it('translates a readable search into the raw kind', () => {
  const kinds = ['rs485_byte', 'i2c_address'];
  expect(rawSearchTerm('RS-485 byte', kinds)).toBe('rs485_byte');
  expect(rawSearchTerm('rs485', kinds)).toBe('rs485');
  expect(rawSearchTerm('0x41', kinds)).toBe('0x41');
  expect(rawSearchTerm('  ', kinds)).toBe('  ');
});
