"""SPI bus tool: request limits, locking, release, mock device, API and MCP."""
import asyncio
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

from app.api import mil as mil_api
from app.capture.capture_manager import CaptureManager
from app.hardware.base import HardwareError
from app.hardware.existing_host_adapter import ExistingHostAdapter
from app.hardware.mock_device import MockDevice
from app.mcp import activity, server as mcp_server
from app.mil import spi_tool
from app.mil.gp8600 import HardwareBusy
from app.mil.spi_tool import SpiTransferRequest


class Recorder(MockDevice):
    def __init__(self):
        super().__init__()
        self.calls, self.releases = [], 0

    def external_spi_transfer(self, *args, **kw):
        self.calls.append((args, kw))
        return super().external_spi_transfer(*args, **kw)

    def external_spi_release(self):
        self.releases += 1


class Manager(CaptureManager):
    def __init__(self, device):
        super().__init__(Mock())
        self.device = device

    def require_device(self):
        return self.device


@pytest.fixture
def device():
    dev = Recorder()
    dev.connect()
    return dev


@pytest.fixture
def manager(device):
    return Manager(device)


def run(manager, **kw):
    return spi_tool.transfer(manager, SpiTransferRequest(**kw))


def test_the_defaults_avoid_the_i2c_pins_and_use_pins_with_a_pull_up():
    request = SpiTransferRequest(read_length=1)
    assert (request.sclk_pin, request.mosi_pin, request.miso_pin,
            request.cs_pin) == (8, 9, 10, 11)


def test_jedec_id_from_the_mock(manager, device):
    result = run(manager, data_hex="9F", read_length=3)
    assert result["mock"] is True
    assert result["sent_hex"] == "9f" and result["received_hex"] == "ff"
    assert result["read_hex"] == "5a4910" and result["fill_hex"] == "ff"
    assert result["hint"] is None and result["read_length"] == 3
    assert result["sclk"] == "D8 (J2/3)" and result["cs"] == "D11 (J2/6)"
    args, kw = device.calls[0]
    assert args == (8, b"\x9f", 3)
    assert kw == dict(mosi_pin=9, miso_pin=10, cs_pin=11, mode=0,
                      sclk_hz=1_000_000, fill=255, lsb_first=False)
    assert device.releases == 1 and manager.hardware_owner is None


def test_the_mock_memory_keeps_what_is_written(manager):
    run(manager, data_hex="10 AB CD")
    assert run(manager, data_hex="90", read_length=3)["read_hex"] == "abcd12"
    # a full duplex read: every byte sent has one received
    result = run(manager, data_hex="8F 00")
    assert result["received_hex"] == "ff0f" and result["read_hex"] == ""


def test_the_mock_itself_releases_nothing():
    MockDevice().external_spi_release()


def test_the_mock_without_mosi_and_without_miso(manager, device):
    result = run(manager, mosi_pin=None, read_length=4, bit_order="lsb",
                 fill=0, mode=3)
    assert result["read_hex"] == "5a49105a" and result["mosi"] is None
    assert device.calls[-1][1]["lsb_first"] is True
    result = run(manager, miso_pin=None, data_hex="05")
    assert result["received_hex"] is None and result["read_hex"] is None
    assert result["miso"] is None and "No MISO" in result["hint"]


@pytest.mark.parametrize("received,hint", [
    (b"\xff\xff", "Every byte read is FF"),
    (b"\x00\x00", "Every byte read is 00"),
    (b"\xff\x00", None),
])
def test_an_idle_looking_reply_is_a_hint_not_an_error(
        manager, device, received, hint):
    device.external_spi_transfer = Mock(return_value=received)
    result = run(manager, read_length=2)
    assert result["read_hex"] == received.hex()
    assert result["hint"] is None if hint is None else hint in result["hint"]


@pytest.mark.parametrize("kw,said,unsaid", [
    ({}, ["falling edge before the first bit", "stronger pull-up"], ["PMOD"]),
    ({"mode": 1, "allow_extra_edge": True},
     ["mode 1 device sees one bit too many"], []),
    ({"mode": 1, "cs_pin": None, "allow_extra_edge": True},
     ["from the first transfer on"], ["only the first"]),
    ({"mode": 1, "mosi_pin": None, "data_hex": ""}, [], ["edge", "one bit"]),
    ({"mode": 3}, [], ["edge", "pull-up"]),
    ({"mosi_pin": None, "data_hex": ""}, [], ["edge", "pull-up"]),
    ({"cs_pin": None, "allow_extra_edge": True},
     ["only the first transfer is in step"],
     ["falling edge"]),
    ({"cs_pin": None, "mode": 2}, ["SCLK needs a pull-up"], ["in step"]),
    ({"cs_pin": 17, "mode": 3}, ["CS on a PMOD pin"], ["SCLK on"]),
    ({"cs_pin": 17, "sclk_pin": 18, "mode": 3}, ["CS and SCLK on a PMOD"], []),
])
def test_warnings_say_what_the_wiring_cannot_do(manager, kw, said, unsaid):
    text = " ".join(run(manager, read_length=1, **kw)["warnings"])
    for words in said:
        assert words in text
    for words in unsaid:
        assert words not in text


