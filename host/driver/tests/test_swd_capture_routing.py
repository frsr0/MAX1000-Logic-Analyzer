"""The SWD branch of capture_with_gen: what it routes, in which order, and that
nothing of it is left for the next user of the generator. Fakes only."""

import itertools
import threading
from unittest.mock import MagicMock

import pytest

from driver import bit_bang
from driver import ols_spi_device as device_module
from driver.spi_protocol import (
    CMD_GEN_STOP,
    REG_FAST_MODE,
    REG_GEN_AUX_PINS,
    REG_GEN_BAUD,
    REG_GEN_CAPTURE_AUX,
    REG_GEN_CAPTURE_SCL_CHAN,
    REG_GEN_CAPTURE_TX_CHAN,
    REG_GEN_DATA,
    REG_GEN_PINS,
    REG_GEN_PROTO,
    ST_CAPTURE_DONE,
    ST_OK,
)

RELEASE = [
    ("command", CMD_GEN_STOP),
    (REG_GEN_PROTO, 0),
    (REG_GEN_AUX_PINS, 0),
    (REG_GEN_DATA, 1 << 8),
    (REG_GEN_CAPTURE_AUX, 0),
    (REG_GEN_CAPTURE_TX_CHAN, 0),
    (REG_GEN_CAPTURE_SCL_CHAN, 1),
]


def _device(monkeypatch):
    """A device that logs register writes and generator stops in order."""
    dev = device_module.OLSDeviceSPI()
    dev.spi = MagicMock()
    dev.spi.stream_payload = None
    dev.pkt = MagicMock()
    dev.log = []
    dev.pkt.write_register.side_effect = lambda reg, value: dev.log.append((reg, value))

    def transaction(command, *args, **kwargs):
        if command == CMD_GEN_STOP:
            dev.log.append(("command", command))
        return (ST_OK, 0, b"")

    dev.pkt.transaction.side_effect = transaction
    dev.pkt.load_gen_data.return_value = True
    dev.pkt.get_status.side_effect = [
        {"capture_seq": 4},
        {"capture_status": ST_CAPTURE_DONE, "capture_seq": 5},
    ]
    dev._ensure_open = MagicMock()
    dev.reset = MagicMock()
    dev._wait_gen_idle = MagicMock(return_value=True)
    dev.set_debug_ch0 = MagicMock()
    dev._write_capture_config = MagicMock()
    dev._repair_boundary_glitches = MagicMock(side_effect=lambda data, start: data)
    dev._stream_readback = MagicMock(return_value=b"\x01\x00" * 4)
    dev.ack_capture_done = MagicMock()
    monkeypatch.setattr(device_module.time, "sleep", lambda _: None)
    return dev


def _capture(dev, **kwargs):
    args = {"rate_hz": 2_000_000, "nsamples": 4, "timeout": 0.01, "proto": "SWD",
            "swd_ops": [("r", 0, 0)], "swd_clk_hz": 100_000,
            "swd_swdio_pin": 3, "swd_swclk_pin": 1}
    args.update(kwargs)
    return dev.capture_with_gen(**args)


def test_the_swd_route_in_order_and_its_release(monkeypatch):
    dev = _device(monkeypatch)
    assert _capture(dev) == b"\x01\x00" * 4
    divider = round(dev.sys_clk / (2 * 100_000) - 1.25)
    assert dev.log == [
        (REG_GEN_CAPTURE_AUX, (3 << 8) | (1 << 12)),   # MISO lane on SWDIO
        (REG_GEN_CAPTURE_TX_CHAN, 0),                  # host's drive, spare
        (REG_GEN_CAPTURE_SCL_CHAN, 1),
        (REG_GEN_PINS, 3 | (1 << 8)),
        (REG_GEN_AUX_PINS, (3 << 16) | (1 << 21)),     # aux input = SWDIO pin
        (REG_GEN_PROTO, 1),                            # open drain
        (REG_GEN_DATA, 1 << 8),                        # no test-mode flags
        (REG_GEN_BAUD, divider),
        (REG_FAST_MODE, 1),
        *RELEASE,
    ]
    assert dev._swd_routes_set is False


def test_every_pin_pair_keeps_the_three_lanes_apart():
    pins = range(bit_bang.SWD_MAX_PIN + 1)
    for swdio, swclk in itertools.permutations(pins, 2):
        lanes = bit_bang.swd_capture_lanes(swdio, swclk)
        assert len(set(lanes)) == 3 and all(0 <= lane < 16 for lane in lanes)
        if swdio < 16:
            assert lanes[0] == swdio
        if swclk < 16:
            assert lanes[1] == swclk
        assert lanes[2] not in (swdio, swclk)


@pytest.mark.parametrize("swdio, swclk", [(1, 1), (23, 1), (1, 25), (-1, 0)])
def test_unusable_pins_are_refused_before_anything_is_written(
        monkeypatch, swdio, swclk):
    dev = _device(monkeypatch)
    with pytest.raises(ValueError, match="two different header pins"):
        _capture(dev, swd_swdio_pin=swdio, swd_swclk_pin=swclk)
    assert dev.log == [] and not dev.reset.called


def test_a_rate_below_the_divider_is_refused_not_masked(monkeypatch):
    dev = _device(monkeypatch)
    with pytest.raises(ValueError, match="lowest it can divide to is about 763 Hz"):
        _capture(dev, swd_clk_hz=762)
    assert dev.log == []
    assert dev._swd_baud_div(763) <= 0xFFFF
    dev._gen_div_width = 24
    assert dev._swd_baud_div(100) > 0xFFFF


def test_a_failed_load_still_releases(monkeypatch):
    dev = _device(monkeypatch)
    dev.pkt.load_gen_data.return_value = False
    with pytest.raises(RuntimeError, match="FIFO load failed"):
        _capture(dev)
    assert dev.log[-len(RELEASE):] == RELEASE


def test_a_stopped_capture_still_releases(monkeypatch):
    dev = _device(monkeypatch)
    dev.pkt.get_status.side_effect = None
    dev.pkt.get_status.return_value = {"capture_seq": 4}
    stop = threading.Event()
    stop.set()
    assert _capture(dev, stop_evt=stop) == b""
    assert dev.log[-len(RELEASE):] == RELEASE


def test_a_generator_that_will_not_idle_stays_open_drain(monkeypatch):
    dev = _device(monkeypatch)
    dev._wait_gen_idle.return_value = False
    _capture(dev)
    assert (REG_GEN_PROTO, 0) not in dev.log
    assert dev.log[-5:] == RELEASE[2:]


def test_a_release_that_fails_does_not_hide_the_result(monkeypatch):
    dev = _device(monkeypatch)
    dev._aux_pins = MagicMock(side_effect=[None, OSError("usb gone")])
    assert _capture(dev) == b"\x01\x00" * 4


def test_other_protocols_are_not_released(monkeypatch):
    dev = _device(monkeypatch)
    dev._gen_data = b"A"
    dev._gen_load_uart = MagicMock()
    _capture(dev, proto=None)
    assert ("command", CMD_GEN_STOP) not in dev.log
    assert (REG_GEN_PROTO, 0) in dev.log
