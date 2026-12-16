"""Sending while the RS-485 monitor runs, and decoding or saving a run again."""
import collections
import time

import numpy as np
import pytest
from pydantic import ValidationError

from app.capture.session_store import SessionStore
from app.hardware.base import HardwareError
from app.mil import rs485, rs485_monitor
from app.mil.rs485 import Rs485ModuleRequest, decode_rs485, run_rs485
from app.mil.rs485_bridge import drop_echo, send_chunk
from app.mil.rs485_monitor import Rs485Monitor, Rs485MonitorConfig

from .test_rs485_edges import HEADERS, _wait, api  # noqa: F401  (fixture)
from .test_rs485_module import FakeHardware, Manager, _mock, _uart_bits


def test_di_must_not_share_a_pin_and_sending_needs_di_and_de():
    with pytest.raises(ValidationError, match="different pins"):
        Rs485MonitorConfig(di_pin=15, ro_pin=15)
    assert Rs485MonitorConfig(di_pin=18).can_send
    assert not Rs485MonitorConfig().can_send
    assert not Rs485MonitorConfig(di_pin=18, de_pin=None).can_send


def test_echoes_are_dropped_and_other_words_kept():
    later = time.monotonic() + 60
    echoes = collections.deque([(1, later), (2, later), (3, 0.0)])
    heard = [(0, 1, True), (10, 9, False), (20, 7, True)]
    # 1 is our own, the damaged one uses up 2's place, 3 has expired.
    assert drop_echo(heard, collections.deque([echoes[0], echoes[1]])) == [
        (10, 9, False), (20, 7, True)]
    stale = collections.deque([(3, 0.0)])
    assert drop_echo([(0, 3, True)], stale) == [(0, 3, True)]


def test_mock_monitor_logs_what_is_sent():
    monitor = Rs485Monitor()
    with pytest.raises(HardwareError, match="not running"):
        monitor.send("01")
    manager = Manager(_mock())
    monitor.start(Rs485MonitorConfig(di_pin=18), manager)
    try:
        assert monitor.status()["can_send"]
        with pytest.raises(ValueError, match="Enter something"):
            monitor.send("")
        with pytest.raises(ValueError, match="at most"):
            monitor.send("00" * (send_chunk(Rs485MonitorConfig()) + 1))
        monitor.send("AA 55")
        _wait(lambda: any(f["sent"] for f in monitor.log()["frames"]))
    finally:
        monitor.stop()
    sent = [f for f in monitor.log()["frames"] if f["sent"]]
    assert [f["data_hex"] for f in sent] == ["aa 55"]


def test_a_full_outbox_refuses_more_and_the_api_says_400():
    import threading

    release = threading.Event()
    monitor = Rs485Monitor()
    monitor._config = Rs485MonitorConfig(di_pin=18)
    monitor._thread = threading.Thread(target=release.wait, daemon=True)
    monitor._thread.start()            # alive, but never drains the outbox
    try:
        for _ in range(rs485_monitor.OUTBOX_LIMIT):
            monitor.send("01")
        with pytest.raises(ValueError, match="Still sending"):
            monitor.send("01")
        assert monitor._outbox.qsize() == rs485_monitor.OUTBOX_LIMIT
    finally:
        release.set()


def test_a_full_outbox_is_a_400_over_http(api):  # noqa: F811
    from unittest.mock import MagicMock
    import queue as queue_module

    from app.api import mil as mil_api

    api.post("/api/mil/rs485/monitor/start", json={"di_pin": 18})
    try:
        full = MagicMock()
        full.put_nowait.side_effect = queue_module.Full
        mil_api.rs485_monitor._outbox = full
        reply = api.post("/api/mil/rs485/monitor/send", json={"data_hex": "01"})
        assert reply.status_code == 400 and "Still sending" in reply.text
    finally:
        api.post("/api/mil/rs485/monitor/stop")


def test_listen_only_monitor_refuses_to_send():
    monitor = Rs485Monitor()
    monitor.start(Rs485MonitorConfig(), Manager(_mock()))
    try:
        with pytest.raises(HardwareError, match="only listen"):
            monitor.send("01")
    finally:
        monitor.stop()


class _Bus(FakeHardware):
    """Hears its own send back on RO, then a reply."""

    def __init__(self, replies):
        super().__init__()
        self.sends = []
        self.replies = replies

    def rs485_module_drive(self, **kwargs):
        super().rs485_module_drive(**kwargs)
        if kwargs.get("repeat") is False:
            self.sends.append(kwargs)


@pytest.mark.parametrize("re_pin", [16, None])
def test_monitor_sends_on_the_bus_between_chunks(re_pin):
    monitor = Rs485Monitor()
    config = Rs485MonitorConfig(di_pin=18, re_pin=re_pin, baud=115200,
                                modbus=False)
    monitor._config = config
    monitor.mock = False
    device = _Bus([])
    monitor._outbox.put([0x41, 0x42])
    monitor._send_queued(config, device, {"symbols": [0]})
    assert len(device.sends) == 1
    assert device.sends[0]["out0_pin"] == 18
    assert [w for w, _ in monitor._echoes] == ([0x41, 0x42] if re_pin else [])
    assert monitor.log()["frames"][0]["sent"]


