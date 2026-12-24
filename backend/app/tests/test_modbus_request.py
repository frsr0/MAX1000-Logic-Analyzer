"""Modbus RTU requests, replies, their send limits and the routes to them."""
import asyncio
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api import mil as mil_api
from app.capture.session_store import SessionStore
from app.hardware.base import HardwareError
from app.hardware.device_models import GeneratorConfig
from app.hardware.existing_host_adapter import ExistingHostAdapter
from app.main import app
from app.mcp import server
from app.mil import modbus_request as modbus
from app.mil.modbus_request import (ModbusRequest, build, build_frame,
                                    checked_frame, frame_limit, parse_reply,
                                    simulated_reply)
from app.mil.rs485_bridge import Rs485Bridge
from app.mil.uart_format import UartFormat
from app.state import capture_manager

from .test_existing_host_adapter import FakeHostDevice
from .test_rs485_module import Manager, _mock

HEADERS = {"X-Client-Id": "modbus-test"}


def request(function=3, unit=1, address=0, **fields):
    if function in (1, 2, 3, 4):
        fields.setdefault("quantity", 1)
    return ModbusRequest(unit=unit, function=function, address=address, **fields)


def framed(text):
    """A frame written out in full, CRC included."""
    return bytes.fromhex(text)


# Frames as published in the Modbus examples (simplymodbus.ca and the
# specification), CRCs included.
VECTORS = [
    (request(3, quantity=10), "01 03 00 00 00 0A C5 CD"),
    (request(1, unit=17, address=19, quantity=37), "11 01 00 13 00 25 0E 84"),
    (request(2, unit=17, address=196, quantity=22), "11 02 00 C4 00 16 BA A9"),
    (request(3, unit=17, address=107, quantity=3), "11 03 00 6B 00 03 76 87"),
    (request(4, unit=17, address=8, quantity=1), "11 04 00 08 00 01 B2 98"),
    (request(5, unit=17, address=172, value=1), "11 05 00 AC FF 00 4E 8B"),
    (request(6, unit=17, address=1, value=3), "11 06 00 01 00 03 9A 9B"),
    (request(15, unit=17, address=19,
             values=[1, 0, 1, 1, 0, 0, 1, 1, 1, 0]),
     "11 0F 00 13 00 0A 02 CD 01 BF 0B"),
    (request(16, unit=17, address=1, values=[10, 258]),
     "11 10 00 01 00 02 04 00 0A 01 02 C6 F0"),
]


@pytest.mark.parametrize("wanted,text", VECTORS)
def test_published_request_frames(wanted, text):
    assert build_frame(wanted) == framed(text)


def test_coil_off_sends_zero():
    assert build_frame(request(5, value=0))[4:6] == b"\x00\x00"


