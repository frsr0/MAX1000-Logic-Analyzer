"""The Bit Banger SWD template: the SWD route's packets with both sides played,
read back by both SWD decoders. Nothing here drives a pin."""
from __future__ import annotations

import numpy as np
import pytest

from app.capture.sample_format import WaveformData
from app.decoders.base import DecodeContext
from app.decoders.swd import SwdDecoder
from app.generator import swd
from app.generator.bitbang import expand_symbols

PACKET = 108  # 46 clocks and 8 idle, 2 symbols each


def request_(ap, read, addr, data=0, ack=1):
    return {"ap": ap, "read": read, "addr": addr, "data": data, "ack": ack}


# every header with data all zeros, all ones and mixed
EVERY = [request_(ap, read, addr, data)
         for data in (0, 0xFFFFFFFF, 0x2BA01477)
         for ap in (False, True) for read in (True, False) for addr in swd.ADDRESSES]
ANSWERS = [request_(False, read, 4, 0x12345678, ack)
           for ack in (1, 2, 4, 7, 1) for read in (True, False)]


def build(requests, **extra):
    return expand_symbols({"encoding": "swd", "requests": requests, **extra}, 200_000)


def expected(r):
    """(apndp, rnw, addr, ack, data, parity_ok) as a decoder should read it."""
    data, parity_ok = r["data"], True
    if r["read"] and r["ack"] != 1:
        data, parity_ok = 0xFFFFFFFF, False  # nobody drove the data phase
    return (int(r["ap"]), int(r["read"]), r["addr"], r["ack"], data, parity_ok)


def decode(symbols, samples=4):
    """Both decoders over the symbols, idle high before and after as the engine
    leaves the pins. Returns (transfers, line resets, selects) per decoder."""
    from driver.decoders import decode_swd

    line = [3] * 3 + list(symbols) + [3] * 3
    swdio = np.repeat([s & 1 for s in line], samples).astype(np.uint16)
    swclk = np.repeat([s >> 1 for s in line], samples).astype(np.uint16)
    wave = WaveformData(sample_rate=1_000_000, digital=swclk | (swdio << 1))
    decoder = SwdDecoder()
    events = decoder.decode(DecodeContext(wave, {"swclk": "d0", "swdio": "d1"}),
                            decoder.defaults()).events
    keys = ("apndp", "rnw", "addr", "ack", "data", "parity_ok")
    app = ([tuple(e["fields"][k] for k in keys) for e in events if e["type"] == "swd_xfer"],
           sum(e["type"] == "swd_linereset" for e in events),
           sum(e["type"] == "swd_jtag2swd" for e in events))
    old = decode_swd([swclk.tolist(), swdio.tolist()], 1_000_000,
                     swclk_idx=0, swdio_idx=1)
    host = ([tuple(e[k] for k in keys) for e in old if e["type"] == "xfer"],
            sum(e["type"] == "linereset" for e in old),
            sum(e["type"] == "jtag2swd" for e in old))
    return app, host


@pytest.mark.parametrize("connect", [True, False])
@pytest.mark.parametrize("idle", [0, 8])
@pytest.mark.parametrize("requests", [EVERY, ANSWERS], ids=["every", "answers"])
def test_both_decoders_read_every_transfer_exactly(connect, idle, requests):
    for start in range(0, len(requests), 5):
        chunk = requests[start:start + 5]
        symbols = build(chunk, jtag_to_swd=connect, idle_cycles=idle)
        resets = 2 if connect else 1
        for got in decode(symbols):
            assert got == ([expected(r) for r in chunk], resets, int(connect))


def test_an_ack_of_no_answer_first_and_last_is_read():
    chunk = [request_(False, True, 0, ack=7), request_(False, False, 0xC, 5, ack=7)]
    for got in decode(build(chunk, jtag_to_swd=False, idle_cycles=0)):
        assert got == ([expected(r) for r in chunk], 1, 0)


def test_idcode_discovery_comes_first_with_the_data_as_given():
    chunk = [request_(False, False, 4, 0x50000000)]
    # no mock target values: the discovery read answers 0, not a DPIDR
    wanted = [(0, 1, 0, 1, 0, True), expected(chunk[0])]
    for got in decode(build(chunk, idcode_discovery=True)):
        assert got == (wanted, 2, 1)
    # alone it is enough for a pattern
    for got in decode(build([], idcode_discovery=True)):
        assert got == (wanted[:1], 2, 1)


@pytest.mark.parametrize("idle", [0, 8])
@pytest.mark.parametrize("connect", [True, False])
def test_a_repeated_pattern_joins_cleanly(connect, idle):
    # ends and starts in every way: a read's turnaround, a released data phase
    chunk = [request_(False, True, 0, 0x2BA01477), request_(False, True, 4, ack=2)]
    symbols = build(chunk, jtag_to_swd=connect, idle_cycles=idle, repeat=2)
    resets = 4 if connect else 2
    for got in decode(symbols):
        assert got == ([expected(r) for r in chunk] * 2, resets, 2 * int(connect))


