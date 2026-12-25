"""The LIS3DH register and FIFO browser: guards, results, routes and seams."""
import threading
from unittest.mock import Mock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api import mil as mil_api
from app.capture.capture_manager import CaptureManager
from app.hardware.base import HardwareError
from app.hardware.existing_host_adapter import ExistingHostAdapter
from app.hardware.mock_device import MockDevice
from app.mil import lis3dh_registers as regs
from app.mil.accelerometer import (AccelerometerConfig, AccelerometerService,
                                   app_register_values)
from app.mil.gp8600 import HardwareBusy

CONFIG = AccelerometerConfig()


class Device(MockDevice):
    """The mock sensor, recording writes and able to fail."""

    def __init__(self):
        super().__init__()
        self.writes, self.reads, self.cleanups = [], [], 0
        self.fail_read = None       # register whose read is not acknowledged
        self.stuck = {}             # register -> value it holds whatever

    def accelerometer_read_register(self, address, register):
        self.reads.append(register)
        if register == self.fail_read:
            raise HardwareError(f"NACK on 0x{register:02X}")
        if register in self.stuck:
            return self.stuck[register]
        return super().accelerometer_read_register(address, register)

    def accelerometer_write_register(self, address, register, value):
        self.writes.append((register, value))
        super().accelerometer_write_register(address, register, value)

    def accelerometer_capture_cleanup(self):
        self.cleanups += 1


class Manager(CaptureManager):
    def __init__(self, device):
        super().__init__(Mock())
        self.device = device

    def require_device(self):
        return self.device


def manager_for(device=None):
    return Manager(device or Device())


def by_name(result):
    return {view["name"]: view for view in result["registers"]}


def test_every_register_has_one_address_and_reserved_ones_are_absent():
    addresses = [register.address for register in regs.REGISTERS]
    assert addresses == sorted(set(addresses))
    reserved = {*range(0x07), 0x0E, *range(0x10, 0x1E)}
    assert not reserved & set(addresses)
    assert set(addresses) == set(range(0x40)) - reserved
    # everything a start writes is a documented, writable register
    for address, value in app_register_values(CONFIG):
        regs.check_write(regs.BY_ADDRESS[address], value)


def test_a_snapshot_names_the_fields_and_makes_nothing_up():
    device = Device()
    manager = manager_for(device)
    result = regs.snapshot(manager)
    views = by_name(result)
    assert result["mock"] and result["i2c_address"] == 0x19
    assert not result["fifo_on"]
    assert views["WHO_AM_I"]["hex"] == "0x33"
    assert views["WHO_AM_I"]["summary"] == "Device identity, 0x33"
    ctrl1 = views["CTRL_REG1"]
    assert ctrl1["binary"] == "00000111" and ctrl1["access"] == "rw"
    assert ctrl1["fields"][0] == {"label": "Data rate", "bits": "7:4",
                                  "value": 0, "meaning": "power down"}
    assert ctrl1["summary"] == "Z axis: on; Y axis: on; X axis: on"
    assert views["CTRL_REG0"]["fields"][1]["meaning"] == "0010000"
    assert views["CTRL_REG0"]["summary"].startswith("SDO/SA0 pull-up (")
    # reads with side effects are listed without a value
    for name in ("REFERENCE", "INT1_SRC", "INT2_SRC", "CLICK_SRC"):
        assert views[name]["value"] is None and views[name]["hex"] is None
        assert views[name]["skipped"] == views[name]["side_effect"]
    assert {0x26, 0x31, 0x35, 0x39}.isdisjoint(device.reads)
    # with the FIFO off the outputs are safe to read
    assert views["OUT_Z_H"]["value"] is not None
    assert device.cleanups == 1 and manager.hardware_owner is None


def test_the_outputs_are_skipped_while_the_fifo_is_on():
    device = Device()
    manager = manager_for(device)
    device.accelerometer_fifo_configure(0x19)
    result = regs.snapshot(manager)
    assert result["fifo_on"] and by_name(result)["OUT_X_L"]["value"] is None
    everything = by_name(regs.snapshot(manager, include_side_effects=True))
    assert all(view["value"] is not None for view in everything.values())


def test_an_undefined_field_value_says_so():
    field = regs.Field_("Data rate", 7, 4, {0: "power down"})
    assert field.decode(0xF0)["meaning"] == "not defined"


def test_a_nack_part_way_fails_the_whole_snapshot():
    device = Device()
    device.fail_read = 0x23
    manager = manager_for(device)
    with pytest.raises(HardwareError, match="NACK on 0x23"):
        regs.snapshot(manager)
    assert manager.hardware_owner is None and device.cleanups == 1


