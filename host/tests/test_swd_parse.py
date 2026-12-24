"""The SWD parser shared by both decoders, above all the data phase after WAIT
and FAULT: present with overrun detection on, left out with it off.

The bit streams are built here, one bit per SWCLK rising edge.
"""
import difflib
import itertools
import random

import pytest

from driver.decoders import decode_swd
from driver.swd_parse import DATA_PHASE_MODES, parse_swd

OK, WAIT, FAULT, NO_ACK = 1, 2, 4, 7
RELEASED = 0xFFFFFFFF
DATA = 0x2BA01477          # nothing in it looks like a request


def word(value, count=32):
    return [(value >> k) & 1 for k in range(count)]


def odd(value):
    return bin(value).count("1") & 1


def transfer(ack=OK, read=True, data=DATA, addr=4, ap=0, phase=None,
             parity=None):
    """One transfer and what a decoder should say of it. ``phase`` says
    whether the data clocks are there; only OK makes them certain."""
    if phase is None:
        phase = ack not in (WAIT, FAULT)
    a2, a3 = (addr >> 2) & 1, (addr >> 3) & 1
    bits = [1, ap, int(read), a2, a3, ap ^ int(read) ^ a2 ^ a3, 0, 1,
            1, *word(ack, 3)]
    if not phase:
        return bits + [1], (ap, int(read), addr, ack, None, None)
    released = read and ack != OK
    if released:
        data = RELEASED
    bit = 1 if released else odd(data)
    if parity is not None:
        bit = parity
    body = word(data) + [bit]
    bits += body + [1] if read else [1] + body
    return bits, (ap, int(read), addr, ack, data, odd(data) == bit)


def capture(*parts, idle=8, reset=True):
    """Transfers, bit lists (taken as they are) and the truth about them."""
    bits = [1] * 56 + [0] * 4 if reset else []
    truth = []
    for part in parts:
        if isinstance(part, list):
            bits += part
            continue
        bits += part[0] + [0] * idle
        truth.append(part[1])
    return bits, truth


def read(bits, mode="auto"):
    return [(x.apndp, x.rnw, x.addr, x.ack, x.data, x.parity_ok)
            for x in parse_swd(bits, mode) if x.kind == "xfer"]


def resets(bits, mode="auto"):
    return sum(x.kind == "linereset" for x in parse_swd(bits, mode))


OKS = (transfer(OK, True, DATA, 0), transfer(OK, False, 0x50000000, 4),
       transfer(OK, True, 7, 4))
RESET = [1] * 56 + [0] * 4


def followers(phase):
    return {
        "ok transfers": (list(OKS), 1),
        "waits, then ok": ([transfer(WAIT, True, phase=phase),
                            transfer(WAIT, False, DATA, phase=phase),
                            transfer(FAULT, False, 0x12345678, 8, phase=phase),
                            transfer(WAIT, True, phase=phase), *OKS], 1),
        "line reset": ([RESET, *OKS], 2),
        # idle 0: a line reset right up against the transfer
        "line reset at once": ([[1] * 56], 2),
        "the end": ([], 1),
    }


@pytest.mark.parametrize("phase", [True, False], ids=["present", "skipped"])
@pytest.mark.parametrize("read_", [True, False], ids=["read", "write"])
@pytest.mark.parametrize("ack", [WAIT, FAULT])
def test_wait_and_fault_in_both_forms(ack, read_, phase):
    own = "always" if phase else "never"
    for idle, (name, (after, wanted_resets)) in itertools.product(
            range(0, 41), followers(phase).items()):
        first = transfer(ack, read_, DATA, phase=phase)
        bits, truth = capture(first, *after, idle=idle)
        if name == "line reset at once" and idle:
            continue
        for mode in ("auto", own):
            assert read(bits, mode) == truth, (mode, idle, name)
            assert resets(bits, mode) == wanted_resets, (mode, idle, name)


def test_both_forms_mixed_in_one_capture():
    parts = [transfer(WAIT, True, phase=True), transfer(WAIT, True),
             transfer(WAIT, False, DATA, phase=True), transfer(WAIT, False),
             transfer(FAULT, False), transfer(FAULT, True, phase=True),
             *OKS]
    for idle in range(0, 41):
        for order in (parts, parts[::-1]):
            bits, truth = capture(*order, idle=idle)
            assert read(bits) == truth, idle


