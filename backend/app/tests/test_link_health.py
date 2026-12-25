"""Link health: verdicts, and that reading it never waits for or touches a
board that is in use."""
import threading

import pytest
from fastapi.testclient import TestClient

from app.capture.session import default_digital_channels
from app.diagnostics.health import build_health
from app.hardware.base import HardwareDevice
from app.hardware.existing_host_adapter import ExistingHostAdapter
from app.hardware.protocol import import_host_driver
from app.main import app
from app.mcp import gateway
from app.state import capture_manager

_, proto = import_host_driver()

# ring indices far past zero: normal for a continuous capture
NORMAL = {
    "capture_status": proto.ST_CAPTURE_DONE, "fifo_level": 0,
    "gen_load_events": 255, "gen_busy": False, "gen_start_req": False,
    "capture_seq": 901, "producer_index": 9_000_000,
    "oldest_index": 4_805_696, "newest_index": 8_999_999,
    "overrun_count": 4_805_696, "done_latched": True,
}


class FakePkt:
    _link_errors = 0
    last_read_starved = False

    def __init__(self):
        self.status = dict(NORMAL)
        self.registers = {proto.REG_PUMP_OVERFLOW_COUNT: 0,
                          proto.REG_DROPPED_SAMPLES: 0}
        self.calls = []

    def get_status(self):
        self.calls.append("status")
        if isinstance(self.status, Exception):
            raise self.status
        return dict(self.status)

    def read_register(self, addr):
        self.calls.append(addr)
        value = self.registers[addr]
        if isinstance(value, Exception):
            raise value
        return value


class FakeDev:
    image_generation = 11
    has_drop_counter = True
    sample_clk = 200_400_000
    accel_i2c_recoveries = 0
    last_gen_capture_error = False
    last_accel_fifo_status = {"overrun": False}

    def __init__(self):
        self.pkt = FakePkt()
        self.accel_fifo_stats = {"status_reads": 40, "empty_reads": 12,
                                 "batches": 3, "samples": 96, "errors": 0}

    def _readback_codec(self):
        return "raw"


@pytest.fixture
def manager():
    """The process manager with a real adapter over a fake driver."""
    before = dict(vars(capture_manager))
    adapter = ExistingHostAdapter()
    adapter._dev = FakeDev()
    adapter._meta = object()
    capture_manager.device = adapter
    capture_manager.device_kind = "hardware"
    capture_manager.capture_state = "idle"
    capture_manager.last_error = None
    capture_manager._accelerometer_reserved = False
    capture_manager.disconnecting = False
    capture_manager._reset_capture_health("")
    yield capture_manager
    vars(capture_manager).update(before)


def items(answer):
    return {i["id"]: i for g in answer["groups"] for i in g["items"]}


def flagged(answer):
    return sorted(k for k, i in items(answer).items()
                  if i["status"] in ("warning", "bad"))


def test_normal_nonzero_counters_raise_no_alarm(manager):
    answer = build_health(manager)
    assert answer["overall"] == {"status": "ok", "text": "No problems found"}
    assert answer["source"] == "live" and answer["age_s"] == 0.0
    got = items(answer)
    assert got["oldest_index"]["value"] == 4_805_696
    assert got["gen_load_events"]["value"] == 255
    assert got["capture_state"]["value"] == "done"
    assert got["done_latched"]["value"] == "yes"
    assert got["sample_clock"]["value"] == 200.4
    assert got["driver_last_error"]["value"] == "none"
    # no capture has run since connecting: unknown, not zero
    assert got["gaps"]["value"] is None
    assert got["pump_stall_cycles"]["value"] is None
    assert flagged(answer) == []


