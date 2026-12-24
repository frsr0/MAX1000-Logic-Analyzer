"""SWD bit stream parser, shared by both SWD decoders.

The input is one SWDIO bit per SWCLK rising edge. A transfer is 8 request
clocks, a turnaround and 3 ACK clocks, then:

* with a data phase: 32 data bits, parity and the other turnaround -
  46 clocks in all, for reads and writes;
* without one: only the turnaround - 13 clocks.

After ACK OK the data phase is always there. After WAIT or FAULT it is there
only if overrun detection is on (Arm ADIv5), which a passive capture does not
show. ``data_phase`` is therefore ``"always"``, ``"never"`` or ``"auto"``.

``auto`` decides each WAIT or FAULT by reading on from both places. A reading
makes sense up to the first clock at which, after idle lows, something starts
that is neither a line reset (50 or more ones) nor a valid request with an ACK
of OK, WAIT, FAULT or none (111), an OK transfer having correct data parity.
The end of the capture makes sense. Each later WAIT or FAULT may be read
either way, and a write's data phase with wrong parity is evidence against
there being one. The reading that makes sense further wins, judged over the
next ``HORIZON`` clocks. A tie is read as "no data phase", so that no value is
reported without evidence for it. A capture that ends inside the data phase
is read as having one, unless a whole request starts inside it.

One tie goes the other way: a read followed by a run of ones long enough for
a released data phase and then a whole line reset (83 after the turnaround)
keeps its data phase. Either reading leaves the same line reset and the same
transfers after it.

No ACK (111) and invalid ACKs are not WAIT or FAULT: they are read with the
data phase, as a host must allow for one when it cannot tell what was
answered.
"""
from collections import namedtuple

DATA_PHASE_MODES = ("auto", "always", "never")

#: ``start``/``end`` are bit indices; ``end`` is the first clock after it.
SwdItem = namedtuple(
    "SwdItem", "kind start end apndp rnw addr ack data parity_ok skipped",
    defaults=(None,) * 6 + (False,))

HORIZON = 1024
_OK, _WAIT, _FAULT, _NO_ACK = 1, 2, 4, 7
_HEADER_AND_ACK = 12
_SKIPPED = 13          # ... and the turnaround
_FULL = 46             # ... or the data phase and its turnaround
_LINE_RESET = 50
# ones after a skipping reading's turnaround that hold both the rest of a
# released read (33 clocks) and a whole line reset
_RELEASED_THEN_RESET = 33 + _LINE_RESET
_JTAG_TO_SWD = 0xE79E


def _value(raw, start, count):
    value = 0
    for k in range(count):
        value |= raw[start + k] << k
    return value


def _run_of_ones(raw, start):
    end = raw.find(0, start)
    return (len(raw) if end < 0 else end) - start


def _request(raw, i):
    """(apndp, rnw, addr) of the request at ``i``, or None if it is not one."""
    apndp, rnw, a2, a3, parity, stop, park = raw[i + 1:i + 8]
    if stop != 0 or park != 1 or (apndp ^ rnw ^ a2 ^ a3) != parity:
        return None
    return apndp, rnw, (a3 << 3) | (a2 << 2)


def _data_start(i, rnw):
    return i + _HEADER_AND_ACK + (0 if rnw else 1)   # a write turns round first


def _parity_ok(raw, start):
    return (raw.count(1, start, start + 32) & 1) == raw[start + 32]