@pytest.mark.parametrize("phase", [True, False], ids=["present", "skipped"])
@pytest.mark.parametrize("read_", [True, False], ids=["read", "write"])
@pytest.mark.parametrize("idle", [0, 8])
def test_a_capture_that_ends_inside_a_transfer(phase, read_, idle):
    """Nothing is invented and no value is made up from part of a data phase."""
    parts = [OKS[0], transfer(WAIT, read_, DATA, phase=phase), OKS[1]]
    bits, truth = capture(*parts, idle=idle)
    for cut in range(len(bits) + 1):
        for mode in ("auto", "always" if phase else "never"):
            got = read(bits[:cut], mode)
            assert len(got) <= len(truth), (cut, mode)
            for mine, true in zip(got, truth):
                assert mine[:4] == true[:4], (cut, mode)
                assert mine[4] in (true[4], None), (cut, mode)


@pytest.mark.parametrize("phase", [True, False], ids=["present", "skipped"])
@pytest.mark.parametrize("read_", [True, False], ids=["read", "write"])
def test_a_capture_that_starts_inside_a_transfer(phase, read_):
    """What is left of the cut-off transfer may look like a request and take
    the ones after it with it, in every setting. Judging for itself the
    parser does no worse than one that is told, and it finds its way back."""
    first = transfer(WAIT, read_, DATA, phase=phase)
    rest = [transfer(WAIT, read_, DATA, phase=phase), *OKS]
    bits, truth = capture(first, *rest, idle=8, reset=False)
    own = "always" if phase else "never"
    for cut in range(1, len(first[0]) + 8):
        got = read(bits[cut:])
        assert got == read(bits[cut:], own), cut
        assert got[-1] == truth[-1], cut


@pytest.mark.parametrize("ack", [0, 3, 5, 6, NO_ACK])
@pytest.mark.parametrize("read_", [True, False])
def test_an_answer_that_is_not_wait_or_fault_keeps_its_data_phase(ack, read_):
    """No ACK and invalid ACKs: a host cannot tell what was answered, so it
    allows for a data phase. All three settings read it the same way."""
    released = transfer(ack, read_, RELEASED, phase=True, parity=1)
    bits, truth = capture(released, OKS[0], idle=0)
    for mode in DATA_PHASE_MODES:
        assert read(bits, mode) == truth
    # cut off, the parser goes on through the rest as it always has
    assert read(bits[:80], "auto")[0][3:] == (ack, None, None)


def test_the_settings_for_one_form_misread_the_other():
    parts = [transfer(WAIT, True), *OKS]
    bits, truth = capture(*parts)
    assert read(bits, "never") == read(bits) == truth
    assert read(bits, "always") != truth
    bits, truth = capture(transfer(WAIT, False, DATA, phase=True), *OKS)
    assert read(bits, "always") == read(bits) == truth
    assert read(bits, "never")[0][4] is None


def test_an_unknown_setting_is_refused():
    with pytest.raises(ValueError, match="data_phase must be one of"):
        list(parse_swd([0], "sometimes"))


def test_each_step_is_reported_to_the_caller():
    seen = []
    list(parse_swd([0, 0, 0], tick=seen.append))
    assert seen == [0, 1, 2]


def test_where_each_transfer_ends():
    for phase, length in ((True, 46), (False, 13)):
        bits, _ = capture(transfer(WAIT, False, DATA, phase=phase), OKS[0])
        items = [x for x in parse_swd(bits) if x.kind == "xfer"]
        assert [(x.end - x.start, x.skipped) for x in items] == [
            (length, not phase), (46, False)]
        assert items[0].end <= items[1].start


# -- what cannot be told apart ------------------------------------------------

def test_a_waited_write_of_zero_cannot_be_told_from_idle_clocks():
    """Data 0 with parity 0 is 33 low clocks. It is reported as no data phase."""
    bits, truth = capture(transfer(WAIT, False, 0, phase=True), *OKS)
    skipped, _ = capture(transfer(WAIT, False), [0] * 33, *OKS)
    assert bits == skipped
    assert read(bits)[0] == truth[0][:4] + (None, None)
    assert read(bits)[1:] == truth[1:]
    assert read(bits, "always") == truth


def test_a_released_read_before_a_long_line_reset_keeps_its_data():
    """83 ones hold either the rest of the data phase and a line reset, or a
    longer line reset. The line reset is found either way."""
    for ones, data in ((82, None), (83, RELEASED)):
        bits, _ = capture(transfer(WAIT, True), [1] * ones, idle=0)
        bits, truth = capture(transfer(WAIT, True), idle=0)
        bits += [1] * ones + [0] * 4
        assert read(bits)[0][4] == data, ones
        assert resets(bits) == 2


