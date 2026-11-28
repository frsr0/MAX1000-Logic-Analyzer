"""Client-supplied ids, paths and sizes stay inside their bounds."""
import base64
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.capture.session_store import SessionStore, safe_id
from app.main import app
from app.state import capture_manager

HDRS = {"Authorization": "Bearer test-token", "X-Client-Id": "safety"}


@pytest.fixture()
def api():
    capture_manager.control.acquire("safety", force=True)
    c = TestClient(app, base_url="http://localhost:8000", headers=HDRS)
    yield c
    capture_manager.control.release("safety")


# -- ids --------------------------------------------------------------------

@pytest.mark.parametrize("bad", ["../x", "a/b", "a\\b", "", ".", "..", "x" * 129,
                                 "dec id", None, 5])
def test_safe_id_refuses_anything_that_could_leave_the_session_dir(bad):
    with pytest.raises(ValueError, match="Invalid decoder id"):
        safe_id("decoder", bad)


def test_safe_id_accepts_the_ids_the_app_makes():
    for good in ("ses_0123abcd", "dec-accel", "dec_9f", "A-b_c"):
        assert safe_id("decoder", good) == good


def test_store_refuses_traversal_in_decoder_and_session_ids(tmp_path):
    store = SessionStore(tmp_path)
    with pytest.raises(ValueError):
        store.save_decoder_events("ses_x", "../../evil", [])
    with pytest.raises(ValueError):
        store.load_decoder_events("ses_x", "..\\evil")
    with pytest.raises(ValueError):
        store.delete_decoder_events("../ses", "dec")
    assert not (tmp_path.parent / "evil.json").exists()


def test_import_refuses_unsafe_decoder_ids(api):
    from app.capture.session import Session
    from app.exports.json_export import session_to_json
    text = session_to_json(Session(id="ses_src", name="imp"), None,
                           {"../../outside": []})
    r = api.post("/api/sessions", json={"json_text": text})
    assert r.status_code == 400
    assert "Invalid decoder id in import" in r.json()["detail"]


def test_csv_export_and_trigger_search_need_a_decoder_of_the_session(api):
    capture_manager.connect("mock")
    try:
        r = api.post("/api/capture/start", json={
            "settings": {"sample_rate": 1_000_000, "num_samples": 2_000,
                         "mock_scenario": "uart"}, "name": "safety"})
        assert r.status_code == 200, r.text
        deadline = time.time() + 15
        while time.time() < deadline:
            st = api.get("/api/capture/state").json()
            if st["state"] in ("done", "error"):
                break
            time.sleep(0.05)
        sid = st["last_session_id"]
        r = api.post(f"/api/sessions/{sid}/export/csv",
                     json={"decoder_instance": "../../etc/passwd"})
        assert r.status_code == 404
        assert "Decoder not found" in r.json()["detail"]
        r = api.post(f"/api/sessions/{sid}/trigger-search",
                     json={"trigger": {"type": "rising", "channel": 0},
                           "decoder_instance": "nope"})
        assert r.status_code == 404
    finally:
        capture_manager.disconnect()


def test_measurement_reads_the_named_decoder_of_the_session(tmp_path, monkeypatch):
    from app.api import measurements as measurements_api
    from app.capture.sample_format import WaveformData
    from app.capture.session import (DecoderInstance, MeasurementInstance,
                                     Session)
    store = SessionStore(tmp_path)
    monkeypatch.setattr(measurements_api, "store", store)
    session = Session(id="ses_m", name="m", decoders=[
        DecoderInstance(id="dec_a", decoder_id="uart", status="done")])
    store.save(session)
    store.save_decoder_events("ses_m", "dec_a", [
        {"type": "byte", "start_sample": 1, "end_sample": 2,
         "start_time": 1.0, "end_time": 2.0}])
    wf = WaveformData(sample_rate=1, digital=np.zeros(4, dtype=np.uint16))
    inst = MeasurementInstance(id="m", type="proto_packet_count", channels=[],
                               settings={"decoder_instance": "dec_a"})
    measurements_api._compute(session, wf, inst)
    assert inst.error is None and inst.result is not None


# -- import limits ----------------------------------------------------------

def _arr(dtype="uint16", shape=(4,), data=None):
    raw = data if data is not None else np.zeros(shape, dtype=dtype).tobytes()
    return {"dtype": dtype, "shape": list(shape),
            "data": base64.b64encode(raw).decode()}


