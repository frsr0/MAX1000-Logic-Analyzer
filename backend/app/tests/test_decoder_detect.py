"""Protocol detection: synthetic captures for each protocol, negatives, the
endpoint and the MCP tool."""
from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.capture.sample_format import WaveformData
from app.capture.session import (CaptureSettings, DecoderInstance, Session,
                                 default_digital_channels)
from app.decoders import detect
from app.decoders.can import can_crc15
from app.generator.protocols import encode, spi_symbols, swd_symbols, uart_symbols
from app.main import app
from app.mcp import server
from app.state import store

RATE = 2_000_000.0
AUTH = {"Authorization": "Bearer test-token", "X-Client-Id": "test-client"}


def session(decoders: Optional[List[DecoderInstance]] = None, enabled=None) -> Session:
    settings = CaptureSettings()
    if enabled is not None:
        settings = CaptureSettings(enabled_digital=enabled)
    return Session(name="detect", channels=default_digital_channels(16),
                   decoders=decoders or [], settings=settings)


def wave(lines: Dict[int, np.ndarray], rate: float = RATE) -> WaveformData:
    """Digital capture from {channel number: bit array}; idle lines stay low."""
    length = max(len(bits) for bits in lines.values())
    word = np.zeros(length, dtype=np.uint16)
    for index, bits in lines.items():
        padded = np.ones(length, dtype=np.uint16) * (bits[-1] if len(bits) else 0)
        padded[:len(bits)] = bits
        word |= padded.astype(np.uint16) << index
    return WaveformData(sample_rate=rate, digital=word)


def stretch(symbols, per_symbol: int) -> np.ndarray:
    return np.repeat(np.asarray(symbols, dtype=np.uint8), per_symbol)


def uart_bits(data: bytes, spb: int, idle: int = 1, gap_bits: int = 12) -> np.ndarray:
    symbols = uart_symbols(data, 115200, idle_bits=gap_bits)
    bits = stretch(np.asarray(symbols) & 1, spb)
    return bits if idle else 1 - bits


def only(suggestions: List[dict], decoder_id: str) -> dict:
    found = [s for s in suggestions if s["decoder_id"] == decoder_id]
    assert len(found) == 1, suggestions
    return found[0]


def can_frame_bits(identifier=0x123, data=b"\xa5", per_bit=4) -> np.ndarray:
    logical = [0]
    logical.extend((identifier >> i) & 1 for i in range(10, -1, -1))
    logical.extend([0, 0, 0])
    logical.extend([(len(data) >> i) & 1 for i in range(3, -1, -1)])
    for byte in data:
        logical.extend((byte >> i) & 1 for i in range(7, -1, -1))
    crc = can_crc15(logical)
    logical.extend((crc >> i) & 1 for i in range(14, -1, -1))
    raw, previous, run = [], None, 0
    for bit in logical:
        raw.append(bit)
        run = run + 1 if bit == previous else 1
        previous = bit
        if run == 5:
            raw.append(1 - bit)
            previous, run = 1 - bit, 1
    raw.extend([1, 0, 1, 1, 1, 1, 1, 1, 1])
    return np.repeat(np.array([1] * 20 + raw + [1] * 20, dtype=np.uint8), per_bit)


# -- UART -------------------------------------------------------------------


def test_uart_baud_is_measured_and_snapped_to_a_standard_rate():
    # 17 samples per bit at 2 MHz is 117.6 kBd: within 4% of 115200.
    suggestions = detect.suggest_decoders(
        session(), wave({3: uart_bits(b"Hello, world! 0123456789", 17)}))
    uart = only(suggestions, "uart")
    assert uart["name"] == "UART"
    assert uart["channels"] == {"rx": "d3"}
    assert uart["settings"] == {"baud": 115200, "auto_baud": False, "idle_level": 1}
    assert 0.5 < uart["confidence"] <= 1
    assert "d3" in uart["reason"] and "no framing errors" in uart["reason"]
    assert "µs" in uart["reason"]


def test_uart_with_a_non_standard_rate_keeps_the_rounded_estimate():
    long_text = bytes(range(33, 123))
    # 20 samples per bit at 1 MHz is 50 kBd, not near any standard rate.
    suggestions = detect.suggest_decoders(
        session(), wave({0: uart_bits(long_text, 20)}, rate=1_000_000))
    uart = only(suggestions, "uart")
    assert uart["settings"]["baud"] == 50_000


def test_uart_that_idles_low_is_suggested_inverted():
    suggestions = detect.suggest_decoders(
        session(), wave({5: uart_bits(b"inverted line!", 17, idle=0)}))
    assert only(suggestions, "uart")["settings"]["idle_level"] == 0
    assert "Idle-low" in only(suggestions, "uart")["reason"]


