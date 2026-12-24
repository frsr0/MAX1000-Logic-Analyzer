"""SWD requests: request bytes, strict validation, limits and matched answers.

Everything runs on the mock device or fakes; no real target has been tested.
"""
from __future__ import annotations

from unittest.mock import Mock

import pytest

from app.generator import swd
from app.generator.bitbang import expand_symbols
from app.generator.controller import validate_generator_payload
from app.hardware.device_models import GeneratorConfig

HDR = {"X-Client-Id": "swd-test"}
DPIDR = {"ap": False, "read": True, "addr": 0, "data": 0}
POWER_UP = [DPIDR,
            {"ap": False, "read": False, "addr": 4, "data": 0x50000000},
            {"ap": False, "read": True, "addr": 4, "data": 0}]

# Request bytes as they are usually quoted, start bit in bit 0:
# start, APnDP, RnW, A2, A3, parity (of the four before it), stop, park.
REQUEST_BYTES = {
    (False, True): [0xA5, 0x8D, 0x95, 0xBD],
    (False, False): [0x81, 0xA9, 0xB1, 0x99],
    (True, True): [0x87, 0xAF, 0xB7, 0x9F],
    (True, False): [0xA3, 0x8B, 0x93, 0xBB],
}


def config(requests, **extra) -> GeneratorConfig:
    return GeneratorConfig(protocol="swd", baud=100_000, tx_pin=1, scl_pin=0,
                           extra={"requests": requests, **extra})


def test_request_bytes_match_the_published_values():
    from driver import bit_bang

    for (ap, read), expected in REQUEST_BYTES.items():
        got = [bit_bang.swd_request_byte(int(ap), int(read), addr)
               for addr in swd.ADDRESSES]
        assert got == expected
    # DPIDR read by hand: 1,0,1,0,0 then parity 0^1^0^0 = 1, stop 0, park 1
    assert 0b10100101 == 0xA5


@pytest.mark.parametrize("request_, message", [
    ({"addr": 5}, "addr must be"),
    ({"addr": 16}, "addr must be"),
    ({"addr": -4}, "addr must be"),
    ({"addr": 4.0}, "addr must be"),
    ({"addr": "4"}, "addr must be"),
    ({"addr": True}, "addr must be"),
    ({"data": -1}, "data must be"),
    ({"data": 0x1_0000_0000}, "data must be"),
    ({"data": "0x50000000"}, "data must be"),
    ({"data": 1.5}, "data must be"),
    ({"data": None}, "data must be"),
    ({"data": False}, "data must be"),
    ({"ap": "false"}, "ap must be true or false"),
    ({"read": "false"}, "read must be true or false"),
    ({"read": 2}, "read must be true or false"),
    ({"ack": 8}, "ack must be"),
    ({"ack": "1"}, "ack must be"),
])
def test_each_bad_value_is_refused_by_name(request_, message):
    with pytest.raises(ValueError, match=message):
        swd.parse_requests([request_])


def test_list_level_errors_and_defaults():
    with pytest.raises(ValueError, match="not valid JSON"):
        swd.parse_requests("[")
    with pytest.raises(ValueError, match="must be a list"):
        swd.parse_requests(5)
    with pytest.raises(ValueError, match="must be objects"):
        swd.parse_requests([1])
    with pytest.raises(ValueError, match="at least one request"):
        validate_generator_payload(config([]))
    with pytest.raises(ValueError, match="jtag_to_swd must be"):
        validate_generator_payload(config([DPIDR], jtag_to_swd="false"))
    [request] = swd.parse_requests('[{"ap": 1, "read": 0}]')
    assert (request.ap, request.read, request.addr, request.data) == (True, False, 0, 0)
    [default] = swd.parse_requests([{}])
    assert (default.ap, default.read, default.register) == (False, True, "DPIDR")


@pytest.mark.parametrize("connect, limit", [(True, 7), (False, 8)])
def test_the_limit_is_the_drivers_and_one_more_is_refused(connect, limit):
    from driver import bit_bang

    assert swd.max_requests(connect) == limit
    at_limit = [DPIDR] * limit
    validate_generator_payload(config(at_limit, jtag_to_swd=connect))
    bit_bang.swd_sequence_symbols(
        swd.driver_ops(swd.parse_requests(at_limit)), connect=connect)
    with pytest.raises(ValueError, match=f"holds {limit} .*Nothing was sent"):
        validate_generator_payload(
            config(at_limit + [DPIDR], jtag_to_swd=connect))


