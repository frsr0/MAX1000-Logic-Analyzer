"""The data phase after WAIT and FAULT, as the app sees it. The parser itself is
tested in host/tests/test_swd_parse.py. Nothing here drives a pin."""
from __future__ import annotations

import random

import numpy as np
import pytest

from app.capture.sample_format import WaveformData
from app.decoders.base import DecodeContext
from app.decoders.swd import SwdDecoder
from app.exports.csv_export import decoder_csv
from app.generator import swd
from app.hardware.device_models import GeneratorConfig

HDR = {"X-Client-Id": "swd-data-phase-test"}
SETTING = "wait_fault_data_phase"


def symbols_for(transfers, idle=8):
    """Line reset, then (request, has a data phase) as SWCLK/SWDIO levels."""
    from driver import bit_bang

    out = bit_bang.swd_line_reset_symbols()
    for request, phase in transfers:
        r = swd.parse_requests([request])[0]
        if phase:
            out += swd.answered_packet(r, r.data, idle)
        else:
            out += (swd.answered_packet(r, 0, 0)[:2 * 12]
                    + bit_bang._swd_bit(1) + bit_bang._swd_bits(0, idle))
    return out


def waveform(symbols, samples=4):
    line = [3] * 3 + list(symbols) + [3] * 3
    swdio = np.repeat([s & 1 for s in line], samples).astype(np.uint16)
    swclk = np.repeat([s >> 1 for s in line], samples).astype(np.uint16)
    return (WaveformData(sample_rate=1_000_000, digital=swclk | (swdio << 1)),
            [swclk.tolist(), swdio.tolist()])


def decode(symbols, **settings):
    wave, _ = waveform(symbols)
    decoder = SwdDecoder()
    return decoder.decode(
        DecodeContext(wave, {"swclk": "d0", "swdio": "d1"}),
        {**decoder.defaults(), **settings})


def transfers(result):
    return [e for e in result.events if e["type"] == "swd_xfer"]


def waited(read=True, ack=2, data=0x12345678):
    return {"ap": False, "read": read, "addr": 4, "data": data, "ack": ack}


DPIDR = {"ap": False, "read": True, "addr": 0, "data": 0x2BA01477, "ack": 1}


def test_the_setting_is_described():
    [field] = [s for s in SwdDecoder().describe()["settings"]
               if s["key"] == SETTING]
    assert field["type"] == "enum" and field["default"] == "auto"
    assert field["options"] == ["auto", "always", "never"]


@pytest.mark.parametrize("read", [True, False])
@pytest.mark.parametrize("ack", [2, 4])
def test_a_transfer_without_a_data_phase_has_no_value_anywhere(read, ack):
    result = decode(symbols_for([(waited(read, ack), False), (DPIDR, True)]))
    first, second = transfers(result)
    assert first["fields"]["data"] is None
    assert first["fields"]["parity_ok"] is None
    name = {2: "WAIT", 4: "FAULT"}[ack]
    assert first["label"] == f"DP {'RD' if read else 'WR'} @0x4 {name}"
    assert first["severity"] == "warning"
    # its annotation stops before the next transfer's begins
    assert first["end_sample"] <= second["start_sample"]
    assert second["fields"]["data"] == 0x2BA01477
    header, row, _ = decoder_csv([first, second], result.columns).splitlines()
    cells = dict(zip(header.split(","), row.split(",")))
    assert cells["data"] == "" and cells["parity_ok"] == ""


def test_an_annotation_of_the_last_transfer_covers_its_turnaround():
    """A capture that stops right after a skipping transfer."""
    symbols = symbols_for([(waited(), False)], idle=0)
    wave, _ = waveform(symbols)
    last = 3 * 4 + len(symbols) * 4
    wave = WaveformData(sample_rate=1_000_000, digital=wave.digital[:last])
    decoder = SwdDecoder()
    [event] = transfers(decoder.decode(
        DecodeContext(wave, {"swclk": "d0", "swdio": "d1"}),
        {**decoder.defaults(), SETTING: "never"}))
    assert event["end_sample"] > event["start_sample"] + 12 * 8


