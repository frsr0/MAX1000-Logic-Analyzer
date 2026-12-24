"""SWD requests: one place that checks them, renders the mock target's answers
and reads the answers back out of the decoder's events.

A request is ``{"ap": bool, "read": bool, "addr": 0|4|8|12, "data": uint32}``.
Left-out fields default to a DP read of address 0 with data 0. ``ack`` (0..7)
is only used by the software waveforms to stage an answer.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from ..hardware import protocol as _host_path  # noqa: F401  (puts host/ on sys.path)

ADDRESSES = (0x0, 0x4, 0x8, 0xC)

# (ap, read) -> addr -> name. DP names are from Arm ADIv5; the AP names are
# those of a MEM-AP with bank 0 selected, which is only a hint.
REGISTERS = {
    (False, True): {0x0: "DPIDR", 0x4: "CTRL/STAT", 0x8: "RESEND", 0xC: "RDBUFF"},
    (False, False): {0x0: "ABORT", 0x4: "CTRL/STAT", 0x8: "SELECT", 0xC: "TARGETSEL"},
}
_AP_REGISTERS = {0x0: "(CSW in MEM-AP bank 0)", 0x4: "(TAR in MEM-AP bank 0)",
                 0x8: "(register 0x8 of the bank)", 0xC: "(DRW in MEM-AP bank 0)"}
REGISTERS[(True, True)] = REGISTERS[(True, False)] = _AP_REGISTERS

ACK_STATUS = {0: "stuck_low", 1: "ok", 2: "wait", 4: "fault", 7: "no_answer"}

STUCK_LOW = "SWDIO stays low: pull-up missing or line held"

# SWDIO and SWCLK are open drain on hardware, so the edges are the pull-ups'.
DEFAULT_CLOCK_HZ = 100_000
# The 16-bit divider's floor at a 100 MHz system clock: 1e8 / (2 * 65536.25).
MIN_CLOCK_HZ = 763
MIN_SAMPLES_PER_CLOCK = 10
# A line reset is at least 50 clocks with SWDIO high; the driver sends 56.
MIN_RESET_CLOCKS = 50
RESET_CLOCKS = 56
MAX_CAPTURE_SAMPLES = 4_194_304
CAPTURE_MARGIN = 1.20
CAPTURE_GUARD_SAMPLES = 2_000

# What the mock target answers to a read whose data is left at 0.
MOCK_DPIDR = 0x2BA01477
_POWER_UP_REQUESTS = 0x50000000  # CSYSPWRUPREQ | CDBGPWRUPREQ


@dataclass(frozen=True)
class SwdRequest:
    ap: bool
    read: bool
    addr: int
    data: int
    ack: int

    @property
    def register(self) -> str:
        return REGISTERS[(self.ap, self.read)][self.addr]


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def parse_flag(value: Any, name: str) -> bool:
    """true/false (or 1/0). A string such as "false" would otherwise be true."""
    if isinstance(value, bool) or (_is_int(value) and value in (0, 1)):
        return bool(value)
    raise ValueError(f"{name} must be true or false, not {value!r}")


def parse_requests(value: Any) -> List[SwdRequest]:
    """Check a request list (or its JSON text) strictly. Empty is allowed."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError(f"SWD requests are not valid JSON: {exc}") from None
    if not isinstance(value, list):
        raise ValueError("SWD requests must be a list")
    out = []
    for number, item in enumerate(value, 1):
        if not isinstance(item, dict):
            raise ValueError(
                "SWD request entries must be objects: SWD requests must be objects "
                f'like {{"ap": false, "read": true, "addr": 0}} (request {number} is not)')
        where = f"SWD request {number}:"
        addr = item.get("addr", 0)
        if not _is_int(addr) or addr not in ADDRESSES:
            raise ValueError(f"{where} addr must be 0, 4, 8 or 12 (0xC), not {addr!r}")
        data = item.get("data", 0)
        if not _is_int(data) or not 0 <= data <= 0xFFFFFFFF:
            raise ValueError(
                f"{where} data must be a whole number from 0 to 0xFFFFFFFF, not {data!r}")
        ack = item.get("ack", 1)
        if not _is_int(ack) or not 0 <= ack <= 7:
            raise ValueError(f"{where} ack must be a whole number from 0 to 7, not {ack!r}")
        out.append(SwdRequest(ap=parse_flag(item.get("ap", False), f"{where} ap"),
                              read=parse_flag(item.get("read", True), f"{where} read"),
                              addr=addr, data=data, ack=ack))
    return out


def jtag_to_swd(extra: Dict[str, Any]) -> bool:
    return parse_flag(extra.get("jtag_to_swd", True), "jtag_to_swd")