# The same table as the maxRequests test in SwdRequestForm.test.tsx.
@pytest.mark.parametrize("extra, limit", [
    ({}, 7),
    ({"jtag_to_swd": False}, 8),
    ({"idcode_discovery": True}, 6),  # discovery takes one place
    ({"idle_cycles": 0}, 8),
    ({"jtag_to_swd": False, "idle_cycles": 0}, 9),
    ({"idle_cycles": 100}, 2),
    ({"repeat": 2}, 2),
    ({"line_reset_cycles": 8}, 7),
    ({"line_reset_cycles": 100}, 5),
    ({"turnaround_cycles": 4}, 6),
    ({"jtag_to_swd": False, "idle_cycles": 0, "turnaround_cycles": 2,
      "line_reset_cycles": 50}, 9),
])
def test_bit_banger_swd_limit(extra, limit):
    base = {"encoding": "swd", **extra}
    cfg = GeneratorConfig(protocol="bitbang", baud=100_000,
                          extra={**base, "requests": [DPIDR] * limit})
    validate_generator_payload(cfg)
    over = cfg.model_copy(update={"extra": {**base, "requests": [DPIDR] * (limit + 1)}})
    with pytest.raises(ValueError, match="exceeds 1024 symbols: remove requests"):
        validate_generator_payload(over)


def test_bit_banger_swd_uses_the_same_checks():
    with pytest.raises(ValueError, match="at least one request"):
        expand_symbols({"encoding": "swd"}, 1000)
    assert expand_symbols({"encoding": "swd", "idcode_discovery": True}, 1000)
    with pytest.raises(ValueError, match="addr must be"):
        expand_symbols({"encoding": "swd", "requests": [{"addr": 3}]}, 1000)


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


def take_control():
    from app.state import capture_manager

    capture_manager.control.acquire(HDR["X-Client-Id"], "test", force=True)


def send(client, requests, capture=True, samples=20_000, **extra):
    take_control()  # an MCP test may have left it with the agent
    return client.post("/api/generator/send", json={
        "config": config(requests, **extra).model_dump(), "capture": capture,
        "capture_rate": 2_000_000, "capture_samples": samples}, headers=HDR)


def rows(response):
    assert response.status_code == 200, response.text
    return response.json()["swd"]["rows"]


def test_bad_requests_are_a_400_with_the_reason(client):
    for requests, message in (([{"data": -1}], "data must be"),
                              (5, "must be a list"),
                              ([DPIDR] * 8, "do not fit"),
                              ([], "at least one")):
        for capture in (True, False):
            response = send(client, requests, capture=capture)
            assert response.status_code == 400, response.text
            assert message in response.json()["detail"]


@pytest.mark.parametrize("connect", [True, False])
def test_mock_answers_every_register_and_the_rows_say_so(client, connect):
    everything = [{"ap": ap, "read": read, "addr": addr, "data": 0x12345678}
                  for (ap, read) in REQUEST_BYTES for addr in swd.ADDRESSES]
    for start in range(0, len(everything), 4):
        chunk = everything[start:start + 4]
        response = send(client, chunk, jtag_to_swd=connect)
        report = response.json()["swd"]
        assert report["simulated"] is True and report["decoded"] == 4
        for asked, row in zip(chunk, rows(response)):
            assert row["status"] == "ok" and row["complete"]
            assert row["value"] == (0x12345678 if asked["read"] else None)
            assert row["parity_ok"] is (True if asked["read"] else None)
            assert row["data"] == (None if asked["read"] else 0x12345678)


def test_mock_target_identifies_itself_and_acknowledges_power_up(client):
    dpidr, write, status = rows(send(client, POWER_UP))
    assert dpidr["value"] == swd.MOCK_DPIDR
    assert dpidr["request_byte"] == 0xA5 and dpidr["register"] == "DPIDR"
    assert dpidr["dpidr"] == {"designer": 0x23B, "designer_name": "Arm",
                              "part": 0xBA, "version": 1, "revision": 2}
    assert write["data"] == 0x50000000 and write["value"] is None
    assert status["value"] == 0xF0000000


@pytest.mark.parametrize("ack, status", [
    (2, "wait"), (4, "fault"), (7, "no_answer"), (3, "bad_ack")])
