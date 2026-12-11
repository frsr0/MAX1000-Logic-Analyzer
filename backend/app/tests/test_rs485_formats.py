"""Every UART format the RS-485 app offers, through the encoder and decoders."""
from __future__ import annotations

import itertools
import time
from types import SimpleNamespace

import numpy as np
import pytest
from pydantic import ValidationError

from app.capture.session_store import SessionStore
from app.hardware.base import HardwareError
from app.hardware.existing_host_adapter import ExistingHostAdapter
from app.mil.rs485 import Rs485ModuleRequest, _reply, run_rs485
from app.mil.rs485_bridge import (MemoryPort, Rs485BridgeConfig, UartStream,
                                  send_chunk)
from app.mil.rs485_monitor import Rs485Monitor, Rs485MonitorConfig
from app.mil.uart_format import (UartFormat, format_words, frame_symbols,
                                 parse_words)

class _MockDevice:
    def get_metadata(self):
        return SimpleNamespace(mock=True)


FORMATS = [
    UartFormat(data_bits=bits, parity=parity, stop_bits=stop, bit_order=order,
               invert=invert)
    for bits, parity, stop, order, invert in itertools.product(
        (5, 8, 9), ("none", "even", "odd", "mark", "space"), (1, 1.5, 2),
        ("lsb", "msb"), (False, True))
]


def _line(words, fmt, spb=16):
    symbols = frame_symbols(words, fmt, 1, 6)
    per_symbol = spb // fmt.per_bit
    return np.repeat(np.array([s & 1 for s in symbols], dtype=np.uint8),
                     per_symbol)


def test_the_stream_decoder_reads_back_what_every_format_sends():
    for fmt in FORMATS:
        words = [0, 1, fmt.mask, 0x15 & fmt.mask, 0x100 & fmt.mask]
        got, errors = UartStream(16, fmt).feed(_line(words, fmt))
        assert (list(got), errors) == (words, 0), fmt


def test_a_wrong_parity_bit_is_an_error():
    sent = UartFormat(parity="mark")
    got, errors = UartStream(16, UartFormat(parity="space")).feed(
        _line([0x41], sent))
    assert list(got) == [] and errors == 1


def test_a_released_bus_is_not_an_error_on_an_inverted_line():
    fmt = UartFormat(invert=True)
    released = np.ones(400, dtype=np.uint8)      # RO rests high
    line = np.concatenate([_line([0x41], fmt), released])
    got, errors = UartStream(16, fmt).feed(line)
    assert (list(got), errors) == ([0x41], 0)


def test_wire_order_of_a_nine_bit_word():
    symbols = frame_symbols([0x101], UartFormat(data_bits=9), 0, 0)
    assert [s & 1 for s in symbols][:11] == [0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 1]


def test_words_are_parsed_and_checked_against_the_data_bits():
    assert parse_words("101 3 A5", 9) == [0x101, 3, 0xA5]
    assert parse_words("0103", 8) == [1, 3]
    assert format_words([0x101, 3], 9) == "101 003"
    for text, bits in (("200", 9), ("zz", 9), ("40", 6), ("1", 8), ("100000000", 32)):
        with pytest.raises(ValueError):
            parse_words(text, bits)


def test_settings_the_hardware_cannot_do_are_refused():
    for bad in ({"baud": 40}, {"baud": 600_000}, {"data_bits": 33},
                {"stop_bits": 0.75}, {"start_bits": 0}, {"parity": "x"}):
        with pytest.raises(ValidationError):
            UartFormat(**bad)
    with pytest.raises(ValidationError, match="Too many words"):
        Rs485ModuleRequest(action="send", data_hex="00" * 64, data_bits=8,
                           parity="even", stop_bits=1.5)
    with pytest.raises(ValidationError, match="COM port"):
        Rs485BridgeConfig(port="COM5", data_bits=9)
    assert Rs485BridgeConfig(port="mcp", data_bits=9).data_bits == 9


def test_one_send_always_fits_the_generator():
    for fmt in FORMATS:
        count = send_chunk(fmt)
        assert count >= 1
        assert len(frame_symbols([0] * count, fmt, 0, 2)) <= 1024, fmt


def test_a_wide_memory_port_keeps_whole_words():
    port = MemoryPort(wide=True)
    port.send([0x1FF, 2])
    assert port.read(10) == [0x1FF, 2]
    port.write([0x101])
    assert port.take(1, 0.05, 10) == [0x101]
    assert port.take(0, 0.05, 10) == []


@pytest.mark.parametrize("settings,data", [
    ({"data_bits": 9, "parity": "even"}, "101 003 1A5"),
    ({"data_bits": 7, "bit_order": "msb", "stop_bits": 1.5}, "412a"),
    ({"parity": "mark", "invert": True, "stop_bits": 2}, "55aa"),
])
@pytest.mark.parametrize("trigger", [False, True])
def test_the_scope_passes_in_other_formats(tmp_path, settings, data, trigger):
    request = Rs485ModuleRequest(
        action="send", data_hex=data, modbus=True, trigger=trigger,
        a_adc=1, b_adc=2, polarity="A>B is 1", save=False, **settings)
    result = run_rs485(_MockDevice(), request, SessionStore(tmp_path))
    assert result["passed"] is True, result["warnings"]
    bits = request.data_bits
    assert result["data_bits"] == bits
    heard = [row["byte"] for row in result["bytes"] if not row["error"]]
    assert set(request.words) <= set(heard)
    assert (result["frames"] is None) == (bits != 8)