class _Lookahead:
    """How far a reading of the bits keeps making sense. Each request position
    is judged once, so a long capture stays linear in time."""

    def __init__(self, raw):
        self.raw = raw
        self.never = len(raw) + _FULL      # no violation before the end
        self.known = {}

    def _judge(self, q):
        """(clock, None) if that settles it, else (None, places to go on)."""
        raw, n = self.raw, len(self.raw)
        if _run_of_ones(raw, q) >= _LINE_RESET or q + _HEADER_AND_ACK > n:
            return self.never, None
        request = _request(raw, q)
        ack = _value(raw, q + 9, 3)
        if request is None or ack not in (_OK, _WAIT, _FAULT, _NO_ACK):
            return q, None
        rnw = request[1]
        start = _data_start(q, rnw)
        complete = start + 33 <= n
        if ack in (_WAIT, _FAULT):
            if not complete:
                return self.never, None
            if rnw or _parity_ok(raw, start):
                return None, (q + _SKIPPED, q + _FULL)
            return None, (q + _SKIPPED,)
        if not complete:
            return self.never, None
        if ack == _OK and not _parity_ok(raw, start):
            return q, None
        return None, (q + _FULL,)

    def reach(self, p):
        """The first clock from ``p`` that a reading cannot explain."""
        first = self.raw.find(1, p)
        if first < 0:
            return self.never
        stack = [first]
        while stack:
            q = stack[-1]
            if q in self.known:
                stack.pop()
                continue
            settled, places = self._judge(q)
            if places is None:
                self.known[q] = settled
                continue
            after = [self.raw.find(1, place) for place in places]
            unknown = [a for a in after if a >= 0 and a not in self.known]
            if unknown:
                stack.extend(unknown)
                continue
            self.known[q] = max(
                self.never if a < 0 else self.known[a] for a in after)
        return self.known[first]

    def skips(self, i, rnw):
        """Whether the WAIT or FAULT transfer at ``i`` has no data phase."""
        raw, n = self.raw, len(self.raw)
        start = _data_start(i, rnw)
        if start + 33 > n:
            q = raw.find(1, i + _SKIPPED)
            # too short for a line reset; only a whole request can show
            # that there was no data phase
            return (q >= 0 and q + _HEADER_AND_ACK <= n
                    and _request(raw, q) is not None
                    and _value(raw, q + 9, 3) in (_OK, _WAIT, _FAULT, _NO_ACK))
        if not rnw and not _parity_ok(raw, start):
            return True
        if rnw and _run_of_ones(raw, i + _SKIPPED) >= _RELEASED_THEN_RESET:
            return False
        limit = i + HORIZON
        return (min(self.reach(i + _SKIPPED), limit)
                >= min(self.reach(i + _FULL), limit))


def parse_swd(bits, data_phase="auto", tick=None):
    """Yield the line resets, JTAG-to-SWD selects and transfers in ``bits``.

    ``tick(i)`` is called before each step, for progress and cancellation.
    """
    if data_phase not in DATA_PHASE_MODES:
        raise ValueError(f"data_phase must be one of {DATA_PHASE_MODES}")
    raw = bytes(bits)
    n = len(raw)
    ahead = _Lookahead(raw)
    i = 0
    while i < n:
        if tick is not None:
            tick(i)
        if not raw[i]:                                   # idle
            i += 1
            continue
        run = _run_of_ones(raw, i)
        if run >= _LINE_RESET:
            yield SwdItem("linereset", i, i + run)
            i += run
            # JTAG-to-SWD select sequence sits between two resets
            if i + 16 <= n and _value(raw, i, 16) == _JTAG_TO_SWD:
                yield SwdItem("jtag2swd", i, i + 16)
                i += 16
            continue
        if i + _HEADER_AND_ACK > n:                      # header + Trn + ACK
            break
        request = _request(raw, i)
        if request is None:
            i += 1
            continue
        apndp, rnw, addr = request
        ack = _value(raw, i + 9, 3)
        start = _data_start(i, rnw)
        refused = ack in (_WAIT, _FAULT)
        skipped = refused and (
            data_phase == "never"
            or (data_phase == "auto" and ahead.skips(i, rnw)))
        data = parity_ok = None
        if skipped:
            end = resume = i + _SKIPPED
        elif start + 33 <= n:
            data = _value(raw, start, 32)
            parity_ok = _parity_ok(raw, start)
            end = resume = start + 33 + (1 if rnw else 0)
        else:
            end = start
            # The cut-off data phase owns the rest, which is too short to
            # hold a line reset. Nothing is promised after any other ACK.
            resume = n if ack in (_OK, _WAIT, _FAULT) else start
        yield SwdItem("xfer", i, end, apndp, rnw, addr, ack, data, parity_ok,
                      skipped)
        i = resume