def max_requests(connect: bool) -> int:
    """Requests that fit one hardware burst (the driver would drop the rest)."""
    from driver import bit_bang  # through the HOST_DIR shim

    return bit_bang.max_swd_ops(connect=connect)


def check_route(extra: Dict[str, Any]) -> List[SwdRequest]:
    """Everything the swd protocol requires of ``extra`` before it is sent."""
    requests = parse_requests(extra.get("requests", []))
    connect = jtag_to_swd(extra)
    if not requests:
        raise ValueError("SWD needs at least one request: nothing was sent")
    limit = max_requests(connect)
    if len(requests) > limit:
        state = "with" if connect else "without"
        raise ValueError(
            f"{len(requests)} SWD requests do not fit the generator: it holds {limit} "
            f"{state} the JTAG-to-SWD sequence. Nothing was sent.")
    return requests


def capture_lanes(swdio_pin: int, swclk_pin: int) -> tuple:
    """(SWDIO pin lane, SWCLK lane, host drive lane) in the capture."""
    from driver import bit_bang  # through the HOST_DIR shim

    return bit_bang.swd_capture_lanes(swdio_pin, swclk_pin)


def check_clock(clock_hz: int) -> None:
    if clock_hz < MIN_CLOCK_HZ:
        raise ValueError(
            f"SWCLK {clock_hz} Hz is below {MIN_CLOCK_HZ} Hz, the slowest the "
            "generator's divider can do")


def burst_symbols(extra: Dict[str, Any]) -> int:
    """Length of the burst the driver sends: two symbols per SWCLK cycle."""
    from driver import bit_bang  # through the HOST_DIR shim

    ops = driver_ops(check_route(extra))
    return len(bit_bang.swd_sequence_symbols(ops, connect=jtag_to_swd(extra)))


def required_capture_samples(extra: Dict[str, Any], clock_hz: int,
                             capture_rate: float) -> int:
    """Samples that hold the whole burst with margin; refuses a capture too
    coarse to read it or too long to keep."""
    check_clock(clock_hz)
    if capture_rate < MIN_SAMPLES_PER_CLOCK * clock_hz:
        raise ValueError(
            f"A capture at {capture_rate:g} Hz has fewer than {MIN_SAMPLES_PER_CLOCK} "
            f"samples per SWCLK period at {clock_hz} Hz: capture at "
            f"{MIN_SAMPLES_PER_CLOCK * clock_hz} Hz or more, or lower SWCLK")
    seconds = burst_symbols(extra) / (2 * clock_hz)
    samples = int(seconds * capture_rate * CAPTURE_MARGIN) + CAPTURE_GUARD_SAMPLES
    if samples > MAX_CAPTURE_SAMPLES:
        raise ValueError(
            f"The SWD burst needs {samples} samples at {capture_rate:g} Hz, more "
            f"than {MAX_CAPTURE_SAMPLES}: lower the capture rate or raise SWCLK")
    return samples


def driver_ops(requests: List[SwdRequest]) -> list:
    return [("r" if r.read else "w", int(r.ap), r.addr, r.data) for r in requests]


def host_symbols(extra: Dict[str, Any]) -> List[int]:
    """The burst the hardware driver sends: what the host alone does."""
    from driver import bit_bang  # through the HOST_DIR shim

    ops = driver_ops(parse_requests(extra.get("requests", [])))
    return bit_bang.swd_sequence_symbols(ops, connect=jtag_to_swd(extra))


def _drive_target(packet: List[int], clock: int, value: int, bits: int) -> None:
    for offset in range(bits):
        level = (value >> offset) & 1
        # A target changes SWDIO on the rising edge, so a bit starts in
        # the previous clock's high half and ends with this clock's low.
        for index in (2 * (clock + offset) - 1, 2 * (clock + offset)):
            packet[index] &= 2 | level  # open drain: either side pulls low


def answered_packet(request: SwdRequest, value: int, idle_clocks: int = 8,
                    turnaround: int = 1) -> List[int]:
    """The driver's packet for one request with a target's ACK, and after an OK
    the read data, put where the host releases SWDIO.

    The data phase is clocked whatever the ACK, as the driver does.
    """
    from driver import bit_bang  # through the HOST_DIR shim

    ap = int(request.ap)
    packet = (bit_bang.swd_read_symbols(ap, request.addr, idle_clocks) if request.read
              else bit_bang.swd_write_symbols(ap, request.addr, request.data, idle_clocks))
    # lengthen both turnarounds, the later one first so the earlier stays put
    for clock in (45 if request.read else 12, 8):
        packet[2 * clock:2 * clock] = packet[2 * clock:2 * clock + 2] * (turnaround - 1)
    _drive_target(packet, 8 + turnaround, request.ack, 3)
    if request.ack == 1 and request.read:
        parity = bin(value).count("1") & 1
        _drive_target(packet, 11 + turnaround, value | (parity << 32), 33)
    return packet