def test_an_answer_that_is_not_ok_never_carries_a_value(client, ack, status):
    [row] = rows(send(client, [{**DPIDR, "ack": ack}]))
    assert row["status"] == status and row["value"] is None
    assert row["parity_ok"] is None and row["dpidr"] is None


def test_a_capture_too_short_says_which_requests_are_missing(client):
    """The routes lengthen a short capture; this goes underneath that, as a
    capture cut short on the way would."""
    from app.capture.session import CaptureSettings
    from app.generator import controller
    from app.state import capture_manager

    # 10 samples a symbol: the preamble ends at 3240, each packet takes 1080
    result = controller._loopback_attempt(
        capture_manager, capture_manager.require_device(), config([DPIDR] * 4),
        CaptureSettings(sample_rate=2_000_000, num_samples=6000), b"")
    got = result.swd["rows"]
    assert [row["status"] for row in got] == ["ok", "ok", "ok", "not_decoded"]
    assert got[2]["complete"] is False and got[2]["value"] is None


def test_the_routes_lengthen_a_capture_that_could_not_hold_the_burst(client):
    response = send(client, [DPIDR] * 3, samples=450)
    assert [row["value"] for row in rows(response)] == [swd.MOCK_DPIDR] * 3


@pytest.mark.parametrize("connect, count, symbols", [
    (True, 1, 264 + 108), (True, 7, 264 + 7 * 108),
    (False, 1, 120 + 108), (False, 8, 120 + 8 * 108),
])
def test_sample_count_holds_the_whole_burst(connect, count, symbols):
    extra = {"requests": [DPIDR] * count, "jtag_to_swd": connect}
    assert swd.burst_symbols(extra) == symbols
    # 100 kHz SWCLK is 200000 symbols a second: 10 samples each at 2 MS/s
    need = int(symbols * 10 * 1.2) + 2000
    cfg = config([DPIDR] * count, jtag_to_swd=connect)
    assert swd.required_capture_samples(extra, 100_000, 2_000_000) == need
    from app.generator.controller import normalized_loopback_samples
    assert normalized_loopback_samples(cfg, 2_000_000, 64) == need
    assert normalized_loopback_samples(cfg, 2_000_000, 100_000) == 100_000


def test_capture_rate_and_length_limits():
    extra = {"requests": [DPIDR]}
    swd.required_capture_samples(extra, 200_000, 2_000_000)  # exactly 10 per period
    with pytest.raises(ValueError, match="fewer than 10 samples per SWCLK period"):
        swd.required_capture_samples(extra, 200_001, 2_000_000)
    with pytest.raises(ValueError, match="lower the capture rate or raise SWCLK"):
        swd.required_capture_samples(extra, swd.MIN_CLOCK_HZ, 200_000_000)


def test_clock_floor_default_and_pins():
    swd.check_clock(swd.MIN_CLOCK_HZ)
    with pytest.raises(ValueError, match="below 763 Hz"):
        validate_generator_payload(config([DPIDR]).model_copy(update={"baud": 762}))
    assert GeneratorConfig(protocol="swd").baud == 100_000
    assert GeneratorConfig(protocol="swd", baud=250_000).baud == 250_000
    assert GeneratorConfig(protocol="uart").baud == 115200
    # the floor is what a 16-bit divider reaches from a 100 MHz system clock
    assert round(100e6 / (2 * swd.MIN_CLOCK_HZ) - 1.25) <= 0xFFFF
    assert round(100e6 / (2 * (swd.MIN_CLOCK_HZ - 1)) - 1.25) > 0xFFFF
    for pins in ({"tx_pin": 0}, {"tx_pin": 23}):
        with pytest.raises(ValueError, match="two different header pins"):
            validate_generator_payload(config([DPIDR]).model_copy(update=pins))