def test_the_longest_request_and_one_byte_more():
    for kw in ({"read_length": 63}, {"data_hex": "00" * 63},
               {"data_hex": "00" * 60, "read_length": 3}):
        assert SpiTransferRequest(**kw)
    for kw in ({"read_length": 64}, {"data_hex": "00" * 64},
               {"data_hex": "00" * 60, "read_length": 4}):
        with pytest.raises(ValidationError, match="At most 63"):
            SpiTransferRequest(**kw)


@pytest.mark.parametrize("kw,match", [
    ({"mosi_pin": 8}, "different pins"),
    ({"miso_pin": 9}, "different pins"),
    ({"cs_pin": 10}, "different pins"),
    ({"mosi_pin": None}, "no MOSI"),
    ({"data_hex": "", "read_length": 0}, "Give bytes"),
    ({"data_hex": "9"}, "hex bytes"),
    ({"data_hex": "zz"}, "hex bytes"),
    ({"sclk_pin": 23}, "less than or equal"),
    ({"sclk_pin": None}, "valid integer"),
    ({"clock_hz": 9_999}, "greater than or equal"),
    ({"clock_hz": 2_000_001}, "less than or equal"),
    ({"mode": 4}, "Input should be"),
    ({"fill": 1}, "Input should be"),
    ({"bit_order": "x"}, "Input should be"),
    ({"read_length": -1}, "greater than or equal"),
])
def test_bad_requests(kw, match):
    with pytest.raises(ValidationError, match=match):
        SpiTransferRequest(**{"data_hex": "00", **kw})


@pytest.mark.parametrize("kw", [
    {},                                             # MOSI and CS
    {"cs_pin": None},
    {"cs_pin": None, "mosi_pin": None, "data_hex": ""},
])
@pytest.mark.parametrize("mode", [0, 1])
def test_a_sampled_extra_edge_needs_the_flag(mode, kw):
    if mode == 0 and not kw:
        return      # with a CS pin a mode 0 device ignores the edge
    args = {"mode": mode, "read_length": 1, **kw}
    with pytest.raises(ValidationError) as caught:
        SpiTransferRequest(**args)
    for words in ("one bit off", "another mode", "no MOSI pin",
                  "allow_extra_edge"):
        assert words in str(caught.value)
    assert SpiTransferRequest(**args, allow_extra_edge=True)


@pytest.mark.parametrize("kw", [
    {"mode": 0}, {"mode": 0, "mosi_pin": None}, {"mode": 2}, {"mode": 3},
    {"mode": 2, "cs_pin": None}, {"mode": 3, "cs_pin": None},
    {"mode": 1, "mosi_pin": None},                  # CS frames the clocks
])
def test_other_cases_do_not_need_the_flag(kw):
    assert SpiTransferRequest(read_length=1, **kw)


def test_the_route_body_and_mcp_refuse_mode_one_without_the_flag(
        manager, device):
    with pytest.raises(ValidationError, match="allow_extra_edge"):
        SpiTransferRequest.model_validate({"mode": 1, "data_hex": "00"})
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(mcp_server, "capture_manager", manager)
        patch.setattr(mcp_server, "_claim_control", Mock())
        with pytest.raises(ToolError, match="allow_extra_edge"):
            mcp_server.spi_transfer("00", mode=1)
        assert not device.calls
        result = mcp_server.spi_transfer("00", mode=1, allow_extra_edge=True)
    assert "one bit too many" in " ".join(result["warnings"])
    assert device.calls[0][1]["mode"] == 1


def test_busy_hardware_is_refused(manager, device):
    manager.capture_state = "armed"
    with pytest.raises(HardwareBusy, match="Stop the current capture"):
        run(manager, read_length=1)
    manager.capture_state = "idle"
    assert manager.reserve_accelerometer("The logger", stop=lambda: None)
    with pytest.raises(HardwareBusy, match="The logger is using"):
        run(manager, read_length=1)
    manager.release_accelerometer()
    manager.reserve_accelerometer = Mock(return_value=False)
    with pytest.raises(HardwareBusy, match="Something else"):
        run(manager, read_length=1)
    assert not device.calls and not device.releases


def test_a_running_generator_is_refused(manager, device):
    device.generator_status = Mock(return_value=Mock(running=True))
    with pytest.raises(HardwareBusy, match="signal generator"):
        run(manager, read_length=1)
    assert manager.hardware_owner is None


def test_a_device_without_spi_is_refused(manager, device):
    device.external_spi_transfer = None
    with pytest.raises(HardwareError, match="no external SPI"):
        run(manager, read_length=1)
    assert manager.hardware_owner is None


