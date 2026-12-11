"""What an MCP agent does is announced to the app, with the RS-485 waveform."""
import numpy as np
import pytest

from app.mcp import activity
from app.mcp.activity import watched
from app.mil.rs485_trace import RoTrace
from app.mil.uart_format import UartFormat

from .test_rs485_edges import HEADERS, api  # noqa: F401  (fixture)


@pytest.fixture()
def events(monkeypatch):
    seen = []
    monkeypatch.setattr(activity.manager, "publish_threadsafe",
                        lambda topic, kind, data: seen.append((kind, data)))
    return seen


def test_quiet_tools_are_not_announced(events):
    assert watched("analyser_status", lambda: 7, (), {}) == 7
    assert events == []


def test_an_action_is_announced_before_and_after(events):
    result = watched("rs485_scope", lambda: {"capture_id": "cap1"}, (), {})
    assert result == {"capture_id": "cap1"}
    running, done = (data for _, data in events)
    assert running["state"] == "running" and running["app"] == "rs485"
    assert running["page"] == "mil" and running["id"] == done["id"]
    assert done["state"] == "done" and done["capture_id"] == "cap1"


def test_the_session_a_tool_made_is_named(events):
    watched("wait_for_capture", lambda **_: {"session_id": "s1"}, (), {})
    assert events[-1][1]["session_id"] == "s1"
    watched("add_decoder", lambda **_: {}, (), {"session_id": "s2"})
    assert events[-1][1]["session_id"] == "s2"
    watched("add_decoder", lambda **_: {}, (), {})
    assert "session_id" not in events[-1][1]
    watched("rs485_close", lambda: "closed", (), {})
    assert events[-1][1]["state"] == "done"


def test_a_failure_is_announced_and_still_raised(events):
    def broken():
        raise ValueError("no device")

    with pytest.raises(ValueError):
        watched("capture", broken, (), {})
    assert events[-1][1] == {**events[-1][1], "state": "error",
                             "error": "no device"}


def test_the_endpoints_give_the_last_scope_and_the_trace(api):  # noqa: F811
    from app.api import mil

    mil._last_result = None
    assert api.get("/api/mil/rs485/last").status_code == 404
    api.post("/api/mil/rs485/run", json={"action": "send", "data_hex": "01",
                                        "save": False})
    assert api.get("/api/mil/rs485/last").json()["capture_id"]
    assert "edges" in api.get("/api/mil/rs485/trace").json()


# -- the RO waveform -----------------------------------------------------------
def _uart(trace, words, fmt=None):
    trace.simulate(words, fmt or UartFormat(), sent=True)


def test_an_empty_trace_has_nothing_to_draw():
    trace = RoTrace()
    assert trace.snapshot()["edges"] == []
    trace.feed(np.ones(0), 1000.0)
    trace.feed(np.ones(50), 1000.0)             # no change: still nothing
    assert trace.snapshot()["edges"] == []


def test_a_simulated_frame_shows_its_bytes():
    trace = RoTrace()
    trace.start("monitor", UartFormat(), 2_000_000.0)
    _uart(trace, [0x41, 0x42])
    shot = trace.snapshot()
    assert shot["source"] == "monitor" and shot["baud"] == 9600
    assert [b["byte"] for b in shot["bytes"]] == [0x41, 0x42]
    assert all(b["sent"] and not b["error"] for b in shot["bytes"])
    assert shot["level"] == 1 and shot["edges"][0][1] == 0
    assert 0 < shot["bytes"][0]["start_ms"] < shot["bytes"][1]["start_ms"]
    assert shot["length_ms"] > shot["bytes"][1]["end_ms"]


def test_only_the_latest_burst_is_shown_and_inverted_lines_idle_low():
    trace = RoTrace()
    trace.start("bridge", UartFormat(), 2_000_000.0)
    _uart(trace, [0x11])
    _uart(trace, [0x22], UartFormat(invert=True, word_gap_bits=1, lead_bits=3))
    shot = trace.snapshot()
    assert [b["byte"] for b in shot["bytes"]] == [0x22]
    inverted = RoTrace()
    inverted.start("bridge", UartFormat(invert=True), 1000.0)
    assert inverted._level == 0


def test_a_long_burst_is_cut_to_the_window_and_real_marks_are_kept():
    trace = RoTrace()
    trace.start("bridge", UartFormat(), 10_000.0)
    toggles = np.tile([0, 1], 1500).astype(np.int8)       # 300 ms of edges
    trace.feed(toggles, 10_000.0)
    trace.mark(2990, 0x55, False, 20.0)
    shot = trace.snapshot()
    assert shot["length_ms"] < 400 and len(shot["edges"]) < 3000
    assert shot["bytes"] == [{**shot["bytes"][0], "byte": 0x55,
                              "error": True, "sent": False}]
