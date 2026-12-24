"""The I2C bus tool: models, guards, results, routes, MCP, mock and adapter."""
import asyncio
from unittest.mock import Mock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api import mil as mil_api
from app.capture.capture_manager import CaptureManager
from app.hardware.base import HardwareError
from app.hardware.existing_host_adapter import (ExistingHostAdapter,
                                                import_host_driver)
from app.hardware.mock_device import MockDevice
from app.mcp import server as mcp_server
from app.mil import i2c_tool
from app.mil.gp8600 import HardwareBusy
from app.mil.i2c_tool import (I2cBusFault, I2cReadRequest, I2cRoute,
                              I2cScanRequest, I2cWriteRequest)


class Device(MockDevice):
    """The mock bus, recording calls, posing as real hardware."""

    def __init__(self, lines=(True, True)):
        super().__init__()
        self.lines, self.log = lines, []

    def get_metadata(self):
        return super().get_metadata().model_copy(update={"mock": False})

    def external_i2c_write(self, sda_pin, scl_pin, frame, speed=None):
        self.log.append(("write", bytes(frame), speed))
        return super().external_i2c_write(sda_pin, scl_pin, frame)

    def external_i2c_line_check(self, sda_pin, scl_pin, speed=None):
        self.log.append(("check",))
        return self.lines

    def external_i2c_release(self):
        self.log.append(("release",))


class Manager(CaptureManager):
    def __init__(self, device):
        super().__init__(Mock())
        self.device = device

    def require_device(self):
        return self.device


def manager_for(device=None):
    return Manager(device or Device())


def free(manager):
    return manager.hardware_owner is None


def test_the_limits_are_what_one_burst_holds():
    import_host_driver()
    from driver import bit_bang

    for size in (0, 1, 2):
        sent = 1 + size if size else 0
        assert i2c_tool.MAX_READ[size] == bit_bang.max_i2c_read_bytes(sent)
        assert i2c_tool.MAX_WRITE[size] == bit_bang.max_i2c_bytes() - 1 - size
    longest = 1 + i2c_tool.MAX_WRITE[0]
    assert len(bit_bang.i2c_symbols(bytes(longest))) <= bit_bang.MAX_SYMBOLS
    # at 10 kHz the longest burst is well inside the driver's 0.1 s wait
    assert bit_bang.MAX_SYMBOLS / (4 * 10_000) < 0.05


@pytest.mark.parametrize("model,fields,message", [
    (I2cRoute, {"sda_pin": 3, "scl_pin": 3}, "different pins"),
    (I2cRoute, {"sda_pin": 23}, "less than or equal to 22"),
    (I2cRoute, {"scl_pin": -1}, "greater than or equal to 0"),
    (I2cRoute, {"speed_hz": 9_999}, "greater than or equal to 10000"),
    (I2cRoute, {"speed_hz": 400_001}, "less than or equal to 400000"),
    (I2cScanRequest, {"first_address": 0x40, "last_address": 0x30}, "above"),
    (I2cScanRequest, {"first_address": 0x00}, "reserved"),
    (I2cScanRequest, {"last_address": 0x78}, "reserved"),
    (I2cReadRequest, {"address": 0x80}, "less than or equal to 127"),
    (I2cReadRequest, {"address": 0x07}, "reserved"),
    (I2cReadRequest, {"address": 0x78}, "reserved"),
    (I2cReadRequest, {"address": 0x50, "register_address": 0x100}, "2-byte"),
    (I2cReadRequest, {"address": 0x50, "length": 0}, "greater than"),
    (I2cReadRequest, {"address": 0x50, "length": 28}, "At most 27"),
    (I2cReadRequest, {"address": 0x50, "register_address": 1, "length": 26},
     "At most 25"),
    (I2cReadRequest, {"address": 0x50, "register_address": 1,
                      "register_bytes": 2, "length": 25}, "At most 24"),
    (I2cWriteRequest, {"address": 0x50, "data_hex": "xyz"}, "hex bytes"),
    (I2cWriteRequest, {"address": 0x50, "data_hex": "  "}, "at least one"),
    (I2cWriteRequest, {"address": 0x50, "data_hex": "00" * 28}, "At most 27"),
    (I2cWriteRequest, {"address": 0x50, "register_address": 0,
                       "data_hex": "00" * 27}, "At most 26"),
])
def test_bad_requests(model, fields, message):
    with pytest.raises(ValidationError, match=message):
        model(**fields)