def test_refusals_reach_rest_mcp_and_both_sweeps(client):
    from mcp.server.mcpserver.exceptions import ToolError
    from app.mcp import server

    fast = config([DPIDR]).model_copy(update={"baud": 1_000_000}).model_dump()
    body = {"config": fast, "capture": True, "capture_rate": 2_000_000,
            "capture_samples": 8_000}
    response = client.post("/api/generator/send", json=body, headers=HDR)
    assert response.status_code == 400
    assert "samples per SWCLK period" in response.json()["detail"]
    with pytest.raises(ToolError, match="samples per SWCLK period"):
        server.send_generator(fast, capture=True, force_control=True)
    take_control()  # back from the MCP agent
    base = config([DPIDR]).model_dump()
    swept = client.post("/api/generator/sweep-capture", json={
        "base": base, "axes": {"baud": [100_000, 1_000_000, 100]},
        "capture_rate": 2_000_000, "capture_samples": 8_000}, headers=HDR).json()
    assert [row["status"] for row in swept["rows"]] == ["passed", "error", "error"]
    assert "samples per SWCLK" in swept["rows"][1]["error"]
    assert "below 763 Hz" in swept["rows"][2]["error"]
    preview = client.post("/api/generator/sweep-preview", json={
        "base": base, "axes": {"baud": [100_000, 100]}}, headers=HDR).json()
    assert [row["status"] for row in preview["rows"]] == ["ok", "error"]


def test_the_answer_is_read_from_the_pin_not_from_what_the_host_drove(client):
    import numpy as np

    from app.capture.session import CaptureSettings
    from app.decoders.base import DecodeContext
    from app.decoders.swd import SwdDecoder
    from app.capture.sample_format import WaveformData
    from app.state import capture_manager

    device = capture_manager.require_device()
    # pins above 15 have no lane of their own
    cfg = config([DPIDR]).model_copy(update={"tx_pin": 18, "scl_pin": 0})
    assert swd.capture_lanes(18, 0) == (1, 0, 2)
    result = device.capture_with_generator(
        CaptureSettings(sample_rate=2_000_000, num_samples=10_000), cfg)
    wave = WaveformData(sample_rate=2_000_000, digital=result.digital)
    decoder = SwdDecoder()

    def acks(lane):
        ctx = DecodeContext(wave, {"swclk": "d0", "swdio": lane})
        return [(e["fields"]["ack"], e["fields"]["data"])
                for e in decoder.decode(ctx, decoder.defaults()).events
                if e["type"] == "swd_xfer"]

    assert acks("d1") == [(1, swd.MOCK_DPIDR)]
    assert acks("d2") == [(7, 0xFFFFFFFF)]  # the host alone never answers
    assert not np.array_equal(result.digital >> 1 & 1, result.digital >> 2 & 1)


def test_decoder_reads_a_bit_from_before_the_rising_edge():
    """A target changes SWDIO on the rising edge itself."""
    from app.decoders.swd import _sample_bits
    from driver.decoders import _swd_sample_bits

    clock = [0, 0, 1, 1, 0, 0, 1, 1]
    data = [1, 1, 0, 0, 0, 0, 1, 1]  # changes with each rising edge
    for sample in (_sample_bits, _swd_sample_bits):
        assert sample(clock, data) == ([1, 0], [2, 6])


def test_a_line_held_low_is_said_plainly(client):
    import numpy as np

    from app.state import capture_manager

    device = capture_manager.require_device()
    real = device.capture_with_generator

    def held_low(settings, cfg):
        result = real(settings, cfg)
        result.digital = result.digital & np.uint16(0xFFFF ^ (1 << cfg.tx_pin))
        return result

    device.capture_with_generator = held_low
    try:
        body = send(client, [DPIDR, DPIDR]).json()
    finally:
        del device.capture_with_generator
    assert body["passed"] is False
    assert body["detail"] == f"FAIL - {swd.STUCK_LOW}"
    assert body["swd"]["stuck_low"] is True and body["swd"]["decoded"] == 0
    assert [row["status"] for row in body["swd"]["rows"]] == ["stuck_low"] * 2
    assert all(row["value"] is None for row in body["swd"]["rows"])


def test_an_ack_of_zero_is_a_line_held_low(client):
    body = send(client, [{**DPIDR, "ack": 0}]).json()
    assert body["passed"] is False and swd.STUCK_LOW in body["detail"]
    [row] = body["swd"]["rows"]
    assert row["status"] == "stuck_low" and row["ack"] == 0 and row["value"] is None
    assert body["swd"]["stuck_low"] is False


def xfer(ap=False, read=True, addr=0, ack=1, data=1, parity_ok=True):
    return {"type": "swd_xfer", "fields": {
        "apndp": int(ap), "rnw": int(read), "addr": addr, "ack": ack,
        "data": data, "parity_ok": parity_ok}}