def test_a_single_byte_at_a_standard_rate_is_enough():
    suggestions = detect.suggest_decoders(session(), wave({3: uart_bits(b"H", 17)}))
    assert only(suggestions, "uart")["confidence"] < 0.6
    assert "1 bytes" in only(suggestions, "uart")["reason"]


def test_one_odd_rate_byte_is_not_enough():
    assert detect.suggest_decoders(
        session(), wave({3: uart_bits(b"H", 20)}, rate=1_000_000)) == []


def test_a_plain_clock_is_not_uart_or_anything():
    clock = np.tile(np.repeat([0, 1], 8), 400)
    assert [s["decoder_id"] for s in detect.suggest_decoders(
        session(), wave({2: clock}))] == ["pwm"]


def test_the_same_byte_over_and_over_is_a_clock_not_uart():
    bits = uart_bits(b"U" * 30, 8, gap_bits=0)
    assert "uart" not in [s["decoder_id"] for s in
                          detect.suggest_decoders(session(), wave({1: bits}))]


def test_idle_and_noise_lines_get_no_suggestion():
    rng = np.random.default_rng(3)
    assert detect.suggest_decoders(session(), wave({0: np.ones(5000, dtype=np.uint8)})) == []
    assert detect.suggest_decoders(session(), wave({0: rng.integers(0, 2, 20000)})) == []


def test_a_uart_with_many_errors_is_rejected():
    bits = uart_bits(b"Hello, world! 0123456789", 17)
    broken = bits.copy()
    broken[::53] ^= 1
    suggestions = detect.suggest_decoders(session(), wave({3: broken}))
    assert "uart" not in [s["decoder_id"] for s in suggestions]


def test_existing_decoder_on_the_same_channels_is_not_suggested_again():
    wf = wave({3: uart_bits(b"Hello, world! 0123456789", 17)})
    have = DecoderInstance(id="x", decoder_id="uart", channels={"rx": "d3"})
    assert detect.suggest_decoders(session([have]), wf) == []
    other = DecoderInstance(id="y", decoder_id="uart", channels={"rx": "d4"})
    assert only(detect.suggest_decoders(session([other]), wf), "uart")


def test_only_the_enabled_lanes_are_considered():
    wf = wave({3: uart_bits(b"Hello, world! 0123456789", 17)})
    assert detect.suggest_decoders(session(enabled=[0, 1]), wf) == []
    assert only(detect.suggest_decoders(session(enabled=[3]), wf), "uart")


# -- I2C --------------------------------------------------------------------


def i2c_wave(data: bytes = b"\x0f", ack: bool = True, repeat: int = 1) -> WaveformData:
    symbols = encode("i2c", data, 1_000_000, {"bus_hz": 100_000, "address": 0x19,
                                              "ack": ack, "read_len": 2})
    symbols = np.asarray(symbols * repeat)
    return wave({2: stretch(symbols & 1, 2), 1: stretch(symbols >> 1, 2)},
                rate=2_000_000)


def test_i2c_is_found_with_clock_and_data_assigned():
    suggestions = detect.suggest_decoders(session(), i2c_wave())
    i2c = only(suggestions, "i2c")
    assert i2c["channels"] == {"scl": "d1", "sda": "d2"}
    assert i2c["confidence"] > 0.7
    assert "address" in i2c["reason"]
    assert [s["decoder_id"] for s in suggestions] == ["i2c"]


def test_i2c_with_one_address_reads_singular():
    symbols = np.asarray(encode("i2c", b"", 1_000_000, {"address": 0x19}))
    wf = wave({2: stretch(symbols & 1, 2), 1: stretch(symbols >> 1, 2)})
    assert "1 address (1 acknowledged)" in only(
        detect.suggest_decoders(session(), wf), "i2c")["reason"]


def test_i2c_where_nothing_answers_is_not_claimed():
    assert "i2c" not in [s["decoder_id"] for s in
                         detect.suggest_decoders(session(), i2c_wave(ack=False))]


def test_i2c_reads_data_that_changes_while_the_clock_is_high_as_not_i2c():
    clock = np.tile(np.repeat([0, 1], 4), 40)
    data = np.tile(np.repeat([0, 1], 8), 20)
    # SDA falling while SCL is high is a START, but there is no address ACK.
    assert "i2c" not in [s["decoder_id"] for s in
                         detect.suggest_decoders(session(), wave({1: clock, 2: data}))]


# -- SWD --------------------------------------------------------------------


def swd_wave(per_symbol: int = 3, **options) -> WaveformData:
    symbols = np.asarray(swd_symbols(**options))
    return wave({3: stretch(symbols & 1, per_symbol),
                 1: stretch((symbols >> 1) & 1, per_symbol)})


