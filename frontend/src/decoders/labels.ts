// Human-readable names for decoder event kinds and field keys.

const ACRONYMS: Record<string, string> = {
  uart: 'UART', rs485: 'RS-485', spi: 'SPI', i2c: 'I²C', can: 'CAN', lin: 'LIN', usb: 'USB', swd: 'SWD', jtag: 'JTAG',
  adc: 'ADC', dac: 'DAC', ack: 'ACK', nack: 'NACK', crc: 'CRC', rw: 'R/W',
};

const UNITS: Record<string, string> = { v: '(V)', hz: '(Hz)', s: '(s)', ns: '(ns)' };

function words(text: string): string[] {
  return String(text).split('_').filter(Boolean).map((word) => word.toLowerCase());
}

function sentence(parts: string[]): string {
  return parts.map((word, i) => ACRONYMS[word] ?? (i === 0 ? word.charAt(0).toUpperCase() + word.slice(1) : word)).join(' ');
}

/** `uart_byte` -> "UART byte", `decoder_error` -> "Decoder error". */
export function kindLabel(kind: string): string {
  const parts = words(kind);
  if (!parts.length) return String(kind);
  return sentence(parts);
}

/**
 * The backend searches raw text. A term typed against the readable name
 * ("RS-485 byte") is translated to the raw kind it names ("rs485_byte").
 */
export function rawSearchTerm(term: string, knownKinds: Iterable<string>): string {
  const needle = term.trim().toLowerCase();
  if (!needle) return term;
  for (const kind of knownKinds) {
    if (kind.toLowerCase().includes(needle)) return term;
  }
  for (const kind of knownKinds) {
    if (kindLabel(kind).toLowerCase().includes(needle)) return kind;
  }
  return term;
}

/** `framing_error` -> "Framing error", `threshold_v` -> "Threshold (V)", `ten_bit` -> "10-bit". */
export function fieldLabel(key: string): string {
  let parts = words(key);
  if (!parts.length) return String(key);
  let unit = '';
  if (parts.length > 1 && UNITS[parts[parts.length - 1]]) {
    unit = ` ${UNITS[parts[parts.length - 1]]}`;
    parts = parts.slice(0, -1);
  }
  if (parts.length === 2 && parts[0] === 'ten' && parts[1] === 'bit') return `10-bit${unit}`;
  return `${sentence(parts)}${unit}`;
}