@pytest.mark.parametrize("connect", [True, False])
@pytest.mark.parametrize("last", [EVERY[:1], [request_(False, False, 4, 0)]])
def test_looping_with_the_fifo_padding_adds_no_clock(connect, last):
    """A loop replays the packed bytes, padding included."""
    from driver import bit_bang

    symbols = build(last, jtag_to_swd=connect, idle_cycles=0)
    packed = bit_bang.pack_symbols(symbols)
    played = [(byte >> shift) & 3 for byte in packed for shift in (0, 2, 4, 6)]
    assert played[:len(symbols)] == symbols
    assert set(played[len(symbols):]) <= {3}
    assert symbols[-1] >= 2  # SWCLK is already high when the padding starts
    for got in decode(played * 3):
        assert got[0] == [expected(last[0])] * 3


@pytest.mark.parametrize("connect", [True, False])
def test_what_the_host_drives_is_the_swd_route(connect):
    from driver import bit_bang

    requests = swd.parse_requests(EVERY[:7])
    route = bit_bang.swd_sequence_symbols(swd.driver_ops(requests), connect=connect)
    # with nobody answering, the template is the route's burst
    silent = [{**r, "ack": 7} for r in EVERY[:7]]
    assert build(silent, jtag_to_swd=connect) == route

    template = build(EVERY[:7], jtag_to_swd=connect)
    assert len(template) == len(route)
    prefix = len(route) - 7 * PACKET
    target = set()
    for n, r in enumerate(requests):
        base = prefix + n * PACKET
        clocks = [*range(9, 12), *(range(12, 45) if r.read else ())]
        for clock in clocks:
            target.update((base + 2 * clock - 1, base + 2 * clock))
    for index, (mine, theirs) in enumerate(zip(template, route)):
        if index in target:
            assert mine & 2 == theirs & 2 and theirs & 1 == 1
        else:
            assert mine == theirs


def test_line_reset_is_never_shorter_than_the_protocol_allows():
    asked = build([request_(False, True, 0)], line_reset_cycles=8, jtag_to_swd=False)
    assert asked == build([request_(False, True, 0)], line_reset_cycles=50,
                          jtag_to_swd=False)
    assert [s & 1 for s in asked[:108]] == [1] * 100 + [0] * 8
    for got in decode(asked):
        assert got[1] == 1 and len(got[0]) == 1


def test_longer_turnarounds_lengthen_both_and_move_the_target():
    r = swd.parse_requests([request_(False, True, 0, 5)])[0]
    w = swd.parse_requests([request_(False, False, 0, 5)])[0]
    for request in (r, w):
        one, three = (swd.answered_packet(request, 5, 8, t) for t in (1, 3))
        assert len(three) - len(one) == 2 * 2 * 2
    one, three = (swd.answered_packet(r, 5, 8, t) for t in (1, 3))
    assert three[:2 * 8] == one[:2 * 8]
    # ACK and data keep their shape, two clocks later
    assert three[2 * 11 - 1:2 * 47 - 1] == one[2 * 9 - 1:2 * 45 - 1]


def test_values_far_past_the_fifo_are_refused_without_building_them():
    for extra in ({"line_reset_cycles": 10**12}, {"idle_cycles": 10**12},
                  {"turnaround_cycles": 10**12}):
        with pytest.raises(ValueError, match="exceeds 1024 symbols"):
            build([request_(False, True, 0)], **extra)


def passive(ack, read, idle_after):
    """A debugger without overrun detection: no data phase after WAIT/FAULT."""
    from driver import bit_bang

    first = swd.parse_requests([request_(False, read, 4, ack=ack)])[0]
    whole = swd.answered_packet(first, 0, 0)
    short = whole[:2 * 12] + bit_bang._swd_bit(1) + bit_bang._swd_bits(0, idle_after)
    symbols = bit_bang.swd_line_reset_symbols() + short
    after = (request_(False, True, 0, 0x2BA01477), request_(False, True, 4, 7),
             request_(False, True, 0xC, 9))
    for r in swd.parse_requests(list(after)):
        symbols += swd.answered_packet(r, r.data)
    return [expected(r) for r in after], decode(symbols)


@pytest.mark.parametrize("ack", [2, 4])
@pytest.mark.parametrize("idle_after", [0, 8])
def test_known_limit_a_skipped_data_phase_costs_the_decoders_the_next_transfer(
        ack, idle_after):
    """Pins today's behaviour: both decoders always expect a data phase."""
    for read in (True, False):
        wanted, got = passive(ack, read, idle_after)
        for transfers, _, _ in got:
            assert transfers[0][:4] == (0, int(read), 4, ack)
            assert transfers[0][4] is not None  # made of the clocks that followed
            assert wanted[0] not in transfers
            assert transfers[-1] == wanted[-1]