def test_swd_is_found_and_spi_is_not_offered_for_its_lines():
    suggestions = detect.suggest_decoders(
        session(), swd_wave(requests=[{"ap": False, "read": True, "addr": 0, "data": 0xBA01}]))
    assert [s["decoder_id"] for s in suggestions] == ["swd"]
    swd = suggestions[0]
    assert swd["name"] == "SWD"
    assert swd["channels"] == {"swclk": "d1", "swdio": "d3"}
    assert swd["settings"] == {}
    assert "line reset" in swd["reason"] and "1 transfer," in swd["reason"]
    assert "1 acknowledged" in swd["reason"]


def test_swd_with_no_target_is_suggested_as_an_expected_no_target_fixture():
    swd = only(detect.suggest_decoders(
        session(), swd_wave(requests=[{"ack": 7}, {"ack": 7, "addr": 4}])), "swd")
    assert swd["settings"] == {"expected_no_target": True}
    assert "2 transfers" in swd["reason"] and "no target" in swd["reason"]


def test_swd_without_jtag_selection_needs_different_requests():
    # The first request's start bit runs into the line reset, so send a spare.
    different = [{"data": 1}, {"data": 1}, {"ap": True, "addr": 4, "data": 2}]
    swd = only(detect.suggest_decoders(
        session(), swd_wave(jtag_to_swd=False, requests=different)), "swd")
    assert "2 transfers" in swd["reason"]
    same = [{"data": 1}, {"data": 1}, {"data": 1}]
    assert "swd" not in [s["decoder_id"] for s in detect.suggest_decoders(
        session(), swd_wave(jtag_to_swd=False, requests=same))]


def test_swd_needs_a_line_reset_a_transfer_and_a_regular_clock():
    # No requests at all: a reset alone proves nothing.
    assert "swd" not in [s["decoder_id"] for s in detect.suggest_decoders(
        session(), swd_wave(requests=[]))]
    # A clock that is not regular is not SWCLK.
    symbols = np.asarray(swd_symbols(requests=[{"data": 1}]))
    clock = stretch((symbols >> 1) & 1, 3)
    rng = np.random.default_rng(5)
    jittery = np.repeat(clock, rng.integers(1, 4, len(clock)))
    data = np.repeat(stretch(symbols & 1, 3), 1)
    assert "swd" not in [s["decoder_id"] for s in detect.suggest_decoders(
        session(), wave({1: jittery[:len(data)], 3: data[:len(jittery)]}))]


def test_swd_that_fails_to_decode_is_dropped(monkeypatch):
    monkeypatch.setattr(detect, "_run", lambda *args, **kwargs: None)
    assert detect._swd(detect._Window(session(), swd_wave(requests=[{"data": 1}])), set()) == []


def test_a_clock_with_a_short_high_run_on_the_data_line_is_not_swd():
    clock = np.tile(np.repeat([0, 1], 4), 400)
    data = np.repeat(np.tile([1, 1, 0, 1, 0, 0, 1, 0], 100), 16)[:len(clock)]
    assert "swd" not in [s["decoder_id"] for s in detect.suggest_decoders(
        session(), wave({1: clock, 3: data}))]


# -- SPI --------------------------------------------------------------------


def spi_wave(words: bytes, cpol: int = 0, cpha: int = 0, chip_select: bool = True,
             miso: bool = False, per_symbol: int = 4, per_word: int = 1,
             idle_symbols: int = 12) -> WaveformData:
    sclk, mosi, cs = [], [], []
    for _ in range(per_word):
        for word in words:
            symbols = np.asarray(spi_symbols(bytes([word]), cpol=cpol, cpha=cpha))
            sclk += list((symbols >> 1) & 1)
            mosi += list(symbols & 1)
            cs += [0] * len(symbols)
            sclk += [cpol] * idle_symbols
            mosi += [0] * idle_symbols
            cs += [1] * idle_symbols
    lines = {1: stretch(sclk, per_symbol), 3: stretch(mosi, per_symbol)}
    if chip_select:
        lines[14] = stretch(cs, per_symbol)
    if miso:
        lines[15] = stretch(1 - np.asarray(mosi), per_symbol)
    return wave(lines)


@pytest.mark.parametrize("cpol,cpha", [(0, 0), (0, 1), (1, 0), (1, 1)])
def test_spi_modes_are_recovered(cpol, cpha):
    suggestions = detect.suggest_decoders(
        session(), spi_wave(b"\x5a\xc3\x3c\xa5", cpol=cpol, cpha=cpha))
    spi = only(suggestions, "spi")
    assert spi["settings"]["cpol"] == cpol
    assert spi["channels"]["sclk"] == "d1"
    assert spi["channels"]["mosi"] == "d3"
    assert spi["channels"]["cs"] == "d14"
    assert spi["settings"]["cs_active"] == 0
    assert spi["settings"]["word_size"] == 8
    assert "chip select d14" in spi["reason"]
    assert [s["decoder_id"] for s in suggestions] == ["spi"]


