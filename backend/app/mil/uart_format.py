"""The serial format of the RS-485 app: how one character looks on the wire.

Everything that sends or reads the bus takes these settings. A "word" is one
character's value, 1 to 32 bits wide.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

MIN_BAUD = 50               # the device refuses rates its divider cannot make
MAX_BAUD = 500_000          # four RO samples a bit at the stream's 2 MS/s
Parity = Literal["none", "even", "odd", "mark", "space"]


class UartFormat(BaseModel):
    baud: int = Field(default=9600, ge=MIN_BAUD, le=MAX_BAUD)
    data_bits: int = Field(default=8, ge=1, le=32)
    start_bits: int = Field(default=1, ge=1, le=16)
    parity: Parity = "none"
    stop_bits: float = Field(default=1, ge=0.5, le=16)
    bit_order: Literal["lsb", "msb"] = "lsb"
    # Idle low at the module's logic pins, with every bit flipped.
    invert: bool = False
    # Extra idle bits between the words of one message.
    word_gap_bits: int = Field(default=0, ge=0, le=200)
    # Idle bits driven, with the driver enabled, before the first word and
    # after the last. None leaves the app's own choice.
    lead_bits: Optional[int] = Field(default=None, ge=0, le=400)
    trail_bits: Optional[int] = Field(default=None, ge=0, le=400)

    @field_validator("stop_bits")
    @classmethod
    def _stop_bits(cls, value: float) -> float:
        if value * 2 != int(value * 2):
            raise ValueError("Stop bits must be a whole or half number")
        return value

    @property
    def per_bit(self) -> int:
        """Generator symbols per bit: two when there is a half stop bit."""
        return 2 if self.stop_bits % 1 else 1

    @property
    def symbol_rate(self) -> int:
        return self.baud * self.per_bit

    @property
    def frame_bits(self) -> int:
        """Bits a receiver reads: start, data, parity and the first stop."""
        return self.start_bits + self.data_bits + (self.parity != "none") + 1

    @property
    def char_bits(self) -> float:
        return self.frame_bits - 1 + self.stop_bits

    @property
    def stop_sample(self) -> float:
        """Where in the first stop bit to read it, in bits from its start."""
        return min(self.stop_bits, 1) / 2

    @property
    def mask(self) -> int:
        return (1 << self.data_bits) - 1

    def uart_settings(self) -> dict:
        """The same format, as the protocol decoders name it."""
        return {"baud": self.baud, "data_bits": self.data_bits,
                "start_bits": self.start_bits,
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
    """Words from hex. Up to 8 data bits they are byte pairs; wider words are
    separated by spaces, such as "101 03 A5"."""
    try:
        if data_bits > 8:
            words = [int(token, 16) for token in text.split()]
        else:
            words = list(bytes.fromhex("".join(text.split())))
    except ValueError:
        raise ValueError(
            "Over 8 data bits, separate the hex words with spaces, such as "
            "101 03 A5" if data_bits > 8
            else "Data must be whole hex bytes, such as 01 03 00 0A")
    high = (1 << data_bits) - 1
    if any(word < 0 or word > high for word in words):
        raise ValueError(f"Each word must be 0 to {high:X} with "
                         f"{data_bits} data bits")
    return words


def format_words(words, data_bits: int) -> str:
    width = max(2, (data_bits + 3) // 4)
    return " ".join(f"{word:0{width}x}" for word in words)


def words_text(words) -> str:
    return "".join(chr(w) if 32 <= w < 127 else "." for w in words)


def frame_symbols(words, fmt: UartFormat, second: int, idle: int) -> list:
    """Generator symbols for *words* on output 0, output 1 held at *second*.

    They play at fmt.symbol_rate, with *idle* idle bits each side unless the
    format sets its own. The length
    is a multiple of four so the FIFO packer adds no padding that would move
    output 1.
    """
    high = (second << 1) | 1
    low = second << 1
    one, zero = (low, high) if fmt.invert else (high, low)
    per_bit = fmt.per_bit
    lead = idle if fmt.lead_bits is None else fmt.lead_bits
    trail = idle if fmt.trail_bits is None else fmt.trail_bits
    symbols = [one] * (lead * per_bit)
    for index, word in enumerate(words):
        if index:
            symbols.extend([one] * (fmt.word_gap_bits * per_bit))
        bits = [(word >> n) & 1 for n in range(fmt.data_bits)]
        if fmt.parity != "none":
            bits.append(parity_bit(sum(bits), fmt.parity))
        if fmt.bit_order == "msb":
            bits[:fmt.data_bits] = bits[fmt.data_bits - 1::-1]
        for bit in [0] * fmt.start_bits + bits:
            symbols.extend([one if bit else zero] * per_bit)
        symbols.extend([one] * int(round(fmt.stop_bits * per_bit)))
    symbols.extend([one] * (trail * per_bit))
    symbols.extend([one] * (-len(symbols) % 4))
    return symbols