def test_json_import_arrays_are_checked_before_allocating(monkeypatch):
    from app.exports import json_export
    assert json_export._unb64(_arr()).tolist() == [0, 0, 0, 0]
    for obj, match in (
            (_arr(dtype="object"), "Unsupported array dtype"),
            (_arr(dtype="<U4"), "Unsupported array dtype"),
            ({**_arr(), "shape": [2, 2]}, "1-D"),
            ({**_arr(), "shape": 4}, "1-D"),
            ({**_arr(), "shape": ["4"]}, "1-D"),
            ({**_arr(), "shape": [-1]}, "1-D"),
            ({**_arr(), "shape": [5]}, "does not match")):
        with pytest.raises(ValueError, match=match):
            json_export._unb64(obj)
    monkeypatch.setattr(json_export, "MAX_SAMPLES", 3)
    with pytest.raises(ValueError, match="at most 3"):
        json_export._unb64(_arr())


def test_csv_import_needs_a_real_rate_and_bounded_rows(monkeypatch):
    from app.exports import importers
    for rate in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="sample_rate"):
            importers.csv_session("D0\n1\n", rate)
    monkeypatch.setattr(importers, "MAX_SAMPLES", 2)
    _session, wf = importers.csv_session("D0\n0\n1\n", 10.0)
    assert wf.num_samples == 2
    with pytest.raises(ValueError, match="more than 2"):
        importers.csv_session("D0\n0\n1\n0\n", 10.0)


def test_vcd_import_bounds_and_out_of_order_changes(monkeypatch):
    from app.exports import importers
    head = "$timescale 1 us $end\n$var wire 1 ! D0 $end\n"
    with pytest.raises(ValueError, match="positive"):
        importers.vcd_session(
            "$timescale 0 us $end\n$var wire 1 ! D0 $end\n#0\n1!\n")
    with pytest.raises(ValueError, match="timestamps"):
        importers.vcd_session(head + "#-3\n1!\n")
    monkeypatch.setattr(importers, "MAX_SAMPLES", 8)
    with pytest.raises(ValueError, match="timestamps"):
        importers.vcd_session(head + "#8\n1!\n")
    # a later change at the same tick wins; a file that goes backwards
    # still gives each tick the latest value at or before it
    _session, wf = importers.vcd_session(
        head + "#2\n1!\n#2\n0!\n#4\n1!\n#1\n1!\n")
    assert wf.digital.tolist() == [0, 1, 0, 0, 1]


def test_oversized_request_bodies_are_refused():
    from app.config import MAX_REQUEST_BYTES
    c = TestClient(app, base_url="http://localhost:8000", headers=HDRS)
    r = c.post("/api/sessions", content=b"{}",
               headers={"Content-Type": "application/json",
                        "Content-Length": str(MAX_REQUEST_BYTES + 1)})
    assert r.status_code == 413


# -- export escaping --------------------------------------------------------

def _export_session(name, color):
    from app.capture.sample_format import WaveformData
    from app.capture.session import Session, default_digital_channels
    session = Session(id="ses_e", name="e", sample_rate=1, num_samples=4)
    session.channels = default_digital_channels(1)
    session.channels[0].name = name
    session.channels[0].color = color
    wf = WaveformData(sample_rate=1, digital=np.array([0, 1, 0, 1], dtype=np.uint16))
    return session, wf


def test_vcd_channel_names_cannot_inject_declarations():
    from app.exports.vcd_export import vcd_export
    session, wf = _export_session("x $end $var wire 1 # evil $end", None)
    text = vcd_export(session, wf)
    assert text.count("$var") == 1
    assert "x__end__var_wire_1___evil__end" in text


def test_report_colours_only_reach_the_svg_as_hex():
    from app.exports.report_export import _safe_color, _waveform_svg
    assert _safe_color("#a1B2c3", "#000") == "#a1B2c3"
    for bad in ('red" onload="alert(1)', "#12", None, 7):
        assert _safe_color(bad, "#000") == "#000"
    session, wf = _export_session("D0", '#fff" onmouseover="x')
    svg = _waveform_svg(session, wf)
    assert "onmouseover" not in svg and 'stroke="#4fc3f7"' in svg