def test_spi_without_chip_select_with_a_second_data_line():
    spi = only(detect.suggest_decoders(
        session(), spi_wave(b"\x5a\xc3\x3c\xa5", chip_select=False, miso=True)), "spi")
    assert "cs" not in spi["channels"] and "cs_active" not in spi["settings"]
    assert spi["channels"]["miso"] == "d15"
    assert "chip select" not in spi["reason"]


def test_spi_with_active_high_chip_select_and_odd_word_size():
    wf = spi_wave(b"\x15\x0a\x15", per_word=1)
    # Rebuild with a 6-bit word by trimming the first two bits of each byte.
    sclk, mosi, cs = [], [], []
    for word in (0x15, 0x2a, 0x15, 0x2a):
        symbols = np.asarray(spi_symbols(bytes([word]), word_size=6))
        sclk += list((symbols >> 1) & 1) + [0] * 12
        mosi += list(symbols & 1) + [0] * 12
        cs += [1] * len(symbols) + [0] * 12
    wf = wave({1: stretch(sclk, 4), 3: stretch(mosi, 4), 14: stretch(cs, 4)})
    spi = only(detect.suggest_decoders(session(), wf), "spi")
    assert spi["settings"]["word_size"] == 6 and spi["settings"]["cs_active"] == 1


def test_spi_in_a_single_burst_has_no_chip_select_but_is_found():
    spi = only(detect.suggest_decoders(
        session(), spi_wave(b"\x5a\xc3", chip_select=False, idle_symbols=0)), "spi")
    assert "1 burst" in spi["reason"]


def test_a_clock_with_unrelated_data_is_not_spi():
    rng = np.random.default_rng(4)
    clock = np.tile(np.repeat([0, 1], 4), 400)
    noise = np.repeat(rng.integers(0, 2, 400), 7)[:len(clock)]
    suggestions = detect.suggest_decoders(session(), wave({1: clock, 3: noise}))
    assert "spi" not in [s["decoder_id"] for s in suggestions]


def test_data_lines_not_steady_at_either_edge_are_not_spi():
    clock = np.tile(np.repeat([0, 1], 8), 100)
    data = np.zeros(len(clock), dtype=np.uint8)
    rising = np.flatnonzero(np.diff(clock) > 0) + 1
    falling = np.flatnonzero(np.diff(clock) < 0) + 1
    data[rising] = 1
    data[falling] = 0
    data = np.where(np.cumsum(np.diff(data, prepend=0) != 0) % 2 == 1, 1, 0)
    flip = np.zeros(len(clock), dtype=np.uint8)
    flip[np.sort(np.concatenate([rising, falling]))] = 1
    toggling = (np.cumsum(flip) % 2).astype(np.uint8)       # changes on every clock edge
    assert "spi" not in [s["decoder_id"] for s in
                         detect.suggest_decoders(session(), wave({1: clock, 3: toggling}))]


def test_a_burst_of_poorly_framed_spi_words_is_dropped(monkeypatch):
    wf = spi_wave(b"\x5a\xc3\x3c\xa5")
    real = detect._run

    def partial(decoder_id, channels, settings, wf):
        result = real(decoder_id, channels, settings, wf)
        if decoder_id == "spi":
            for event in result.events:
                event["severity"] = "warning"
        return result
    monkeypatch.setattr(detect, "_run", partial)
    assert "spi" not in [s["decoder_id"] for s in detect.suggest_decoders(session(), wf)]


# -- RS-485 -----------------------------------------------------------------


def rs485_wave(swing: float = 3.0, noise: float = 0.02, correlated: bool = False):
    bits = uart_bits(b"RS485 test frame", 52)
    rng = np.random.default_rng(1)
    b = np.where(bits == 1, 2.5 + swing / 2, 2.5 - swing / 2).astype(np.float32)
    a = b.copy() if correlated else (5.0 - b)
    a += rng.normal(0, noise, len(a)).astype(np.float32)
    b += rng.normal(0, noise, len(b)).astype(np.float32)
    return WaveformData(sample_rate=500_000.0, analog={"a1": a, "a3": b})


def test_rs485_pair_is_found_and_baud_estimated():
    suggestions = detect.suggest_decoders(session(), rs485_wave())
    rs485 = only(suggestions, "rs485")
    assert sorted(rs485["channels"].values()) == ["a1", "a3"]
    assert set(rs485["channels"]) == {"a", "b"}
    assert rs485["settings"]["baud"] == 9600 and rs485["settings"]["polarity"] == "auto"
    assert rs485["settings"]["threshold_v"] == 0.2
    assert "opposition" in rs485["reason"] and "no framing errors" in rs485["reason"]