def test_one_missed_answer_is_not_a_missing_sensor():
    device = Device()
    probe, answers = device.accelerometer_probe, [None, None]
    device.accelerometer_probe = lambda: answers.pop() if answers else probe()
    assert regs.snapshot(manager_for(device))["i2c_address"] == 0x19
    assert not answers


def test_an_unplugged_sensor_is_an_error():
    device = Device()
    device.accelerometer_probe = lambda: None
    with pytest.raises(HardwareError, match="did not answer"):
        regs.snapshot(manager_for(device))
    device.accelerometer_probe = Mock(side_effect=OSError("USB gone"))
    manager = manager_for(device)
    with pytest.raises(HardwareError, match="USB gone"):
        regs.snapshot(manager)
    assert manager.hardware_owner is None


def test_reading_one_register():
    result = regs.read_one(manager_for(), regs.register_at("0x0F"))
    assert result["register"]["value"] == 0x33


@pytest.mark.parametrize("address,message", [
    ("0x00", "reserved"), ("14", "reserved"), ("0x1D", "reserved"),
    ("0x40", "reserved"), ("spam", "not a register address")])
def test_reserved_and_unknown_addresses(address, message):
    with pytest.raises(regs.WriteRefused, match=message):
        regs.register_at(address)


@pytest.mark.parametrize("address,value,message", [
    (0x0F, 0x00, "read-only"), (0x31, 0x00, "read-only"),
    (0x2F, 0x00, "read-only"), (0x1E, 0x00, "reserved bits"),
    (0x1E, 0x91, "reserved bits"), (0x1F, 0x01, "reserved bits"),
    (0x22, 0x01, "reserved bits"), (0x24, 0x10, "reserved bits"),
    (0x25, 0x04, "reserved bits"), (0x32, 0x80, "reserved bits"),
    (0x38, 0x40, "reserved bits"), (0x3E, 0x80, "reserved bits"),
    (0x20, 0xA7, "data-rate"), (0x23, 0x06, "self-test")])
def test_refused_writes_never_reach_the_bus(address, value, message):
    device = Device()
    with pytest.raises(regs.WriteRefused, match=message):
        regs.write_one(manager_for(device), regs.BY_ADDRESS[address], value)
    assert not device.writes and not device.reads


def test_a_write_reads_back():
    device = Device()
    result = regs.write_one(manager_for(device), regs.BY_ADDRESS[0x20], 0x57)
    assert device.writes == [(0x20, 0x57)]
    assert result["register"]["value"] == result["written"] == 0x57
    assert regs.write_one(manager_for(device), regs.BY_ADDRESS[0x1E],
                          0x90)["register"]["value"] == 0x90


def test_a_mismatch_names_both_values():
    device = Device()
    device.stuck[0x20] = 0x07
    with pytest.raises(HardwareError, match="0x07 after writing 0x57"):
        regs.write_one(manager_for(device), regs.BY_ADDRESS[0x20], 0x57)


def test_boot_clears_itself_and_is_waited_for():
    waits = []
    device = Device()
    result = regs.write_one(manager_for(device), regs.BY_ADDRESS[0x24], 0xC0,
                            sleep=waits.append)
    assert result["register"]["value"] == 0x40 and waits == [regs.BOOT_WAIT_S]
    device.stuck[0x24] = 0x00       # the other bits still have to match
    with pytest.raises(HardwareError, match="reads back"):
        regs.write_one(manager_for(device), regs.BY_ADDRESS[0x24], 0xC0,
                       sleep=waits.append)


def test_restore_after_bad_writes_puts_every_register_back():
    device = Device()
    manager = manager_for(device)
    for address, value in ((0x21, 0x08), (0x20, 0x08), (0x3E, 0x10),
                           (0x23, 0x71), (0x1E, 0x90)):
        regs.write_one(manager, regs.BY_ADDRESS[address], value)
    result = regs.restore(manager, CONFIG)
    expected = dict(app_register_values(CONFIG))
    expected.update({0x24: 0x40, 0x2E: 0x9F})
    assert result["restored"] == len(expected)
    for address, value in expected.items():
        assert device.accelerometer_read_register(0x19, address) == value


def test_restore_that_does_not_take_is_reported():
    device = Device()
    device.stuck[0x21] = 0x08
    with pytest.raises(HardwareError, match="CTRL_REG2 reads 0x08, not 0x00"):
        regs.restore(manager_for(device), CONFIG)


def test_restore_without_fifo_support_leaves_the_fifo_off():
    device = Device()
    device.accelerometer_fifo_configure = lambda *args, **kwargs: None
    assert regs.restore(manager_for(device), CONFIG)["restored"]
    assert device.accelerometer_read_register(0x19, 0x24) == 0