def test_requests_accept_their_limits():
    assert I2cReadRequest(address=0x03, allow_reserved=True, length=27)
    assert I2cScanRequest(first_address=0, last_address=0x7F,
                          allow_reserved=True)
    assert I2cWriteRequest(address=0x50, data_hex="0A ff").data_hex == "0aff"
    assert I2cWriteRequest(address=0x50, register_address=0x1234,
                           register_bytes=2, data_hex="00" * 25)


def test_scan_finds_devices_and_sends_only_addresses():
    device = Device()
    manager = manager_for(device)
    result = i2c_tool.scan(manager, I2cScanRequest(speed_hz=50_000))
    assert result["found"] == [0x50, 0x68] and result["probed"] == 112
    assert result["mock"] is False and result["sda"].startswith("PIO_01")
    writes = [entry for entry in device.log if entry[0] == "write"]
    assert [w[1] for w in writes] == [bytes([a << 1]) for a in range(8, 0x78)]
    assert {w[2] for w in writes} == {50_000}
    assert device.log[0] == ("check",) and device.log[-1] == ("release",)
    assert free(manager)


@pytest.mark.parametrize("lines,names", [
    ((False, True), "SDA on"), ((True, False), "SCL on"),
    ((False, False), "SDA on .* and SCL on"),
])
def test_an_unusable_bus_is_an_error_before_anything_is_sent(lines, names):
    for run, request in (
            (i2c_tool.scan, I2cScanRequest()),
            (i2c_tool.read, I2cReadRequest(address=0x50)),
            (i2c_tool.write, I2cWriteRequest(address=0x50, data_hex="00"))):
        device = Device(lines=lines)
        manager = manager_for(device)
        with pytest.raises(I2cBusFault, match=f"unusable: {names}"):
            run(manager, request)
        assert device.log == [("check",), ("release",)] and free(manager)


def test_every_address_answering_is_a_fault():
    device = Device()
    device.external_i2c_write = Mock(return_value=(True,))
    with pytest.raises(I2cBusFault, match="every address answered"):
        i2c_tool.scan(manager_for(device), I2cScanRequest())
    # a short range that all answers is just what was found
    result = i2c_tool.scan(manager_for(device), I2cScanRequest(
        first_address=0x50, last_address=0x51))
    assert result["found"] == [0x50, 0x51]


def test_a_line_that_drops_during_a_scan_is_reported():
    device = Device()

    def stuck(*_, **__):
        device.lines = (False, True)
        raise HardwareError("External I2C RX capture was incomplete")

    device.external_i2c_write = stuck
    with pytest.raises(I2cBusFault, match="SDA"):
        i2c_tool.scan(manager_for(device), I2cScanRequest())


def test_scl_dropping_during_a_scan_is_not_reported_as_no_devices():
    device = Device()

    def probe(*_, **__):
        device.lines = (True, False)
        return (False,)

    device.external_i2c_write = probe
    with pytest.raises(I2cBusFault, match="SCL"):
        i2c_tool.scan(manager_for(device), I2cScanRequest())


@pytest.mark.parametrize("check", [None, HardwareError("also broken")])
def test_the_first_transfer_error_is_kept_when_the_lines_are_fine(check):
    device = Device()
    device.external_i2c_write = Mock(side_effect=OSError("FTDI read failed"))
    if check is not None:
        device.external_i2c_line_check = Mock(side_effect=[(True, True), check])
    manager = manager_for(device)
    with pytest.raises(HardwareError, match="transfer failed: FTDI"):
        i2c_tool.scan(manager, I2cScanRequest())
    assert device.log[-1] == ("release",) and free(manager)