def test_small_swings_noise_and_in_phase_pairs_are_not_rs485():
    assert detect.suggest_decoders(session(), rs485_wave(swing=0.3)) == []
    assert detect.suggest_decoders(session(), rs485_wave(correlated=True)) == []
    rng = np.random.default_rng(2)
    noisy = WaveformData(sample_rate=500_000.0, analog={
        "a1": rng.normal(2.5, 1.0, 5000).astype(np.float32),
        "a2": rng.normal(2.5, 1.0, 5000).astype(np.float32)})
    assert detect.suggest_decoders(session(), noisy) == []


def test_rs485_with_a_narrow_swing_uses_a_smaller_threshold():
    rs485 = only(detect.suggest_decoders(session(), rs485_wave(swing=0.7)), "rs485")
    assert 0.12 < rs485["settings"]["threshold_v"] < 0.16


def test_flat_or_tiny_analog_pairs_are_ignored():
    flat = WaveformData(sample_rate=1e5, analog={"a1": np.zeros(4000, np.float32),
                                                 "a2": np.zeros(4000, np.float32)})
    assert detect.suggest_decoders(session(), flat) == []
    tiny = WaveformData(sample_rate=1e5, analog={"a1": np.zeros(8, np.float32),
                                                 "a2": np.ones(8, np.float32)})
    assert detect.suggest_decoders(session(), tiny) == []


def test_a_slow_differential_signal_is_not_rs485():
    # A square wave whose half period is 2 samples: below the 3 sample floor.
    x = np.tile(np.repeat([0.0, 3.0], 2), 500).astype(np.float32)
    wf = WaveformData(sample_rate=1e5, analog={"a1": x, "a2": 3.0 - x})
    assert detect.suggest_decoders(session(), wf) == []


def test_a_differential_swing_that_never_toggles_is_not_rs485():
    ramp = np.concatenate([np.zeros(500), np.full(500, 3.0)]).astype(np.float32)
    wf = WaveformData(sample_rate=1e5, analog={"a1": ramp, "a2": 3.0 - ramp})
    assert detect.suggest_decoders(session(), wf) == []


def test_rs485_that_fails_to_decode_or_is_mostly_errors_is_dropped(monkeypatch):
    wf = rs485_wave()
    real = detect._run

    def failing(decoder_id, *args):
        return None
    monkeypatch.setattr(detect, "_run", failing)
    assert detect.suggest_decoders(session(), wf) == []

    def errors(decoder_id, channels, settings, window):
        result = real(decoder_id, channels, settings, window)
        for event in result.events:
            event["severity"] = "error"
        return result
    monkeypatch.setattr(detect, "_run", errors)
    assert detect.suggest_decoders(session(), wf) == []


def test_rs485_with_some_errors_counts_them_in_the_reason(monkeypatch):
    wf = rs485_wave()
    real = detect._run

    def one_error(decoder_id, channels, settings, window):
        result = real(decoder_id, channels, settings, window)
        result.events[0]["severity"] = "error"
        return result
    monkeypatch.setattr(detect, "_run", one_error)
    assert "1 errors" in only(detect.suggest_decoders(session(), wf), "rs485")["reason"]


# -- CAN --------------------------------------------------------------------


def test_can_frame_is_found_with_its_bit_rate():
    wf = wave({4: can_frame_bits(per_bit=4)}, rate=2_000_000)    # 500 kbit/s
    can = only(detect.suggest_decoders(session(), wf), "can")
    assert can["settings"] == {"bit_rate": 500_000}
    assert can["confidence"] == 0.9 and "500 kbit/s" in can["reason"]
    assert can["channels"] == {"rx": "d4"}


def test_a_line_at_a_non_can_rate_is_not_can():
    wf = wave({4: can_frame_bits(per_bit=5)}, rate=2_000_000)    # 400 kbit/s
    assert "can" not in [s["decoder_id"] for s in detect.suggest_decoders(session(), wf)]


def test_can_needs_a_gap_between_frames():
    bits = np.repeat([1, 0, 1, 0, 0, 1, 1, 0, 1, 1, 0, 0] * 3, 4).astype(np.uint8)
    assert "can" not in [s["decoder_id"] for s in
                         detect.suggest_decoders(session(), wave({4: bits}))]


def test_can_with_a_bad_crc_is_not_claimed():
    bits = can_frame_bits(per_bit=4)
    bits[4 * 40:4 * 42] ^= 1
    assert "can" not in [s["decoder_id"] for s in
                         detect.suggest_decoders(session(), wave({4: bits}))]


