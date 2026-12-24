"""External-pin I2C: read, line check, bus clear and release.

The RX samples come from a small simulated slave that watches SCL and SDA edge
by edge, symbol by symbol, so the driver's decoder is not checked against its
own idea of where the bits are.
"""
from unittest.mock import MagicMock

import pytest

from driver import bit_bang
from driver.spi_protocol import (CMD_GEN_STOP, REG_GEN_AUX_PINS, REG_GEN_DATA,
                                 REG_GEN_PINS, REG_GEN_PROTO)


class Slave:
    """An open-drain I2C device that follows the wire.

    *nack* names the bytes (0-based, over the whole message) it leaves
    unacknowledged; after that it takes no part until the next START.
    """

    def __init__(self, address=0x50, data=b"", nack=()):
        self.address, self.data, self.nack = address, bytes(data), set(nack)
        self.written = bytearray()

    def wire(self, symbols, stuck_sda=False, stuck_scl=False):
        """(SDA, SCL) levels per symbol."""
        sda_levels, scl_levels = [], []
        pull, state, bits, byte, count, sent = False, "idle", 0, 0, 0, 0
        scl_before, sda_before = 1, 1
        for symbol in symbols:
            scl = 0 if stuck_scl else (symbol >> 1) & 1
            master = symbol & 1
            if scl_before and not scl:      # SCL fell: change what we drive
                pull = False
                if state == "receive" and bits == 8:
                    acked = count not in self.nack and (
                        not first or byte >> 1 == self.address)
                    pull = acked
                    if first:
                        reading = byte & 1
                    else:
                        self.written.append(byte)
                    state = "ack" if acked else "idle"
                    count += 1
                elif state == "ack":
                    state = "send" if first and reading else "receive"
                    first, bits, byte = False, 0, 0
                    if state == "send":
                        pull = not self._bit(sent, 0)
                elif state == "send":
                    if bits < 8:
                        pull = not self._bit(sent, bits)
                    else:
                        state = "master_ack"
                elif state == "master_ack":
                    if master_nack:
                        state = "idle"
                    else:
                        sent, state, bits = sent + 1, "send", 0
                        pull = not self._bit(sent, 0)
            sda = 0 if stuck_sda or pull else master
            if scl and not scl_before:      # SCL rose: sample
                if state == "receive":
                    byte, bits = (byte << 1) | sda, bits + 1
                elif state == "send":
                    bits += 1
                elif state == "master_ack":
                    master_nack = sda
            elif scl and scl_before and sda != sda_before:
                if not sda:                 # START or repeated START
                    state, bits, byte, first, pull = "receive", 0, 0, True, False
                else:                       # STOP
                    state, pull = "idle", False
            sda_levels.append(sda)
            scl_levels.append(scl)
            scl_before, sda_before = scl, sda
        return sda_levels, scl_levels

    def _bit(self, index, bit):
        value = self.data[index] if index < len(self.data) else 0xFF
        return (value >> (7 - bit)) & 1