def test_read_and_write_reach_the_mock_memory():
    manager = manager_for()
    plain = i2c_tool.read(manager, I2cReadRequest(address=0x50, length=3))
    assert plain["ok"] and plain["data_hex"] == "000102"
    assert [a["label"] for a in plain["acks"]] == ["address+R"]
    written = i2c_tool.write(manager, I2cWriteRequest(
        address=0x50, register_address=0x20, data_hex="de ad"))
    assert written["ok"] and written["data_hex"] == "dead"
    assert [(a["label"], a["value"]) for a in written["acks"]] == [
        ("address+W", 0xA0), ("register byte", 0x20),
        ("data byte 1", 0xDE), ("data byte 2", 0xAD)]
    back = i2c_tool.read(manager, I2cReadRequest(
        address=0x50, register_address=0x1F, length=4))
    assert back["data_hex"] == "1fdead22"
    identity = i2c_tool.read(manager, I2cReadRequest(
        address=0x68, register_address=0x75, length=2))
    assert identity["data_hex"] == "6800"
    i2c_tool.write(manager, I2cWriteRequest(
        address=0x68, register_address=0x75, data_hex="11"))
    assert i2c_tool.read(manager, I2cReadRequest(
        address=0x68, register_address=0x75))["data_hex"] == "68"
    wide = i2c_tool.read(manager, I2cReadRequest(
        address=0x50, register_address=0x0102, register_bytes=2))
    assert [a["label"] for a in wide["acks"]] == [
        "address+W", "register high byte", "register low byte", "address+R"]
    assert wide["ok"]


def test_a_missing_device_is_a_nack_with_no_data():
    manager = manager_for()
    result = i2c_tool.read(manager, I2cReadRequest(
        address=0x21, register_address=0, length=4))
    assert not result["ok"] and result["data_hex"] is None
    assert result["error"] == "NACK: no device answered at address 0x21."
    result = i2c_tool.write(manager, I2cWriteRequest(address=0x21,
                                                     data_hex="00"))
    assert not result["ok"] and "no device answered" in result["error"]


@pytest.mark.parametrize("acked,named", [
    ((True, False, True), "register byte"), ((True, True, False), "address+R"),
])
def test_a_refused_byte_is_named(acked, named):
    device = Device()
    device.external_i2c_read = Mock(return_value=(None, acked))
    result = i2c_tool.read(manager_for(device), I2cReadRequest(
        address=0x50, register_address=5))
    assert named in result["error"] and result["data_hex"] is None


def test_a_refused_data_byte_is_named():
    device = Device()
    device.external_i2c_write = Mock(return_value=(True, True, False, True))
    result = i2c_tool.write(manager_for(device), I2cWriteRequest(
        address=0x50, register_address=5, data_hex="0102"))
    assert result["error"] == (
        "NACK: the device did not acknowledge the data byte 1 (0x01).")


@pytest.mark.parametrize("ok", [True, False])
def test_bus_clear_says_whether_the_lines_came_free(ok):
    device = Device(lines=(ok, True))
    result = i2c_tool.bus_clear(manager_for(device), I2cRoute())
    assert result["ok"] is ok and result["sda_high"] is ok
    assert result["scl_high"] is True
    assert device.log == [("check",), ("release",)]