# -- 1-Wire -----------------------------------------------------------------


def onewire_wave(data: bytes = b"\x33\xa5", rate: float = 1_000_000.0):
    symbols = np.asarray(encode("1wire", data, int(rate), {}))
    bits = np.concatenate([np.ones(50, np.uint8), symbols.astype(np.uint8) & 1,
                           np.ones(400, np.uint8)])
    return wave({6: bits}, rate=rate)


def test_onewire_reset_presence_and_slots_are_found():
    onewire = only(detect.suggest_decoders(session(), onewire_wave()), "onewire")
    assert onewire["channels"] == {"dq": "d6"}
    assert "presence" in onewire["reason"] and onewire["confidence"] > 0.7
    assert "1 reset pulse " in onewire["reason"]


def test_onewire_reset_without_slots_is_not_claimed():
    wf = onewire_wave(data=b"")
    assert "onewire" not in [s["decoder_id"] for s in detect.suggest_decoders(session(), wf)]


def test_onewire_two_resets_read_plural():
    first = np.asarray(encode("1wire", b"\x33", 1_000_000, {})).astype(np.uint8) & 1
    bits = np.concatenate([np.ones(50, np.uint8), first, np.ones(300, np.uint8), first,
                           np.ones(300, np.uint8)])
    found = only(detect.suggest_decoders(session(), wave({6: bits}, rate=1_000_000)), "onewire")
    assert "2 reset pulses" in found["reason"]


def test_a_long_low_without_a_presence_pulse_is_not_onewire():
    bits = np.ones(4000, np.uint8)
    for start in range(200, 3600, 700):
        bits[start:start + 500] = 0
    assert detect.suggest_decoders(session(), wave({6: bits})) == []


def test_a_reset_cut_off_by_the_end_of_the_capture_is_ignored():
    bits = np.concatenate([np.ones(100, np.uint8), np.zeros(500, np.uint8),
                           np.ones(10, np.uint8)])
    assert detect.suggest_decoders(session(), wave({6: bits})) == []


def test_a_uart_is_not_onewire_even_with_long_lows():
    suggestions = detect.suggest_decoders(
        session(), wave({6: uart_bits(b"\x00\x00\xff\x00 data \x00", 52, gap_bits=30)},
                        rate=1_000_000))
    assert "onewire" not in [s["decoder_id"] for s in suggestions]


# -- PWM --------------------------------------------------------------------


def test_pwm_with_a_stable_period_is_suggested_last():
    symbols = np.asarray(encode("pwm", b"", 1_000_000,
                                {"frequency_hz": 5000, "duty_pct": 25, "cycles": 40}))
    pwm = only(detect.suggest_decoders(session(), wave({7: stretch(symbols, 1)},
                                                       rate=1_000_000)), "pwm")
    assert pwm["settings"] == {"edge": "rising"}
    assert "5 kHz" in pwm["reason"] and "25% duty" in pwm["reason"]


def test_a_clock_is_pwm_at_half_duty_with_less_confidence():
    clock = np.tile(np.repeat([0, 1], 10), 100)
    pwm = only(detect.suggest_decoders(session(), wave({7: clock})), "pwm")
    assert pwm["confidence"] == 0.45
    assert "100 kHz" in pwm["reason"]


def test_a_burst_of_pulses_with_long_gaps_is_not_pwm():
    one = np.concatenate([np.ones(10), np.zeros(10)])
    bits = np.concatenate([np.tile(one, 5), np.zeros(300), np.tile(one, 5), np.zeros(80)])
    assert "pwm" not in [s["decoder_id"] for s in
                         detect.suggest_decoders(session(), wave({7: bits.astype(np.uint8)}))]


def test_extreme_duty_or_fast_pulses_are_not_pwm():
    tiny = np.zeros(4000, np.uint8)
    tiny[::40] = 1                                  # 2.5% duty is fine ...
    assert only(detect.suggest_decoders(session(), wave({7: tiny})), "pwm")
    nearly_off = np.tile(np.concatenate([np.ones(1), np.zeros(399)]), 12).astype(np.uint8)
    assert detect.suggest_decoders(session(), wave({7: nearly_off})) == []
    fast = np.tile([0, 1, 0], 100).astype(np.uint8)
    assert detect.suggest_decoders(session(), wave({7: fast})) == []


# -- Resolution --------------------------------------------------------------


def test_lines_used_by_a_stronger_protocol_are_not_offered_again():
    wf = i2c_wave(repeat=3)
    ids = [s["decoder_id"] for s in detect.suggest_decoders(session(), wf)]
    assert ids == ["i2c"]


