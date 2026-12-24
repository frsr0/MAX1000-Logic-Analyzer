"""Modbus RTU requests from fields, and their replies read against the request.

No hardware access: this builds bytes and reads bytes. Addresses are the
protocol's own zero-based ones (holding register 40001 is address 0).
"""
from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field, model_validator

from ..decoders.modbus import FUNC_NAMES, modbus_crc16
from .rs485 import GEN_FIFO_SYMBOLS, IDLE_BITS, MAX_SEND_BYTES
from .rs485_bridge import send_chunk
from .uart_format import UartFormat, format_words, frame_symbols

READS = (1, 2, 3, 4)
BIT_FUNCTIONS = (1, 2, 5, 15)
WRITES = (5, 6, 15, 16)
# Largest quantity of one request, by function.
MAX_QUANTITY = {1: 2000, 2: 2000, 3: 125, 4: 125, 15: 1968, 16: 123}
EXCEPTION_NAMES = {
    1: "Illegal function", 2: "Illegal data address", 3: "Illegal data value",
    4: "Server device failure", 5: "Acknowledge", 6: "Server device busy",
    8: "Memory parity error", 10: "Gateway path unavailable",
    11: "Gateway target device failed to respond",
}
# Which send path a frame has to fit: the RS-485 app's run, the monitor or
# open bus, or the Signal Generator page.
SendPath = Literal["exchange", "monitor", "generator"]
PATH_NAMES = {"exchange": "An RS-485 run", "monitor": "The RS-485 bus",
              "generator": "The signal generator"}


class ModbusRequest(BaseModel):
    """One request. Reads take *quantity*; 05 takes *value* 0 or 1, 06 takes
    *value* 0..65535; 0F and 10 take *values*."""
    unit: int = Field(ge=0, le=247)
    function: Literal[1, 2, 3, 4, 5, 6, 15, 16]
    address: int = Field(ge=0, le=0xFFFF)
    quantity: Optional[int] = None
    value: Optional[int] = None
    values: Optional[List[int]] = None

    @model_validator(mode="after")
    def _limits(self):
        name = f"Function {self.function:02X}"
        wanted = ("quantity" if self.function in READS
                  else "value" if self.function in (5, 6) else "values")
        if getattr(self, wanted) is None:
            raise ValueError(f"{name} needs {wanted}")
        for other in ("quantity", "value", "values"):
            if other != wanted and getattr(self, other) is not None:
                raise ValueError(f"{name} takes {wanted}, not {other}")
        if self.unit == 0 and not self.writes:
            raise ValueError("Unit 0 is a broadcast, which only writes can use: "
                             "a read would get no reply")
        if self.function == 5 and self.value not in (0, 1):
            raise ValueError("A coil value is 0 (off) or 1 (on)")
        if self.function == 6 and not 0 <= self.value <= 0xFFFF:
            raise ValueError("A register value is 0 to 65535")
        if self.values is not None:
            high = 1 if self.function == 15 else 0xFFFF
            if any(not 0 <= value <= high for value in self.values):
                raise ValueError("Coil values are 0 or 1" if high == 1
                                 else "Register values are 0 to 65535")
        limit = MAX_QUANTITY.get(self.function, 1)
        if not 1 <= self.count <= limit:
            raise ValueError(f"{name} takes 1 to {limit} "
                             f"{self.unit_name}s at a time")
        if self.address + self.count > 0x10000:
            raise ValueError("The request runs past address 65535")
        return self

    @property
    def writes(self) -> bool:
        return self.function in WRITES

    @property
    def broadcast(self) -> bool:
        return self.unit == 0

    @property
    def count(self) -> int:
        if self.function in READS:
            return self.quantity
        return len(self.values) if self.values is not None else 1

    @property
    def unit_name(self) -> str:
        return "coil" if self.function in (1, 5, 15) else (
            "input" if self.function == 2 else "register")


def _word(value: int) -> bytes:
    return value.to_bytes(2, "big")


def _with_crc(body: bytes) -> bytes:
    return body + modbus_crc16(body).to_bytes(2, "little")


def _crc_ok(frame: bytes) -> bool:
    return modbus_crc16(frame[:-2]) == int.from_bytes(frame[-2:], "little")


def _pack_bits(values: list) -> bytes:
    """Coils eight to a byte, the first in the lowest bit."""
    return bytes(sum(bit << n for n, bit in enumerate(values[i:i + 8]))
                 for i in range(0, len(values), 8))


