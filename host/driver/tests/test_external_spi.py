"""External-pin SPI: all modes, both bit orders, pin routes, failures, release.

The device on the wire is simulated from the symbol stream and the routes the
driver sets, with time in system clocks as the FPGA has it: a symbol lasts
Bit_Div + 1 clocks (one more after every fourth), the pins follow one clock
after the engine, and RX sample i is the line as it stood when symbol i was
about to leave. The driver's decoder is not used to say where the bits are.
"""
from unittest.mock import MagicMock

import pytest

from driver import bit_bang
from driver.spi_protocol import (CMD_ABORT_CAPTURE, CMD_GEN_STOP,
                                 GEN_FLAG_SPI_TEST, REG_GEN_AUX_PINS,
                                 REG_GEN_BAUD, REG_GEN_DATA, REG_GEN_PINS,
                                 REG_GEN_PROTO)

SCLK, MOSI, MISO, CS = 8, 9, 10, 11


class Device:
    """An SPI slave: samples on one edge of its mode, shifts on the other.

    It drives bit n of its reply once it has sampled n bits, changing only on
    CS falling (CPHA=0) or on a shifting edge, *delay* clocks later.
    """

    def __init__(self, mode, reply, delay=1, lsb_first=False):
        self.cpol, self.cpha = mode >> 1, mode & 1
        self.delay, self.lsb_first = delay, lsb_first
        self.reply_bits = [b for byte in reply for b in self._bits(byte)]
        self.received_bits, self.edges = [], []

    def _bits(self, byte):
        order = range(8) if self.lsb_first else range(7, -1, -1)
        return [(byte >> i) & 1 for i in order]

    @property
    def received(self):
        bits, weights = self.received_bits, self._weights()
        return bytes(sum(w * b for w, b in zip(weights, bits[i:i + 8]))
                     for i in range(0, len(bits) // 8 * 8, 8))

    def _weights(self):
        order = range(8) if self.lsb_first else range(7, -1, -1)
        return [1 << i for i in order]

    def run(self, levels):
        """*levels*: (time, sclk, mosi, cs) changes. Returns MISO(time)."""
        changes = []

        def drive(at):
            n = len(self.received_bits)
            changes.append((at + self.delay,
                            self.reply_bits[n] if n < len(self.reply_bits)
                            else 1))

        sclk_before, cs_before = None, 1
        for time, sclk, mosi, cs in levels:
            if cs_before and not cs and not self.cpha:
                drive(time)
            if sclk_before is not None and sclk != sclk_before and not cs:
                leading = sclk != self.cpol
                self.edges.append((time, sclk))
                if leading != bool(self.cpha):
                    self.received_bits.append(mosi)
                else:
                    drive(time)
            sclk_before, cs_before = sclk, cs

        def miso(time):
            value = 1
            for at, level in changes:
                if at <= time:
                    value = level
            return value
        return miso


class Bench:
    """Stands in for the generator, its routes and the RX FIFO."""

    def __init__(self, device_spi, slave=None, sclk_idle_before=1):
        self.slave, self.spi = slave, device_spi
        self.sclk_idle_before = sclk_idle_before
        self.writes, self.symbols, self.aux, self.pins = [], None, {}, {}
        device_spi.pkt = MagicMock()
        device_spi.pkt.write_register.side_effect = \
            lambda reg, value: self.writes.append((reg, value))
        device_spi.pkt.load_gen_data.side_effect = self.load
        device_spi.spi.flush = MagicMock()
        device_spi._aux_pins = MagicMock(
            side_effect=lambda **kw: self.aux.update(kw))
        device_spi._start_gen_accepted = MagicMock(return_value=True)
        device_spi._wait_gen_idle = MagicMock(return_value=True)
        device_spi.gen_rx_read = self.rx

    def load(self, packed):
        self.symbols = [(b >> (2 * k)) & 3 for b in packed for k in range(4)]
        return True

    def levels(self):
        """(time, sclk, mosi, cs) at each change of the pins, and tick times."""
        div = dict(self.writes)[REG_GEN_BAUD]
        pins = dict(self.writes)[REG_GEN_PINS]
        tx, sclk = pins & 0x1F, (pins >> 8) & 0x1F
        assert sclk == SCLK
        cs_on_data = tx == CS
        aux_cs = self.aux.get("cs_pin") is not None
        ticks, now = [], div + 1
        for i in range(len(self.symbols)):
            ticks.append(now)
            now += div + 1 + (i % 4 == 3)
        # busy: the engine still idles high, and the aux CS is already low
        levels = [(0, 1, 1, 1),
                  (1, 1, 1, 0 if aux_cs else 1)]
        for tick, symbol in zip(ticks, self.symbols):
            data = symbol & 1
            cs = data if cs_on_data else (0 if aux_cs else 1)
            levels.append((tick + 1, symbol >> 1, data, cs))
        return levels, ticks

    def rx(self, max_bytes):
        levels, ticks = self.levels()
        miso = self.slave.run(levels)
        bits = [miso(t - 1) for t in ticks]
        bits = bits[:len(bits) // 8 * 8]    # a part byte is never pushed
        return bytes(sum(bit << i for i, bit in enumerate(bits[j:j + 8]))
                     for j in range(0, len(bits), 8))[:max_bytes]


def transfer(device_spi, **kw):
    args = dict(mosi_pin=MOSI, miso_pin=MISO, cs_pin=CS)
    args.update(kw)
    return device_spi.external_spi_transfer(SCLK, **args)


TX = bytes([0x9F, 0x00, 0xA5, 0x01])
REPLY = bytes([0x12, 0x80, 0x55, 0xFE, 0x01, 0x7F])


@pytest.mark.parametrize("lsb_first", [False, True])
@pytest.mark.parametrize("clock", [10_000, 1_000_000, 2_000_000])
@pytest.mark.parametrize("mode", [0, 1, 2, 3])
def test_full_duplex_without_mosi_sees_a_cleanly_framed_device(
        device_spi, mode, clock, lsb_first):
    """With CS on the symbol stream the framing is exact in every mode."""
    slave = Device(mode, REPLY, lsb_first=lsb_first)
    Bench(device_spi, slave)
    got = transfer(device_spi, tx=b"", read_len=6, mosi_pin=None, mode=mode,
                   sclk_hz=clock, lsb_first=lsb_first)
    assert got == REPLY
    assert len(slave.edges) == 6 * 16       # no edge but the clocks


@pytest.mark.parametrize("lsb_first", [False, True])
@pytest.mark.parametrize("mode", [2, 3])
def test_full_duplex_with_cpol_one_is_clean(device_spi, mode, lsb_first):
    slave = Device(mode, REPLY, lsb_first=lsb_first)
    Bench(device_spi, slave)
    got = transfer(device_spi, tx=TX, read_len=2, mode=mode,
                   lsb_first=lsb_first)
    assert got == REPLY
    assert slave.received == TX + b"\xff\xff"
    assert len(slave.edges) == 6 * 16


@pytest.mark.parametrize("lsb_first", [False, True])
def test_mode_zero_with_aux_cs_has_one_extra_falling_edge(
        device_spi, lsb_first):
    """The known limit: SCLK is high when CS falls, then goes to idle. A
    device that only advances after it has sampled does not mind."""
    slave = Device(0, REPLY, lsb_first=lsb_first)
    bench = Bench(device_spi, slave)
    got = transfer(device_spi, tx=TX, read_len=2, fill=0, lsb_first=lsb_first)
    assert got == REPLY and slave.received == TX + b"\0\0"
    assert len(slave.edges) == 6 * 16 + 1
    levels, _ = bench.levels()
    assert slave.edges[0] == (levels[2][0], 0)      # the lead-in symbol


def test_mode_one_with_aux_cs_samples_one_bit_too_many(device_spi):
    """Why the tool warns: the extra falling edge is a mode 1 sample edge."""
    slave = Device(1, REPLY)
    Bench(device_spi, slave)
    got = transfer(device_spi, tx=TX, mode=1)
    assert len(slave.received_bits) == len(TX) * 8 + 1
    assert slave.received != TX and got != REPLY[:4]


@pytest.mark.parametrize("delay_symbols", [0, 0.5, 0.9])
@pytest.mark.parametrize("mode", [0, 1, 2, 3])
def test_a_slow_device_is_read_within_half_a_clock(
        device_spi, mode, delay_symbols):
    div = round(100_000_000 / 2_000_000 - 1.25)
    slave = Device(mode, REPLY, delay=int(div * delay_symbols))
    Bench(device_spi, slave)
    assert transfer(device_spi, read_len=6, mosi_pin=None, mode=mode) == REPLY


def test_a_device_slower_than_half_a_clock_is_read_wrongly(device_spi):
    Bench(device_spi, Device(0, REPLY, delay=60))
    assert transfer(device_spi, read_len=6, mosi_pin=None) != REPLY


@pytest.mark.parametrize("mode", [0, 1, 2, 3])
def test_symbols_frame_the_clocks(mode):
    idle = mode >> 1
    for cs_on_data in (False, True):
        symbols, samples = bit_bang.spi_transfer_symbols(
            b"\xa5\x0f", mode, cs_on_data=cs_on_data)
        assert len(symbols) % 8 == 0 and len(samples) == 16
        assert symbols[0] >> 1 == symbols[-1] >> 1 == idle
        # each sample symbol starts the edge the mode samples on
        rising = (mode & 1) == idle
        for i in samples:
            assert (symbols[i - 1] >> 1, symbols[i] >> 1) == \
                ((0, 1) if rising else (1, 0))
    assert [s & 1 for s in symbols[:4]] == [1, 1, 0, 0]
    assert [s & 1 for s in symbols[-4:]] == [0, 0, 1, 1]


def test_the_longest_transfer_fits_and_one_more_byte_does_not(device_spi):
    limit = bit_bang.max_spi_transfer_bytes()
    assert limit == 63
    bench = Bench(device_spi, Device(3, bytes(range(63))))
    assert transfer(device_spi, read_len=63, mode=3) == bytes(range(63))
    assert len(bench.symbols) == 1016 <= bit_bang.MAX_SYMBOLS
    for read_len in (64, 0):
        with pytest.raises(ValueError, match="1 to 63"):
            transfer(device_spi, read_len=read_len)


def test_routes_and_flags(device_spi):
    bench = Bench(device_spi, Device(0, REPLY))
    transfer(device_spi, tx=b"\x9f")
    writes = dict(bench.writes)
    assert writes[REG_GEN_DATA] == (1 << 8) | GEN_FLAG_SPI_TEST
    assert writes[REG_GEN_PROTO] == 0
    assert writes[REG_GEN_PINS] == MOSI | (SCLK << 8)
    assert bench.aux == {"cs_pin": CS, "miso_pin": MISO}
    device_spi.pkt.transaction.assert_called_once_with(
        CMD_ABORT_CAPTURE, timeout=0.5)


def test_no_mosi_puts_cs_on_the_data_output(device_spi):
    bench = Bench(device_spi, Device(0, REPLY))
    transfer(device_spi, read_len=1, mosi_pin=None)
    assert dict(bench.writes)[REG_GEN_PINS] == CS | (SCLK << 8)
    assert bench.aux == {"cs_pin": None, "miso_pin": MISO}


def test_no_cs_and_no_mosi(device_spi):
    bench = Bench(device_spi)
    device_spi.gen_rx_read = lambda max_bytes: b"\xff" * max_bytes
    assert transfer(device_spi, read_len=2, mosi_pin=None,
                    cs_pin=None) == b"\xff\xff"
    assert dict(bench.writes)[REG_GEN_PINS] == 24 | (SCLK << 8)
    assert bench.aux == {"cs_pin": None, "miso_pin": MISO}


def test_no_miso_clocks_out_and_reads_nothing(device_spi):
    bench = Bench(device_spi)
    device_spi.gen_rx_read = MagicMock()
    assert transfer(device_spi, tx=b"\x01", miso_pin=None) is None
    device_spi.gen_rx_read.assert_not_called()
    assert bench.aux == {"cs_pin": CS, "miso_pin": None}


@pytest.mark.parametrize("args,match", [
    ({"mosi_pin": SCLK}, "different external"),
    ({"miso_pin": 23}, "different external"),
    ({"cs_pin": -1}, "different external"),
    ({"mosi_pin": None}, "no MOSI"),
    ({"read_len": -1}, "negative"),
    ({"sclk_hz": 9_999}, "10 kHz to 2 MHz"),
    ({"sclk_hz": 2_000_001}, "10 kHz to 2 MHz"),
    ({"mode": 4}, "mode"),
])
def test_bad_requests_touch_nothing(device_spi, args, match):
    bench = Bench(device_spi)
    with pytest.raises(ValueError, match=match):
        transfer(device_spi, tx=b"\x00", **args)
    assert not bench.writes and bench.symbols is None


def test_sclk_is_required(device_spi):
    Bench(device_spi)
    with pytest.raises(ValueError, match="different external"):
        device_spi.external_spi_transfer(None, b"\0")


@pytest.mark.parametrize("failing,match", [
    ("_start_gen_accepted", "did not start"),
    ("_wait_gen_idle", "did not finish"),
])
def test_a_generator_that_does_not_run_is_an_error(device_spi, failing, match):
    Bench(device_spi)
    getattr(device_spi, failing).return_value = False
    with pytest.raises(RuntimeError, match=match):
        transfer(device_spi, tx=b"\0")


def test_the_wait_covers_a_slow_burst(device_spi):
    Bench(device_spi, Device(0, REPLY))
    transfer(device_spi, read_len=63, sclk_hz=10_000)
    assert device_spi._wait_gen_idle.call_args.kwargs["timeout"] > 0.1


def test_short_rx_is_an_error(device_spi):
    Bench(device_spi)
    device_spi.gen_rx_read = lambda max_bytes: b"\xff"
    with pytest.raises(RuntimeError, match="incomplete"):
        transfer(device_spi, tx=b"\0")


def test_release_leaves_no_route_flag_or_pin(device_spi):
    bench = Bench(device_spi, Device(0, REPLY))
    transfer(device_spi, tx=b"\0")
    device_spi.pkt.transaction.reset_mock()
    bench.writes.clear()
    device_spi.external_release()
    device_spi.pkt.transaction.assert_called_once_with(
        CMD_GEN_STOP, timeout=0.5)
    assert dict(bench.writes) == {REG_GEN_DATA: 1 << 8, REG_GEN_PROTO: 0,
                                  REG_GEN_PINS: 3 | (1 << 8)}
    device_spi._aux_pins.assert_called_with()
