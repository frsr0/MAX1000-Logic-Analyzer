"""Decoder fixes from the code review: I2C glitch filter, plateau search and
10-bit prefixes; UART stop-bit sampling."""
import numpy as np

from app.capture.sample_format import WaveformData
from app.decoders import i2c as i2c_mod
from app.decoders.base import DecodeContext
from app.decoders.i2c import I2cDecoder
from app.decoders.uart import UartDecoder
from app.hardware.mock_signals import i2c_signal

RATE = 1_000_000.0


def _i2c(address, data=b"\x12", n=4000):
    scl, sda = i2c_signal(n, RATE, 50_000, address, True, data, start_sample=100)
    dig = scl.astype(np.uint16) | (sda.astype(np.uint16) << 1)
    return DecodeContext(WaveformData(sample_rate=RATE, digital=dig),
                         {"scl": "d0", "sda": "d1"})


def _address_event(result):
    return next(e for e in result.events if e["type"] == "i2c_address")


def test_seven_bit_address_is_not_flagged():
    dec = I2cDecoder()
    ev = _address_event(dec.decode(_i2c(0x50), dec.defaults()))
    assert ev["fields"]["address"] == 0x50 and ev["fields"]["ten_bit"] is False
    assert ev["severity"] == "normal"


def test_ten_bit_address_prefix_is_flagged_not_shown_as_seven_bit():
    dec = I2cDecoder()
    for prefix in (0x78, 0x7B):
        ev = _address_event(dec.decode(_i2c(prefix), dec.defaults()))
        assert ev["fields"]["ten_bit"] is True
        assert ev["severity"] == "warning"
        assert "10-bit address prefix" in ev["label"]


def test_explicit_glitch_filter_is_used_exactly(monkeypatch):
    seen = []
    real = i2c_mod._glitch_filter

    def spy(line, ft):
        seen.append(ft)
        return real(line, ft)

    monkeypatch.setattr(i2c_mod, "_glitch_filter", spy)
    dec = I2cDecoder()
    # 50 kHz at 1 MS/s: 20-sample period, so auto would pick 20 // 8 = 2;
    # an explicit 1 used to be raised to 2.
    dec.decode(_i2c(0x50), {**dec.defaults(), "glitch_filter": 1})
    assert seen == [1, 1]
    seen.clear()
    dec.decode(_i2c(0x50), {**dec.defaults(), "glitch_filter": 0})
    assert seen == [2, 2]                       # 0 = auto


def test_plateau_search_matches_a_linear_scan():
    # SCL ends high (after STOP) and also has interior plateaus: the binary
    # search has to give the same byte values as the scan it replaced.
    dec = I2cDecoder()
    res = dec.decode(_i2c(0x3C, b"\xA5\x0F\xF0"), dec.defaults())
    data = [e["fields"]["byte"] for e in res.events if e["type"] == "i2c_byte"]
    assert data == [0xA5, 0x0F, 0xF0]


def _uart_frame(value, spb=10):
    bits = [1] * spb + [0] * spb
    bits += [((value >> i) & 1) for i in range(8) for _ in range(spb)]
    bits += [1] * spb + [1] * spb
    return np.asarray(bits, dtype=np.uint8)


def test_uart_glitch_in_a_low_stop_bit_is_a_framing_error():
    spb = 10
    sig = _uart_frame(0x41, spb)
    stop_start = spb + spb + 8 * spb
    sig[stop_start:stop_start + spb] = 0
    centre = int(round(spb + spb / 2 + 9 * spb))
    sig[centre] = 1                 # one-sample glitch at the stop-bit centre
    wf = WaveformData(sample_rate=10_000, digital=sig.astype(np.uint16))
    dec = UartDecoder()
    res = dec.decode(DecodeContext(wf, {"rx": "d0"}), {**dec.defaults(), "baud": 1000})
    ev = res.events[0]
    assert ev["fields"]["byte"] == 0x41
    assert ev["fields"]["framing_error"] is True


def test_uart_below_four_samples_per_bit_keeps_the_one_sample_tolerance():
    spb = 3
    sig = _uart_frame(0x41, spb)
    stop_start = spb + spb + 8 * spb
    sig[stop_start + 1] = 0         # stop bit centre low, its neighbour high
    wf = WaveformData(sample_rate=3_000, digital=sig.astype(np.uint16))
    dec = UartDecoder()
    res = dec.decode(DecodeContext(wf, {"rx": "d0"}), {**dec.defaults(), "baud": 1000})
    assert res.events[0]["fields"]["byte"] == 0x41
    assert res.events[0]["fields"]["framing_error"] is False


def test_uart_clean_stop_bit_still_passes():
    sig = _uart_frame(0x41)
    wf = WaveformData(sample_rate=10_000, digital=sig.astype(np.uint16))
    dec = UartDecoder()
    res = dec.decode(DecodeContext(wf, {"rx": "d0"}), {**dec.defaults(), "baud": 1000})
    assert res.events[0]["fields"]["framing_error"] is False