def test_busy_hardware_is_refused():
    request = I2cRoute()
    manager = manager_for()
    manager.capture_state = "capturing"
    with pytest.raises(HardwareBusy, match="current capture"):
        i2c_tool.bus_clear(manager, request)
    manager.capture_state = "idle"
    assert manager.reserve_accelerometer("The GP8600 pattern")
    with pytest.raises(HardwareBusy, match="The GP8600 pattern is using"):
        i2c_tool.bus_clear(manager, request)
    with patch.object(CaptureManager, "hardware_owner", None), \
            pytest.raises(HardwareBusy, match="Something else"):
        i2c_tool.bus_clear(manager, request)
    manager.release_accelerometer()

    device = Device()
    device._gen_running = True
    manager = manager_for(device)
    with pytest.raises(HardwareBusy, match="signal generator"):
        i2c_tool.bus_clear(manager, request)
    assert not device.log and free(manager)


def test_while_it_runs_nothing_else_gets_the_generator():
    device = Device()
    manager = manager_for(device)

    def check(*_, **__):
        assert manager.hardware_owner == i2c_tool.OWNER
        with pytest.raises(HardwareError, match="signal generator"):
            manager.check_generator_free()
        return True, True

    device.external_i2c_line_check = check
    i2c_tool.bus_clear(manager, I2cRoute())
    assert free(manager)


def test_a_device_without_external_i2c_is_refused():
    manager = manager_for(object())
    with pytest.raises(HardwareError, match="no external I2C"):
        i2c_tool.bus_clear(manager, I2cRoute())
    assert free(manager)


def test_a_disconnect_stops_a_scan_part_way():
    device = Device()
    manager = manager_for(device)
    probes = []

    def probe(*_, **__):
        probes.append(1)
        if len(probes) == 3:
            manager._owner_stop()       # what disconnect() does
        return (False,)

    device.external_i2c_write = probe
    with pytest.raises(HardwareBusy, match="disconnected"):
        i2c_tool.scan(manager, I2cScanRequest())
    assert len(probes) == 3 and device.log[-1] == ("release",)
    assert free(manager)


def test_a_release_failure_does_not_hide_the_first_error():
    device = Device(lines=(False, True))
    device.external_i2c_release = Mock(side_effect=HardwareError("gone"))
    manager = manager_for(device)
    with pytest.raises(I2cBusFault):
        i2c_tool.scan(manager, I2cScanRequest())
    assert free(manager)
    # on its own it is reported
    device.lines = (True, True)
    with pytest.raises(HardwareError, match="gone"):
        i2c_tool.bus_clear(manager, I2cRoute())
    assert free(manager)


def test_routes_need_control_and_report_errors():
    device = Device()
    manager = mil_api.capture_manager
    scan = I2cScanRequest()
    idle = patch.object(mil_api.accelerometer, "status",
                        return_value={"running": False})
    with idle, patch.object(manager, "require_device", return_value=device):
        with patch.object(mil_api, "require_control") as control:
            assert mil_api.mil_i2c_scan(scan, "me")["found"] == [0x50, 0x68]
            assert mil_api.mil_i2c_read(
                I2cReadRequest(address=0x50), "me")["ok"]
            assert mil_api.mil_i2c_write(
                I2cWriteRequest(address=0x50, data_hex="00"), "me")["ok"]
            assert mil_api.mil_i2c_clear(I2cRoute(), "me")["ok"]
            assert control.call_count == 4
            device.lines = (False, True)
            with pytest.raises(HTTPException) as raised:
                mil_api.mil_i2c_scan(scan, "me")
            assert raised.value.status_code == 502
            assert "unusable" in raised.value.detail
            assert manager.reserve_accelerometer("The monitor")
            try:
                with pytest.raises(HTTPException) as raised:
                    mil_api.mil_i2c_scan(scan, "me")
                assert raised.value.status_code == 409
            finally:
                manager.release_accelerometer()
            with patch.object(mil_api.accelerometer, "status",
                              return_value={"running": True}), \
                    pytest.raises(HTTPException) as raised:
                mil_api.mil_i2c_clear(I2cRoute(), "me")
            assert raised.value.status_code == 409
        device.log.clear()
        refused = HTTPException(409, "controlled by another client")
        with patch.object(mil_api, "require_control", side_effect=refused), \
                pytest.raises(HTTPException) as raised:
            mil_api.mil_i2c_write(
                I2cWriteRequest(address=0x50, data_hex="00"), "other")
        assert raised.value is refused and not device.log


