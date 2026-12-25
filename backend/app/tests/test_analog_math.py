"""Analog math channels: A-B and A+B, and what reads them afterwards."""
from __future__ import annotations

import io
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.api.replay import _lane
from app.capture.capture_manager import CaptureManager
from app.capture.sample_format import WaveformData
from app.capture.session import (CaptureSettings, Session,
                                 default_analog_channels)
from app.capture.session_store import SessionStore
from app.decoders.detect import _Window
from app.exports.csv_export import samples_csv
from app.exports.importers import csv_session
from app.exports.json_export import session_from_json, session_to_json
from app.exports.npz_export import npz_export
from app.exports.report_export import html_report
from app.generator.replay import ReplayError
from app.hardware.mock_device import MockDevice
from app.main import app
from app.state import store
from app.waveform.derived import create_derived_channel

N = 4000
A = np.linspace(0.0, 3.3, N, dtype=np.float32)
B = A[::-1].copy()


@pytest.fixture(scope="module")
def client():
    # no lifespan: it can only run once per process, and test_api runs it
    yield TestClient(app, base_url="http://localhost:8000", headers={
        "Authorization": "Bearer test-token",
        "X-Client-Id": "test-client"})


def _pair(a=A, b=B, rate=1e6):
    session = Session(name="math", sample_rate=rate, num_samples=len(a),
                      channels=default_analog_channels(2, adc_channels=[1, 2]))
    wf = WaveformData(sample_rate=rate,
                      analog={"a1": a.copy(), "a2": b.copy()})
    return session, wf


@pytest.fixture
def saved(client):
    made = []

    def make(a=A, b=B):
        session, wf = _pair(a, b)
        store.save(session)
        store.save_waveform(session.id, wf)
        made.append(session.id)
        return session.id
    yield make
    for session_id in made:
        store.delete(session_id)


def _add(client, sid, source="a1", name=None, kind="subtract", **derive):
    derive.setdefault("source2", "a2")
    body = {"source": source, "derive": {"kind": kind, **derive}}
    if name:
        body["name"] = name
    return client.post(f"/api/sessions/{sid}/derived-channels", json=body)


def test_subtract_and_add_store_float32_results(client, saved):
    sid = saved()
    diff = _add(client, sid).json()
    assert diff["name"] == "AIN3 - AIN1"
    assert (diff["type"], diff["source"], diff["units"]) == ("analog", "a1", "V")
    assert diff["derive"] == {"kind": "subtract", "source2": "a2",
                              "gain": 1.0, "units": "V"}
    assert diff["threshold"] == 0.0 and diff["volts_per_div"] == 1.0
    total = _add(client, sid, kind="add", gain=2, units=" A ").json()
    assert (total["name"], total["units"]) == ("AIN3 + AIN1", "A")
    assert total["threshold"] == pytest.approx(6.6)
    assert total["volts_per_div"] == 2.0
    wf = store.load_waveform(sid)
    assert wf.analog[diff["id"]].dtype == np.float32
    np.testing.assert_allclose(wf.analog[diff["id"]], A - B, atol=1e-6)
    np.testing.assert_allclose(wf.analog[total["id"]], (A + B) * 2.0, rtol=1e-6)
    # a second one gets its own name; a given name is kept
    assert _add(client, sid).json()["name"] == "AIN3 - AIN1 2"
    assert _add(client, sid).json()["name"] == "AIN3 - AIN1 3"
    assert _add(client, sid, name="shunt").json()["name"] == "shunt"


@pytest.mark.parametrize("source, derive, message", [
    ("nope", {}, "analog channels, got 'nope'"),
    ("d0", {}, "analog channels"),
    ("a1", {"source2": "nope"}, "got 'nope'"),
    ("a1", {"source2": ["a2"]}, "analog channels"),
    ("a1", {"source2": None}, "source2"),
    ("a1", {"source2": "a1"}, "two different"),
    ("a1", {"gain": 0}, "other than zero"),
    ("a1", {"gain": True}, "must be a number"),
    ("a1", {"gain": "2"}, "must be a number"),
    ("a1", {"gain": None}, "must be a number"),
    ("a1", {"gain": 10 ** 400}, "too large"),
    ("a1", {"gain": 1e300}, "not a finite number everywhere"),
    ("a1", {"units": ""}, "units"),
    ("a1", {"units": "   "}, "units"),
    ("a1", {"units": "ohmmeters"}, "units"),
    ("a1", {"units": 5}, "units"),
    ("a1", {"units": "a\nb"}, "units"),
    ("a1", {"units": "(A)"}, "units"),
])
def test_refusals_change_nothing(client, saved, source, derive, message):
    sid = saved()
    before = client.get(f"/api/sessions/{sid}").json()
    response = _add(client, sid, source=source, **derive)
    assert response.status_code == 400, response.text
    assert message in response.json()["detail"]
    assert client.get(f"/api/sessions/{sid}").json() == before
    assert list(store.load_waveform(sid).analog) == ["a1", "a2"]