def test_monitor_leaves_its_own_echo_out_of_the_log(monkeypatch):
    spb = 2_000_000 / 115200
    quiet = np.ones(4000, dtype=np.uint16)
    heard = _uart_bits(b"AB", spb)
    reply = _uart_bits(b"ok", spb)

    class Chunk:
        sample_rate = 2_000_000.0
        gaps = 0

        def __init__(self, bits):
            self.digital = bits.astype(np.uint16) << 15

    monitor = Rs485Monitor()

    class Device(_Bus):
        def stream_capture(self, settings, stop_evt=None):
            monitor.send("41 42")
            yield Chunk(quiet)          # the message goes out after this one
            yield Chunk(np.concatenate([heard, quiet, reply, quiet]))

    manager = Manager(Device([]))
    monitor.start(Rs485MonitorConfig(di_pin=18, baud=115200, modbus=False),
                  manager)
    _wait(lambda: not monitor.running)
    frames = monitor.log()["frames"]
    assert [(f["sent"], f["text"]) for f in frames] == [(True, "AB"),
                                                        (False, "ok")]


# -- decoding again ---------------------------------------------------------
def _run(store, **kwargs):
    kwargs.setdefault("action", "send")
    kwargs.setdefault("data_hex", "48 69")
    return run_rs485(_mock(), Rs485ModuleRequest(save=False, **kwargs), store)


def test_a_run_can_be_decoded_again_and_saved_later(tmp_path):
    store = SessionStore(tmp_path)
    first = _run(store, modbus=False)
    assert first["session_id"] is None and first["passed"]
    wrong = decode_rs485(first["capture_id"],
                         Rs485ModuleRequest(baud=4800, save=False), store)
    assert wrong["baud"] == 4800 and not wrong["passed"]
    assert wrong["capture_id"] == first["capture_id"]
    assert wrong["sent_hex"] == first["sent_hex"] == "4869"
    assert wrong["a_v"] == first["a_v"]
    kept = decode_rs485(first["capture_id"], Rs485ModuleRequest(save=True),
                        store)
    assert kept["passed"] and store.get(kept["session_id"]) is not None


def test_decoding_again_says_when_it_cannot(tmp_path):
    store = SessionStore(tmp_path)
    first = _run(store)
    with pytest.raises(HardwareError, match="no longer held"):
        decode_rs485("cap-other", Rs485ModuleRequest(), store)
    with pytest.raises(HardwareError, match="too slow"):
        decode_rs485(first["capture_id"], Rs485ModuleRequest(baud=500000),
                     store)
    rs485._held = None
    with pytest.raises(HardwareError, match="no longer held"):
        decode_rs485(first["capture_id"], Rs485ModuleRequest(), store)


def test_a_message_that_no_longer_fits_is_not_checked(tmp_path):
    store = SessionStore(tmp_path)
    first = _run(store, data_hex="ff")
    again = decode_rs485(first["capture_id"],
                         Rs485ModuleRequest(data_bits=7, save=False), store)
    assert again["passed"] is None and again["sent_hex"] is None
    assert any("do not fit" in warning for warning in again["warnings"])


# -- HTTP and MCP -------------------------------------------------------------
def test_decode_and_send_endpoints(api):  # noqa: F811
    first = api.post("/api/mil/rs485/run", json={
        "action": "send", "data_hex": "01", "save": False}).json()
    again = api.post("/api/mil/rs485/decode", json={
        "capture_id": first["capture_id"], "config": {"save": True}})
    assert again.status_code == 200 and again.json()["session_id"]
    gone = api.post("/api/mil/rs485/decode",
                    json={"capture_id": "nope", "config": {}})
    assert gone.status_code == 409

    send = "/api/mil/rs485/monitor/send"
    assert api.post(send, json={"data_hex": "01"}).status_code == 409
    api.post("/api/mil/rs485/monitor/start", json={"di_pin": 18})
    try:
        assert api.post(send, json={"data_hex": "zz"}).status_code == 400
        assert api.post(send, json={"data_hex": "01"}).status_code == 200
    finally:
        api.post("/api/mil/rs485/monitor/stop")


def test_mcp_can_send_while_monitoring(monkeypatch):
    from app.mcp import server

    sent = []
    monkeypatch.setattr(server, "_claim_control", lambda force: None)
    monkeypatch.setattr(rs485_monitor.rs485_monitor, "send",
                        lambda data: sent.append(data) or {"running": True})
    assert server.rs485_monitor_send("01 02") == {"running": True}
    assert sent == ["01 02"]