@pytest.mark.parametrize("error,match", [
    (HardwareError("did not finish"), "^did not finish"),
    (RuntimeError("link lost"), "SPI transfer failed: link lost"),
])
def test_the_pins_are_released_after_a_failure(manager, device, error, match):
    device.external_spi_transfer = Mock(side_effect=error)
    with pytest.raises(HardwareError, match=match):
        run(manager, read_length=1)
    assert device.releases == 1 and manager.hardware_owner is None


def test_a_failed_release_does_not_hide_the_first_error(manager, device):
    device.external_spi_transfer = Mock(side_effect=HardwareError("first"))
    device.external_spi_release = Mock(side_effect=HardwareError("second"))
    with pytest.raises(HardwareError, match="first"):
        run(manager, read_length=1)


def test_a_failed_release_after_success_is_an_error(manager, device):
    device.external_spi_release = Mock(side_effect=HardwareError("gone"))
    with pytest.raises(HardwareError, match="gone"):
        run(manager, read_length=1)
    assert manager.hardware_owner is None


def test_a_disconnect_stops_the_request(manager, device):
    def reserve(owner, stop):
        stop()
        return True
    manager.reserve_accelerometer = reserve
    manager.release_accelerometer = Mock()
    with pytest.raises(HardwareBusy, match="disconnected"):
        run(manager, read_length=1)
    assert not device.calls and device.releases == 1


def test_the_route_needs_control_and_maps_errors(manager):
    request = SpiTransferRequest(data_hex="9F", read_length=3)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(mil_api, "capture_manager", manager)
        patch.setattr(mil_api, "require_control", Mock())
        assert mil_api.mil_spi_transfer(request, "me")["read_hex"] == "5a4910"
        patch.setattr(mil_api.accelerometer, "status",
                      lambda: {"running": True})
        with pytest.raises(HTTPException) as caught:
            mil_api.mil_spi_transfer(request, "me")
        assert caught.value.status_code == 409
        patch.setattr(mil_api.accelerometer, "status", lambda: {})
        for error, code in ((HardwareBusy("busy"), 409),
                            (HardwareError("broken"), 502)):
            patch.setattr(spi_tool, "transfer", Mock(side_effect=error))
            with pytest.raises(HTTPException) as caught:
                mil_api.mil_spi_transfer(request, "me")
            assert caught.value.status_code == code
        patch.setattr(mil_api, "require_control", Mock(
            side_effect=HTTPException(409, "no control")))
        with pytest.raises(HTTPException, match="no control"):
            mil_api.mil_spi_transfer(request, "me")


def test_the_mcp_tool_reaches_every_option(manager, device):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(mcp_server, "capture_manager", manager)
        claim = Mock()
        patch.setattr(mcp_server, "_claim_control", claim)
        assert mcp_server.spi_transfer("9F", 3)["read_hex"] == "5a4910"
        claim.assert_called_once_with(False)
        mcp_server.spi_transfer(
            "", 2, mode=3, clock_hz=10_000, sclk_pin=1, mosi_pin=None,
            miso_pin=2, cs_pin=None, fill=0, bit_order="lsb",
            force_control=True)
        args, kw = device.calls[-1]
        assert args == (1, b"", 2)
        assert kw == dict(mosi_pin=None, miso_pin=2, cs_pin=None, mode=3,
                          sclk_hz=10_000, fill=0, lsb_first=True)
    tools = {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}
    assert "spi_transfer" in tools
    assert activity.ACTIONS["spi_transfer"][1:] == ("mil", "spi")


def test_the_adapter_passes_the_transfer_on_and_maps_errors():
    adapter = ExistingHostAdapter.__new__(ExistingHostAdapter)
    adapter._lock = MagicMock()
    adapter._dev = None
    adapter.external_spi_release()      # nothing connected: nothing to do
    with pytest.raises(HardwareError, match="not connected"):
        adapter.external_spi_transfer(8, b"\0")
    driver = adapter._dev = MagicMock()
    driver.external_spi_transfer.return_value = b"\x12"
    assert adapter.external_spi_transfer(
        8, b"\x9f", 1, mosi_pin=9, miso_pin=10, cs_pin=11, mode=2,
        sclk_hz=50_000, fill=0, lsb_first=True) == b"\x12"
    driver.external_spi_transfer.assert_called_once_with(
        8, b"\x9f", 1, mosi_pin=9, miso_pin=10, cs_pin=11, mode=2,
        sclk_hz=50_000, fill=0, lsb_first=True)
    for pins in ({"mosi_pin": 8}, {"miso_pin": 23}, {"cs_pin": -1}):
        with pytest.raises(HardwareError, match="different external"):
            adapter.external_spi_transfer(8, b"\0", **pins)
    with pytest.raises(HardwareError, match="different external"):
        adapter.external_spi_transfer(None, b"\0")
    driver.external_spi_transfer.side_effect = RuntimeError("did not start")
    with pytest.raises(HardwareError, match="did not start"):
        adapter.external_spi_transfer(8, b"\0")
    adapter.external_spi_release()
    driver.external_release.assert_called_once_with()
    driver.external_release.side_effect = RuntimeError("link lost")
    with pytest.raises(HardwareError, match="link lost"):
        adapter.external_spi_release()