def test_bad_parity_is_reported_with_the_value_and_not_decoded_as_an_id():
    report = swd.build_report(swd.parse_requests([DPIDR]),
                              [xfer(data=swd.MOCK_DPIDR, parity_ok=False)], False)
    [row] = report["rows"]
    assert row["value"] == swd.MOCK_DPIDR and row["parity_ok"] is False
    assert row["dpidr"] is None and report["simulated"] is False


def test_matching_stops_at_the_first_transfer_that_is_not_the_one_asked_for():
    requests = swd.parse_requests([DPIDR, {"addr": 4}, DPIDR])
    events = [{"type": "swd_linereset", "fields": {}}, xfer(),
              xfer(addr=8), xfer()]
    report = swd.build_report(requests, events, False)
    assert [row["status"] for row in report["rows"]] == ["ok", "not_decoded", "not_decoded"]
    assert report["decoded"] == 3
    assert swd.decode_dpidr(2) is None
    assert swd.decode_dpidr(1)["designer_name"] is None


def test_a_write_goes_out_again_when_the_capture_does_not_pass(client):
    """Why the page asks before a write: a failed capture is retried."""
    from app.state import capture_manager

    device = capture_manager.require_device()
    spy = Mock(wraps=device.capture_with_generator)
    device.capture_with_generator = spy
    try:
        response = send(client, [{**POWER_UP[1], "ack": 2}],
                        expect_target_response=True)
        assert response.json()["passed"] is False
        assert spy.call_count == 2
        spy.reset_mock()
        assert send(client, [POWER_UP[1]]).json()["passed"] is True
        assert spy.call_count == 1
    finally:
        del device.capture_with_generator


def test_mcp_send_generator_has_the_same_checks_and_answers(client):
    from mcp.server.mcpserver.exceptions import ToolError
    from app.mcp import server

    payload = config([DPIDR]).model_dump()
    result = server.send_generator(payload, capture=True, capture_samples=4_000,
                                   force_control=True)
    assert result["swd"]["rows"][0]["value"] == swd.MOCK_DPIDR
    for capture in (True, False):
        with pytest.raises(ToolError, match="addr must be"):
            server.send_generator(config([{"addr": 2}]).model_dump(), capture=capture,
                                  force_control=True)
    with pytest.raises(ToolError, match="do not fit"):
        server.send_generator(config([DPIDR] * 8).model_dump(), force_control=True)
    bitbang = GeneratorConfig(protocol="bitbang",
                              extra={"encoding": "swd", "requests": [{"data": -1}]})
    with pytest.raises(ToolError, match="data must be"):
        server.send_generator(bitbang.model_dump(), force_control=True)


def hardware(cfg, unlimited, capture=None):
    """Run the hardware adapter's swd branch over a fake driver."""
    from app.capture.session import CaptureSettings
    from app.hardware.existing_host_adapter import ExistingHostAdapter
    from app.tests.test_existing_host_adapter import FakeHostDevice

    adapter = ExistingHostAdapter()
    device = FakeHostDevice()
    device.gen_capture_unlimited = unlimited
    device.capture_with_gen = capture or Mock(return_value=b"\x01\x00" * 4)
    adapter._dev = device
    adapter.capture_with_generator(
        CaptureSettings(sample_rate=2_000_000, num_samples=4), cfg)
    return device.capture_with_gen


def test_hardware_route_passes_the_clock_and_says_why_it_refuses():
    from app.hardware.base import HardwareError

    cfg = config([DPIDR] * 7)
    called = hardware(cfg, unlimited=False).call_args.kwargs
    assert called["swd_clk_hz"] == 100_000 and len(called["swd_ops"]) == 7
    # 1020 symbols at 2 kHz SWCLK last 255 ms
    slow = cfg.model_copy(update={"baud": 2_000})
    with pytest.raises(HardwareError, match="255 ms .* at most 50 ms"):
        hardware(slow, unlimited=False)
    assert hardware(slow, unlimited=True).call_args.kwargs["swd_clk_hz"] == 2_000
    with pytest.raises(HardwareError, match="below 763 Hz"):
        hardware(cfg.model_copy(update={"baud": 100}), unlimited=True)
    refusal = Mock(side_effect=ValueError("too slow for this image"))
    with pytest.raises(HardwareError, match="too slow for this image"):
        hardware(cfg, unlimited=True, capture=refusal)