def test_mcp_tools_cover_the_app():
    manager = mcp_server.capture_manager
    with patch.object(mcp_server, "_claim_control") as claim, \
            patch.object(manager, "require_device", return_value=Device()):
        assert mcp_server.i2c_scan()["found"] == [0x50, 0x68]
        assert mcp_server.i2c_write(0x50, "42", register_address=1)["ok"]
        assert mcp_server.i2c_read(0x50, register_address=1)["data_hex"] == "42"
        assert mcp_server.i2c_bus_clear()["ok"]
        assert claim.call_count == 4
        with pytest.raises(Exception, match="At most 27"):
            mcp_server.i2c_read(0x50, length=28)
    names = {tool.name for tool in asyncio.run(mcp_server.mcp.list_tools())}
    assert {"i2c_scan", "i2c_read", "i2c_write", "i2c_bus_clear"} <= names


def test_the_mock_bus_needs_nothing_connected_but_says_so():
    result = i2c_tool.scan(manager_for(MockDevice()), I2cScanRequest())
    assert result["mock"] is True and result["found"] == [0x50, 0x68]
    clear = i2c_tool.bus_clear(manager_for(MockDevice()), I2cRoute())
    assert clear["mock"] is True and clear["ok"]


def test_adapter_prepares_each_transaction_and_maps_errors():
    adapter = ExistingHostAdapter()
    adapter.external_i2c_release()      # nothing connected: nothing to do
    with pytest.raises(HardwareError, match="not connected"):
        adapter.external_i2c_read(3, 4, b"", 1, 0x50)
    driver = adapter._dev = Mock()
    driver.external_i2c_read.return_value = (b"\x01", (True,))
    driver.external_i2c_line_check.return_value = (True, False)
    driver.external_i2c_bus_clear.return_value = True
    driver.external_i2c_write.return_value = [True]

    assert adapter.external_i2c_read(3, 4, b"\x00", 2, 0x50, speed=10_000) \
        == (b"\x01", (True,))
    driver.external_i2c_prepare.assert_called_with(3, 4, 10_000)
    driver.external_i2c_read.assert_called_once_with(b"\x00", 2, 0x50)
    assert adapter.external_i2c_line_check(3, 4) == (True, False)
    driver.external_i2c_prepare.assert_called_with(3, 4)
    driver.external_i2c_line_check.assert_called_once_with(3, 4)
    assert adapter.external_i2c_bus_clear(3, 4) is True
    assert adapter.external_i2c_write(3, 4, b"\xa0", speed=400_000) == (True,)
    driver.external_i2c_prepare.assert_called_with(3, 4, 400_000)
    adapter.external_i2c_release()
    driver.external_i2c_release.assert_called_once_with()

    for call in (lambda: adapter.external_i2c_read(3, 3, b"", 1, 0x50),
                 lambda: adapter.external_i2c_line_check(23, 1),
                 lambda: adapter.external_i2c_bus_clear(1, -1)):
        with pytest.raises(HardwareError, match="different external"):
            call()
    driver.external_i2c_read.side_effect = ValueError("too long")
    with pytest.raises(HardwareError, match="too long"):
        adapter.external_i2c_read(3, 4, b"", 99, 0x50)
    driver.external_i2c_release.side_effect = RuntimeError("link lost")
    with pytest.raises(HardwareError, match="link lost"):
        adapter.external_i2c_release()


def test_activity_names_the_app():
    from app.mcp import activity
    for tool in ("i2c_scan", "i2c_read", "i2c_write", "i2c_bus_clear"):
        assert activity.ACTIONS[tool][1:] == ("mil", "i2c")
