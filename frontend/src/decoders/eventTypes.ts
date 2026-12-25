// Event types the backend decoders emit, offered where one is typed by hand.
export const EVENT_TYPES = [
  'bus_value', 'bus_word', 'can_frame', 'hdlc_frame', 'i2c_address', 'i2c_byte', 'i2c_restart',
  'i2c_start', 'i2c_stop', 'i2s_sample', 'ir_nec', 'jtag_shift', 'lin_error', 'lin_frame',
  'manchester_word', 'midi_message', 'midi_realtime', 'modbus_frame', 'modbus_runt', 'nrz_word',
  'ow_byte', 'ow_reset', 'ps2_byte', 'pwm_cycle', 'quadrature_step', 'rs485_byte',
  'smbus_transaction', 'spi_word', 'swd_jtag2swd', 'swd_linereset', 'swd_xfer', 'uart_byte',
];