def test_every_real_fault_is_flagged_once(manager):
    dev = manager.device._dev
    dev.pkt._link_errors = 3
    dev.pkt.last_read_starved = True
    dev.pkt.registers = {proto.REG_PUMP_OVERFLOW_COUNT: 1,
                         proto.REG_DROPPED_SAMPLES: 70}
    dev.last_gen_capture_error = True
    dev.accel_i2c_recoveries = 1
    dev.accel_fifo_stats["errors"] = 2
    dev.last_accel_fifo_status = {"overrun": True}
    answer = build_health(manager)
    assert flagged(answer) == [
        "dropped_register", "fifo_errors", "gen_capture_error",
        "i2c_recoveries", "link_errors", "overflow_count", "read_starved"]
    assert answer["overall"] == {"status": "warning", "text": "7 warnings"}
    assert all(items(answer)[k]["reason"] for k in flagged(answer))
    # a full sensor buffer is normal when nothing was reading it
    assert items(answer)["fifo_overrun"]["value"] == "yes"

    # the same loss seen by the app's own total is one warning, not two
    manager._reset_capture_health("continuous")
    manager.capture_health.update(dropped_samples=70, gaps=2,
                                  truncated_captures=1, observed_fraction=0.5,
                                  held_from_rate=1_000_000.0)
    answer = build_health(manager)
    got = items(answer)
    assert got["dropped_register"]["status"] == "info"
    assert got["observed"]["value"] == 50.0
    assert got["held_from_rate"]["value"] == 1_000_000.0
    assert {"dropped_samples", "gaps", "truncated"} <= set(flagged(answer))


def test_failed_capture_is_a_problem(manager):
    manager.capture_state = "error"
    manager.last_error = "No trigger"
    answer = build_health(manager)
    assert items(answer)["result"]["reason"] == "No trigger"
    assert answer["overall"] == {"status": "bad", "text": "1 problem"}
    manager.last_error = None
    manager.device._dev.pkt._link_errors = 1
    answer = build_health(manager)
    assert items(answer)["result"]["reason"] == "The capture failed."
    assert answer["overall"]["text"] == "1 problem, 1 warning"


def hold(lock):
    """Take ``lock`` on another thread; returns the function that frees it."""
    taken, free = threading.Event(), threading.Event()

    def run():
        with lock:
            taken.set()
            free.wait(10)

    thread = threading.Thread(target=run)
    thread.start()
    assert taken.wait(10)

    def release():
        free.set()
        thread.join(10)

    return release


@pytest.mark.parametrize("which", ["device", "link"])
def test_a_held_lock_is_never_waited_for(manager, which):
    pkt = manager.device._dev.pkt
    lock = manager.device._lock if which == "device" else proto._LINK_LOCK
    release = hold(lock)
    try:
        first = build_health(manager)
    finally:
        release()
    assert pkt.calls == []
    assert first["source"] == "none"
    assert "has not been read because it is busy" in first["note"]
    assert first["overall"]["text"] == "No problems found (board not read yet)"
    assert items(first)["board_reply"]["value"] is None
    assert items(first)["producer_index"]["value"] is None

    build_health(manager)                      # fills the cache
    release = hold(lock)
    try:
        cached = build_health(manager)
    finally:
        release()
    assert cached["source"] == "cached" and cached["age_s"] >= 0
    assert "s old" in cached["note"]
    assert items(cached)["producer_index"]["value"] == 9_000_000
    # both locks are free again afterwards
    assert build_health(manager)["source"] == "live"


@pytest.mark.parametrize("state, why", [
    ({"capture_state": "capturing"}, "a capture is running"),
    ({"capture_state": "armed"}, "a capture is running"),
    ({"_accelerometer_reserved": True, "_owner": "RS-485 monitor"},
     "RS-485 monitor is using the hardware"),
    ({"disconnecting": True}, "the board is being disconnected"),
])
def test_a_busy_board_is_left_alone(manager, state, why):
    vars(manager).update(state)
    answer = build_health(manager)
    assert manager.device._dev.pkt.calls == []
    assert why in answer["note"]


@pytest.mark.parametrize("status", [{}, OSError("FT_IO_ERROR")])
def test_unplugged_board_is_bad_and_shows_no_stale_values(manager, status):
    build_health(manager)
    pkt = manager.device._dev.pkt
    pkt.status, pkt.calls = status, []
    answer = build_health(manager)
    got = items(answer)
    assert got["board_reply"]["status"] == "bad"
    assert got["producer_index"]["value"] is None
    assert answer["overall"]["status"] == "bad"
    assert pkt.calls == ["status"]             # no register reads after that


def test_unplugged_between_the_status_and_the_counters(manager):
    pkt = manager.device._dev.pkt
    pkt.registers[proto.REG_PUMP_OVERFLOW_COUNT] = OSError("gone")
    got = items(build_health(manager))
    assert got["board_reply"]["value"] == "yes"
    assert got["producer_index"]["value"] == 9_000_000
    assert got["overflow_count"]["value"] is None