@pytest.mark.parametrize("value, data", [
    ("auto", None), ("always", "present"), ("never", None),
    (None, None), ("nonsense", None)])
def test_the_setting_and_what_stands_in_for_it(value, data):
    """Left out or unknown, as in decoder settings saved before, is auto."""
    symbols = symbols_for([(waited(), False), (DPIDR, True)])
    settings = {} if value is None else {SETTING: value}
    first = transfers(decode(symbols, **settings))[0]["fields"]
    assert (first["data"] is None) == (data is None)


def test_both_decoders_agree_on_random_traffic():
    from driver.decoders import decode_swd

    rng = random.Random(3)
    keys = ("apndp", "rnw", "addr", "ack", "data", "parity_ok")
    for _ in range(20):
        chosen = [({"ap": rng.random() < 0.5, "read": rng.random() < 0.5,
                    "addr": rng.choice(swd.ADDRESSES),
                    "data": rng.getrandbits(32),
                    "ack": rng.choice((1, 1, 2, 4))}, rng.random() < 0.5)
                  for _ in range(8)]
        chosen = [(r, phase or r["ack"] == 1) for r, phase in chosen]
        symbols = symbols_for(chosen, idle=rng.choice((0, 3, 8, 40)))
        for mode in ("auto", "always", "never"):
            app = [tuple(e["fields"][k] for k in keys)
                   for e in transfers(decode(symbols, **{SETTING: mode}))]
            host = [tuple(e[k] for k in keys)
                    for e in decode_swd(waveform(symbols)[1], 1_000_000,
                                        swclk_idx=0, swdio_idx=1,
                                        data_phase=mode)
                    if e["type"] == "xfer"]
            assert app == host, mode


def test_a_report_row_copes_with_a_transfer_without_data():
    event = {"type": "swd_xfer", "fields": {
        "apndp": 0, "rnw": 1, "addr": 0, "ack": 2,
        "data": None, "parity_ok": None}}
    report = swd.build_report(swd.parse_requests([{}]), [event], False)
    [row] = report["rows"]
    assert row["status"] == "wait" and row["value"] is None
    assert row["complete"] is False


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from app.main import app
    from app.state import capture_manager

    # not entered as a context: the app's lifespan can only run once per process
    test_client = TestClient(app, base_url="http://localhost:8000",
                             headers={"Authorization": "Bearer test-token", **HDR})
    capture_manager.control.acquire(HDR["X-Client-Id"], "test", force=True)
    assert test_client.post("/api/connect", json={"device_id": "mock"}).status_code == 200
    yield test_client
    capture_manager.disconnect()
    capture_manager.control.release(HDR["X-Client-Id"])


def test_the_swd_route_says_its_data_phase_is_there(client):
    """Its saved decoder says so too, and settings from before still run."""
    from app.state import capture_manager, store

    capture_manager.control.acquire(HDR["X-Client-Id"], "test", force=True)
    # a waited write of 0: judged by itself it would show no data phase
    config = GeneratorConfig(
        protocol="swd", baud=100_000, tx_pin=1, scl_pin=0,
        extra={"requests": [waited(read=False, data=0)]})
    sent = client.post("/api/generator/send", json={
        "config": config.model_dump(), "capture": True,
        "capture_rate": 2_000_000, "capture_samples": 20_000}, headers=HDR)
    assert sent.status_code == 200, sent.text
    [row] = sent.json()["swd"]["rows"]
    assert row["status"] == "wait" and row["complete"] is True
    base = f"/api/sessions/{sent.json()['session_id']}"
    [inst] = [d for d in client.get(base).json()["decoders"]
              if d["decoder_id"] == "swd"]
    assert inst["settings"][SETTING] == "always"

    def data():
        run = client.post(f"{base}/decoders/{inst['id']}/run", headers=HDR)
        assert run.status_code == 200, run.text
        events = client.get(f"{base}/decoders/{inst['id']}/annotations").json()
        return [e["fields"]["data"] for e in events["events"]
                if e["type"] == "swd_xfer"]

    assert data() == [0]
    stored = store.get(sent.json()["session_id"])
    del stored.decoders[0].settings[SETTING]
    assert data() == [None]