def test_the_mock_monitor_speaks_nine_bits():
    class Manager:
        def require_device(self):
            return _MockDevice()

        def reserve_accelerometer(self, *args, **kwargs):
            return True

        def release_accelerometer(self):
            pass

    monitor = Rs485Monitor()
    monitor.start(Rs485MonitorConfig(data_bits=9), Manager())
    deadline = time.monotonic() + 3
    while monitor.log()["frames_total"] < 1 and time.monotonic() < deadline:
        time.sleep(0.02)
    monitor.stop()
    frame = monitor.log()["frames"][0]
    assert frame["data_hex"].startswith("101 003") and frame["modbus"] is None


def test_a_nine_bit_mock_listen_has_an_address_word(tmp_path):
    result = run_rs485(
        _MockDevice(), Rs485ModuleRequest(data_bits=9, save=False, a_adc=1,
                                          b_adc=2, polarity="A>B is 1"),
        SessionStore(tmp_path))
    assert result["bytes"][0]["byte"] == 0x101


def test_mcp_text_that_does_not_fit_the_data_bits_is_refused(monkeypatch):
    from app.mcp import server

    monkeypatch.setattr(server, "_claim_control", lambda force=False: {})
    monkeypatch.setattr(server.rs485_bridge, "memory_port",
                        lambda: MemoryPort())
    monkeypatch.setattr(server.rs485_bridge, "_config",
                        Rs485BridgeConfig(port="mcp", data_bits=5))
    with pytest.raises(Exception, match="does not fit 5 data bits"):
        server.rs485_send(text="a")


@pytest.mark.parametrize("fmt", [
    UartFormat(data_bits=1), UartFormat(data_bits=12, start_bits=3),
    UartFormat(data_bits=32, parity="odd", bit_order="msb", stop_bits=2.5),
    UartFormat(stop_bits=0.5), UartFormat(stop_bits=16, start_bits=2),
    UartFormat(word_gap_bits=30, lead_bits=0, trail_bits=7),
])
def test_unusual_formats_read_back(tmp_path, fmt):
    words = [1, fmt.mask, 0, 0x5A5A5A5A & fmt.mask]
    line = np.concatenate([np.ones(64, dtype=np.uint8), _line(words, fmt),
                           np.ones(64 * 20, dtype=np.uint8)])
    got, errors = UartStream(16, fmt).feed(line)
    assert (list(got), errors) == (words, 0)

    settings = fmt.model_dump()
    request = Rs485ModuleRequest(
        action="send", data_hex=format_words(words, fmt.data_bits), save=False,
        a_adc=1, b_adc=2, polarity="A>B is 1", **settings)
    result = run_rs485(_MockDevice(), request, SessionStore(tmp_path))
    assert result["passed"] is True, result["bytes"]


def test_lead_trail_and_gap_set_the_idle_around_words():
    fmt = UartFormat(lead_bits=3, trail_bits=5, word_gap_bits=4)
    assert len(frame_symbols([0, 0], fmt, 0, 20)) == 3 + 10 + 4 + 10 + 5


def test_a_word_that_cannot_fit_is_refused():
    with pytest.raises(ValidationError, match="does not fit"):
        Rs485BridgeConfig(port="mcp", lead_bits=400, trail_bits=400,
                          stop_bits=0.5, data_bits=32, start_bits=16)


def test_a_rate_below_the_divider_floor_is_refused():
    adapter = ExistingHostAdapter()
    adapter._dev = SimpleNamespace(
        sys_clk=100_000_000, gen_div_mask=0xFFFF, _aux_pins=lambda **_: None,
        clear_live_gen=lambda: None)
    adapter._second_output_flags = lambda *_: 0
    with pytest.raises(HardwareError, match="cannot send below"):
        adapter.rs485_module_drive([3, 3, 3, 3], 50, 18, repeat=False)


@pytest.mark.parametrize("settings,data", [({}, "0102"), ({"data_bits": 12}, "ABC 001")])
def test_an_exchange_separates_the_reply_from_what_was_sent(tmp_path, settings, data):
    request = Rs485ModuleRequest(
        action="exchange", data_hex=data, save=False, a_adc=1, b_adc=2,
        polarity="A>B is 1", **settings)
    assert request.trigger is True
    result = run_rs485(_MockDevice(), request, SessionStore(tmp_path))
    assert result["passed"] is True, result["warnings"]
    assert [r["byte"] for r in result["reply"]] == request.listen_words
    assert 4 < result["reply_after_ms"] < 12
    assert result["sent_hex"]


def test_an_exchange_that_does_not_read_back_has_no_reply():
    assert _reply([], [1]) == {"reply": [], "reply_after_ms": None}


def test_a_rate_the_divider_can_make_is_played():
    played = []
    adapter = ExistingHostAdapter()
    adapter._dev = SimpleNamespace(
        sys_clk=100_000_000, gen_div_mask=0xFFFFFF, _aux_pins=lambda **_: None,
        clear_live_gen=lambda: None,
        send_raw_symbols=lambda symbols, **_: played.append(symbols))
    adapter._second_output_flags = lambda *_: 0
    adapter.rs485_module_drive([3, 3, 3, 3], 50, 18, repeat=False)
    assert played


def test_an_exchange_works_without_ro(tmp_path):
    request = Rs485ModuleRequest(
        action="exchange", data_hex="0102", ro_pin=None, save=False, a_adc=1,
        b_adc=2, polarity="A>B is 1")
    result = run_rs485(_MockDevice(), request, SessionStore(tmp_path))
    assert result["passed"] is True and result["reply"]