def test_the_fifo_is_read_once_in_the_present_scale_and_mode():
    device = Device()
    manager = manager_for(device)
    off = regs.read_fifo(manager)
    assert not off["fifo_on"] and off["samples"] == [] and off["mode"] == "bypass"
    regs.restore(manager, CONFIG)
    result = regs.read_fifo(manager)
    assert result["fifo_on"] and result["mode"] == "stream"
    assert result["level"] == 8 and len(result["samples"]) == 8
    assert result["samples"][0] == {"x_g": 0.0, "y_g": 0.0, "z_g": 1.0}
    assert result["full_scale_g"] == 2 and result["warnings"] == []
    for address, value in ((0x23, 0x7A), (0x21, 0x08), (0x20, 0x2F)):
        regs.write_one(manager, regs.BY_ADDRESS[address], value)
    result = regs.read_fifo(manager)
    assert result["operating_mode"] == "low_power"
    assert result["full_scale_g"] == 16
    assert result["samples"][0]["z_g"] == pytest.approx(0.96)
    assert len(result["warnings"]) == 2
    regs.write_one(manager, regs.BY_ADDRESS[0x20], 0x27)
    assert regs.read_fifo(manager)["operating_mode"] == "high_resolution"
    regs.write_one(manager, regs.BY_ADDRESS[0x23], 0x80)
    assert regs.read_fifo(manager)["operating_mode"] == "normal"


@pytest.mark.parametrize("source,level", [(0x40, 32), (0x20, 0), (0x85, 5)])
def test_the_fifo_level_follows_the_status_register(source, level):
    device = Device()
    device.accelerometer_fifo_configure(0x19)
    device.stuck[0x2F] = source
    assert regs.read_fifo(manager_for(device))["level"] == level


def test_a_fifo_that_cannot_be_read_is_an_error():
    device = Device()
    device.accelerometer_fifo_configure(0x19)
    device.stuck[0x2F] = 0x04
    device.accelerometer_read_fifo = lambda *args, **kwargs: None
    with pytest.raises(HardwareError, match="FIFO could not be read"):
        regs.read_fifo(manager_for(device))


@pytest.mark.parametrize("state", ["armed", "capturing"])
def test_a_capture_is_not_disturbed(state):
    manager = manager_for()
    manager.capture_state = state
    with pytest.raises(HardwareBusy, match="capture"):
        regs.snapshot(manager)


def test_busy_hardware_is_refused():
    device = Device()
    manager = manager_for(device)
    assert manager.reserve_accelerometer()      # as tracking does
    with pytest.raises(HardwareBusy, match="Accelerometer stream"):
        regs.write_one(manager, regs.BY_ADDRESS[0x20], 0x57)
    manager.release_accelerometer()
    manager.reserve_accelerometer("The I2C bus tool")
    with pytest.raises(HardwareBusy, match="I2C bus tool"):
        regs.snapshot(manager)
    manager.release_accelerometer()
    device.generator_status = lambda: Mock(running=True)
    with pytest.raises(HardwareBusy, match="signal generator"):
        regs.snapshot(manager)
    assert not device.writes and manager.hardware_owner is None


def test_a_device_without_a_sensor_is_refused():
    with pytest.raises(HardwareError, match="no accelerometer"):
        regs.snapshot(manager_for(object()))


def test_tracking_cannot_start_while_a_request_runs():
    device = Device()
    manager = manager_for(device)
    refused = []

    def probe():
        refused.append(not manager.reserve_accelerometer())
        return 0x19

    device.accelerometer_probe = probe
    regs.snapshot(manager)
    assert refused == [True]


def test_a_disconnect_stops_a_snapshot():
    device = Device()
    manager = manager_for(device)

    def probe():
        manager._owner_stop()
        return 0x19

    device.accelerometer_probe = probe
    with pytest.raises(HardwareBusy, match="disconnected"):
        regs.snapshot(manager)


def test_a_cleanup_failure_does_not_hide_the_result_and_cleanup_is_optional():
    device = Device()
    device.accelerometer_capture_cleanup = Mock(side_effect=OSError("gone"))
    assert regs.read_one(manager_for(device), regs.BY_ADDRESS[0x0F])
    device.accelerometer_capture_cleanup = None
    assert regs.read_one(manager_for(device), regs.BY_ADDRESS[0x0F])


def test_a_refused_wait_leaves_the_capture_lock_alone():
    manager = manager_for()
    with manager._cap_lock:
        assert not manager.reserve_accelerometer("x", wait=False)
    assert manager.reserve_accelerometer("x", wait=False)