def _unpack_bits(data: bytes, count: int) -> list:
    return [(data[i // 8] >> (i % 8)) & 1 for i in range(count)]


def build_frame(request: ModbusRequest) -> bytes:
    """The whole RTU frame, CRC low byte first."""
    body = bytes([request.unit, request.function]) + _word(request.address)
    if request.function in READS:
        body += _word(request.quantity)
    elif request.function == 5:
        body += _word(0xFF00 if request.value else 0)
    elif request.function == 6:
        body += _word(request.value)
    else:
        data = (_pack_bits(request.values) if request.function == 15
                else b"".join(map(_word, request.values)))
        body += _word(request.count) + bytes([len(data)]) + data
    return _with_crc(body)


def hex_text(data) -> str:
    return format_words(data, 8).upper()


def breakdown(request: ModbusRequest) -> list:
    """The frame field by field, for reading before it is sent."""
    frame = build_frame(request)
    target = "broadcast to every unit" if request.broadcast else (
        f"unit {request.unit}")
    rows = [("Unit", frame[:1], target),
            ("Function", frame[1:2], FUNC_NAMES[request.function]),
            ("Address", frame[2:4], str(request.address))]
    if request.function in READS:
        rows.append(("Quantity", frame[4:6], str(request.quantity)))
    elif request.function == 5:
        rows.append(("Value", frame[4:6], "on" if request.value else "off"))
    elif request.function == 6:
        rows.append(("Value", frame[4:6], str(request.value)))
    else:
        rows += [("Quantity", frame[4:6], str(request.count)),
                 ("Byte count", frame[6:7], str(frame[6])),
                 ("Values", frame[7:-2],
                  " ".join(str(value) for value in request.values))]
    rows.append(("CRC", frame[-2:], "low byte first"))
    return [{"name": name, "hex": hex_text(data), "text": text}
            for name, data, text in rows]


def frame_limit(path: str, fmt: UartFormat) -> int:
    """The longest frame the path sends in one piece in this serial format."""
    if path == "monitor":
        return send_chunk(fmt)
    if path == "generator":
        from driver import bit_bang  # through the HOST_DIR shim
        return bit_bang.max_uart_bytes()
    count = MAX_SEND_BYTES
    while count and len(frame_symbols(
            [0] * count, fmt, 0, IDLE_BITS)) > GEN_FIFO_SYMBOLS:
        count -= 1
    return count


def checked_frame(request: ModbusRequest, path: str, fmt: UartFormat) -> bytes:
    """The frame, or a refusal when the path could not send all of it."""
    if fmt.data_bits != 8:
        raise ValueError("Modbus RTU needs 8 data bits; the serial format has "
                         f"{fmt.data_bits}")
    frame = build_frame(request)
    limit = frame_limit(path, fmt)
    if len(frame) <= limit:
        return frame
    advice = ""
    if request.function in (15, 16):
        # 9 bytes surround the data of a multiple write.
        room = max(0, limit - 9)
        most = room * 8 if request.function == 15 else room // 2
        advice = f": write at most {most} {request.unit_name}s at a time"
    raise ValueError(
        f"This request is {len(frame)} bytes. {PATH_NAMES[path]} sends at most "
        f"{limit} in one piece in this serial format, and part of a frame is "
        f"never sent{advice}")


def build(request: ModbusRequest, path: Optional[str] = None,
          fmt: Optional[UartFormat] = None) -> dict:
    """The frame and what it says; with *path*, refused if that cannot send it."""
    fmt = fmt or UartFormat()
    frame = build_frame(request) if path is None else checked_frame(
        request, path, fmt)
    return {"frame_hex": hex_text(frame), "length": len(frame),
            "limit": None if path is None else frame_limit(path, fmt),
            "writes": request.writes, "broadcast": request.broadcast,
            "breakdown": breakdown(request)}


def _values(request: ModbusRequest, values: list) -> list:
    return [{"address": request.address + n, "value": value}
            for n, value in enumerate(values)]


def _span(request: ModbusRequest) -> str:
    name = request.unit_name
    if request.count == 1:
        return f"{name} {request.address}"
    return f"{name}s {request.address} to {request.address + request.count - 1}"


def parse_reply(request: ModbusRequest, data: bytes,
                errors: Optional[list] = None) -> dict:
    """What *data* says as a reply to *request*.

    *errors* flags bytes that arrived with a framing or parity error. Values
    are given only for a reply whose CRC and fields match the request.
    """
    errors = list(errors) if errors is not None else [False] * len(data)
    heard = hex_text(data)

    def answer(status: str, message: str, values=None, **extra) -> dict:
        return {"status": status, "ok": status in ("ok", "broadcast"),
                "message": message, "reply_hex": heard, "values": values,
                **extra}

    # Turning the bus round can leave a damaged byte before the reply.
    skip = next((i for i, bad in enumerate(errors) if not bad), len(errors))
    if skip > 1 and skip == len(errors):
        return answer("framing_error",
                      "Only damaged bytes were heard: check the baud rate, "
                      "parity and wiring")
    data, errors = data[skip:], errors[skip:]
    if not data:
        if request.broadcast:
            return answer("broadcast",
                          "Broadcast sent. No unit replies to a broadcast, so "
                          "nothing confirms that it was carried out")
        return answer("no_reply", "No reply")
    if request.broadcast:
        return answer("unexpected_reply",
                      "Something answered a broadcast, which no unit should")

    function = data[1] if len(data) > 1 else 0
    # How long this reply is, as far as its own first bytes say.
    if len(data) < 5:
        length = None
    elif function & 0x80:
        length = 5
    elif function in READS:
        length = 5 + data[2]
    elif function in WRITES:
        length = 8
    else:
        length = len(data)
    if length is None or len(data) < length:
        of = "" if length is None else f" of {length}"
        return answer("too_short",
                      f"The reply is cut short: {len(data)}{of} bytes")
    frame, rest = data[:length], data[length:]
    if any(errors[:length]):
        return answer("framing_error",
                      "Bytes of the reply arrived with framing or parity "
                      "errors, so it is not read")
    if not _crc_ok(frame):
        return answer("bad_crc",
                      "The reply's CRC is wrong, so it is not read")
    if frame[0] != request.unit:
        return answer("wrong_unit",
                      f"The reply is from unit {frame[0]}, not unit "
                      f"{request.unit}")
    if function not in (request.function, request.function | 0x80):
        return answer("wrong_function",
                      f"The reply is for function {function:02X}, not "
                      f"{request.function:02X}")

    if function & 0x80:
        code = frame[2]
        name = EXCEPTION_NAMES.get(code, "Unknown exception")
        result = answer("exception",
                        f"The device refused: exception {code:02X}, {name}",
                        exception_code=code, exception=name)
    elif request.function in READS:
        count = ((request.count + 7) // 8 if request.function in BIT_FUNCTIONS
                 else request.count * 2)
        if frame[2] != count:
            return answer("wrong_byte_count",
                          f"The reply holds {frame[2]} data bytes; this "
                          f"request needs {count}")
        payload = frame[3:-2]
        values = (_unpack_bits(payload, request.count)
                  if request.function in BIT_FUNCTIONS
                  else [int.from_bytes(payload[i:i + 2], "big")
                        for i in range(0, count, 2)])
        result = answer("ok", f"Read {_span(request)}",
                        _values(request, values))
    else:
        sent = build_frame(request)
        # 05 and 06 echo the whole request; 0F and 10 echo address and quantity.
        matches = (frame == sent if request.function in (5, 6)
                   else frame[2:6] == sent[2:6])
        if not matches:
            return answer("bad_echo",
                          "The reply does not repeat what was asked for, so "
                          "the write is not confirmed")
        written = (request.values if request.values is not None
                   else [request.value])
        result = answer("ok", f"The device confirmed writing {_span(request)}",
                        _values(request, written))

    # A damaged byte after the reply is the driver letting go of the bus.
    if rest and not all(errors[length:]):
        result["status"], result["ok"] = "trailing_bytes", False
        result["extra_hex"] = hex_text(rest)
        result["message"] += (f". But {len(rest)} more bytes followed the "
                              "reply, so something else is on the bus or the "
                              "format is wrong")
    return result


def parse_exchange(request: ModbusRequest, result: dict) -> dict:
    """The reply inside the result of an RS-485 exchange run."""
    if not result["passed"]:
        # Without our own frame there is no telling where a reply would start.
        reply = {"status": "request_not_seen", "ok": False, "reply_hex": "",
                 "values": None,
                 "message": "The request was not read back on A/B, so no reply "
                            "can be told apart from it. It may still have "
                            "reached the device"}
    else:
        rows = result["reply"]
        reply = parse_reply(request, bytes(row["byte"] for row in rows),
                            [row["error"] for row in rows])
    return {**reply, "simulated": result["mock"]}


def simulated_reply(request: ModbusRequest) -> bytes:
    """What the mock device answers: made-up values, a correct frame."""
    if request.broadcast:
        return b""
    head = bytes([request.unit, request.function])
    if request.function in (5, 6):
        return build_frame(request)
    if request.function in (15, 16):
        return _with_crc(build_frame(request)[:6])
    numbers = range(request.address, request.address + request.count)
    data = (_pack_bits([n % 2 for n in numbers])
            if request.function in BIT_FUNCTIONS
            else b"".join(_word((0x1000 + n) & 0xFFFF) for n in numbers))
    return _with_crc(head + bytes([len(data)]) + data)