def test_waited_write_data_that_looks_like_a_request():
    """0x1234 spells a request. Here both readings make sense, so no data
    phase is reported and a transfer is read out of the data."""
    bits, truth = capture(
        transfer(WAIT, True, phase=True), transfer(WAIT, False, phase=True),
        transfer(FAULT, False, 0x1234, 8, phase=True),
        transfer(WAIT, True, phase=True), *OKS, idle=12)
    got = read(bits)
    assert got[2] == truth[2][:4] + (None, None)
    assert len(got) == len(truth) + 1
    assert read(bits, "always") == truth


def test_a_write_with_wrong_parity_counts_against_a_data_phase():
    bits, _ = capture(transfer(WAIT, False, DATA, phase=True,
                               parity=odd(DATA) ^ 1), OKS[0])
    assert read(bits)[0][4] is None
    assert read(bits, "always")[0][4:] == (DATA, False)


def test_a_short_capture_with_a_whole_request_after_a_skipped_wait():
    bits, truth = capture(transfer(WAIT, False), idle=0)
    bits += [0] * 2 + OKS[0][0][:12]
    assert read(bits) == truth + [OKS[0][1][:4] + (None, None)]


def test_a_capture_that_ends_in_idle_clocks_after_a_waited_write():
    bits, truth = capture(transfer(WAIT, False), idle=8)
    assert read(bits) == truth


def test_jtag_to_swd_between_two_line_resets():
    bits = [1] * 56 + word(0xE79E, 16) + [1] * 56 + [0] * 4
    assert [x.kind for x in parse_swd(bits)] == [
        "linereset", "jtag2swd", "linereset"]


# -- in bulk --------------------------------------------------------------------

IDLES = {
    "none": lambda r: 0,
    "8": lambda r: 8,
    "0 to 40": lambda r: r.randrange(41),
    "0 or 8": lambda r: r.choice((0, 8)),
}


def traffic(rng, phase, idle, count=12):
    """Random traffic. ``phase`` True, False, or None for a choice each time."""
    bits, truth = list(RESET), []
    for _ in range(count):
        if rng.random() < 0.04:
            bits += [1] * rng.randrange(50, 70) + [0] * max(2, idle(rng))
        ack = rng.choices((OK, WAIT, FAULT), (5, 4, 1))[0]
        present = ack == OK or (rng.random() < 0.5 if phase is None else phase)
        value = rng.choice((0, RELEASED, 1, 0x50000000, 0xF0,
                            rng.getrandbits(32), rng.getrandbits(32),
                            rng.getrandbits(32), rng.getrandbits(8)))
        clocks, said = transfer(ack, bool(rng.randrange(2)), value,
                                rng.choice((0, 4, 8, 12)), rng.randrange(2),
                                phase=present)
        bits += clocks + [0] * idle(rng)
        truth.append(said)
    return bits, truth


def errors(truth, got):
    """(lost or invented, wrong data presence) between two transfer lists."""
    match = difflib.SequenceMatcher(
        None, [t[:4] for t in truth], [g[:4] for g in got], autojunk=False)
    blocks = match.get_matching_blocks()
    hit = sum(b.size for b in blocks)
    data = sum(truth[b.a + k] != got[b.b + k]
               for b in blocks for k in range(b.size))
    return len(truth) + len(got) - 2 * hit, data


@pytest.mark.parametrize("name", IDLES)
def test_random_traffic_without_a_data_phase_is_exact(name):
    rng = random.Random(7)
    for k in range(300):
        bits, truth = traffic(rng, False, IDLES[name])
        assert read(bits) == truth, k
        assert read(bits, "never") == truth, k


@pytest.mark.parametrize("name", IDLES)
def test_random_traffic_with_a_data_phase(name):
    """Exact when told so. Judging for itself it mostly misses the data of a
    waited write of 0, and rarely takes write data for a request."""
    rng = random.Random(7)
    total = lost = wrong = 0
    for k in range(300):
        bits, truth = traffic(rng, True, IDLES[name])
        assert read(bits, "always") == truth, k
        away, data = errors(truth, read(bits))
        total, lost, wrong = total + len(truth), lost + away, wrong + data
    assert lost < 0.01 * total
    assert wrong < 0.05 * total


def test_the_host_decoder_takes_the_setting():
    bits, truth = capture(transfer(WAIT, False, DATA, phase=True), *OKS)
    clk, dio = [], []
    for bit in bits:
        clk += [0, 0, 1, 1]
        dio += [bit] * 4
    channels = [clk, clk, clk, dio]
    for mode, first in (("always", DATA), ("never", None), ("auto", DATA)):
        events = decode_swd(channels, 1, data_phase=mode)
        got = [e for e in events if e["type"] == "xfer"]
        assert got[0]["data"] == first
    assert decode_swd(channels, 1) == decode_swd(channels, 1, data_phase="auto")