def test_a_tracking_start_after_writes_configures_everything():
    """The worker's configure step undoes what the browser wrote."""
    device = Device()
    manager = manager_for(device)
    for address, value in ((0x21, 0x08), (0x3E, 0x10), (0x24, 0x40)):
        regs.write_one(manager, regs.BY_ADDRESS[address], value)
    device._lock = threading.Lock()
    AccelerometerService._configure(device, None, 0x19, CONFIG)
    for address, value in app_register_values(CONFIG):
        assert device.accelerometer_read_register(0x19, address) == value


def test_models_are_strict_about_the_allow_flag():
    assert regs.RegisterWriteRequest(value=1).allow_writes is False
    for bad in ({"value": 1, "allow_writes": "yes"}, {"value": 256},
                {"value": -1}, {"value": "1"}):
        with pytest.raises(ValidationError):
            regs.RegisterWriteRequest(**bad)


def test_routes_enforce_control_the_allow_flag_and_tracking():
    device = Device()
    manager = mil_api.capture_manager
    idle = patch.object(mil_api.accelerometer, "status",
                        return_value={"running": False})
    write = regs.RegisterWriteRequest(value=0x57, allow_writes=True)
    with idle, patch.object(manager, "require_device", return_value=device), \
            patch.object(mil_api, "require_control") as control:
        assert mil_api.mil_accelerometer_registers(False, "me")["registers"]
        assert mil_api.mil_accelerometer_register("0x0F", "me")["register"]
        assert control.call_count == 0
        mil_api.mil_accelerometer_registers(True, "me")
        mil_api.mil_accelerometer_register("0x26", "me")
        assert control.call_count == 2
        assert mil_api.mil_accelerometer_register_write(
            "0x20", write, "me")["written"] == 0x57
        assert mil_api.mil_accelerometer_registers_restore(
            regs.RestoreRequest(allow_writes=True), "me")["restored"]
        assert mil_api.mil_accelerometer_fifo_read("me")["fifo_on"]
        assert control.call_count == 5

        device.writes.clear()
        for call, status in (
                (lambda: mil_api.mil_accelerometer_register_write(
                    "0x20", regs.RegisterWriteRequest(value=1), "me"), 403),
                (lambda: mil_api.mil_accelerometer_registers_restore(
                    regs.RestoreRequest(), "me"), 403),
                (lambda: mil_api.mil_accelerometer_register_write(
                    "0x10", write, "me"), 422),
                (lambda: mil_api.mil_accelerometer_register("0x10", "me"),
                 422)):
            with pytest.raises(HTTPException) as raised:
                call()
            assert raised.value.status_code == status
        assert not device.writes
        device.fail_read = 0x07
        with pytest.raises(HTTPException) as raised:
            mil_api.mil_accelerometer_registers(False, "me")
        assert raised.value.status_code == 502
    with patch.object(mil_api.accelerometer, "status",
                      return_value={"running": True}), \
            patch.object(mil_api, "require_control"):
        for call in (lambda: mil_api.mil_accelerometer_registers(False, "me"),
                     lambda: mil_api.mil_accelerometer_register_write(
                         "0x20", write, "me"),
                     lambda: mil_api.mil_accelerometer_fifo_read("me")):
            with pytest.raises(HTTPException) as raised:
                call()
            assert raised.value.status_code == 409
    assert not device.writes


def test_the_adapter_never_turns_a_fault_into_a_value():
    adapter = ExistingHostAdapter()
    for call in (lambda: adapter.accelerometer_read_register(0x19, 0x20),
                 lambda: adapter.accelerometer_write_register(0x19, 0x20, 1)):
        with pytest.raises(HardwareError, match="not connected"):
            call()
    dev = Mock()
    adapter._dev = dev
    dev.accel_read_i2c.return_value = 0x33
    assert adapter.accelerometer_read_register(0x19, 0x0F) == 0x33
    dev.accel_read_i2c.return_value = None
    with pytest.raises(HardwareError, match="NACK"):
        adapter.accelerometer_read_register(0x19, 0x0F)
    dev.accel_write_i2c.return_value = True
    adapter.accelerometer_write_register(0x19, 0x20, 0x27)
    dev.accel_write_i2c.assert_called_with(0x20, 0x27, dev_addr=0x19)
    dev.accel_write_i2c.return_value = False
    with pytest.raises(HardwareError, match="did not acknowledge"):
        adapter.accelerometer_write_register(0x19, 0x20, 0x27)


def test_the_mock_sensor_reports_data_ready_only_when_running():
    device = MockDevice()
    assert device.accelerometer_read_register(0x19, 0x27) == 0
    device.accelerometer_write_register(0x19, 0x20, 0x27)
    assert device.accelerometer_read_register(0x19, 0x27) == 0x0F