@pytest.mark.parametrize("gain", [float("nan"), float("inf")])
def test_non_finite_gain_is_refused(gain):
    session, wf = _pair()
    with pytest.raises(ValueError, match="finite"):
        create_derived_channel(session, wf, "a1",
                               {"kind": "add", "source2": "a2", "gain": gain})
    assert len(session.channels) == 2 and len(wf.analog) == 2


def test_unequal_lengths_are_named_and_not_cut():
    session, wf = _pair(b=B[:-5])
    with pytest.raises(ValueError, match="a1 has 4000 samples, a2 has 3995"):
        create_derived_channel(session, wf, "a1",
                               {"kind": "subtract", "source2": "a2"})
    assert len(session.channels) == 2 and len(wf.analog) == 2


def test_names_scales_and_sources_that_are_derived():
    session, wf = _pair(a=A * 0, b=A * 0)
    session.channels[0].name = "probe"
    session.channels[1].name = "AIN1 unmapped"
    zero = create_derived_channel(session, wf, "a1",
                                  {"kind": "subtract", "source2": "a2"})
    assert zero.name == "probe - AIN1" and zero.volts_per_div == 1.0
    small = create_derived_channel(session, wf, "a1", {
        "kind": "add", "source2": "a2", "gain": -1})
    assert small.threshold == pytest.approx(-3.3)
    wf.analog["a1"] = A * 0 + 0.001
    tiny = create_derived_channel(session, wf, "a1",
                                  {"kind": "subtract", "source2": "a2"})
    assert tiny.volts_per_div == pytest.approx(0.01)
    # math of math, a filter of math and a threshold of math
    again = create_derived_channel(session, wf, zero.id, {
        "kind": "add", "source2": tiny.id, "units": "A"})
    smooth = create_derived_channel(session, wf, again.id,
                                    {"kind": "moving_average"})
    assert (smooth.units, smooth.threshold, smooth.volts_per_div) == (
        "A", again.threshold, again.volts_per_div)
    flat = create_derived_channel(session, wf, again.id, {"kind": "baseline"})
    assert flat.threshold == 0.0
    bits = create_derived_channel(session, wf, tiny.id, {"kind": "threshold"})
    assert wf.derived_digital[bits.id].all()   # 1 mV is above its own 0 V
    empty = _pair(a=A[:0], b=B[:0])
    assert create_derived_channel(
        *empty, "a1", {"kind": "add", "source2": "a2"}).volts_per_div == 1.0