def template_symbols(options: Dict[str, Any]) -> List[int]:
    """The Bit Banger SWD template: the route's packets with both sides played,
    each answer taken from its request. It drives SWDIO push-pull, so it is for
    exercising decoders and must not be wired to a target.
    """
    from driver import bit_bang  # through the HOST_DIR shim

    requests = parse_requests(options.get("requests", []))
    if options.get("idcode_discovery"):
        requests = [*parse_requests([{}]), *requests]

    def cycles(name: str, default: int, low: int) -> int:
        # past the FIFO size a pattern is refused anyway, so go no further
        return min(bit_bang.MAX_SYMBOLS, max(low, int(options.get(name, default))))

    reset = cycles("line_reset_cycles", RESET_CLOCKS, MIN_RESET_CLOCKS)
    idle = cycles("idle_cycles", 8, 0)
    turnaround = cycles("turnaround_cycles", 1, 1)
    symbols = (bit_bang.swd_jtag_to_swd_symbols(reset) if jtag_to_swd(options)
               else bit_bang.swd_line_reset_symbols(reset))
    for request in requests:
        symbols += answered_packet(request, request.data, idle, turnaround)
    return symbols


def mock_symbols(extra: Dict[str, Any]) -> List[int]:
    """The line the pin would show: the hardware driver's burst, with a
    simulated target pulling the open-drain SWDIO low."""
    from driver import bit_bang  # through the HOST_DIR shim

    requests = parse_requests(extra.get("requests", []))
    connect = jtag_to_swd(extra)
    symbols = (bit_bang.swd_jtag_to_swd_symbols() if connect
               else bit_bang.swd_line_reset_symbols())
    control = 0
    for r in requests:
        value = r.data
        if r.read and not value and not r.ap and r.addr == 0x0:
            value = MOCK_DPIDR
        elif r.read and not value and not r.ap and r.addr == 0x4:
            value = control
        elif not r.read and r.ack == 1 and not r.ap and r.addr == 0x4:
            # each power-up request bit is acknowledged by the bit above it
            control = (r.data | ((r.data & _POWER_UP_REQUESTS) << 1)) & 0xFFFFFFFF
        symbols += answered_packet(r, value)
    return symbols


def decode_dpidr(value: int) -> Optional[Dict[str, Any]]:
    """Fields of a DP identification register; bit 0 reads as one."""
    if not value & 1:
        return None
    designer = (value >> 1) & 0x7FF
    return {"designer": designer, "designer_name": "Arm" if designer == 0x23B else None,
            "part": (value >> 20) & 0xFF, "version": (value >> 12) & 0xF,
            "revision": value >> 28}


def build_report(requests: List[SwdRequest], events: List[dict], simulated: bool,
                 stuck_low: bool = False) -> dict:
    """Match the decoder's transfers to the requests, strictly in order.

    A transfer with another header ends the matching: guessing which later
    transfer belongs to which request could show one register's value as
    another's.
    """
    from driver import bit_bang  # through the HOST_DIR shim

    transfers = [e["fields"] for e in events if e["type"] == "swd_xfer"]
    matching = True
    rows = []
    for index, r in enumerate(requests):
        row: Dict[str, Any] = {
            "ap": r.ap, "read": r.read, "addr": r.addr, "register": r.register,
            "request_byte": bit_bang.swd_request_byte(int(r.ap), int(r.read), r.addr),
            "data": None if r.read else r.data,
            # a line held low hides the request bits too: nothing decodes
            "status": "stuck_low" if stuck_low else "not_decoded",
            "value": None, "parity_ok": None,
            "complete": False, "dpidr": None,
        }
        rows.append(row)
        got = transfers[index] if matching and index < len(transfers) else {}
        if (got.get("apndp"), got.get("rnw"), got.get("addr")) != (r.ap, r.read, r.addr):
            matching = False
            continue
        row["status"] = ACK_STATUS.get(got["ack"], "bad_ack")
        row["ack"] = got["ack"]
        row["complete"] = got.get("data") is not None
        # Only an acknowledged read has a value: after anything else the
        # line is released and reads as FFFFFFFF.
        if r.read and row["status"] == "ok" and row["complete"]:
            row["value"] = got["data"]
            row["parity_ok"] = got["parity_ok"]
            if not r.ap and r.addr == 0x0 and got["parity_ok"]:
                row["dpidr"] = decode_dpidr(got["data"])
    return {"simulated": simulated, "requests": len(requests), "stuck_low": stuck_low,
            "decoded": len(transfers), "rows": rows}