@pytest.mark.parametrize("function,text,values", [
    (1, "11 01 05 CD 6B B2 0E 1B 45 E6",
     [(0xCD6BB20E1B >> (8 * (4 - i // 8)) >> (i % 8)) & 1 for i in range(37)]),
    (2, "11 02 03 AC DB 35 20 18",
     [(0xACDB35 >> (8 * (2 - i // 8)) >> (i % 8)) & 1 for i in range(22)]),
    (3, "11 03 06 AE 41 56 52 43 40 49 AD", [0xAE41, 0x5652, 0x4340]),
    (4, "11 04 02 00 0A F8 F4", [10]),
])
def test_published_read_replies(function, text, values):
    address = {1: 19, 2: 196, 3: 107, 4: 8}[function]
    wanted = request(function, unit=17, address=address, quantity=len(values))
    reply = parse_reply(wanted, framed(text))
    assert (reply["status"], reply["ok"]) == ("ok", True)
    assert [row["value"] for row in reply["values"]] == values
    assert reply["values"][0]["address"] == address


@pytest.mark.parametrize("index,text", [
    (5, "11 05 00 AC FF 00 4E 8B"), (6, "11 06 00 01 00 03 9A 9B"),
    (7, "11 0F 00 13 00 0A 26 99"), (8, "11 10 00 01 00 02 12 98"),
])
def test_published_write_replies(index, text):
    wanted = VECTORS[index][0]
    reply = parse_reply(wanted, framed(text))
    assert (reply["status"], reply["ok"]) == ("ok", True)
    assert "confirmed writing" in reply["message"]
    assert reply["values"][0]["address"] == wanted.address


def test_published_exception_reply_and_an_unknown_code():
    wanted = request(1, unit=10, address=0x04A1)
    reply = parse_reply(wanted, framed("0A 81 02 B0 53"))
    assert reply["status"] == "exception" and not reply["ok"]
    assert reply["exception"] == "Illegal data address"
    assert reply["exception_code"] == 2 and reply["values"] is None
    odd = parse_reply(wanted, modbus._with_crc(bytes([10, 0x81, 0x55])))
    assert odd["exception"] == "Unknown exception"


GOOD = framed("11 03 06 AE 41 56 52 43 40 49 AD")
ASKED = request(3, unit=17, address=107, quantity=3)


def _crc(body):
    return modbus._with_crc(bytes(body))


@pytest.mark.parametrize("data,status,words", [
    (b"", "no_reply", "No reply"),
    (GOOD[:1], "too_short", "1 bytes"),
    (GOOD[:4], "too_short", "4 bytes"),
    (GOOD[:-1], "too_short", "10 of 11"),
    (GOOD[:-1] + b"\x00", "bad_crc", "CRC is wrong"),
    (_crc([12, 3, 6, 0, 1, 0, 2, 0, 3]), "wrong_unit", "unit 12, not unit 17"),
    (_crc([17, 4, 6, 0, 1, 0, 2, 0, 3]), "wrong_function", "04, not 03"),
    (_crc([17, 0x2B, 1, 2, 3]), "wrong_function", "2B, not 03"),
    (_crc([17, 0x84, 2]), "wrong_function", "84, not 03"),
    (_crc([17, 3, 4, 0, 1, 0, 2]), "wrong_byte_count", "4 data bytes"),
])
def test_replies_that_are_not_values(data, status, words):
    reply = parse_reply(ASKED, data)
    assert reply["status"] == status and words in reply["message"]
    assert not reply["ok"] and reply["values"] is None


@pytest.mark.parametrize("function,fields,body", [
    (5, {"value": 1}, [1, 5, 0, 0, 0, 0]),
    (6, {"value": 7}, [1, 6, 0, 0, 0, 8]),
    (15, {"values": [1, 1]}, [1, 15, 0, 0, 0, 3]),
    (16, {"values": [1]}, [1, 16, 0, 1, 0, 1]),
])
def test_a_write_reply_that_does_not_echo_is_not_a_success(function, fields, body):
    reply = parse_reply(request(function, **fields), _crc(body))
    assert reply["status"] == "bad_echo" and reply["values"] is None


def test_trailing_bytes_are_reported_and_line_noise_is_not():
    reply = parse_reply(ASKED, GOOD + b"\x99\x98")
    assert reply["status"] == "trailing_bytes" and not reply["ok"]
    assert reply["extra_hex"] == "99 98" and len(reply["values"]) == 3
    # A damaged byte either side is the bus turning round.
    noisy = parse_reply(ASKED, b"\x00" + GOOD + b"\x00",
                        [True] + [False] * len(GOOD) + [True])
    assert noisy["ok"]


def test_damaged_bytes_are_never_values():
    errors = [False] * len(GOOD)
    errors[4] = True
    assert parse_reply(ASKED, GOOD, errors)["status"] == "framing_error"
    assert parse_reply(ASKED, b"\x00\x00", [True, True])["status"] == "framing_error"
    assert parse_reply(ASKED, b"\x00", [True])["status"] == "no_reply"


def test_broadcast_expects_silence():
    wanted = request(6, unit=0, value=1)
    assert wanted.broadcast and simulated_reply(wanted) == b""
    silent = parse_reply(wanted, b"")
    assert silent["status"] == "broadcast" and silent["ok"]
    assert parse_reply(wanted, build_frame(wanted))["status"] == "unexpected_reply"


@pytest.mark.parametrize("function,limit,field", [
    (1, 2000, "quantity"), (2, 2000, "quantity"), (3, 125, "quantity"),
    (4, 125, "quantity"), (15, 1968, "values"), (16, 123, "values"),
])
def test_quantity_limits_at_and_past_the_edge(function, limit, field):
    def fields(count):
        return {field: count if field == "quantity" else [0] * count}

    assert request(function, **fields(1)).count == 1
    assert request(function, **fields(limit)).count == limit
    for count in (0, limit + 1):
        with pytest.raises(ValidationError, match=f"1 to {limit}"):
            request(function, **fields(count))
    assert request(function, address=65536 - limit, **fields(limit))
    with pytest.raises(ValidationError, match="past address 65535"):
        request(function, address=65537 - limit, **fields(limit))


@pytest.mark.parametrize("fields", [
    {"unit": -1, "function": 3, "address": 0, "quantity": 1},
    {"unit": 248, "function": 3, "address": 0, "quantity": 1},
    {"unit": 0, "function": 3, "address": 0, "quantity": 1},
    {"unit": 1, "function": 7, "address": 0, "quantity": 1},
    {"unit": 1, "function": 3, "address": -1, "quantity": 1},
    {"unit": 1, "function": 3, "address": 65536, "quantity": 1},
    {"unit": 1, "function": 3, "address": 0},
    {"unit": 1, "function": 3, "address": 0, "quantity": 1, "value": 1},
    {"unit": 1, "function": 5, "address": 0, "value": 2},
    {"unit": 1, "function": 6, "address": 0, "value": -1},
    {"unit": 1, "function": 6, "address": 0, "value": 65536},
    {"unit": 1, "function": 15, "address": 0, "values": [2]},
    {"unit": 1, "function": 16, "address": 0, "values": [65536]},
])
def test_requests_outside_the_protocol_are_refused(fields):
    with pytest.raises(ValidationError):
        ModbusRequest(**fields)


def test_the_edges_of_unit_address_and_value_are_accepted():
    assert request(3, unit=247, address=65535)
    assert request(6, unit=0, value=65535)
    assert request(16, values=[0, 65535])


@pytest.mark.parametrize("fmt", [
    UartFormat(), UartFormat(parity="even"), UartFormat(stop_bits=2)])
def test_frame_limits_of_each_send_path(fmt):
    assert frame_limit("exchange", fmt) == 64
    assert frame_limit("monitor", fmt) == 80
    assert frame_limit("generator", fmt) == 101


def test_a_frame_the_path_cannot_send_whole_is_refused():
    fmt = UartFormat()
    assert len(checked_frame(request(16, values=[0] * 27), "exchange", fmt)) == 63
    with pytest.raises(ValueError, match="at most 27 registers"):
        checked_frame(request(16, values=[0] * 28), "exchange", fmt)
    assert len(checked_frame(request(15, values=[0] * 440), "exchange", fmt)) == 64
    with pytest.raises(ValueError, match="at most 440 coils"):
        checked_frame(request(15, values=[0] * 441), "exchange", fmt)
    assert checked_frame(request(16, values=[0] * 35), "monitor", fmt)
    with pytest.raises(ValueError, match="at most 35"):
        checked_frame(request(16, values=[0] * 36), "monitor", fmt)
    assert checked_frame(request(16, values=[0] * 46), "generator", fmt)
    with pytest.raises(ValueError, match="at most 46"):
        checked_frame(request(16, values=[0] * 47), "generator", fmt)
    # Long gaps leave no room even for a read.
    roomy = UartFormat(lead_bits=400, trail_bits=400, word_gap_bits=200)
    with pytest.raises(ValueError, match="never sent$"):
        checked_frame(request(3), "exchange", roomy)
    with pytest.raises(ValueError, match="8 data bits"):
        checked_frame(request(3), "exchange", UartFormat(data_bits=7))


def test_build_breaks_the_frame_into_fields():
    plain = build(request(3, quantity=10))
    assert plain["frame_hex"] == "01 03 00 00 00 0A C5 CD"
    assert plain["limit"] is None and not plain["writes"]
    assert [row["name"] for row in plain["breakdown"]] == [
        "Unit", "Function", "Address", "Quantity", "CRC"]
    many = build(request(16, unit=0, values=[1, 2]), "monitor")
    assert many["limit"] == 80 and many["writes"] and many["broadcast"]
    assert many["breakdown"][0]["text"] == "broadcast to every unit"
    assert many["breakdown"][-2]["text"] == "1 2"
    assert build(request(5, value=1))["breakdown"][3]["text"] == "on"
    assert build(request(5, value=0))["breakdown"][3]["text"] == "off"
    assert build(request(6, value=9))["breakdown"][3]["text"] == "9"


@pytest.mark.parametrize("wanted", [
    request(1, address=3, quantity=11), request(2, quantity=8),
    request(3, address=5, quantity=4), request(4),
    request(5, value=1), request(6, value=4),
    request(15, values=[1, 0, 1]), request(16, values=[1, 2]),
])
def test_the_simulated_reply_reads_as_a_good_reply(wanted):
    assert parse_reply(wanted, simulated_reply(wanted))["ok"]


@pytest.fixture
def client(monkeypatch, tmp_path):
    """The API with a mock device that owns the hardware for the test."""
    monkeypatch.setattr(capture_manager, "store", SessionStore(tmp_path))
    monkeypatch.setattr(capture_manager, "require_device", lambda: _mock())
    capture_manager.control.acquire("modbus-test", "test", force=True)
    yield TestClient(app, base_url="http://localhost:8000",
                     headers={"Authorization": "Bearer test-token"})
    capture_manager.control.release("modbus-test")


def body(wanted, **rest):
    return {"request": wanted.model_dump(exclude_none=True), **rest}


def test_build_and_parse_need_no_control(client):
    capture_manager.control.release("modbus-test")
    capture_manager.control.acquire("someone-else", "other", force=True)
    try:
        built = client.post("/api/mil/modbus/build", json=body(
            request(3, quantity=10), path="exchange"), headers=HEADERS)
        assert built.json()["frame_hex"] == "01 03 00 00 00 0A C5 CD"
        parsed = client.post("/api/mil/modbus/parse", json=body(
            ASKED, reply_hex=GOOD.hex()), headers=HEADERS)
        assert parsed.json()["values"][0] == {"address": 107, "value": 0xAE41}
        refused = client.post("/api/mil/modbus/transact", json=body(request(3)),
                              headers=HEADERS)
        assert refused.status_code == 409
    finally:
        capture_manager.control.release("someone-else")


def test_build_and_parse_say_what_is_wrong(client):
    seven = client.post("/api/mil/modbus/build", json=body(
        request(3), path="monitor", format={"data_bits": 7}), headers=HEADERS)
    assert seven.status_code == 400 and "8 data bits" in seven.json()["detail"]
    bad = client.post("/api/mil/modbus/parse", json=body(
        request(3), reply_hex="0"), headers=HEADERS)
    assert bad.status_code == 400
    outside = client.post("/api/mil/modbus/build", json={"request": {
        "unit": 1, "function": 3, "address": 0, "quantity": 126}},
        headers=HEADERS)
    assert outside.status_code == 422


@pytest.mark.parametrize("wanted,status", [
    (request(3, quantity=3), "ok"), (request(16, values=[5, 6]), "ok"),
    (request(6, unit=0, value=1), "broadcast"),
])
def test_a_transaction_on_the_mock_device(client, wanted, status):
    response = client.post("/api/mil/modbus/transact", json=body(
        wanted, config={"save": False, "modbus": True}), headers=HEADERS)
    assert response.status_code == 200, response.text
    out = response.json()
    assert out["reply"]["status"] == status and out["reply"]["simulated"]
    assert out["result"]["action"] == "exchange" and out["result"]["mock"]
    assert bytes.fromhex(out["result"]["sent_hex"]) == build_frame(wanted)


@pytest.mark.parametrize("config,words", [
    ({"data_bits": 9}, "8 data bits"),
    ({"di_pin": None}, "DI pin"),
    ({"baud": 10}, "greater than or equal to 50"),
    ({"baud": 50}, "longer than the longest capture"),
])
def test_a_transaction_that_cannot_be_run_is_refused(client, config, words):
    response = client.post("/api/mil/modbus/transact",
                           json=body(request(3), config=config), headers=HEADERS)
    assert response.status_code == 400 and words in response.json()["detail"]


def test_a_transaction_waits_for_the_hardware(client):
    assert capture_manager.reserve_accelerometer("A test", stop=lambda: None)
    try:
        response = client.post("/api/mil/modbus/transact",
                               json=body(request(3)), headers=HEADERS)
        assert response.status_code == 409 and "A test" in response.json()["detail"]
    finally:
        capture_manager.release_accelerometer()


def test_a_request_that_was_not_read_back_has_no_reply():
    reply = modbus.parse_exchange(request(6, value=1),
                                  {"passed": False, "mock": False, "reply": []})
    assert reply["status"] == "request_not_seen" and reply["values"] is None
    assert "may still have reached" in reply["message"]


# ── MCP ──

def test_the_mcp_tool_is_listed():
    names = {tool.name for tool in asyncio.run(server.mcp.list_tools())}
    assert "modbus_request" in names


def test_mcp_builds_without_touching_anything():
    out = server.modbus_request(1, 3, 0, quantity=10, send=False)
    assert out["frame_hex"] == "01 03 00 00 00 0A C5 CD"


def test_mcp_without_an_open_bus_runs_an_exchange(client):
    capture_manager.control.release("modbus-test")
    try:
        out = server.modbus_request(1, 3, 2, quantity=2)
    finally:
        capture_manager.control.release(server.MCP_CLIENT_ID)
    assert out["via"] == "exchange" and out["session_id"]
    assert [row["value"] for row in out["reply"]["values"]] == [0x1002, 0x1003]


class OpenBus:
    """The open bus: hears *reply* after whatever is sent."""

    def __init__(self, reply=b"", **config):
        self.reply = reply
        self.sent = b""
        self.running = True
        self.tx_bytes = 0
        self.error = None
        self.config = Mock(data_bits=8, mask=255, echo=False, re_pin=16,
                           **config)
        fmt = UartFormat()
        for name in ("lead_bits", "trail_bits", "word_gap_bits", "stop_bits",
                     "per_bit", "symbol_rate", "parity", "start_bits",
                     "bit_order", "invert"):
            setattr(self.config, name, getattr(fmt, name))

    def memory_port(self):
        return self

    def clear(self):
        pass

    def send(self, data):
        self.sent = bytes(data)
        self.tx_bytes += len(data)

    def take(self, timeout_s, quiet_s, limit):
        return self.sent + self.reply if self.config.echo else self.reply

    def status(self):
        return {"mock": False, "rx_errors": 0}


def test_mcp_sends_once_on_an_open_bus(monkeypatch):
    bus = OpenBus(framed("11 06 00 01 00 03 9A 9B"))
    monkeypatch.setattr(server, "rs485_bridge", bus)
    out = server.modbus_request(17, 6, 1, value=3)
    assert out["via"] == "open bus" and out["reply"]["ok"]
    assert bus.sent == framed("11 06 00 01 00 03 9A 9B")
    assert bus.tx_bytes == len(bus.sent)
    bus.config.echo = True
    assert server.modbus_request(17, 6, 1, value=3)["reply"]["status"] == "ok"
    bus.config.re_pin = None        # nothing echoes: the reply is kept whole
    bus.config.echo = False
    assert server.modbus_request(17, 6, 1, value=3)["reply"]["status"] == "ok"
    with pytest.raises(Exception, match="leave config"):
        server.modbus_request(17, 6, 1, value=3, config={})
    with pytest.raises(Exception, match="at most 35"):
        server.modbus_request(17, 16, 1, values=[0] * 36)
    bus.config.data_bits = 7
    with pytest.raises(Exception, match="8 data bits"):
        server.modbus_request(17, 3, 1, quantity=1)


def test_mcp_on_the_mock_bus_reports_no_reply(monkeypatch):
    bus = Rs485Bridge()
    monkeypatch.setattr(server, "rs485_bridge", bus)
    monkeypatch.setattr(server, "capture_manager", Manager(_mock()))
    monkeypatch.setattr(server, "_claim_control", lambda force: {})
    server.rs485_open(echo=True)
    try:
        out = server.modbus_request(1, 3, 0, quantity=1, reply_timeout_ms=50)
    finally:
        bus.stop()
    assert out["reply"]["status"] == "no_reply" and out["reply"]["simulated"]


# ── the generator never sends part of a frame ──

@pytest.mark.parametrize("protocol", ["uart", "rs485"])
def test_the_hardware_generator_refuses_what_it_would_cut_short(protocol):
    adapter = ExistingHostAdapter()
    device = FakeHostDevice()
    device.send_uart = device.send_rs485 = device.capture_with_gen = Mock()
    adapter._dev = device
    fits = GeneratorConfig(protocol=protocol, data_hex="55" * 101)
    adapter.generator_configure(fits)
    long = GeneratorConfig(protocol=protocol, data_hex="55" * 102)
    with pytest.raises(HardwareError, match="nothing was sent"):
        adapter.generator_configure(long)
    with pytest.raises(HardwareError, match="102 bytes"):
        adapter.capture_with_generator(Mock(), long)
    device.send_uart.assert_not_called()


def test_other_protocols_are_not_held_to_the_uart_length():
    ExistingHostAdapter._check_uart_length("bitbang", bytes(200))
    ExistingHostAdapter().generator_configure(GeneratorConfig(data_hex=""))


def test_the_parse_route_is_the_parser():
    out = mil_api.mil_modbus_parse(mil_api.ModbusParseRequest(
        request=ASKED, reply_hex=""))
    assert out["status"] == "no_reply"