def test_a_difference_reads_as_bits_around_zero(client, saved):
    sid = saved()
    ch = _add(client, sid).json()
    cid = ch["id"]
    edges = client.get(f"/api/sessions/{sid}/edges",
                       params={"channel": cid}).json()
    assert edges["edges"] == [N // 2]
    # the level follows the channel
    client.patch(f"/api/sessions/{sid}",
                 json={"channels": [{"id": cid, "threshold": 1.0}]})
    moved = client.get(f"/api/sessions/{sid}/edges",
                       params={"channel": cid}).json()
    assert moved["edges"][0] > N // 2
    filtered = client.post(f"/api/sessions/{sid}/derived-channels", json={
        "source": cid, "derive": {"kind": "debounce", "hold": 2}})
    assert filtered.status_code == 200


def test_negative_values_through_window_overview_values_and_analysis(client, saved):
    sid = saved()
    cid = _add(client, sid, gain=5, units="A").json()["id"]
    window = client.get(f"/api/sessions/{sid}/raw",
                        params={"start": 0, "end": 3}).json()
    assert window[f"analog_{cid}"][0] == pytest.approx(-16.5)
    for url, params in (("waveform", {"resolution": 100}), ("overview", {})):
        data = client.get(f"/api/sessions/{sid}/{url}", params=params).content
        head = json.loads(data[8:8 + int.from_bytes(data[4:8], "little")])
        assert any(cid in a["name"] for a in head["arrays"])
    lod = store.get_lod(sid)
    assert min(lod.analog_levels[cid][0].vmin) == pytest.approx(-16.5)
    value = client.get(f"/api/sessions/{sid}/value-at",
                       params={"sample": 0, "channels": cid}).json()
    assert value["values"][cid] == pytest.approx(-16.5)
    low = client.post(f"/api/sessions/{sid}/measurements",
                      json={"type": "ana_min", "channels": [cid]}).json()
    assert low["result"]["value"] == pytest.approx(-16.5)
    assert low["result"]["unit"] == "A"
    raw = client.post(f"/api/sessions/{sid}/measurements",
                      json={"type": "ana_min", "channels": ["a1"]}).json()
    assert raw["result"]["unit"] == "V"
    for url in ("envelope", "threshold-sweep"):
        body = client.get(f"/api/sessions/{sid}/{url}",
                          params={"channel": cid}).json()
        assert body["units"] == "A"
    body = client.get(f"/api/sessions/{sid}/event-correlation", params={
        "analog_channel": cid, "digital_channel": cid}).json()
    assert body["units"] == "A"
    body = client.get(f"/api/sessions/{sid}/eye",
                      params={"channel": cid, "baud": 2000}).json()
    assert body["units"] == "A" and body["v_min"] < 0
    with pytest.raises(ReplayError, match="analog"):
        _lane(store.get(sid), store.load_waveform(sid), cid)


def test_flat_message_uses_the_units(client, saved):
    sid = saved(a=A, b=A)
    cid = _add(client, sid, units="A").json()["id"]
    findings = client.get(f"/api/sessions/{sid}/sanity").json()["findings"]
    assert any(f["message"] == f"{cid}: flat at 0.000 A" for f in findings)


def _math_session():
    session, wf = _pair()
    create_derived_channel(session, wf, "a1", {"kind": "subtract",
                                               "source2": "a2"})
    amps = create_derived_channel(session, wf, "a1", {
        "kind": "subtract", "source2": "a2", "gain": 1e-7, "units": "A"})
    return session, wf, amps.id


def test_csv_keeps_name_units_and_small_values():
    session, wf, amps = _math_session()
    session.channels[-1].name = session.channels[-2].name   # the same twice
    session.channels[0].name = "AIN"
    session.channels[1].name = "AIN"
    text = samples_csv(session, wf)
    header = text.splitlines()[0]
    assert header == ("sample,time_s,AIN (V),AIN #2 (V),AIN3 - AIN1 (V),"
                      "AIN3 - AIN1 #2 (analog: A)")
    back, back_wf = csv_session(text, 1e6)
    analog = {c.id: c.units for c in back.channels if c.type == "analog"}
    assert analog == {"AIN": "V", "AIN #2": "V", "AIN3 - AIN1": "V",
                      "AIN3 - AIN1 #2": "A"}
    np.testing.assert_allclose(back_wf.analog["AIN3 - AIN1 #2"],
                               wf.analog[amps], rtol=1e-6)


def test_csv_repeated_headers_and_digital_names_with_brackets():
    session, wf, _ = _math_session()
    session.channels[-2].name = session.channels[-1].name = "I"
    session.channels[-1].units = "V"
    header = samples_csv(session, wf).splitlines()[0]
    assert header.endswith("I (V),I #2 (V)")
    back, back_wf = csv_session("sample,time_s,data (n),x (V)\n0,0,1,2\n", 1e6)
    assert back.channels[0].name == "data (n)"
    assert list(back_wf.analog) == ["x"]


def test_json_npz_report_and_saved_session_round_trip(tmp_path):
    session, wf, amps = _math_session()
    text = session_to_json(session, wf)
    back, back_wf, _ = session_from_json(text)
    assert back.channels[-1].derive == session.channels[-1].derive
    assert back.channels[-1].units == "A"
    np.testing.assert_array_equal(back_wf.analog[amps], wf.analog[amps])
    saved_arrays = np.load(io.BytesIO(npz_export(session, wf)))
    np.testing.assert_array_equal(saved_arrays[f"analog_{amps}"], wf.analog[amps])
    assert "AIN3 - AIN1" in html_report(session, wf, {})

    first = SessionStore(tmp_path)
    first.save(session)
    first.save_waveform(session.id, wf)
    again = SessionStore(tmp_path)
    loaded = again.load_waveform(session.id)
    np.testing.assert_array_equal(loaded.analog[amps], wf.analog[amps])
    assert loaded.thresholds[amps] == 0.0
    assert again.get(session.id).channels[-1].units == "A"
    copy = again.duplicate(session.id)
    assert again.load_waveform(copy.id).thresholds[amps] == 0.0


def test_suggestions_ignore_math_channels():
    session, wf, amps = _math_session()
    assert set(_Window(session, wf).wf.analog) == {"a1", "a2"}


def _manager(tmp_path):
    manager = CaptureManager(SessionStore(tmp_path))
    manager.device = MockDevice()
    manager.device.connect()
    manager.device_kind = "mock"
    return manager


def _capture(manager, source_id, **settings):
    settings.setdefault("mode", "analog_all")
    settings.setdefault("analog_enabled", True)
    manager._capture_worker(CaptureSettings(num_samples=64, **settings), "",
                            None, source_id)
    assert manager.capture_state == "done", manager.capture_error
    return manager.store.get(manager.last_session_id)


def test_math_is_computed_again_on_the_next_capture(tmp_path):
    manager = _manager(tmp_path)
    source = _capture(manager, None)
    ids = [c.id for c in source.channels if c.type == "analog"]
    wf = manager.store.load_waveform(source.id)
    first = create_derived_channel(source, wf, ids[0], {
        "kind": "subtract", "source2": ids[1], "units": "A"})
    of_math = create_derived_channel(source, wf, first.id, {
        "kind": "add", "source2": ids[2]})
    filtered = create_derived_channel(source, wf, ids[0],
                                      {"kind": "moving_average"})
    orphan = create_derived_channel(source, wf, filtered.id, {
        "kind": "add", "source2": ids[0]})
    first.name, first.volts_per_div, first.enabled = "shunt", 0.2, False
    # the dependant comes first in the list
    source.channels.remove(of_math)
    source.channels.insert(0, of_math)
    manager.store.save(source)

    new = _capture(manager, source.id)
    by_id = {c.id: c for c in new.channels}
    # the filter and the math made from it follow too
    assert filtered.id in by_id and orphan.id in by_id
    assert (by_id[first.id].name, by_id[first.id].volts_per_div,
            by_id[first.id].enabled) == ("shunt", 0.2, False)
    new_wf = manager.store.load_waveform(new.id)
    np.testing.assert_allclose(
        new_wf.analog[first.id],
        new_wf.analog[ids[0]] - new_wf.analog[ids[1]], atol=1e-6)
    assert of_math.id in new_wf.analog and new_wf.thresholds[first.id] == 0.0
    # every listed analog channel has data
    assert {c.id for c in new.channels if c.type == "analog"} == set(new_wf.analog)


def test_math_that_cannot_be_computed_is_noted(tmp_path, monkeypatch):
    manager = _manager(tmp_path)
    source = _capture(manager, None)
    ids = [c.id for c in source.channels if c.type == "analog"]
    wf = manager.store.load_waveform(source.id)
    made = create_derived_channel(source, wf, ids[0],
                                  {"kind": "subtract", "source2": ids[1]})
    made.derive = {**made.derive, "gain": 0}
    manager.store.save(source)
    new = _capture(manager, source.id)
    assert made.id not in {c.id for c in new.channels}
    assert any("not carried over" in d["message"] for d in new.diagnostics)


def test_a_live_window_gets_no_math(tmp_path):
    manager = _manager(tmp_path)
    source = _capture(manager, None)
    ids = [c.id for c in source.channels if c.type == "analog"]
    wf = manager.store.load_waveform(source.id)
    made = create_derived_channel(source, wf, ids[0],
                                  {"kind": "subtract", "source2": ids[1]})
    manager.store.save(source)
    settings = CaptureSettings(num_samples=64, mode="analog_all_continuous",
                               analog_enabled=True)
    result = manager.device.capture(settings)
    live = manager._result_to_live_session(settings, result, "", 1, None,
                                           source.id)
    assert made.id not in {c.id for c in live.channels}


def test_an_explicit_level_wins_over_the_channel_level():
    session, wf, amps = _math_session()
    assert wf.channel_bits(amps, 1.0).sum() == 0
    assert wf.channel_bits(amps).sum() == N // 2
