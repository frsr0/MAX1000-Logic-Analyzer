"""Analog (voltage) eye diagram: threshold-triggered folding and eye metrics."""
from __future__ import annotations

import numpy as np
import pytest
from fastapi import HTTPException

from app.api import waveform as waveform_api
from app.capture.sample_format import WaveformData
from app.capture.session import Session, default_digital_channels
from app.state import store

RATE = 50_000.0
BAUD = 1_000.0  # 50 samples per unit interval


def _nrz(seed: int, n_bits: int = 400, noise: float = 0.02, high: float = 3.3):
    rng = np.random.default_rng(seed)
    bits = rng.integers(0, 2, n_bits).astype(np.float64)
    signal = np.repeat(bits, 50) * high
    signal = np.convolve(signal, np.ones(5) / 5, mode="same")
    return signal + rng.normal(0, noise, len(signal))


def _save(analog, digital=None, rate=RATE):
    session = Session(name="eye", channels=default_digital_channels(2))
    store.save(session)
    store.save_waveform(session.id, WaveformData(
        sample_rate=rate, digital=digital,
        analog={k: np.asarray(v, dtype=np.float32) for k, v in analog.items()}))
    return session


def test_analog_eye_reports_open_eye_metrics():
    wave = _nrz(1)
    wave[100:107] = 0.0  # glitch right after an edge region, closer than 0.5 UI
    wave[105:107] = 3.3
    session = _save({"a0": wave})
    eye = waveform_api.digital_eye_diagram(session.id, "a0", BAUD)
    assert eye["kind"] == "analog"
    assert eye["subtract"] is None
    assert eye["traces"] > 50
    assert len(eye["grid"]) == 64 and len(eye["grid"][0]) == 160
    assert eye["v_min"] < 0 and eye["v_max"] > 3.3 - 0.2
    assert eye["v_min"] < eye["threshold"] < eye["v_max"]
    assert eye["eye_height_v"] > 2.0
    assert 0.3 < eye["eye_width_ui"] < 1.0
    assert eye["unit_samples"] == pytest.approx(50.0)
    # highest row (top) holds the high level, lowest row the low level
    top = sum(eye["grid"][0]) + sum(eye["grid"][1]) + sum(eye["grid"][2])
    bottom = sum(eye["grid"][-1]) + sum(eye["grid"][-2]) + sum(eye["grid"][-3])
    assert top > 0 and bottom > 0


def test_analog_eye_differential_subtract_and_threshold_override():
    a = _nrz(2)
    b = 3.3 - a
    session = _save({"a0": a, "a1": b})
    diff = waveform_api.digital_eye_diagram(
        session.id, "a0", BAUD, subtract="a1")
    assert diff["subtract"] == "a1"
    assert diff["eye_height_v"] > 4.0  # +-3.3 V swing
    assert diff["v_min"] < -3.0 and diff["v_max"] > 3.0
    single = waveform_api.digital_eye_diagram(session.id, "a0", BAUD, threshold=1.0)
    assert single["threshold"] == 1.0
    assert single["traces"] > 0
    nothing = waveform_api.digital_eye_diagram(session.id, "a0", BAUD, threshold=50.0)
    assert nothing["traces"] == 0
    assert nothing["eye_height_v"] is None and nothing["eye_width_ui"] is None


def test_analog_eye_subtract_uses_shorter_channel():
    a = _nrz(3)
    session = _save({"a0": a, "a1": a[:-100] * 0})
    eye = waveform_api.digital_eye_diagram(session.id, "a0", BAUD, subtract="a1")
    assert eye["traces"] > 0


def test_analog_eye_rejects_bad_subtract():
    session = _save({"a0": _nrz(4), "a1": _nrz(5)}, digital=np.zeros(20_000, dtype=np.uint16))
    with pytest.raises(HTTPException) as unknown:
        waveform_api.digital_eye_diagram(session.id, "a0", BAUD, subtract="nope")
    assert unknown.value.status_code == 404
    with pytest.raises(HTTPException) as digital:
        waveform_api.digital_eye_diagram(session.id, "a0", BAUD, subtract="d0")
    assert digital.value.status_code == 400
    with pytest.raises(HTTPException) as same:
        waveform_api.digital_eye_diagram(session.id, "a0", BAUD, subtract="a0")
    assert same.value.status_code == 400
    wf = store.load_waveform(session.id)
    wf.derived_digital["x"] = np.zeros(len(wf.analog["a0"]), dtype=np.uint8)
    store.save_waveform(session.id, wf)
    with pytest.raises(HTTPException) as derived:
        waveform_api.digital_eye_diagram(session.id, "a0", BAUD, subtract="x")
    assert derived.value.status_code == 400