def test_at_most_four_suggestions_strongest_first(monkeypatch):
    def many(win, claimed):
        return [detect._suggestion("uart", {"rx": f"d{i}"}, {}, 0.4 + i / 100, "x")
                for i in range(8)]
    monkeypatch.setattr(detect, "_STAGES", (many,))
    found = detect.suggest_decoders(session(), wave({0: uart_bits(b"abc", 17)}))
    assert len(found) == 4
    assert [s["confidence"] for s in found] == sorted(
        (s["confidence"] for s in found), reverse=True)


def test_weak_candidates_are_dropped(monkeypatch):
    monkeypatch.setattr(detect, "_STAGES", (
        lambda win, claimed: [detect._suggestion("uart", {"rx": "d0"}, {}, 0.1, "x")],))
    assert detect.suggest_decoders(session(), wave({0: uart_bits(b"abc", 17)})) == []


def test_a_stage_that_raises_is_skipped(monkeypatch):
    def broken(win, claimed):
        raise RuntimeError("boom")
    monkeypatch.setattr(detect, "_STAGES", (broken, detect._uart))
    assert only(detect.suggest_decoders(
        session(), wave({3: uart_bits(b"Hello, world! 0123456789", 17)})), "uart")


def test_odd_input_never_raises():
    assert detect.suggest_decoders(session(), None) == []
    assert detect.suggest_decoders(session(), WaveformData(sample_rate=1e6)) == []
    assert detect.suggest_decoders(session(), WaveformData(
        sample_rate=0, digital=np.zeros(100, np.uint16))) == []
    assert detect.suggest_decoders(None, wave({0: np.ones(10, np.uint8)})) == []


def test_a_decoder_that_raises_gives_no_suggestion(monkeypatch):
    class Boom:
        id = "boom"
        name = "Boom"

        def defaults(self):
            return {}

        def decode(self, ctx, settings):
            raise RuntimeError("boom")
    monkeypatch.setattr(detect.registry, "get", lambda decoder_id: Boom())
    assert detect._run("uart", {}, {}, WaveformData(sample_rate=1.0)) is None


def test_formatting_helpers():
    assert detect._time(2.5e-3) == "2.5 ms"
    assert detect._time(104e-6) == "104 µs"
    assert detect._time(8.5e-6) == "8.5 µs"
    assert detect._hz(2.5e6) == "2.5 MHz"
    assert detect._hz(1500) == "1.5 kHz"
    assert detect._hz(50) == "50 Hz"
    assert detect._bit_samples(np.array([1, 1])) == 0.0
    assert detect._snap_baud(1_000_000, 104.17) == (9600, True)
    assert detect._snap_baud(1_000_000, 20) == (50_000, False)


# -- Decoders that fail or find nothing -------------------------------------------


@pytest.mark.parametrize("decoder_id,wf", [
    ("i2c", i2c_wave()),
    ("spi", spi_wave(b"\x5a\xc3\x3c\xa5")),
    ("can", wave({4: can_frame_bits()})),
    ("onewire", onewire_wave(rate=1_000_000)),
    ("uart", wave({3: uart_bits(b"Hello, world! 0123456789", 17)})),
])
def test_a_candidate_whose_test_decode_fails_or_reads_nothing_is_dropped(
        monkeypatch, decoder_id, wf):
    assert only(detect.suggest_decoders(session(), wf), decoder_id)
    for outcome in (None, detect.DecoderResult()):
        monkeypatch.setattr(detect, "_run", lambda *args, outcome=outcome: outcome)
        assert decoder_id not in [s["decoder_id"] for s in
                                  detect.suggest_decoders(session(), wf)]


def test_the_same_byte_repeated_is_not_uart_even_at_a_standard_rate():
    bits = np.concatenate([uart_bits(b"\xa5", 17, gap_bits=2 + 3 * k) for k in range(12)])
    assert "uart" not in [s["decoder_id"] for s in
                          detect.suggest_decoders(session(), wave({3: bits}))]


def test_onewire_slots_that_never_complete_a_byte_are_not_claimed():
    symbols = np.asarray(encode("1wire", b"", 1_000_000, {})).astype(np.uint8) & 1
    shorts = np.tile(np.concatenate([np.zeros(6), np.ones(70)]), 3).astype(np.uint8)
    bits = np.concatenate([np.ones(50, np.uint8), symbols, shorts, np.ones(100, np.uint8)])
    assert "onewire" not in [s["decoder_id"] for s in
                             detect.suggest_decoders(session(), wave({6: bits}, rate=1_000_000))]


