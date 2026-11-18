"""Accelerometer I2C bus clear and single retry.

A burst that ends while the LIS3DH drives SDA low leaves the slave holding the
line, so the next transaction NACKs.  accel_read_i2c / accel_write_i2c clear
the bus once (nine SDA-released clocks, then STOP) and retry once.
"""
from unittest.mock import MagicMock

from driver import bit_bang
from driver.ols_spi_device import OLSDeviceSPI


CLEAR = bit_bang.i2c_bus_clear_symbols()
NACK = ([0x32, 0x0F, 0x33, 0xAB], [1, 0, 0, 1])
GOOD_READ = ([0x32, 0x0F, 0x33, 0xAB], [0, 0, 0, 1])
GOOD_WRITE = ([0x32, 0x20, 0x27], [0, 0, 0])
NACK_WRITE = ([0x32, 0x20, 0x27], [0, 1, 0])


def _device():
    dev = OLSDeviceSPI()
    dev.spi = MagicMock()
    dev.pkt = MagicMock()
    dev.sys_clk = 100_000_000
    return dev


def _bursts(dev):
    """Symbol lists passed to _gen_run_and_rx, in call order."""
    return [c.args[0] for c in dev._gen_run_and_rx.call_args_list]


def _is_clear(syms):
    return syms == CLEAR


# ── symbol shape ─────────────────────────────────────────────────────

def test_bus_clear_symbols_have_nine_released_clocks_then_stop():
    syms = bit_bang.i2c_bus_clear_symbols()

    assert len(syms) == 2 + 9 * 4 + 4 + 2
    assert syms[:2] == [0b11, 0b11]
    assert syms[-2:] == [0b11, 0b11]

    for i in range(9):
        clock = syms[2 + 4 * i:6 + 4 * i]
        # SCL low then high, SDA released (bit0 = 1) for every symbol.
        assert clock == [0b01, 0b01, 0b11, 0b11]

    assert syms[38:42] == [0b01, 0b00, 0b10, 0b11]  # STOP
    assert all(0 <= s <= 3 for s in syms)


def test_bus_clear_symbols_pack_into_generator_fifo():
    packed = bit_bang.pack_symbols(bit_bang.i2c_bus_clear_symbols())
    assert len(packed) == (len(CLEAR) + 3) // 4


# ── counter and default ──────────────────────────────────────────────

def test_recovery_counter_starts_at_zero():
    assert _device().accel_i2c_recoveries == 0


def test_bus_clear_reports_whether_burst_ran_and_ignores_rx():
    dev = _device()
    dev._gen_run_and_rx = MagicMock(return_value=[1, 0, 1])
    assert dev.accel_i2c_bus_clear(speed=100_000) is True
    assert dev.accel_i2c_recoveries == 1

    args, kwargs = dev._gen_run_and_rx.call_args
    assert args[0] == CLEAR
    assert args[1] == dev._accel_i2c_divider(100_000)
    assert kwargs == {"spi_test": False, "timeout": 0.25}


def test_bus_clear_returns_false_when_rx_empty():
    dev = _device()
    dev._gen_run_and_rx = MagicMock(return_value=[])
    assert dev.accel_i2c_bus_clear() is False
    assert dev.accel_i2c_recoveries == 1


# ── accel_read_i2c ───────────────────────────────────────────────────

def test_read_success_first_time_does_not_clear_bus():
    dev = _device()
    dev._gen_run_and_rx = MagicMock(return_value=[1])
    dev._i2c_rx_decode = MagicMock(return_value=GOOD_READ)

    assert dev.accel_read_i2c(0x0F) == 0xAB
    assert dev._gen_run_and_rx.call_count == 1
    assert not _is_clear(_bursts(dev)[0])
    assert dev.accel_i2c_recoveries == 0


def test_read_first_nack_clears_once_then_retry_succeeds():
    dev = _device()
    dev._gen_run_and_rx = MagicMock(return_value=[1])
    dev._i2c_rx_decode = MagicMock(side_effect=[NACK, GOOD_READ])

    assert dev.accel_read_i2c(0x0F) == 0xAB
    bursts = _bursts(dev)
    assert len(bursts) == 3
    assert not _is_clear(bursts[0])
    assert _is_clear(bursts[1])
    assert not _is_clear(bursts[2])
    assert dev.accel_i2c_recoveries == 1