def test_failed_register_reads_are_not_zero(manager):
    pkt = manager.device._dev.pkt
    pkt.registers = {proto.REG_PUMP_OVERFLOW_COUNT: -1,
                     proto.REG_DROPPED_SAMPLES: -1}
    pkt.status.pop("capture_status")
    got = items(build_health(manager))
    assert got["overflow_count"]["value"] is None
    assert got["dropped_register"]["value"] is None
    assert got["capture_state"]["value"] is None


def test_older_image_and_driver_say_not_available(manager):
    class OldDev:
        image_generation = 0
        pkt = type("P", (), {"get_status": lambda self: {
            "capture_status": proto.ST_CAPTURE_IDLE, "fifo_level": 0}})()

    manager.device._dev = OldDev()
    answer = build_health(manager)
    got = items(answer)
    for key in ("producer_index", "gen_busy", "overflow_count", "link_errors",
                "dropped_register", "read_starved", "fifo_errors",
                "i2c_recoveries", "gen_capture_error", "readback_codec",
                "sample_clock", "fifo_overrun"):
        assert got[key]["value"] is None, key
        assert got[key]["status"] == "info", key
    assert got["gen_fifo"]["value"] == 0       # a real zero stays zero
    assert answer["overall"]["status"] == "ok"


def test_cache_is_dropped_when_the_board_is_reopened(manager):
    build_health(manager)
    manager.device._dev = FakeDev()
    assert manager.device.read_health(may_read=False)["source"] == "none"


def test_adapter_without_a_device(manager):
    adapter = ExistingHostAdapter()
    assert adapter.read_health() == {}
    assert adapter._refresh_health() is False


def test_device_that_fails_the_health_read_is_bad(manager, monkeypatch):
    def boom(may_read=True):
        raise OSError("unplugged mid-read")

    monkeypatch.setattr(manager.device, "read_health", boom)
    assert items(build_health(manager))["board_reply"]["status"] == "bad"


def test_disconnected(manager):
    manager.device = None
    manager.device_kind = None
    answer = build_health(manager)
    assert answer["connected"] is False
    assert answer["overall"] == {"status": "info", "text": "Not connected"}
    assert [g["id"] for g in answer["groups"]] == ["link", "capture"]
    assert answer["note"].startswith("Connect a board")


def test_connected_adapter_that_reports_nothing(manager, monkeypatch):
    monkeypatch.setattr(manager.device, "read_health", lambda may_read: {})
    assert build_health(manager)["source"] == "none"


def test_base_device_reports_nothing():
    assert HardwareDevice.read_health(object()) == {}


def test_endpoint_with_the_mock_and_over_mcp(manager):
    headers = {"Authorization": "Bearer test-token", "X-Client-Id": "health"}
    manager.device = None
    manager.control.holder = None
    # no lifespan: the app's MCP session manager starts only once a process
    client = TestClient(app, base_url="http://localhost:8000", headers=headers)
    assert client.get("/api/device/health").json()["connected"] is False
    assert client.post("/api/connect", json={"device_id": "mock"}).status_code == 200
    answer = client.get("/api/device/health").json()
    assert answer["overall"] == {"status": "ok", "text": "No problems found"}
    assert items(answer)["connection"]["value"] == "mock device"
    assert items(answer)["producer_index"]["value"] is None
    via_mcp = gateway.request("GET", "/api/device/health", None, None, "mcp")
    assert "overall" in str(via_mcp)
    caps = client.get("/api/device/capabilities").json()
    assert caps["capture_channel_pins"] == list(range(16))
    assert caps["pin_map_fixed"] is True
    client.post("/api/disconnect")


@pytest.mark.parametrize("clock, pins, fixed", [
    (200_400_000, list(range(16)), True),
    (100_000_000, list(range(15)) + [24], False),
])
def test_capture_channel_pins_follow_the_image(clock, pins, fixed):
    adapter = ExistingHostAdapter()
    dev = FakeDev()
    dev.sample_clk = clock
    adapter._dev = dev
    caps = adapter.get_capabilities()
    assert caps.capture_channel_pins == pins
    assert caps.pin_map_fixed is fixed


def test_session_channel_15_is_named_for_the_pin_it_samples():
    last = default_digital_channels()[15]
    assert (last.name, last.pin_index, last.fpga_pin) == ("CH15 PIO_01", 15, "PIN_M3")
