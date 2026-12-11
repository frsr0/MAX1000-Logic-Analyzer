"""The serial format of the RS-485 app: how one character looks on the wire.

Everything that sends or reads the bus takes these settings. A "word" is one
character's value, 5 to 9 bits wide.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

MIN_BAUD = 1200             # the generator's divider cannot go much lower
MAX_BAUD = 250_000
Parity = Literal["none", "even", "odd", "mark", "space"]


class UartFormat(BaseModel):
    baud: int = Field(default=9600, ge=MIN_BAUD, le=MAX_BAUD)
    data_bits: int = Field(default=8, ge=5, le=9)
    parity: Parity = "none"
    stop_bits: float = 1
    bit_order: Literal["lsb", "msb"] = "lsb"
    # Idle low at the module's logic pins, with every bit flipped.
    invert: bool = False

    @field_validator("stop_bits")
    @classmethod
    def _stop_bits(cls, value: float) -> float:
        if value not in (1, 1.5, 2):
            raise ValueError("Stop bits must be 1, 1.5 or 2")
        return value

    @property
    def per_bit(self) -> int:
        """Generator symbols per bit: half bits are needed for 1.5 stop bits."""
        return 2 if self.stop_bits == 1.5 else 1

    @property
    def symbol_rate(self) -> int:
        return self.baud * self.per_bit

    @property
    def frame_bits(self) -> int:
        """Bits a receiver reads: start, data, parity and the first stop."""
        return 2 + self.data_bits + (self.parity != "none")

    @property
    def char_bits(self) -> float:
        return self.frame_bits - 1 + self.stop_bits

    @property
    def mask(self) -> int:
        return (1 << self.data_bits) - 1

    def uart_settings(self) -> dict:
        """The same format, as the protocol decoders name it."""
        return {"baud": self.baud, "data_bits": self.data_bits,
                "parity": self.parity, "stop_bits": float(self.stop_bits),
                "bit_order": self.bit_order,
                "idle_level": 0 if self.invert else 1}


def parity_bit(ones: int, parity: str) -> int:
    """The parity bit that follows data holding *ones* one-bits."""
    if parity == "mark":
        return 1
    if parity == "space":
        return 0
    return (ones & 1) if parity == "even" else (ones & 1) ^ 1


def parse_words(text: str, data_bits: int) -> list:
    """Words from hex. Up to 8 data bits they are byte pairs; with 9 each word
    is separated by spaces, such as "101 03 A5"."""
    try:
        if data_bits > 8:
            words = [int(token, 16) for token in text.split()]
        else:
            words = list(bytes.fromhex("".join(text.split())))
    except ValueError:
        raise ValueError(
            "With 9 data bits, separate the hex words with spaces, such as "
            "101 03 A5" if data_bits > 8
            else "Data must be whole hex bytes, such as 01 03 00 0A")
    high = (1 << data_bits) - 1
    if any(word < 0 or word > high for word in words):
        raise ValueError(f"Each word must be 0 to {high:X} with "
                         f"{data_bits} data bits")
    return words


def format_words(words, data_bits: int) -> str:
    width = 3 if data_bits > 8 else 2
    return " ".join(f"{word:0{width}x}" for word in words)


def words_text(words) -> str:
    return "".join(chr(w) if 32 <= w < 127 else "." for w in words)


def frame_symbols(words, fmt: UartFormat, second: int, idle: int) -> list:
    """Generator symbols for *words* on output 0, output 1 held at *second*.

    They play at fmt.symbol_rate, with *idle* idle bits each side. The length
    is a multiple of four so the FIFO packer adds no padding that would move
    output 1.
    """
    high = (second << 1) | 1
    low = second << 1
    one, zero = (low, high) if fmt.invert else (high, low)
    per_bit = fmt.per_bit
    symbols = [one] * (idle * per_bit)
    for word in words:
        bits = [(word >> n) & 1 for n in range(fmt.data_bits)]
        if fmt.parity != "none":
            bits.append(parity_bit(sum(bits), fmt.parity))
        if fmt.bit_order == "msb":
            bits[:fmt.data_bits] = bits[fmt.data_bits - 1::-1]
        for bit in [0] + bits:
            symbols.extend([one if bit else zero] * per_bit)
        symbols.extend([one] * int(round(fmt.stop_bits * per_bit)))
    symbols.extend([one] * (idle * per_bit))
    symbols.extend([one] * (-len(symbols) % 4))
    return symbols