def test_chip_select_search_skips_busy_lines_and_prefers_the_likeliest():
    base = spi_wave(b"\x5a\xc3\x3c\xa5")
    rng = np.random.default_rng(9)
    word = base.digital.copy()
    # d9 flips at random all through the bursts: neither data nor chip select.
    word |= (np.repeat(rng.integers(0, 2, len(word) // 5 + 1), 5)[:len(word)]
             .astype(np.uint16) << 9)
    # d15 follows chip select but changes extra times between bursts: a worse CS.
    cs = ((base.digital >> 14) & 1).astype(np.uint16)
    extra = cs.copy()
    gaps = np.flatnonzero(cs == 1)
    extra[gaps[20:24]] = 0
    extra[gaps[60:64]] = 0
    word |= extra << 15
    spi = only(detect.suggest_decoders(
        session(), WaveformData(sample_rate=RATE, digital=word)), "spi")
    assert spi["channels"]["cs"] == "d14"


def test_a_line_that_ends_where_it_started_is_not_a_chip_select():
    base = spi_wave(b"\x5a\xc3\x3c\xa5", chip_select=False)
    clock = (base.digital >> 1) & 1
    edges = np.flatnonzero(np.diff(clock.astype(np.int8)) != 0)
    bursts_gap = np.flatnonzero(np.diff(edges) > 20)
    line = np.ones(len(clock), dtype=np.uint16)
    line[edges[bursts_gap[0]] + 10:edges[bursts_gap[0] + 1] - 10] = 0
    # also give it enough edges to be considered
    for k in bursts_gap[1:]:
        line[edges[k] + 10:edges[k + 1] - 10] = 0
    wf = WaveformData(sample_rate=RATE, digital=base.digital | (line << 14))
    spi = only(detect.suggest_decoders(session(), wf), "spi")
    assert "cs" not in spi["channels"]


# -- Big captures -------------------------------------------------------------


def test_a_long_capture_is_analysed_from_its_busiest_window():
    quiet = np.ones(1_500_000, np.uint8)
    busy = uart_bits(b"Hello, world! 0123456789" * 6, 17)
    bits = np.concatenate([quiet, busy, quiet[:300_000]])
    wf = wave({3: bits})
    assert wf.num_samples > detect.WINDOW_SAMPLES * 5
    assert only(detect.suggest_decoders(session(), wf), "uart")["settings"]["baud"] == 115200
    # analog activity counts too, and the window never runs past the capture
    analog = np.zeros(wf.num_samples, np.float32)
    analog[1_600_000:1_600_400:2] = 3.0
    mixed = WaveformData(sample_rate=RATE, digital=wf.digital, analog={"a1": analog})
    start, end = detect._busiest_window(mixed)
    assert 0 <= start < end <= mixed.num_samples
    assert detect._busiest_window(WaveformData(sample_rate=1.0, analog={
        "a1": np.zeros(detect.WINDOW_SAMPLES + 10, np.float32)}))[1] > 0


def test_test_decodes_stop_at_a_bounded_number_of_edges():
    edges = np.arange(detect.VERIFY_EDGES + 5) * 10
    wf = WaveformData(sample_rate=1.0, digital=np.zeros(edges[-1] + 10, np.uint16),
                      analog={"a1": np.zeros(edges[-1] + 10, np.float32)})
    clipped = detect._prefix(wf, edges)
    assert clipped.num_samples == edges[detect.VERIFY_EDGES]
    assert detect._prefix(wf, edges[:100]) is wf
    analog_only = WaveformData(sample_rate=1.0, analog={"a1": np.zeros(edges[-1] + 10, np.float32)})
    assert detect._prefix(analog_only, edges).num_samples == edges[detect.VERIFY_EDGES]


# -- Endpoint and MCP tool ------------------------------------------------------


@pytest.fixture
def stored_uart():
    s = session()
    store.save(s)
    store.save_waveform(s.id, wave({3: uart_bits(b"Hello, world! 0123456789", 17)}))
    yield s
    store.delete(s.id)


def test_endpoint_returns_suggestions_for_a_session(stored_uart):
    client = TestClient(app, base_url="http://localhost:8000", headers=AUTH)
    body = client.get(f"/api/sessions/{stored_uart.id}/decoder-suggestions").json()
    assert body["suggestions"][0]["decoder_id"] == "uart"
    assert client.get("/api/sessions/nope/decoder-suggestions").status_code == 404
    bare = session()
    store.save(bare)
    try:
        assert client.get(f"/api/sessions/{bare.id}/decoder-suggestions").json() == {
            "suggestions": []}
    finally:
        store.delete(bare.id)


def test_mcp_tool_returns_the_same_suggestions(stored_uart):
    body = server.suggest_decoders(stored_uart.id)
    assert body["suggestions"][0]["decoder_id"] == "uart"
    assert body == {"suggestions": detect.suggest_decoders(
        stored_uart, store.load_waveform(stored_uart.id))}
    with pytest.raises(Exception, match="Session not found"):
        server.suggest_decoders("missing")