def test_analog_eye_validates_baud_and_rate():
    session = _save({"a0": _nrz(6)})
    with pytest.raises(HTTPException):
        waveform_api.digital_eye_diagram(session.id, "a0", 0)
    with pytest.raises(HTTPException):
        waveform_api.digital_eye_diagram(session.id, "a0", RATE)
    with pytest.raises(HTTPException) as missing:
        waveform_api.digital_eye_diagram(session.id, "a9", BAUD)
    assert missing.value.status_code == 404


def test_analog_eye_pure_noise_is_closed():
    noise = np.random.default_rng(7).normal(0, 1.0, 20_000)
    session = _save({"a0": noise})
    eye = waveform_api.digital_eye_diagram(session.id, "a0", BAUD)
    assert eye["traces"] > 100
    assert eye["eye_height_v"] is None
    assert eye["eye_width_ui"] is None


def test_analog_eye_differential_idling_on_threshold_stays_open():
    # RS-485 with the driver off between bytes: A-B rests at 0 V, which is the
    # automatic threshold. Hysteresis keeps idle noise from triggering traces.
    rng = np.random.default_rng(11)
    frames = []
    for _ in range(40):
        bits = np.concatenate(([0], rng.integers(0, 2, 8), [1])).astype(np.float64)
        frames.append(np.repeat(bits * 2 - 1, 50) * 3.4)  # +/-3.4 V levels
        frames.append(np.zeros(300))  # driver off: 0 V differential
    diff = np.concatenate(frames)
    a = 2.5 + diff / 2 + rng.normal(0, 0.03, len(diff))
    b = 2.5 - diff / 2 + rng.normal(0, 0.03, len(diff))
    session = _save({"a0": a, "a1": b})
    eye = waveform_api.digital_eye_diagram(session.id, "a0", BAUD, subtract="a1")
    assert abs(eye["threshold"]) < 0.2
    assert 40 <= eye["traces"] < 400
    assert eye["eye_height_v"] is not None and eye["eye_height_v"] > 4.0
    assert eye["eye_width_ui"] is not None and eye["eye_width_ui"] > 0.5


def test_analog_eye_signal_inside_the_band_has_no_traces():
    wave = _nrz(3)
    session = _save({"a0": wave})
    # A threshold far outside the signal puts every sample past one band edge.
    assert waveform_api.digital_eye_diagram(session.id, "a0", BAUD, threshold=50.0)["traces"] == 0
    # A flat line exactly on the threshold never leaves the band.
    session = _save({"a0": np.zeros(2_000)})
    assert waveform_api.digital_eye_diagram(session.id, "a0", BAUD, threshold=0.0)["traces"] == 0


def test_analog_eye_flat_signal_has_no_traces():
    session = _save({"a0": np.zeros(2_000)})
    eye = waveform_api.digital_eye_diagram(session.id, "a0", BAUD)
    assert eye["traces"] == 0
    assert eye["eye_height_v"] is None and eye["eye_width_ui"] is None
    assert eye["v_max"] > eye["v_min"]


def test_analog_eye_caps_traces_at_ten_thousand():
    square = np.tile(np.array([0.0, 1.0]), 10_020)
    session = _save({"a0": square}, rate=2.0)
    eye = waveform_api.digital_eye_diagram(session.id, "a0", baud=1, ui_width=1)
    assert eye["traces"] == 10_000


def test_digital_eye_reports_kind():
    packed = np.tile(np.array([0, 1], dtype=np.uint16), 200)
    session = _save({}, digital=packed, rate=100.0)
    eye = waveform_api.digital_eye_diagram(session.id, "d0", 10)
    assert eye["kind"] == "digital"
    assert "subtract" not in eye