def attach(device_spi, slave, delay=1, **faults):
    """Make the driver's generator and RX FIFO behave like a wired bus.

    *delay* is how many symbols the RX sample lags the wire.
    """
    device_spi.pkt = MagicMock()
    device_spi.spi.flush = MagicMock()
    loaded = {"miso": "sda"}
    bursts = []

    def aux(miso_pin=None, **_):
        loaded["miso"] = "scl" if miso_pin == loaded.get("scl_pin") else "sda"

    def load(packed):
        loaded["symbols"] = [(b >> (2 * k)) & 3 for b in packed for k in range(4)]

    def burst(max_bytes):
        symbols = loaded["symbols"]
        bursts.append(symbols)
        sda, scl = slave.wire(symbols, **faults)
        line = scl if loaded["miso"] == "scl" else sda
        rx = [1] * delay + line[:len(line) - delay]
        rx = rx[:len(symbols) // 8 * 8]     # a part byte is never pushed
        return bytes(sum(bit << i for i, bit in enumerate(rx[j:j + 8]))
                     for j in range(0, len(rx), 8))[:max_bytes]

    device_spi._aux_pins = MagicMock(side_effect=aux)
    device_spi._load_gen_data = load
    device_spi._start_gen_accepted = MagicMock(return_value=True)
    device_spi._wait_gen_idle = MagicMock(return_value=True)
    device_spi.gen_rx_read = burst
    loaded["scl_pin"] = 16
    return bursts


@pytest.mark.parametrize("delay", [0, 1, 2])
@pytest.mark.parametrize("register", [b"\x10", b"\x01\x00", b""])
def test_read_returns_the_slave_bytes_at_any_sample_offset(
        device_spi, delay, register):
    data = bytes([0x00, 0xFF, 0x55, 0xA5, 0x01, 0x80])
    slave = Slave(data=data)
    attach(device_spi, slave, delay)
    got, acks = device_spi.external_i2c_read(register, len(data), 0x50)
    assert got == data
    assert acks == (True,) * (len(register) + 2 if register else 1)
    assert bytes(slave.written) == register


def test_longest_reads_fit_the_generator_fifo(device_spi):
    for register, limit in ((b"", 27), (b"\x00", 25), (b"\x00\x00", 24)):
        attach(device_spi, Slave(data=bytes(range(limit))))
        assert device_spi.external_i2c_read(register, limit, 0x50)[0] \
            == bytes(range(limit))
        with pytest.raises(ValueError, match=f"1 to {limit} bytes"):
            device_spi.external_i2c_read(register, limit + 1, 0x50)
    with pytest.raises(ValueError, match="1 to 27"):
        device_spi.external_i2c_read(b"", 0, 0x50)
    with pytest.raises(ValueError, match="0x00 to 0x7F"):
        device_spi.external_i2c_read(b"", 1, 0x80)


def test_a_plain_read_has_no_repeated_start():
    symbols = bit_bang.i2c_plain_read_symbols(2, 0xA1)
    assert len(symbols) == 44 + 36 * 2
    slave = Slave(data=b"\x12\x34")
    sda, scl = slave.wire(symbols)
    starts = sum(scl[i] and scl[i - 1] and sda[i - 1] and not sda[i]
                 for i in range(1, len(sda)))
    assert starts == 1 and not slave.written
    assert len(bit_bang.i2c_plain_read_symbols(27, 0xA1)) <= bit_bang.MAX_SYMBOLS


# A byte the slave refuses still lets it answer after the repeated START; the
# read address is then the next byte it counts.
@pytest.mark.parametrize("register,nack,expected", [
    (b"\x10", (0, 1), (False, False, False)),   # nobody answers
    (b"\x10", (1,), (True, False, True)),       # register refused
    (b"\x01\x02", (2,), (True, True, False, True)),
    (b"\x10", (2,), (True, True, False)),       # address+R refused
    (b"", (0,), (False,)),
])
def test_a_nack_is_reported_and_no_data_returned(
        device_spi, register, nack, expected):
    attach(device_spi, Slave(data=b"\x11\x22", nack=nack))
    got, acks = device_spi.external_i2c_read(register, 2, 0x50)
    assert got is None and acks == expected


def test_a_wrong_address_is_a_nack_not_ff(device_spi):
    attach(device_spi, Slave(address=0x21, data=b"\x11"))
    assert device_spi.external_i2c_read(b"\x00", 4, 0x50) \
        == (None, (False, False, False))


@pytest.mark.parametrize("delay", [0, 1])
def test_writes_report_each_ack(device_spi, delay):
    slave = Slave()
    attach(device_spi, slave, delay)
    frame = b"\xa0\x10\x0a\xff"
    assert device_spi.external_i2c_write(frame) == (True,) * 4
    assert bytes(slave.written) == frame[1:]
    attach(device_spi, Slave(nack=(2,)), delay)
    assert device_spi.external_i2c_write(frame) == (True, True, False, False)
    attach(device_spi, Slave(address=0x21), delay)
    assert device_spi.external_i2c_write(b"\xa0") == (False,)


def test_a_frame_of_zeros_is_not_read_as_acknowledged(device_spi):
    attach(device_spi, Slave())
    assert device_spi.external_i2c_write(b"\x00\x00") == (False, False)


def test_sda_held_low_is_an_error_for_reads(device_spi):
    attach(device_spi, Slave(), stuck_sda=True)
    with pytest.raises(RuntimeError, match="never read high"):
        device_spi.external_i2c_read(b"\x00", 2, 0x50)


@pytest.mark.parametrize("faults,expected", [
    ({}, (True, True)),
    ({"stuck_sda": True}, (False, True)),
    ({"stuck_scl": True}, (True, False)),
    ({"stuck_sda": True, "stuck_scl": True}, (False, False)),
])
@pytest.mark.parametrize("delay", [0, 1, 2])
def test_line_check_sees_each_line(device_spi, faults, expected, delay):
    bursts = attach(device_spi, Slave(), delay, **faults)
    assert device_spi.external_i2c_line_check(15, 16) == expected
    assert [list(map(int, b)) for b in bursts] \
        == [bit_bang.i2c_line_check_symbols()] * 2
    # the sampler is left on SDA for the transaction that follows
    device_spi._aux_pins.assert_called_with(miso_pin=15)


def test_a_line_with_no_pull_up_does_not_come_back(device_spi):
    # a floating pad keeps the level it was last driven to
    attach(device_spi, Slave())
    device_spi.gen_rx_read = lambda max_bytes: b"\x0f" + bytes(5)
    assert device_spi.external_i2c_line_check(15, 16) == (False, False)


def test_the_line_check_is_harmless_to_a_device():
    slave = Slave()
    sda, scl = slave.wire(bit_bang.i2c_line_check_symbols())
    assert not slave.written and sda[-1] == scl[-1] == 1
    assert len(sda) % 8 == 0


@pytest.mark.parametrize("stuck", [False, True])
def test_bus_clear_reports_whether_sda_came_free(device_spi, stuck):
    bursts = attach(device_spi, Slave(), stuck_sda=stuck)
    assert device_spi.external_i2c_bus_clear() is not stuck
    clear = bit_bang.i2c_bus_clear_symbols()
    assert bursts[0][:len(clear)] == clear and len(bursts[0]) % 8 == 0


def test_short_rx_is_an_error(device_spi):
    attach(device_spi, Slave())
    device_spi.gen_rx_read = lambda max_bytes: b"\xff"
    for call in (device_spi.external_i2c_bus_clear,
                 lambda: device_spi.external_i2c_line_check(15, 16)):
        with pytest.raises(RuntimeError, match="incomplete"):
            call()


def test_release_takes_the_generator_off_the_pins(device_spi):
    device_spi.pkt = MagicMock()
    device_spi.spi.flush = MagicMock()
    device_spi._accel_i2c_setup = (b"x", 1, False)
    device_spi.gen_pins = {"tx": 15, "scl": 16}
    device_spi.external_i2c_release()
    device_spi.pkt.transaction.assert_called_once_with(
        CMD_GEN_STOP, timeout=0.5)
    writes = dict(c.args for c in device_spi.pkt.write_register.call_args_list)
    assert writes == {REG_GEN_DATA: 1 << 8, REG_GEN_PROTO: 0,
                      REG_GEN_AUX_PINS: 0, REG_GEN_PINS: 3 | (1 << 8)}
    assert device_spi._accel_i2c_setup is None