def test_read_empty_first_burst_clears_then_retry_succeeds():
    dev = _device()
    dev._gen_run_and_rx = MagicMock(side_effect=[[], [1], [1]])
    dev._i2c_rx_decode = MagicMock(return_value=GOOD_READ)

    assert dev.accel_read_i2c(0x0F) == 0xAB
    assert dev._gen_run_and_rx.call_count == 3
    assert _is_clear(_bursts(dev)[1])
    assert dev.accel_i2c_recoveries == 1


def test_read_failing_both_attempts_clears_exactly_once():
    dev = _device()
    dev._gen_run_and_rx = MagicMock(return_value=[1])
    dev._i2c_rx_decode = MagicMock(return_value=NACK)

    assert dev.accel_read_i2c(0x0F) is None
    bursts = _bursts(dev)
    assert len(bursts) == 3
    assert sum(_is_clear(b) for b in bursts) == 1
    assert dev.accel_i2c_recoveries == 1


def test_read_retry_uses_same_speed_and_timeout_as_first_attempt():
    dev = _device()
    dev._gen_run_and_rx = MagicMock(return_value=[])

    assert dev.accel_read_i2c(0x0F, speed=50_000, timeout=0.5) is None
    calls = dev._gen_run_and_rx.call_args_list
    divider = dev._accel_i2c_divider(50_000)
    assert [c.args[1] for c in calls] == [divider, divider, divider]
    assert calls[0].kwargs["timeout"] == 0.5
    assert calls[2].kwargs["timeout"] == 0.5


# ── accel_write_i2c ──────────────────────────────────────────────────

def test_write_success_first_time_does_not_clear_bus():
    dev = _device()
    dev._gen_run_and_rx = MagicMock(return_value=[1])
    dev._i2c_rx_decode = MagicMock(return_value=GOOD_WRITE)

    assert dev.accel_write_i2c(0x20, 0x27) is True
    assert dev._gen_run_and_rx.call_count == 1
    assert dev.accel_i2c_recoveries == 0


def test_write_first_nack_clears_once_then_retry_succeeds():
    dev = _device()
    dev._gen_run_and_rx = MagicMock(return_value=[1])
    dev._i2c_rx_decode = MagicMock(side_effect=[NACK_WRITE, GOOD_WRITE])

    assert dev.accel_write_i2c(0x20, 0x27) is True
    bursts = _bursts(dev)
    assert len(bursts) == 3
    assert _is_clear(bursts[1])
    assert dev.accel_i2c_recoveries == 1


def test_write_empty_first_burst_clears_then_retry_succeeds():
    dev = _device()
    dev._gen_run_and_rx = MagicMock(side_effect=[[], [1], [1]])
    dev._i2c_rx_decode = MagicMock(return_value=GOOD_WRITE)

    assert dev.accel_write_i2c(0x20, 0x27) is True
    assert _is_clear(_bursts(dev)[1])
    assert dev.accel_i2c_recoveries == 1


def test_write_failing_both_attempts_clears_exactly_once():
    dev = _device()
    dev._gen_run_and_rx = MagicMock(return_value=[1])
    dev._i2c_rx_decode = MagicMock(return_value=NACK_WRITE)

    assert dev.accel_write_i2c(0x20, 0x27) is False
    bursts = _bursts(dev)
    assert len(bursts) == 3
    assert sum(_is_clear(b) for b in bursts) == 1
    assert dev.accel_i2c_recoveries == 1


def test_write_both_attempts_empty_returns_false_after_one_clear():
    dev = _device()
    dev._gen_run_and_rx = MagicMock(return_value=[])

    assert dev.accel_write_i2c(0x20, 0x27) is False
    assert dev._gen_run_and_rx.call_count == 3
    assert dev.accel_i2c_recoveries == 1
