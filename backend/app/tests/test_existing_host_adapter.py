from types import SimpleNamespace
from unittest.mock import Mock, call
import itertools
import time
import threading

import numpy as np
import pytest

from driver.spi_protocol import GEN_FLAG_SPI_TEST
from app.capture.session import CaptureSettings
from app.hardware.device_models import GeneratorConfig
from app.hardware.base import HardwareError
from app.hardware.existing_host_adapter import (
    DIGITAL_NARROW_LOGICAL_SAMPLES,
    DIGITAL_SDRAM_WORDS,
    ExistingHostAdapter,
    _MAX6675_FRAME_SYMBOLS,
    _MAX6675_PRECHARGE_FRAME_SYMBOLS,
    _MAX6675_PRECHARGED_FRAME_SYMBOLS,
    _MAX6675_TWO_PIN_FRAME_SYMBOLS,
)
from app.triggers.hardware_support import to_register_config, to_register_mask
from app.hardware.base import NoTriggerError
from unittest.mock import patch


class FakeSpi:
    def flush(self):
        pass


class FakePkt:
    def __init__(self):
        self.arm_capture = Mock(return_value=0x10)
        self.transaction = Mock(return_value=(0, 0, b""))
        self.ack_capture_done = Mock(return_value=True)
        self.get_status = Mock(return_value={
            "capture_seq": 42,
            "producer_index": 4096,
            "oldest_index": 1024,
            "overrun_count": 0,
        })


class FakeHostDevice:
    def __init__(self):
        self.sample_clk = 200_000_000
        self.sys_clk = 100_000_000
        self.debug_ch0_enabled = False
        self._raw_flags = 0
        self.fast_mode_enabled = False
        self.spi = FakeSpi()
        self.pkt = FakePkt()
        self.capture = Mock(return_value=b"\x01\x00" * 2048)
        self.reset = Mock()
        self.set_analog_config = Mock()
        self.raw_mode = Mock(side_effect=self._raw_mode)
        self.open = Mock()
        self.close = Mock()
        self.set_bitbang_pwm = Mock()
        self.set_live_gen = Mock()
        self.clear_live_gen = Mock()
        self.live_gen_active = False
        self.finish_orphan_loop = Mock(return_value=False)
        self.actual_symbol_rate = lambda rate: self.sys_clk / (self._uart_baud_div(rate) + 1.25)
        self._uart_baud_div = lambda rate: max(1, int(round(self.sys_clk / max(1, int(rate)) - 1.25)))
        self._gen_div_width = 16
        self.gen_div_mask = 0xFFFF
        self.set_readback_compression = Mock()
        self.set_packed_mode = Mock()
        self.set_schmitt = Mock()
        self._write_capture_config = Mock()
        self.read_capture_range = Mock(return_value=b"\x01\x00" * 2048)
        self.ack_capture_done = self.pkt.ack_capture_done
        self.get_metadata = Mock(return_value=b"\x12\x34")
        self._readback_codec = Mock(return_value="raw")
        self.configure_pattern_trigger = Mock()
        self.dropped_samples = None
        self.read_dropped_samples = Mock(return_value=7)
        self.consume_stream_gap = Mock(return_value=False)

    @property
    def raw_flags(self):
        return self._raw_flags

    @raw_flags.setter
    def raw_flags(self, value):
        self._raw_flags = value

    def _raw_mode(self, enable):
        assert enable is False
        self._raw_flags = 0

    def flush(self):
        self.spi.flush()


class RecordingLock:
    def __init__(self):
        self.enter_count = 0
        self.exit_count = 0

    def __enter__(self):
        self.enter_count += 1
        return self

    def __exit__(self, exc_type, exc, tb):
        self.exit_count += 1
        return False


def test_measured_safe_deep_digital_capture_uses_finite_sdram_path():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()

    result = adapter.capture(CaptureSettings(
        sample_rate=14_000_000,
        num_samples=2048,
        enabled_digital=list(range(16)),
    ))

    dev = adapter._dev
    dev.capture.assert_called_once()
    dev.read_capture_range.assert_not_called()
    assert len(result.digital) == 2048


def test_high_rate_single_shot_deep_digital_is_allowed():
    # Single-shot deep SDRAM capture is validated clean to the full sample clock
    # (open-page write path + producer-done completion), so a 100 MHz / 2048-word
    # capture is no longer blocked and produces no error-level finding.
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    settings = CaptureSettings(
        sample_rate=100_000_000,
        num_samples=2048,
        enabled_digital=list(range(16)),
    )

    findings = adapter.validate_settings(settings)
    assert not any(f["level"] == "error" for f in findings)

    adapter.capture(settings)
    adapter._dev.capture.assert_called_once()


def test_rolling_boundary_repair_reports_ring_overrun_warning_when_called_directly():
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    dev.pkt.get_status = Mock(return_value={
        "capture_seq": 42,
        "producer_index": 4096,
        "oldest_index": 1024,
        "overrun_count": 3,
    })
    adapter._dev = dev

    _, start_sample = adapter._rolling_single_shot_capture(
        dev, rate=100_000_000, nsamp=2048, progress=None,
        stop_evt=None)

    assert start_sample == 2048
    assert adapter._last_rolling_status["overrun_count"] == 3


def test_200mhz_single_shot_deep_digital_capture_uses_finite_sdram_path():
    # 200 MHz single-shot deep capture is now allowed: it streams through the
    # finite SDRAM path (dev.capture), not the rolling ring read-back.
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    settings = CaptureSettings(
        sample_rate=200_000_000,
        num_samples=2048,
        enabled_digital=list(range(16)),
    )

    findings = adapter.validate_settings(settings)
    assert not any(f["level"] == "error" for f in findings)

    result = adapter.capture(settings)
    adapter._dev.capture.assert_called_once()
    adapter._dev.read_capture_range.assert_not_called()
    assert len(result.digital) == 2048


@pytest.mark.parametrize("mode", ["rolling", "continuous"])
def test_live_digital_rejects_rates_above_the_ceiling(mode):
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    settings = CaptureSettings(
        mode=mode, auto_rearm=True, sample_rate=2_000_000, num_samples=1024,
        enabled_digital=list(range(16)))

    errors = [f for f in adapter.validate_settings(settings)
              if f["level"] == "error"]
    assert len(errors) == 1
    assert "exceeds the 1.5 MHz limit" in errors[0]["message"]
    assert "16-channel digital" in errors[0]["message"]
    assert "single-shot" in errors[0]["message"]


@pytest.mark.parametrize("rate", [10_000, 500_000, 1_000_000, 1_250_000, 1_500_000])
def test_live_digital_accepts_rates_up_to_the_ceiling(rate):
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    settings = CaptureSettings(
        mode="rolling", auto_rearm=True, sample_rate=rate, num_samples=1024)
    assert not [f for f in adapter.validate_settings(settings)
                if f["level"] == "error"]


def test_live_narrow_ceiling_is_24_megahertz():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    ok = CaptureSettings(mode="digital_narrow", sample_rate=24_000_000,
                         num_samples=1024, enabled_digital=[0])
    assert not [f for f in adapter.validate_settings(ok)
                if f["level"] == "error"]
    bad = ok.model_copy(update={"sample_rate": 25_000_000})
    errors = [f for f in adapter.validate_settings(bad)
              if f["level"] == "error"]
    assert len(errors) == 1
    assert "exceeds the 24 MHz limit" in errors[0]["message"]
    assert "one-channel narrow digital" in errors[0]["message"]


@pytest.mark.parametrize("settings", [
    # single-shot stays clean to the full sample clock
    CaptureSettings(mode="single", sample_rate=200_000_000, num_samples=1024),
    # a bounded (non-auto-rearm) rolling capture is not a Live stream
    CaptureSettings(mode="rolling", sample_rate=50_000_000, num_samples=1024),
    # packed MSO runs through repeated captures
    CaptureSettings(mode="continuous", auto_rearm=True, packed_mode=True,
                    sample_rate=100_000_000, num_samples=1024),
])
def test_rate_ceiling_does_not_apply_outside_live_digital(settings):
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    assert adapter._live_rate_ceiling(settings) is None
    assert not [f for f in adapter.validate_settings(settings)
                if f["level"] == "error"]


def test_bounded_rolling_capture_at_high_rate_still_works():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    settings = CaptureSettings(
        mode="rolling", sample_rate=50_000_000, num_samples=1024,
        enabled_digital=list(range(16)))

    result = adapter.capture(settings)

    adapter._dev.capture.assert_called_once()
    adapter._dev.read_capture_range.assert_not_called()
    assert result.divider == 3
    assert len(result.digital) == 2048


def test_rolling_boundary_repair_uses_absolute_sample_index():
    adapter = ExistingHostAdapter()
    samples = np.array([0x1234, 0x1235, 0x1234], dtype="<u2")

    fixed, repaired = adapter._repair_rolling_boundary_glitches(
        samples.tobytes(), start_sample=255)

    assert repaired == 1
    assert np.frombuffer(fixed, dtype="<u2").tolist() == [0x1234, 0x1234, 0x1234]


def test_small_single_capture_uses_bram_limit_1024():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()

    result = adapter.capture(CaptureSettings(
        sample_rate=100_000_000,
        num_samples=1024,
        enabled_digital=list(range(16)),
    ))

    dev = adapter._dev
    dev.capture.assert_called_once()
    assert dev.fast_mode_enabled is True
    assert len(result.digital) == 2048


def test_real_hardware_capabilities_advertise_200mhz_digital_sampling():
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    dev.image_generation = 4
    dev.has_true_read_data = True
    dev.has_drop_counter = True
    dev.rle_flush_fixed = True
    dev.continuous_no_host_loss = True
    dev.narrow_no_loss = True
    dev.narrow_lanes = True
    dev.packed_analog_only = True
    dev.gen_capture_unlimited = True
    dev.read_compensation_active = True
    adapter._dev = dev

    caps = adapter.get_capabilities()

    assert caps.max_sample_rate == 200_000_000
    assert caps.sample_clk_hz == 200_000_000
    assert caps.max_samples == DIGITAL_SDRAM_WORDS
    assert caps.image_generation == 4
    assert caps.read_compensation_active is True
    assert caps.image_features == {
        "has_true_read_data": True,
        "has_drop_counter": True,
        "rle_flush_fixed": True,
        "continuous_no_host_loss": True,
        "narrow_no_loss": True,
        "narrow_lanes": True,
        "packed_analog_stream": True,
        "fast_adc": False,
        "packed_pair": False,
        "gen_capture_unlimited": True,
    }
    assert any("64 Mbit SDRAM" in note for note in caps.notes)
    # the analog note follows the image: this one predates the generation-7 ADC
    assert any("24,850 S/s per lane" in note and "49,700 frames/s" in note
               for note in caps.notes)
    adapter._dev.image_generation = 9
    notes = adapter.get_capabilities().notes
    assert any("248,020 S/s per lane" in note and "496,040 frames/s" in note
               for note in notes)
    assert caps.generator_protocols == ["uart", "rs485", "i2c", "spi", "swd", "bitbang"]


def test_adapter_capabilities_report_unknown_image_without_a_device():
    caps = ExistingHostAdapter().get_capabilities()
    assert caps.image_generation is None
    assert caps.read_compensation_active is False
    assert caps.image_features == {
        "has_true_read_data": False,
        "has_drop_counter": False,
        "rle_flush_fixed": False,
        "continuous_no_host_loss": False,
        "narrow_no_loss": False,
        "narrow_lanes": False,
        "packed_analog_stream": False,
        "fast_adc": False,
        "packed_pair": False,
        "gen_capture_unlimited": False,
    }


def test_real_route_accepts_gpio_spi_cs_and_miso_requests():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()

    adapter.validate_generator_config(
        GeneratorConfig(protocol="spi", extra={"cs_pin": 7}))
    adapter.validate_generator_config(
        GeneratorConfig(protocol="spi", extra={"miso_pin": 6}))


def test_generator_config_rejects_pins_outside_0_25():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()

    with pytest.raises(HardwareError,
                       match=r"RS-485 DE pin must be a physical pin in range 0\.\.25"):
        adapter.validate_generator_config(
            GeneratorConfig(protocol="rs485", extra={"de_pin": 26}))
    with pytest.raises(HardwareError,
                       match=r"SPI CS pin must be a physical pin in range 0\.\.25"):
        adapter.validate_generator_config(
            GeneratorConfig(protocol="spi", extra={"cs_pin": -1}))
    with pytest.raises(HardwareError,
                       match=r"SPI MISO pin must be a physical pin in range 0\.\.25"):
        adapter.validate_generator_config(
            GeneratorConfig(protocol="spi", extra={"miso_pin": 26}))
    # boundary pins 0 and 25 are valid
    adapter.validate_generator_config(
        GeneratorConfig(protocol="spi", extra={"cs_pin": 0, "miso_pin": 25}))


def test_generator_config_rejects_capture_channel_outside_0_15():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()

    with pytest.raises(HardwareError,
                       match=r"SPI miso_capture_channel must be in range 0\.\.15"):
        adapter.validate_generator_config(
            GeneratorConfig(protocol="spi",
                            extra={"miso_capture_channel": 16}))
    with pytest.raises(HardwareError,
                       match=r"SPI cs_capture_channel must be in range 0\.\.15"):
        adapter.validate_generator_config(
            GeneratorConfig(protocol="spi",
                            extra={"cs_capture_channel": -1}))
    # boundary capture channels are valid
    adapter.validate_generator_config(
        GeneratorConfig(protocol="spi",
                        extra={"cs_capture_channel": 0,
                               "miso_capture_channel": 15}))


def test_generator_config_rejects_rs485_de_equal_to_a_or_b():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()

    with pytest.raises(HardwareError,
                       match="RS-485 DE pin must differ from A and B pins"):
        adapter.validate_generator_config(
            GeneratorConfig(protocol="rs485", tx_pin=2, scl_pin=1,
                            extra={"de_pin": 2}))
    with pytest.raises(HardwareError,
                       match="RS-485 DE pin must differ from A and B pins"):
        adapter.validate_generator_config(
            GeneratorConfig(protocol="rs485", tx_pin=2, scl_pin=1,
                            extra={"de_pin": 1}))
    adapter.validate_generator_config(
        GeneratorConfig(protocol="rs485", tx_pin=2, scl_pin=1,
                        extra={"de_pin": 3}))


def test_generator_config_rejects_spi_cs_miso_equal_to_mosi_sclk():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()

    with pytest.raises(HardwareError,
                       match="SPI CS/MISO pins must differ from MOSI and SCLK pins"):
        adapter.validate_generator_config(
            GeneratorConfig(protocol="spi", tx_pin=5, scl_pin=4,
                            extra={"cs_pin": 5}))
    with pytest.raises(HardwareError,
                       match="SPI CS/MISO pins must differ from MOSI and SCLK pins"):
        adapter.validate_generator_config(
            GeneratorConfig(protocol="spi", tx_pin=5, scl_pin=4,
                            extra={"miso_pin": 4}))
    adapter.validate_generator_config(
        GeneratorConfig(protocol="spi", tx_pin=5, scl_pin=4,
                        extra={"cs_pin": 7, "miso_pin": 6}))


def test_generator_config_rejects_duplicate_cs_miso_capture_channels():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()

    with pytest.raises(HardwareError,
                       match="SPI CS/MISO capture channels must differ"):
        adapter.validate_generator_config(
            GeneratorConfig(protocol="spi",
                            extra={"cs_capture_channel": 14,
                                   "miso_capture_channel": 14}))
    adapter.validate_generator_config(
        GeneratorConfig(protocol="spi",
                        extra={"cs_capture_channel": 14,
                               "miso_capture_channel": 15}))


def test_generator_config_rejects_features_not_routed_by_firmware(monkeypatch):
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    caps = adapter.get_capabilities().model_copy(deep=True)
    for route in caps.generator_routes:
        if route.protocol == "spi":
            route.features = [f for f in route.features
                              if f not in ("cs", "miso")]
        elif route.protocol == "rs485":
            route.features = [f for f in route.features if f != "de_pin"]
        elif route.protocol == "swd":
            route.features = [f for f in route.features
                              if f != "transaction_capture"]
    monkeypatch.setattr(adapter, "get_capabilities", lambda: caps)

    with pytest.raises(HardwareError,
                       match="SPI CS output is not routed by the connected "
                             "device firmware"):
        adapter.validate_generator_config(
            GeneratorConfig(protocol="spi", extra={"cs_pin": 7}))
    with pytest.raises(HardwareError,
                       match="SPI MISO output is not routed by the connected "
                             "device firmware"):
        adapter.validate_generator_config(
            GeneratorConfig(protocol="spi", extra={"miso_pin": 6}))
    with pytest.raises(HardwareError,
                       match="a separate RS-485 DE pin is not routed by the "
                             "connected device firmware"):
        adapter.validate_generator_config(
            GeneratorConfig(protocol="rs485", extra={"de_pin": 2}))
    with pytest.raises(HardwareError,
                       match="SWD transaction capture is not routed by the "
                             "connected device firmware"):
        adapter.validate_generator_config(GeneratorConfig(protocol="swd"))
    # declining the optional capture target validates without the feature
    adapter.validate_generator_config(
        GeneratorConfig(protocol="swd",
                        extra={"capture_target_response": False}))


def test_adapter_is_not_connected_until_its_metadata_is_read(monkeypatch):
    # /api/status asks is_connected() then get_metadata(); answering True
    # half way through connect() made the status poll fail with a 502.
    import app.hardware.existing_host_adapter as module
    seen = []

    class SlowOpen(FakeHostDevice):
        def __init__(self):
            super().__init__()
            self.open = lambda: seen.append(adapter.is_connected())

    class DriverModule:
        OLSDeviceSPI = SlowOpen

    monkeypatch.setattr(module, "import_host_driver",
                        lambda: (DriverModule, object()))
    adapter = ExistingHostAdapter()
    adapter.connect()
    assert seen == [False]
    assert adapter.is_connected() is True


def test_adapter_connect_disconnect_and_unavailable_metadata(monkeypatch):
    import app.hardware.existing_host_adapter as module

    class DriverModule:
        OLSDeviceSPI = FakeHostDevice

        @staticmethod
        def find_spi_device():
            return True

    monkeypatch.setattr(module, "import_host_driver",
                        lambda: (DriverModule, object()))
    assert module.hardware_available() is True
    adapter = ExistingHostAdapter()
    meta = adapter.connect()
    assert meta.mock is False
    assert adapter.is_connected() is True
    assert adapter.get_metadata().device_name == "MAX1000 OLS Logic Analyzer"
    adapter.disconnect()
    assert adapter.is_connected() is False

    class BrokenDriver:
        @staticmethod
        def find_spi_device():
            raise RuntimeError("driver unavailable")

    monkeypatch.setattr(module, "import_host_driver",
                        lambda: (BrokenDriver, object()))
    assert module.hardware_available() is False


def test_adapter_generator_status_self_test_debug_and_validation():
    adapter = ExistingHostAdapter()
    assert adapter.self_test()["passed"] is False
    dev = FakeHostDevice()
    dev.pkt.get_status.return_value = {"gen_busy": False, "capture_seq": 0}
    adapter._dev = dev
    status = adapter.generator_status()
    assert status.supported and status.busy is False
    checks = adapter.self_test()
    assert checks["passed"] is True
    debug = adapter.get_debug_info()
    assert debug.raw_metadata == "1234"
    assert debug.extra["readback_codec"] == "raw"
    with pytest.raises(HardwareError, match="not supported"):
        adapter.generator_configure(type("Cfg", (), {"protocol": "can"})())


def test_adapter_generator_start_and_capture_protocol_failures():
    adapter = ExistingHostAdapter()
    with pytest.raises(HardwareError, match="not connected"):
        adapter.generator_start()
    dev = FakeHostDevice()
    dev.send_uart = Mock()
    dev.send_rs485 = Mock()
    dev.i2c_read_setup = Mock()
    dev.start_gen = Mock()
    adapter._dev = dev
    with pytest.raises(HardwareError, match="not configured"):
        adapter.generator_start()
    from app.hardware.device_models import GeneratorConfig
    for protocol in ("uart", "rs485", "i2c"):
        cfg = GeneratorConfig(protocol=protocol, data_hex="41")
        adapter.generator_configure(cfg)
        dev.clear_live_gen.reset_mock()
        adapter.generator_start()
        # or the next capture would start a loop that was armed before
        dev.clear_live_gen.assert_called_once_with()
    adapter.generator_configure(GeneratorConfig(protocol="spi", data_hex="41"))
    with pytest.raises(HardwareError, match=r"requires 'Send \+ capture'"):
        adapter.generator_start()
    adapter.generator_stop()


def test_adapter_live_generator_uart_uses_repeating_pattern():
    from app.hardware.device_models import GeneratorConfig
    from app.hardware.existing_host_adapter import ExistingHostAdapter

    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    dev.send_uart = Mock()
    dev.send_rs485 = Mock()
    adapter._dev = dev
    adapter.generator_configure(GeneratorConfig(
        protocol="uart", data_hex="55", baud=1200, tx_pin=3))
    adapter.generator_start(live=True)
    # Live mode must NOT take the one-shot path.
    dev.send_uart.assert_not_called()
    dev.send_rs485.assert_not_called()
    dev.set_live_gen.assert_called_once()
    kwargs = dev.set_live_gen.call_args.kwargs
    assert kwargs["packed_symbols"]
    assert kwargs["symbol_rate"] == 1200
    assert kwargs["tx_pin"] == 3


def test_adapter_live_generator_rs485_adds_pair_flag():
    from app.hardware.device_models import GeneratorConfig
    from app.hardware.existing_host_adapter import ExistingHostAdapter
    from driver.spi_protocol import GEN_FLAG_RS485_PAIR

    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    dev.send_rs485 = Mock()
    adapter._dev = dev
    adapter.generator_configure(GeneratorConfig(
        protocol="rs485", data_hex="55", baud=9600,
        tx_pin=3, scl_pin=1))
    adapter.generator_start(live=True)
    dev.send_rs485.assert_not_called()
    kwargs = dev.set_live_gen.call_args.kwargs
    assert kwargs["tx_pin"] == 3
    assert kwargs["scl_pin"] == 1
    assert kwargs["flags"] == GEN_FLAG_RS485_PAIR


def test_adapter_live_generator_bitbang_packs_symbols():
    from app.hardware.device_models import GeneratorConfig
    from app.hardware.existing_host_adapter import ExistingHostAdapter

    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    dev.send_raw_symbols = Mock()
    adapter._dev = dev
    adapter.generator_configure(GeneratorConfig(
        protocol="bitbang", baud=100_000, tx_pin=3, scl_pin=1,
        extra={"preset": "square", "count": 32}))
    adapter.generator_start(live=True)
    dev.send_raw_symbols.assert_not_called()
    args, kwargs = dev.set_live_gen.call_args
    assert args[0]  # packed symbols passed positionally
    assert kwargs["symbol_rate"] == 100_000
    assert kwargs["tx_pin"] == 3
    # Without this flag the pin mux leaves the second output floating.
    assert kwargs["flags"] == GEN_FLAG_SPI_TEST


@pytest.mark.parametrize("scl_pin,expected", [(1, 0x02), (3, 0), (None, 0)])
def test_second_output_is_enabled_only_with_a_pin_of_its_own(scl_pin, expected):
    from app.hardware.existing_host_adapter import ExistingHostAdapter

    dev = Mock()
    assert ExistingHostAdapter._second_output_flags(dev, 3, scl_pin) == expected
    # A chip-select left from an earlier capture must not be driven with it.
    assert dev._aux_pins.called == bool(expected)


@pytest.mark.parametrize("protocol", ["i2c", "spi", "swd"])
def test_adapter_live_generator_unsupported_protocol(protocol):
    from app.hardware.device_models import GeneratorConfig
    from app.hardware.existing_host_adapter import ExistingHostAdapter

    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    adapter._dev = dev
    adapter.generator_configure(GeneratorConfig(
        protocol=protocol, data_hex="41", baud=400_000))
    with pytest.raises(HardwareError, match="cannot stream standalone"):
        adapter.generator_start(live=True)


def test_adapter_generator_stop_clears_live_gen():
    from app.hardware.device_models import GeneratorConfig
    from app.hardware.existing_host_adapter import ExistingHostAdapter

    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    adapter._dev = dev
    adapter.generator_configure(GeneratorConfig(
        protocol="uart", data_hex="55", baud=1200, tx_pin=3))
    adapter.generator_start(live=True)
    assert dev.set_live_gen.called
    adapter.generator_stop()
    dev.clear_live_gen.assert_called_once()


def test_adapter_generator_status_reports_live_gen_running():
    from app.hardware.device_models import GeneratorConfig
    from app.hardware.existing_host_adapter import ExistingHostAdapter

    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    dev.pkt.get_status = Mock(return_value={"gen_busy": False})
    adapter._dev = dev
    adapter.generator_configure(GeneratorConfig(protocol="uart", baud=115200))
    # The FPGA busy bit is not set until the first capture re-kick; an armed
    # repeating pattern must still report as running.
    assert adapter.generator_status().running is False
    dev.live_gen_active = True
    assert adapter.generator_status().running is True
    dev.live_gen_active = False
    assert adapter.generator_status().running is False


def test_adapter_generator_status_reports_actual_rate_and_floor():
    from app.hardware.device_models import GeneratorConfig
    from app.hardware.existing_host_adapter import ExistingHostAdapter

    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()  # sys_clk = 100 MHz
    adapter._dev = dev
    adapter.generator_configure(GeneratorConfig(protocol="uart", baud=9600))
    st = adapter.generator_status()
    assert st.actual_symbol_rate == pytest.approx(
        100_000_000 / (dev._uart_baud_div(9600) + 1.25))
    assert st.below_floor is False
    adapter.generator_configure(GeneratorConfig(protocol="uart", baud=1000))
    st = adapter.generator_status()
    assert st.below_floor is True
    # I2C reports no symbol rate (different divider model).
    adapter.generator_configure(GeneratorConfig(protocol="i2c", baud=100_000))
    assert adapter.generator_status().actual_symbol_rate is None


def test_adapter_capture_recovery_and_trigger_configuration():
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    dev.capture.side_effect = RuntimeError("boom")
    adapter._dev = dev
    with pytest.raises(HardwareError, match="Capture failed"):
        adapter.capture(CaptureSettings(num_samples=1024))
    assert dev.reset.called

    settings = CaptureSettings(num_samples=1024)
    settings.trigger.type = "uart_byte"
    settings.trigger.value = 0x55
    dev.trigger_decode = Mock()
    adapter._build_trigger(settings)
    dev.trigger_decode.assert_called_once()


def test_adapter_rolling_helpers_cover_repair_and_abort_paths():
    adapter = ExistingHostAdapter()
    raw = np.array([0, 1, 0], dtype="<u2").tobytes()
    assert adapter._repair_rolling_boundary_glitches(raw, 0) == (raw, 0)
    assert adapter._repair_rolling_boundary_glitches(b"x", 0) == (b"x", 0)
    dev = FakeHostDevice()
    dev.pkt.arm_capture.return_value = -1
    adapter._dev = dev
    assert adapter._rolling_single_shot_capture(dev, rate=1e6, nsamp=8,
                                                progress=None, stop_evt=None) == (b"", 0)


def test_adapter_rolling_progress_short_read_and_abort_failures():
    import app.hardware.existing_host_adapter as module
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    progress = Mock()
    data, start = adapter._rolling_single_shot_capture(
        dev, rate=100_000_000, nsamp=2048, progress=progress, stop_evt=None)
    assert len(data) == 4096 and start == 2048 and progress.called
    dev = FakeHostDevice(); dev.read_capture_range.return_value = b""
    with pytest.raises(HardwareError, match="returned 0 samples"):
        adapter._rolling_single_shot_capture(dev, rate=100_000_000, nsamp=2048,
                                              progress=Mock(), stop_evt=None)
    dev = FakeHostDevice(); dev.pkt.transaction.side_effect = RuntimeError("abort failed")
    result, _ = adapter._rolling_single_shot_capture(
        dev, rate=100_000_000, nsamp=2048, progress=Mock(), stop_evt=None)
    assert len(result) == 4096
    stop = threading.Event(); stop.set()
    assert adapter._rolling_single_shot_capture(
        FakeHostDevice(), rate=100_000_000, nsamp=2048, progress=None,
        stop_evt=stop) == (b"", 0)


def test_adapter_remaining_capture_and_recovery_branches(monkeypatch):
    import app.hardware.existing_host_adapter as module
    adapter = ExistingHostAdapter()
    with pytest.raises(HardwareError, match="Device not connected"):
        list(adapter.stream_capture(CaptureSettings(mode="digital_narrow")))
    dev = FakeHostDevice(); adapter._dev = dev
    with pytest.raises(HardwareError, match="timed out"):
        monkeypatch.setattr(module.time, "time", Mock(side_effect=[0, 10]))
        dev.pkt.get_status.return_value = {}
        adapter._rolling_single_shot_capture(dev, rate=1e6, nsamp=8,
                                             progress=None, stop_evt=None)
    monkeypatch.undo()
    odd = np.array([0x1234, 0x1235, 0x1234], dtype="<u2").tobytes() + b"x"
    fixed, repaired = adapter._repair_rolling_boundary_glitches(odd, 255)
    assert repaired == 1 and fixed.endswith(b"x")
    adapter._dev = None; adapter._recover_after_failed_capture()
    dev = FakeHostDevice(); dev.set_analog_config.side_effect = RuntimeError("analog fail")
    dev.close.side_effect = RuntimeError("reopen fail"); adapter._dev = dev
    adapter._recover_after_failed_capture()


def test_adapter_generator_capture_unknown_empty_and_progress_paths():
    from app.hardware.device_models import GeneratorConfig
    adapter = ExistingHostAdapter(); dev = FakeHostDevice(); adapter._dev = dev
    unknown = GeneratorConfig.model_construct(protocol="can", data_hex="41", baud=1,
                                              tx_pin=0, scl_pin=1)
    with pytest.raises(HardwareError, match="not supported"):
        adapter.capture_with_generator(CaptureSettings(num_samples=8), unknown)
    dev.capture_with_gen = Mock(return_value=b"")
    with pytest.raises(HardwareError, match="no data"):
        adapter.capture_with_generator(CaptureSettings(num_samples=8),
                                       GeneratorConfig(protocol="uart"))
    def capture(**kwargs):
        kwargs["progress_cb"](None, 4, 8)
        return b"\x01\x00" * 4
    dev.capture_with_gen = Mock(side_effect=capture)
    progress = Mock()
    adapter.capture_with_generator(CaptureSettings(num_samples=4),
                                    GeneratorConfig(protocol="uart"), progress=progress)
    progress.assert_called_once_with(4, 8, "capturing")


def test_adapter_normalizes_driver_progress_payload_before_backend_callback():
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    adapter._dev = dev

    def capture(**kwargs):
        kwargs["progress_cb"](b"\x01\x00" * 4, 4, 8)
        return b"\x01\x00" * 4

    dev.capture = Mock(side_effect=capture)
    progress = Mock()

    adapter.capture(
        CaptureSettings(mode="single", sample_rate=1_000_000, num_samples=4),
        progress=progress,
    )

    progress.assert_called_once_with(4, 8, "capturing")


def test_adapter_analog_and_mixed_strategies_decode_wire_frames():
    from driver.wire_format import MODE_ANALOG_FAST, MODE_ANALOG_ALL, MODE_MIXED, payload_to_wire
    adapter = ExistingHostAdapter(); dev = FakeHostDevice(); adapter._dev = dev
    fast_payload = bytes([0x23, 0x01])
    dev.capture.return_value = payload_to_wire(fast_payload, MODE_ANALOG_FAST)
    fast = adapter.capture(CaptureSettings(mode="analog", num_samples=1,
                                           analog_enabled=True))
    assert fast.digital is None and "a1" in fast.analog
    all_payload = bytes(range(12))
    dev.capture.return_value = payload_to_wire(all_payload, MODE_ANALOG_ALL)
    all_result = adapter.capture(CaptureSettings(mode="analog_all", num_samples=1,
                                                 analog_enabled=True))
    assert all_result.digital is None and all_result.analog

    mixed_payload = bytes([0x34, 0x12]) + bytes(range(12))
    dev.capture.return_value = payload_to_wire(mixed_payload, MODE_MIXED)
    mixed = adapter.capture(CaptureSettings(mode="mixed", num_samples=1,
                                            analog_enabled=True))
    assert mixed.digital.tolist() == [0x1234] and mixed.analog


@pytest.mark.parametrize("mode", ["analog", "analog_all", "mixed"])
def test_adapter_analog_strategies_report_empty_and_incomplete_frames(mode):
    adapter = ExistingHostAdapter(); dev = FakeHostDevice(); adapter._dev = dev
    dev.capture.return_value = b""
    with pytest.raises(HardwareError, match="returned 0 bytes"):
        adapter.capture(CaptureSettings(mode=mode, num_samples=1, analog_enabled=True))
    dev.capture.return_value = b"\x00"
    with pytest.raises(HardwareError, match="no complete frames"):
        adapter.capture(CaptureSettings(mode=mode, num_samples=1, analog_enabled=True))


def test_adapter_remaining_error_and_diagnostic_branches(monkeypatch):
    import app.hardware.existing_host_adapter as module
    monkeypatch.setattr(module, "import_host_driver",
                        lambda: (_ for _ in ()).throw(RuntimeError("no driver")))
    assert module.hardware_available() is False
    adapter = ExistingHostAdapter()
    with pytest.raises(HardwareError, match="only implemented"):
        list(adapter.stream_capture(CaptureSettings(mode="single")))
    adapter._dev = FakeHostDevice()
    adapter._dev.capture.side_effect = HardwareError("expected")
    with pytest.raises(HardwareError, match="expected"):
        adapter.capture(CaptureSettings(mode="single", num_samples=4))
    monkeypatch.setattr(adapter, "_strategy_for", lambda _: None)
    with pytest.raises(HardwareError, match="No capture strategy"):
        adapter.capture(CaptureSettings(mode="single", num_samples=4))
    adapter._dev.pkt.get_status.side_effect = RuntimeError("status lost")
    assert adapter.generator_status().busy is False
    debug = adapter.get_debug_info()
    assert "status lost" in debug.last_error
    adapter._dev.get_metadata.side_effect = RuntimeError("meta lost")
    adapter._dev.pkt.get_status.side_effect = RuntimeError("status lost")
    result = adapter.self_test()
    assert result["passed"] is False
    adapter._dev = None
    with pytest.raises(HardwareError, match="not connected"):
        adapter.capture_with_generator(CaptureSettings(), type("Cfg", (), {"protocol": "uart"})())
    for i in range(501):
        adapter._log(str(i))
    assert len(adapter._command_log) < 500


def test_adapter_strategy_and_disconnect_exception_branches():
    adapter = ExistingHostAdapter()
    assert adapter._strategy_for(type("Settings", (), {"mode": "unknown"})()) is None
    adapter._dev = FakeHostDevice()
    adapter._dev.close.side_effect = RuntimeError("close failed")
    adapter.disconnect()
    assert adapter.is_connected() is False
    adapter.generator_stop()


def test_adapter_connect_failure_closes_partial_device(monkeypatch):
    import app.hardware.existing_host_adapter as module

    class FailingDevice(FakeHostDevice):
        def __init__(self):
            super().__init__()
            self.open.side_effect = RuntimeError("open failed")

    class DriverModule:
        OLSDeviceSPI = FailingDevice

    monkeypatch.setattr(module, "import_host_driver",
                        lambda: (DriverModule, object()))
    adapter = ExistingHostAdapter()
    with pytest.raises(HardwareError, match="Failed to open/reset"):
        adapter.connect()
    assert adapter._dev is None
    assert adapter.is_connected() is False


def test_adapter_connect_tolerates_metadata_failure_and_close_failure(monkeypatch):
    import app.hardware.existing_host_adapter as module
    class Device(FakeHostDevice):
        def __init__(self):
            super().__init__()
            self.get_metadata.side_effect = RuntimeError("metadata unavailable")
            self.reset.side_effect = [None]
    class Driver:
        OLSDeviceSPI = Device
    monkeypatch.setattr(module, "import_host_driver", lambda: (Driver, object()))
    adapter = ExistingHostAdapter(); meta = adapter.connect()
    assert meta.firmware_version == "unknown"
    adapter._dev.close.side_effect = RuntimeError("close failed")
    adapter.disconnect()
    assert not adapter.is_connected()

    class Broken(Device):
        def __init__(self):
            super().__init__(); self.reset.side_effect = RuntimeError("reset failed")
            self.close.side_effect = RuntimeError("close failed")
    class BrokenDriver: OLSDeviceSPI = Broken
    monkeypatch.setattr(module, "import_host_driver", lambda: (BrokenDriver, object()))
    with pytest.raises(HardwareError, match="reset failed"):
        ExistingHostAdapter().connect()


@pytest.mark.parametrize("protocol", ["uart", "rs485", "i2c", "spi"])
def test_adapter_generator_capture_protocol_matrix(protocol):
    from app.hardware.device_models import GeneratorConfig

    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    dev.capture_with_gen = Mock(return_value=b"\x01\x00" * 8)
    dev.set_pin_map = Mock()
    dev.start_gen = Mock()
    adapter._dev = dev
    cfg = GeneratorConfig(protocol=protocol, data_hex="4142", baud=100_000,
                          tx_pin=3, scl_pin=1, i2c_address=0x3C,
                          i2c_register=0x10)

    progress = Mock()
    # the sensor's SDA (channel 13) is high, its SCL (channel 14) low
    dev.accel_capture_dialogue = Mock(return_value=b"\x01\x20" * 8)
    result = adapter.capture_with_generator(
        CaptureSettings(sample_rate=1_000_000, num_samples=8), cfg,
        progress=progress)

    dev.set_pin_map.assert_not_called()
    assert dev.set_analog_config.call_args_list[-1] == call(0)
    if protocol == "i2c":
        dev.capture_with_gen.assert_not_called()
        assert result.digital.tolist() == [0x2009] * 8
    else:
        dev.capture_with_gen.assert_called_once()
        assert result.digital.tolist() == [1] * 8


@pytest.mark.parametrize("read_len,reads", [(0, 0), (2, 2), (255, 255)])
def test_i2c_capture_talks_to_the_sensor_and_shows_the_chosen_channels(read_len, reads):
    from app.hardware.device_models import GeneratorConfig
    from driver import bit_bang

    adapter = ExistingHostAdapter()
    adapter._dev = dev = FakeHostDevice()
    # SDA then SCL high, with the chosen channels' own pins high throughout
    dev.accel_capture_dialogue = Mock(return_value=bytes([0x06, 0x20, 0x06, 0x40]))
    result = adapter.capture_with_generator(
        CaptureSettings(sample_rate=2_000_000, num_samples=2),
        GeneratorConfig(protocol="i2c", baud=100_000, tx_pin=2, scl_pin=1,
                        i2c_read_len=read_len))
    assert result.digital.tolist() == [0x2004, 0x4002]
    symbols, divider = dev.accel_capture_dialogue.call_args.args
    frame = b"\x32\x0f"
    limit = bit_bang.max_i2c_read_bytes(2)
    assert symbols == (bit_bang.i2c_read_symbols(frame, min(read_len, limit), 0x33)
                       if reads else bit_bang.i2c_symbols(frame))
    assert divider == 250


@pytest.mark.parametrize("sda,scl", [(1, 1), (16, 1), (2, 20)])
def test_i2c_capture_refuses_channels_it_cannot_show(sda, scl):
    from app.hardware.device_models import GeneratorConfig

    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    with pytest.raises(HardwareError, match="two different capture channels"):
        adapter.capture_with_generator(
            CaptureSettings(), GeneratorConfig(protocol="i2c", tx_pin=sda, scl_pin=scl))


def test_generated_captures_are_labelled_with_the_rate_they_ran_at():
    """The driver truncates its divider: 30 MHz runs at 200 / 6 MHz."""
    from app.hardware.device_models import GeneratorConfig

    adapter = ExistingHostAdapter()
    adapter._dev = dev = FakeHostDevice()
    dev.capture_with_gen = Mock(return_value=b"\x01\x00" * 8)
    result = adapter.capture_with_generator(
        CaptureSettings(sample_rate=30_000_000, num_samples=8), GeneratorConfig())
    assert result.sample_rate == pytest.approx(200e6 / 6)


def test_adapter_stream_capture_reports_drop_deltas_and_gaps():
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()

    def stream_ring_capture(**kwargs):
        dev.dropped_samples = 5
        yield b"\x01\x00", 16, 1, 0
        dev.dropped_samples = 9
        yield b"\x01\x00", 16, 1, 0
        dev.dropped_samples = 2
        yield b"\x01\x00", 16, 1, 3

    dev.stream_ring_capture = Mock(side_effect=stream_ring_capture)
    adapter._dev = dev
    results = list(adapter.stream_capture(
        CaptureSettings(mode="digital_narrow", sample_rate=1_000_000,
                        num_samples=1, enabled_digital=[0])))
    assert [r.dropped_samples for r in results] == [5, 4, 2]
    assert [r.gaps for r in results] == [0, 0, 1]


def test_adapter_finite_live_capture_reports_drop_counter_and_failure():
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    adapter._dev = dev
    rolling = adapter.capture(CaptureSettings(
        mode="rolling", sample_rate=1_000_000, num_samples=2048))
    assert rolling.dropped_samples == 7

    dev.read_dropped_samples = Mock(side_effect=RuntimeError("counter read failed"))
    failed = adapter.capture(CaptureSettings(
        mode="continuous", sample_rate=1_000_000, num_samples=2048))
    assert failed.dropped_samples is None


def test_adapter_stream_capture_unpacks_narrow_ring_and_restores_flags():
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    def stream_ring_capture(**kwargs):
        kwargs["progress_cb"](b"\x01\x00", 16, 1)
        yield b"\x01\x00", 16, 1, 2
    dev.stream_ring_capture = Mock(side_effect=stream_ring_capture)
    adapter._dev = dev
    progress = Mock()
    result = list(adapter.stream_capture(
        CaptureSettings(mode="digital_narrow", sample_rate=1_000_000,
                        num_samples=1, enabled_digital=[3]),
        progress=progress))
    assert len(result) == 1
    assert result[0].sample_rate == pytest.approx(1_000_000)
    assert "overrun count is 2" in result[0].warnings[1]
    progress.assert_called_once_with(16, 1, "capturing")
    assert dev._raw_flags == 0
    with pytest.raises(HardwareError, match="only implemented"):
        list(adapter.stream_capture(CaptureSettings(mode="single")))


def test_narrow_stream_drops_the_packing_an_analog_capture_left_behind():
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    dev._raw_flags = 0x100280  # packed two-lane analog, as an A/B capture leaves it
    armed = []

    def stream_ring_capture(**kwargs):
        armed.append(dev._raw_flags)
        yield b"\x01\x00", 16, 1, 0

    dev.stream_ring_capture = Mock(side_effect=stream_ring_capture)
    adapter._dev = dev
    list(adapter.stream_capture(CaptureSettings(
        mode="digital_narrow", sample_rate=1_000_000, num_samples=1,
        enabled_digital=[3])))
    assert armed[0] & (0x100000 | 0x80 | 0xF00) == 0


def test_adapter_lifecycle_and_generator_validation_errors():
    from app.hardware.device_models import GeneratorConfig

    adapter = ExistingHostAdapter()
    with pytest.raises(HardwareError, match="not connected"):
        adapter.get_metadata()
    with pytest.raises(HardwareError, match="Device not connected"):
        adapter.generator_start()
    with pytest.raises(HardwareError, match="not supported"):
        adapter.generator_configure(GeneratorConfig(protocol="pwm"))
    assert adapter.generator_status().busy is False
    assert adapter.self_test()["passed"] is False
    with pytest.raises(HardwareError, match="not connected"):
        adapter.capture(CaptureSettings())
    assert adapter._strategy_for(CaptureSettings(mode="single")) is not None
    assert adapter._strategy_for(CaptureSettings(mode="mixed")) is not None
    assert adapter._strategy_for(CaptureSettings(mode="analog")) is not None
    assert adapter._strategy_for(CaptureSettings(mode="analog_all")) is not None
    assert adapter._strategy_for(CaptureSettings(mode="digital_narrow")) is not None


def test_mcp4725_measurement_rejects_disconnected_invalid_route_and_missing_adc():
    adapter = ExistingHostAdapter()
    with pytest.raises(HardwareError, match="Device not connected"):
        adapter.mcp4725_write_and_measure(0x60, 100)

    adapter._dev = FakeHostDevice()
    adapter._dev.raw_mode = Mock()
    with pytest.raises(HardwareError, match="different external"):
        adapter.mcp4725_write_and_measure(0x60, 100, 4, 4, 3)
    with pytest.raises(HardwareError, match="different external"):
        adapter.mcp4725_write_and_measure(0x60, 100, 23, 3, 3)
    with pytest.raises(HardwareError, match="ADC channel"):
        adapter.mcp4725_write_and_measure(0x60, 100, 4, 3, 5)

    adapter._dev.capture_with_gen = Mock(return_value=b"\x00\x00" * 64)
    adapter.capture = Mock(return_value=SimpleNamespace(analog={"a1": np.array([])}))
    with pytest.raises(HardwareError, match="returned no analog samples"):
        adapter.mcp4725_write_and_measure(0x60, 100, adc_channel=1)


def test_mcp4725_measurement_retries_truncated_capture_and_keeps_partial_acks():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    adapter._dev.raw_mode = Mock()
    # Three attempts each contain fewer than 27 SCL rising edges. The adapter
    # still performs the voltage measurement and reports the ACKs it observed.
    adapter._dev.capture_with_gen = Mock(
        return_value=b"\x00\x00\x02\x00" * 10)
    adapter.capture = Mock(return_value=SimpleNamespace(
        analog={"a3": np.ones(32, dtype=np.float32)}))

    result = adapter.mcp4725_write_and_measure(0x60, 100)

    assert len(result) == 32
    assert adapter._dev.capture_with_gen.call_count == 3
    # The first nine rising edges are present, so one ACK slot can be decoded
    # even though the truncated capture is retried for the full frame.
    assert adapter.mcp4725_last_acknowledgements() == (True,)


def test_mcp4725_measurement_wraps_host_driver_capture_errors():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    adapter._dev.raw_mode = Mock()
    adapter._dev.capture_with_gen = Mock(side_effect=RuntimeError("FTDI read failed"))

    with pytest.raises(HardwareError, match="MCP4725 I2C capture failed: FTDI read failed"):
        adapter.mcp4725_write_and_measure(0x60, 2048, 4, 5, 3)


@pytest.mark.parametrize("failure", [RuntimeError("prepare failed"),
                                     ValueError("bad pins")])
def test_mcp4725_fast_i2c_wraps_driver_errors(failure):
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    adapter._dev.external_i2c_prepare = Mock(side_effect=failure)
    with pytest.raises(HardwareError, match="failed|pins"):
        adapter.mcp4725_prepare_fast(4, 3)

    adapter._dev.external_i2c_prepare = Mock()
    adapter.mcp4725_prepare_fast(4, 3)
    adapter._dev.external_i2c_write = Mock(side_effect=failure)
    with pytest.raises(HardwareError, match="failed|pins"):
        adapter.mcp4725_write_fast(0x60, 100)


def test_mcp4725_fast_i2c_requires_connection_and_rejects_invalid_pins():
    adapter = ExistingHostAdapter()
    with pytest.raises(HardwareError, match="Device not connected"):
        adapter.mcp4725_prepare_fast(4, 3)
    with pytest.raises(HardwareError, match="Device not connected"):
        adapter.mcp4725_write_fast(0x60, 100)

    adapter._dev = FakeHostDevice()
    with pytest.raises(HardwareError, match="different external"):
        adapter.mcp4725_prepare_fast(4, 4)
    with pytest.raises(HardwareError, match="different external"):
        adapter.mcp4725_prepare_fast(23, 3)


@pytest.mark.parametrize("trigger, expected", [
    ("high", (0b1010, 0b1010)),
    ("low", (0b1010, 0)),
])
def test_level_triggers_encode_fpga_mask_and_value(trigger, expected):
    from app.capture.session import TriggerConfig

    assert to_register_config(TriggerConfig(type=trigger, channels=[1, 3])) == expected


def test_pattern_and_bus_value_triggers_encode_selected_bits():
    from app.capture.session import TriggerConfig

    assert to_register_config(TriggerConfig(
        type="pattern", channels=[4, 6, 8], pattern="1x0")) == (0x110, 0x10)
    assert to_register_config(TriggerConfig(
        type="bus_value", channels=[2, 5, 7], value=0b101)) == (0xA4, 0x84)


def test_adapter_builds_level_trigger_register_pair():
    from app.capture.session import TriggerConfig

    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    settings = CaptureSettings(trigger=TriggerConfig(
        type="pattern", channels=[0, 2, 4], pattern="1x0"))

    assert adapter._build_trigger(settings) == (0x11, 0x01)


def test_trigger_register_mapping_rejects_malformed_and_legacy_cases():
    from app.capture.session import TriggerConfig
    assert to_register_config(TriggerConfig(type="rising")) is None
    assert to_register_config(TriggerConfig(type="high")) is None
    assert to_register_config(TriggerConfig(type="pattern", pattern="xxx")) is None
    assert to_register_config(TriggerConfig(type="pattern", pattern="1z")) is None
    assert to_register_config(TriggerConfig(type="bus_value", value=1)) is None
    rising = TriggerConfig(type="rising", channels=[0, 15])
    assert to_register_mask(rising) == (1 << 30) | 0x8001
    assert to_register_mask(TriggerConfig(type="high", channels=[0])) is None


def test_invalid_advertised_level_trigger_is_rejected_before_capture():
    from app.capture.session import TriggerConfig

    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    findings = adapter.validate_settings(CaptureSettings(
        trigger=TriggerConfig(type="pattern", channels=[0], pattern="1x")))

    assert any(f["level"] == "error" and "Invalid pattern" in f["message"]
               for f in findings)


def test_spi_generator_capture_loops_mosi_sclk_on_configured_pins():
    from app.hardware.device_models import GeneratorConfig
    from app.capture.session import CaptureSettings as _CS

    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    adapter._dev.capture_with_gen = Mock(return_value=b"\x00\x00" * 4)
    cfg = GeneratorConfig(protocol="spi", data_hex="55aa", baud=1_000_000,
                          tx_pin=3, scl_pin=1)

    result = adapter.capture_with_generator(_CS(sample_rate=2_000_000, num_samples=4), cfg)

    adapter._dev.capture_with_gen.assert_called_once()
    _, kwargs = adapter._dev.capture_with_gen.call_args
    assert kwargs["proto"] == "SPI"
    assert kwargs["spi_mosi_pin"] == 3
    assert kwargs["spi_sclk_pin"] == 1
    assert kwargs["spi_miso_pin"] == 23
    assert kwargs["spi_miso_channel"] == 15
    assert kwargs["spi_cs_channel"] is None
    # sys_clk // (2 * baud) = 100_000_000 // (2 * 1_000_000) = 50
    assert kwargs["spi_clk_div"] == 50
    assert len(result.digital) == 4


def test_generator_capture_passes_optional_rs485_de_and_spi_aux_routes():
    from app.hardware.device_models import GeneratorConfig
    from app.capture.session import CaptureSettings as _CS

    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    adapter._dev.capture_with_gen = Mock(return_value=b"\x00\x00" * 4)
    rs = GeneratorConfig(protocol="rs485", data_hex="55", tx_pin=3,
                         scl_pin=1, extra={"de_pin": 6})
    adapter.capture_with_generator(_CS(sample_rate=2_000_000, num_samples=4), rs)
    _, kwargs = adapter._dev.capture_with_gen.call_args
    assert kwargs["rs485_de_pin"] == 6

    adapter._dev.capture_with_gen.reset_mock()
    spi = GeneratorConfig(protocol="spi", data_hex="55", tx_pin=3,
                          scl_pin=1, extra={"cs_pin": 7, "cs_capture_channel": 13,
                                            "miso_pin": 8,
                                            "miso_capture_channel": 14})
    adapter.capture_with_generator(_CS(sample_rate=2_000_000, num_samples=4), spi)
    _, kwargs = adapter._dev.capture_with_gen.call_args
    assert kwargs["spi_cs_pin"] == 7
    assert kwargs["spi_cs_channel"] == 13
    assert kwargs["spi_miso_pin"] == 8
    assert kwargs["spi_miso_channel"] == 14


def test_spi_generator_rejects_standalone_send():
    from app.hardware.device_models import GeneratorConfig

    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    adapter.generator_configure(GeneratorConfig(protocol="spi", data_hex="55"))

    with pytest.raises(HardwareError, match="Send \\+ capture"):
        adapter.generator_start()


def test_self_test_uses_generator_control_plane_instead_of_legacy_pwm_loopback():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    adapter._dev.pkt.get_status.return_value = {
        "gen_busy": False,
        "capture_seq": 42,
        "producer_index": 0,
        "oldest_index": 0,
        "overrun_count": 0,
    }

    result = adapter.self_test()

    assert result["passed"] is True
    assert [c["name"] for c in result["checks"]] == [
        "metadata", "status", "generator_control_plane",
    ]
    adapter._dev.set_bitbang_pwm.assert_not_called()


def test_generator_status_serializes_status_polling_through_adapter_lock():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    adapter._lock = RecordingLock()
    adapter._gen_cfg = Mock(protocol="uart", model_dump=Mock(return_value={"protocol": "uart"}))
    adapter._dev.pkt.get_status.return_value = {"gen_busy": True}

    status = adapter.generator_status()

    assert status.busy is True
    assert adapter._lock.enter_count == 1
    assert adapter._lock.exit_count == 1
    adapter._dev.pkt.get_status.assert_called_once()


def test_get_debug_info_serializes_hardware_reads_through_adapter_lock():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    adapter._lock = RecordingLock()
    adapter._timings = {"adapter_s": 1.0}
    adapter._dev._timings = {"device_s": 2.0}
    adapter._dev.pkt.get_status.return_value = {"gen_busy": False}

    info = adapter.get_debug_info()

    assert info.raw_metadata == "1234"
    assert info.raw_status == {"gen_busy": False}
    assert info.timings["adapter_s"] == 1.0
    assert info.timings["device_s"] == 2.0
    assert info.extra["readback_codec"] == "raw"
    assert adapter._lock.enter_count == 1
    assert adapter._lock.exit_count == 1
    adapter._dev.get_metadata.assert_called_once()
    adapter._dev.pkt.get_status.assert_called_once()


def test_narrow_digital_validation_uses_packed_logical_depth():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()

    ok = adapter.validate_settings(CaptureSettings(
        mode="digital_narrow",
        sample_rate=14_000_000,
        num_samples=DIGITAL_NARROW_LOGICAL_SAMPLES,
        enabled_digital=[0],
    ))
    too_deep = adapter.validate_settings(CaptureSettings(
        mode="digital_narrow",
        sample_rate=14_000_000,
        num_samples=DIGITAL_NARROW_LOGICAL_SAMPLES + 1,
        enabled_digital=[0],
    ))

    assert not [f for f in ok if f["level"] == "error"]
    assert any(f["level"] == "error" and "packed capture depth" in f["message"]
               for f in too_deep)


def test_200mhz_small_digital_capture_is_allowed_and_uses_divider_zero():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    settings = CaptureSettings(
        sample_rate=200_000_000,
        num_samples=1024,
        enabled_digital=list(range(16)),
    )

    findings = adapter.validate_settings(settings)
    result = adapter.capture(settings)

    assert not [f for f in findings if f["level"] == "error"]
    adapter._dev.capture.assert_called_once()
    assert adapter._dev.capture.call_args.kwargs["rate_hz"] == 200_000_000
    assert adapter._dev.fast_mode_enabled is True
    assert result.divider == 0


def test_narrow_digital_capture_packs_selected_channel():
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    flags_seen = []

    def capture_side_effect(*args, **kwargs):
        flags_seen.append(dev._raw_flags)
        # 0x8005 has bits 0, 2, and 15 set; unpacked onto selected d3 below.
        return b"\x05\x80"

    dev.capture.side_effect = capture_side_effect
    adapter._dev = dev

    result = adapter.capture(CaptureSettings(
        mode="digital_narrow",
        sample_rate=200_000_000,
        num_samples=16,
        enabled_digital=[3],
    ))

    dev.capture.assert_called_once()
    assert dev.capture.call_args.kwargs["nsamples"] == 1
    assert flags_seen == [0x2000 | (3 << 14)]
    assert dev._raw_flags == 0
    assert np.flatnonzero(result.digital).tolist() == [0, 2, 15]
    assert set(result.digital[np.flatnonzero(result.digital)].tolist()) == {1 << 3}
    assert result.sample_rate == 200_000_000


def test_mixed_capture_validation_reports_packed_frame_contract():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()

    findings = adapter.validate_settings(CaptureSettings(
        sample_rate=50_000_000,
        num_samples=1024,
        analog_enabled=True,
        mode="mixed",
        enabled_digital=list(range(16)),
    ))

    assert not [f for f in findings if f["level"] == "error"]
    assert any(f["level"] == "info"
               and "single time-correlated packed frame" in f["message"]
               for f in findings)


def test_analog_only_capture_validation_reports_current_adc_scan():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()

    findings = adapter.validate_settings(CaptureSettings(
        sample_rate=33_000_000,
        num_samples=1024,
        analog_enabled=True,
        mode="analog",
        enabled_digital=[],
    ))

    assert not [f for f in findings if f["level"] == "error"]
    assert any(f["level"] == "info" and "RTL analog-only frames" in f["message"]
               for f in findings)


def test_analog_only_capture_uses_adc_only_hardware_stream():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()

    result = adapter.capture(CaptureSettings(
        sample_rate=100_000,
        num_samples=128,
        analog_enabled=True,
        mode="analog",
        enabled_digital=[],
    ))

    dev = adapter._dev
    dev.capture.assert_called_once()
    assert dev.capture.call_args.kwargs["nsamples"] == 128
    dev.set_analog_config.assert_any_call(0x18, adc_channel=1)
    assert result.digital is None
    assert list(result.analog) == ["a1"]
    # Frames are ADC-paced: the time base is the measured frame rate, not the
    # requested 100 kHz.
    assert result.sample_rate == 99_400.0
    assert dev.capture.call_args.kwargs["rate_hz"] == pytest.approx(99_400)


@pytest.mark.parametrize("requested", [10_000, 100_000, 1_000_000])
def test_analog_fast_sample_rate_ignores_the_requested_rate(requested):
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    result = adapter.capture(CaptureSettings(
        sample_rate=requested, num_samples=128, analog_enabled=True,
        mode="analog", enabled_digital=[]))
    assert result.sample_rate == 99_400.0


def test_maximum_analog_capture_uses_packed_four_lane_path():
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice(); adapter._dev = dev

    # Packed path: 4 real lanes via MODE_PACKED_MSO; the fake device returns
    # a flat (W=0) anchored analog block so decode yields 4 non-empty lanes.
    ana_header = (0 << 11) | (1 << 10)  # W=0, bit10=1 (anchors follow)
    words = [ana_header, 100, 200, 300, 400]
    dev.capture = Mock(return_value=np.array(words, dtype="<u2").tobytes())

    result = adapter.capture(CaptureSettings(
        sample_rate=100_000,
        num_samples=128,
        analog_enabled=True,
        mode="analog_all",
        enabled_digital=[],
    ))

    dev = adapter._dev
    dev.capture.assert_called_once()
    assert dev.raw_flags & 0x100000  # MODE_PACKED_MSO set
    # The strategy does not set the legacy MODE_ANALOG_ALL register config.
    assert call(0x38) not in [c for c in dev.set_analog_config.call_args_list]
    assert result.digital is None
    assert len(result.analog) == 4
    assert list(result.analog) == ["a1", "a2", "a3", "a4"]
    assert result.sample_rate == pytest.approx(99_400 / 4)


def test_mixed_capture_uses_single_packed_pass():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()

    result = adapter.capture(CaptureSettings(
        sample_rate=100_000,
        num_samples=128,
        mode="mixed",
        analog_enabled=True,
        enabled_digital=list(range(16)),
    ))

    dev = adapter._dev
    # One pass: the packed frame carries digital + ADC together.
    dev.capture.assert_called_once()
    assert dev.capture.call_args.kwargs["nsamples"] == 128 * 3 + 2
    dev.set_analog_config.assert_any_call(0x08)   # MODE_MIXED
    assert len(result.digital) == 128
    # Mixed mode returns the two physical ADC lanes using their ADC identity:
    # ADC1 -> a1 (AIN3), ADC2 -> a2 (AIN1).  Generic synthetic fixtures may
    # still use a0, but a MAX1000 mixed capture must not shift physical lanes.
    assert sorted(result.analog) == ["a1", "a2"]
    # ADC-paced frames: measured 49.7 kHz regardless of the requested rate,
    # and the request word rate is the frame rate times three.
    assert result.sample_rate == 49_700.0
    assert dev.capture.call_args.kwargs["rate_hz"] == pytest.approx(49_700 * 3)


def test_mixed_continuous_packs_and_skips_recovery_reset():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()

    result = adapter.capture(CaptureSettings(
        sample_rate=100_000, num_samples=128,
        mode="mixed_continuous", analog_enabled=True,
        enabled_digital=list(range(16)),
    ))

    dev = adapter._dev
    # Same single packed pass as mixed...
    dev.capture.assert_called_once()
    assert dev.capture.call_args.kwargs["nsamples"] == 128 * 3 + 2
    dev.set_analog_config.assert_any_call(0x08)
    assert len(result.digital) == 128
    assert sorted(result.analog) == ["a1", "a2"]
    # ...but the per-capture anti-wedge recovery (disable analog + reopen) is
    # skipped so the continuous loop streams without a reset gap.
    dev.close.assert_not_called()
    assert call(0) not in dev.set_analog_config.call_args_list


def test_packed_capture_decodes_to_standard_result_contract():
    # Regression test for the packed-mode integration bug: packed_decode
    # returns (16, N) uint8 bit-planes + raw ADC codes, but CaptureResult
    # contracts require 1-D bit-packed uint16 .digital and volts .analog
    # keyed like every other strategy ("a0".."a3"), not "adc0".."adc3".
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()

    # 4 digital_rle packets (one per slice), each dwell=3 -> run_len=4,
    # exactly covering total_samples=4 (no tail padding involved).
    # word = 0x8000 | (slice<<13) | (value<<9) | dwell
    dig0 = 0x8000 | (0 << 13) | (0b0001 << 9) | 3  # slice0 -> ch0=1
    dig1 = 0x8000 | (1 << 13) | (0b0010 << 9) | 3  # slice1 -> ch5=1
    dig2 = 0x8000 | (2 << 13) | (0b0000 << 9) | 3  # slice2 -> 0
    dig3 = 0x8000 | (3 << 13) | (0b0000 << 9) | 3  # slice3 -> 0

    # One flat (W=0) analog block: header + 4 anchors, no payload words.
    ana_header = (0 << 11) | (1 << 10)  # W=0, bit10=1 (anchors follow)
    ana_anchors = [100, 200, 300, 400]

    words = [dig0, ana_header, dig1, ana_anchors[0],
             dig2, ana_anchors[1], dig3, ana_anchors[2], ana_anchors[3]]
    dev.capture = Mock(return_value=np.array(words, dtype="<u2").tobytes())
    adapter._dev = dev

    result = adapter.capture(CaptureSettings(
        sample_rate=200_000_000,
        num_samples=4,
        packed_mode=True,
        analog_enabled=True,
        enabled_digital=list(range(16)),
    ))

    dev.set_packed_mode.assert_called_once_with(True)
    dev.set_readback_compression.assert_called_once_with("raw")

    # .digital must be 1-D, bit-packed uint16 (matches every other strategy),
    # not the decoder's internal (16, N) bit-plane shape.
    assert result.digital.ndim == 1
    assert len(result.digital) == 4
    assert result.digital.dtype == np.uint16
    # ch0 (bit0) and ch5 (bit5) held high for all 4 samples -> 0x21 each word.
    assert result.digital.tolist() == [0x21, 0x21, 0x21, 0x21]

    # .analog must be volts, keyed "a{n}" like analog/mixed/analog_all
    # strategies — not the decoder's raw "adc{n}" 12-bit-code keys.
    assert sorted(result.analog) == ["a0", "a1", "a2", "a3"]
    for i, code in enumerate(ana_anchors):
        expected_v = code * (3.3 / 4095)
        assert result.analog[f"a{i}"] == pytest.approx(expected_v, rel=1e-4)
        assert result.analog[f"a{i}"].dtype == np.float32


def test_analog_continuous_streams_adc_only_no_recovery():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()

    result = adapter.capture(CaptureSettings(
        sample_rate=100_000, num_samples=128,
        mode="analog_continuous", analog_enabled=True,
        enabled_digital=[],
    ))

    dev = adapter._dev
    dev.capture.assert_called_once()
    assert dev.capture.call_args.kwargs["nsamples"] == 128
    dev.set_analog_config.assert_any_call(0x18, adc_channel=1)
    assert result.digital is None
    assert list(result.analog) == ["a1"]
    dev.close.assert_not_called()


def test_validate_settings_never_touches_the_hardware():
    """Validation runs in an API thread, possibly while a capture owns the SPI
    link: it must not write the pattern-trigger registers (that raced the
    capture thread's transactions and also clobbered a running setup)."""
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    adapter._dev.configure_pattern_trigger = Mock()
    adapter._dev.trigger_decode = Mock()
    findings = adapter.validate_settings(CaptureSettings(
        sample_rate=14_000_000, num_samples=2048,
        enabled_digital=list(range(16))))
    assert isinstance(findings, list)
    adapter._dev.configure_pattern_trigger.assert_not_called()
    adapter._dev.trigger_decode.assert_not_called()
    # a capture still configures it
    adapter.capture(CaptureSettings(sample_rate=14_000_000, num_samples=2048,
                                    enabled_digital=list(range(16))))
    adapter._dev.configure_pattern_trigger.assert_called_once_with(None)


def test_adapter_stream_capture_does_not_hold_the_lock_between_chunks():
    """Generator start/stop/status and status polls must work during a live
    stream: the adapter lock may only be held while the driver advances."""
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()

    def stream_ring_capture(**kwargs):
        for _ in range(3):
            yield b"\x01\x00", 16, 1, 0
    dev.stream_ring_capture = Mock(side_effect=stream_ring_capture)
    adapter._dev = dev
    settings = CaptureSettings(mode="digital_narrow", sample_rate=1_000_000,
                               num_samples=1, enabled_digital=[0])
    stream = adapter.stream_capture(settings)

    def other_thread_can_lock():
        result = []

        def probe():
            got = adapter._lock.acquire(blocking=False)   # re-entrant lock: must be another thread
            if got:
                adapter._lock.release()
            result.append(got)
        worker = threading.Thread(target=probe)
        worker.start()
        worker.join()
        return result[0]

    for _ in range(3):
        next(stream)
        assert other_thread_can_lock(), "adapter lock held while a chunk is with the consumer"
    stream.close()
    assert dev._raw_flags == 0


@pytest.mark.parametrize("left_over", [0x100000, 0x900480])
@pytest.mark.parametrize("protocol", ["uart", "rs485", "spi", "i2c"])
def test_generator_capture_drops_the_packing_an_analog_capture_left_behind(
        left_over, protocol):
    """Flags as a four-input and a two-input capture leave them on the board:
    with them set, 20,000 requested samples came back as 198 and 15."""
    from app.hardware.device_models import GeneratorConfig

    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    dev._raw_flags = left_over
    dev.set_pin_map = Mock()
    armed = []
    dev.capture_with_gen = Mock(
        side_effect=lambda *_a, **_kw: armed.append(dev._raw_flags) or b"\x01\x00" * 8)
    dev.accel_capture_dialogue = dev.capture_with_gen
    adapter._dev = dev
    adapter.capture_with_generator(
        CaptureSettings(sample_rate=1_000_000, num_samples=8),
        GeneratorConfig(protocol=protocol, data_hex="41", baud=100_000,
                        tx_pin=0, scl_pin=1))
    assert armed == [0]


@pytest.mark.parametrize("flag,expect_warning", [(True, True), (False, False), (None, False)])
def test_generator_capture_reports_the_fsm_error_flag(flag, expect_warning):
    """The FPGA gen-capture FSM gives a generator 50 ms; a longer burst cuts the
    internal loopback lanes. The driver reads the flag; the adapter must not
    hide it from the user."""
    from app.hardware.device_models import GeneratorConfig

    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    dev.capture_with_gen = Mock(return_value=b"\x01\x00" * 8)
    dev.last_gen_capture_error = flag
    adapter._dev = dev
    cfg = GeneratorConfig(protocol="uart", data_hex="4142", baud=1200, tx_pin=22, scl_pin=1)
    result = adapter.capture_with_generator(
        CaptureSettings(sample_rate=1_000_000, num_samples=8), cfg)
    assert bool(result.warnings) is expect_warning
    if expect_warning:
        assert "50 ms" in result.warnings[0]


def test_build_trigger_without_configuration_never_touches_the_device():
    """Pre-flight validation (configure=False) inspects the trigger only.

    _build_trigger is called with configure=False from settings validation,
    before any hardware access; it must not write the pattern-trigger
    registers or the protocol-trigger decoder.
    """
    from app.capture.session import TriggerConfig

    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    dev.configure_pattern_trigger = Mock()
    dev.trigger_decode = Mock()
    adapter._dev = dev

    generic = CaptureSettings(trigger=TriggerConfig(
        type="generic_pattern", channels=[0], pattern="1x",
        clock_source="internal_baud", baud=115200))
    assert adapter._build_trigger(generic, configure=False) is None
    dev.configure_pattern_trigger.assert_not_called()

    uart = CaptureSettings(trigger=TriggerConfig(
        type="uart_byte", value=0x57, channels=[3], baud=9600))
    assert adapter._build_trigger(uart, configure=False) is None
    dev.trigger_decode.assert_not_called()


def test_mcp4725_measurement_propagates_hardware_errors_unchanged():
    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    adapter._dev.raw_mode = Mock()
    adapter._dev.capture_with_gen = Mock(
        side_effect=HardwareError("generator link is busy"))

    with pytest.raises(HardwareError, match="generator link is busy"):
        adapter.mcp4725_write_and_measure(0x60, 100)
    assert adapter._dev.capture.call_count == 0
    assert adapter._dev.capture_with_gen.call_count == 1

    adapter = ExistingHostAdapter()
    adapter._dev = FakeHostDevice()
    adapter._dev.raw_mode = Mock()
    adapter._dev.capture_with_gen = Mock(return_value=b"\x00\x00" * 64)
    adapter.capture = Mock(side_effect=HardwareError("adc down"))
    with pytest.raises(HardwareError, match="adc down"):
        adapter.mcp4725_write_and_measure(0x60, 100)

    adapter.capture = Mock(side_effect=RuntimeError("adc crash"))
    with pytest.raises(HardwareError,
                       match="MCP4725 analog measurement failed: adc crash"):
        adapter.mcp4725_write_and_measure(0x60, 100)


def test_capture_reports_a_truncated_finite_capture_with_both_counts():
    """A single-shot capture that outran the SDRAM write pump comes back short;
    the result must say so instead of looking healthy."""
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    dev.capture = Mock(return_value=b"\x01\x00" * 8)
    dev.last_capture_truncated = True
    adapter._dev = dev

    result = adapter.capture(CaptureSettings(
        mode="single", sample_rate=200_400_000, num_samples=4096))

    assert result.truncated is True
    assert len(result.digital) == 8
    assert len(result.warnings) == 1
    assert "Truncated capture" in result.warnings[0]
    assert "8 of 4096" in result.warnings[0]


def test_capture_does_not_treat_packed_compression_as_truncation():
    """Packed readback commits far fewer words than requested samples; that is
    compression, not an SDRAM overflow, so no warning may be emitted."""
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    words = [
        0x8000 | (0 << 13) | (0b0001 << 9) | 3,
        0x8000 | (1 << 13) | (0b0010 << 9) | 3,
        0x8000 | (2 << 13) | (0b0000 << 9) | 3,
        0x8000 | (3 << 13) | (0b0000 << 9) | 3,
        0x0400, 100, 200, 300, 400,
    ]
    dev.capture = Mock(return_value=np.array(words, dtype="<u2").tobytes())
    dev.last_capture_truncated = False
    adapter._dev = dev

    result = adapter.capture(CaptureSettings(
        sample_rate=1_000_000, num_samples=16, packed_mode=True))

    assert result.truncated is False
    assert len(result.digital) == 16
    assert result.warnings == []


def test_capture_without_truncation_carries_no_truncation_warning():
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    dev.capture = Mock(return_value=b"\x01\x00" * 4)
    dev.last_capture_truncated = False
    adapter._dev = dev

    result = adapter.capture(CaptureSettings(
        mode="single", sample_rate=1_000_000, num_samples=4))

    assert result.truncated is False
    assert all("Truncated capture" not in w for w in result.warnings)


def test_capture_reports_a_short_read_without_the_truncation_flag():
    """A short read that the driver did not attribute to an overflow still has
    to be visible; it just cannot claim a committed/requested truncation."""
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    dev.capture = Mock(return_value=b"\x01\x00")
    dev.last_capture_truncated = False
    adapter._dev = dev

    result = adapter.capture(CaptureSettings(
        mode="single", sample_rate=1_000_000, num_samples=4))

    assert result.truncated is False
    assert result.warnings == ["Device returned 1 effective samples for 4 requested"]


MAX6675_CS_LANE = 2
MAX6675_SCLK_LANE = 1
MAX6675_MISO_LANE = 0


def _max6675_capture_bytes(bits, stray_pulses=False):
    """Pack a MAX6675 frame as capture words.

    CS idles high. The frame has CS low, with each bit getting two SCLK-low
    samples and four SCLK-high samples while MISO holds the bit. CS returns
    high afterwards. With ``stray_pulses`` set, two extra SCLK pulses are
    driven with CS high before and after the frame, with MISO high.
    """
    sclk = 1 << MAX6675_SCLK_LANE
    cs = 1 << MAX6675_CS_LANE
    samples = [sclk | cs]

    def pulse(miso, cs_high):
        base = cs if cs_high else 0
        samples.extend([base | miso] * 2)
        samples.extend([base | sclk | miso] * 4)

    stray_miso = 1 << MAX6675_MISO_LANE
    if stray_pulses:
        pulse(stray_miso, cs_high=True)
    for bit in bits:
        pulse(bit << MAX6675_MISO_LANE, cs_high=False)
    if stray_pulses:
        pulse(stray_miso, cs_high=True)
    samples.append(sclk | cs)
    return b"".join(word.to_bytes(2, "little") for word in samples)


TWO_PIN_TX_LANE = 2
TWO_PIN_SCLK_LANE = 1
TWO_PIN_CS_LANE = 0
TWO_PIN_MISO_LANE = 3


def _max6675_two_pin_capture_bytes(bits, stray_pulses=False):
    """Pack a two-pin MAX6675 frame as capture words.

    The generator data output (TX) is high in every sample and the auxiliary
    CS lane is high outside the busy window and low inside it, where each bit
    gets two SCK-low samples and four SCK-high samples. With ``stray_pulses``
    set, two extra SCK pulses are driven while the auxiliary CS is high.
    """
    tx = 1 << TWO_PIN_TX_LANE
    sclk = 1 << TWO_PIN_SCLK_LANE
    cs = 1 << TWO_PIN_CS_LANE
    idle = tx | cs
    samples = [idle | sclk]

    def pulse(miso, cs_low):
        base = tx if cs_low else idle
        samples.extend([base | miso] * 2)
        samples.extend([base | sclk | miso] * 4)

    stray_miso = 1 << TWO_PIN_MISO_LANE
    if stray_pulses:
        pulse(stray_miso, cs_low=False)
    for bit in bits:
        pulse(bit << TWO_PIN_MISO_LANE, cs_low=True)
    if stray_pulses:
        pulse(stray_miso, cs_low=False)
    samples.append(idle | sclk)
    return b"".join(word.to_bytes(2, "little") for word in samples)


def _max6675_adapter(raw=None, side_effect=None):
    adapter = ExistingHostAdapter()
    dev = FakeHostDevice()
    dev.set_analog_config = Mock()
    dev.raw_mode = Mock()
    dev.gen_capture_unlimited = True
    dev._gen_capture_output_channels = Mock(
        return_value=(MAX6675_CS_LANE, MAX6675_SCLK_LANE))
    dev._aux_pins = Mock()
    dev._set_gen_capture_aux = Mock()
    dev.capture_with_gen = Mock(return_value=raw, side_effect=side_effect)
    adapter._dev = dev
    return adapter, dev


def _bits(value, width=16):
    return [int(c) for c in format(value, f"0{width}b")]


def test_max6675_good_frame_decodes_and_cleans_up():
    adapter, dev = _max6675_adapter(_max6675_capture_bytes(_bits(0x02A8)))

    result = adapter.max6675_read(so_pin=4, cs_pin=5, sck_pin=6)

    assert result == {"raw": 0x02A8, "clocks": 16}
    dev.capture_with_gen.assert_called_once_with(
        rate_hz=10_000, nsamples=2850, timeout=6, proto="SPI",
        spi_mosi_pin=5, spi_sclk_pin=6, spi_clk_div=50_000,
        spi_cs_pin=None, spi_miso_pin=4, spi_de_pin=None,
        spi_miso_channel=MAX6675_MISO_LANE,
        spi_symbols=_MAX6675_FRAME_SYMBOLS,
        fast_mode=False, reset_board=False)
    assert dev._gen_data == b"\x00\x00"
    dev._aux_pins.assert_called_once_with()
    dev._set_gen_capture_aux.assert_called_once_with()


def test_max6675_more_than_16_clocks_uses_only_the_first_16_bits():
    bits = _bits(0x02A8) + [1]
    adapter, _dev = _max6675_adapter(_max6675_capture_bytes(bits))

    assert adapter.max6675_read(4, 5, 6) == {"raw": 0x02A8, "clocks": 17}


def test_max6675_fewer_than_16_clocks_is_left_aligned():
    adapter, _dev = _max6675_adapter(_max6675_capture_bytes([1, 0, 1, 1, 0, 0, 0, 0]))

    assert adapter.max6675_read(4, 5, 6) == {"raw": 0xB000, "clocks": 8}


def test_max6675_ignores_sck_edges_while_cs_is_high():
    adapter, _dev = _max6675_adapter(
        _max6675_capture_bytes(_bits(0x02A8), stray_pulses=True))

    assert adapter.max6675_read(4, 5, 6) == {"raw": 0x02A8, "clocks": 16}


def test_max6675_empty_capture_returns_zero_clocks():
    adapter, _dev = _max6675_adapter(b"")

    assert adapter.max6675_read(4, 5, 6) == {"raw": 0, "clocks": 0}


def test_max6675_none_capture_returns_zero_clocks():
    adapter, _dev = _max6675_adapter(None)

    assert adapter.max6675_read(4, 5, 6) == {"raw": 0, "clocks": 0}


def test_max6675_requires_a_connected_device():
    adapter = ExistingHostAdapter()
    with pytest.raises(HardwareError, match="Device not connected"):
        adapter.max6675_read(4, 5, 6)


@pytest.mark.parametrize("unlimited", [False, "missing"])
def test_max6675_requires_image_generation_4(unlimited):
    adapter, dev = _max6675_adapter(_max6675_capture_bytes(_bits(0x02A8)))
    if unlimited == "missing":
        del dev.gen_capture_unlimited
    else:
        dev.gen_capture_unlimited = unlimited

    with pytest.raises(HardwareError, match="image generation 4 or newer"):
        adapter.max6675_read(4, 5, 6)
    dev.capture_with_gen.assert_not_called()


def test_max6675_frame_symbol_layout():
    assert len(_MAX6675_FRAME_SYMBOLS) == 520 + 4 + 32 + 3
    assert _MAX6675_FRAME_SYMBOLS[0] == 0b11
    assert _MAX6675_FRAME_SYMBOLS[-1] == 0b11


def test_max6675_holds_another_cs_pin_high_through_the_de_route():
    adapter, dev = _max6675_adapter(_max6675_capture_bytes(_bits(0x02A8)))

    result = adapter.max6675_read(4, 5, 6, hold_cs_pins=(16,))

    assert result == {"raw": 0x02A8, "clocks": 16}
    kwargs = dev.capture_with_gen.call_args.kwargs
    assert kwargs["spi_de_pin"] == 16
    assert kwargs["spi_cs_pin"] is None
    assert "spi_cs_channel" not in kwargs
    assert kwargs["nsamples"] == 2850
    dev._aux_pins.assert_called_once_with()


@pytest.mark.parametrize("hold, message", [
    ((16, 15, 14), "At most two held CS pins"),
    (16, "tuple or list of pin numbers"),
    (1.0, "tuple or list of pin numbers"),
    (True, "tuple or list of pin numbers"),
    ((True,), "external digital pins"),
    ((1.0,), "external digital pins"),
    ((-1,), "external digital pins"),
    ((23,), "external digital pins"),
    ((16, 16), "must not repeat or match"),
    ((4,), "must not repeat or match"),
    ((5,), "must not repeat or match"),
    ((6,), "must not repeat or match"),
])
def test_max6675_rejects_invalid_held_cs_pins(hold, message):
    adapter, dev = _max6675_adapter(b"")

    with pytest.raises(HardwareError, match=message):
        adapter.max6675_read(4, 5, 6, hold_cs_pins=hold)
    dev.capture_with_gen.assert_not_called()


@pytest.mark.parametrize("pins", [(4, 4, 6), (4, 6, 6), (23, 5, 6),
                                  (4, -1, 6), (4, 5, 23)])
def test_max6675_rejects_equal_or_out_of_range_pins(pins):
    adapter, dev = _max6675_adapter(b"")

    with pytest.raises(HardwareError,
                       match="SO, CS and SCK must be different external digital pins"):
        adapter.max6675_read(*pins)
    dev.capture_with_gen.assert_not_called()


def test_max6675_propagates_hardware_error_and_still_cleans_up():
    adapter, dev = _max6675_adapter(
        side_effect=HardwareError("device busy"))

    with pytest.raises(HardwareError, match="device busy"):
        adapter.max6675_read(4, 5, 6)
    dev._aux_pins.assert_called_once_with()
    dev._set_gen_capture_aux.assert_called_once_with()


def test_max6675_wraps_driver_errors_and_still_cleans_up():
    adapter, dev = _max6675_adapter(side_effect=RuntimeError("x"))

    with pytest.raises(HardwareError, match="MAX6675 SPI capture failed: x"):
        adapter.max6675_read(4, 5, 6)
    dev._aux_pins.assert_called_once_with()
    dev._set_gen_capture_aux.assert_called_once_with()


def test_max6675_cleanup_failure_does_not_mask_the_decoded_result():
    adapter, dev = _max6675_adapter(_max6675_capture_bytes(_bits(0x0123)))
    dev._aux_pins = Mock(side_effect=RuntimeError("aux stuck"))

    assert adapter.max6675_read(4, 5, 6) == {"raw": 0x0123, "clocks": 16}
    dev._set_gen_capture_aux.assert_not_called()


def test_max6675_two_pin_frame_symbol_layout():
    symbols = _MAX6675_TWO_PIN_FRAME_SYMBOLS

    assert len(symbols) == 8 + 32 + 4
    assert all(symbol & 0b01 for symbol in symbols)
    rising = sum(1 for previous, current in zip(symbols, symbols[1:])
                 if not previous & 0b10 and current & 0b10)
    assert rising == 16
    assert symbols[:8] == [0b01] * 8
    assert symbols[-4:] == [0b01] * 4


def test_max6675_two_pin_read_holds_two_cs_pins_high():
    adapter, dev = _max6675_adapter(
        _max6675_two_pin_capture_bytes(_bits(0x02A8)))

    result = adapter.max6675_read(4, 3, 6, hold_cs_pins=(16, 15))

    assert result == {"raw": 0x02A8, "clocks": 16}
    dev._gen_capture_output_channels.assert_called_once_with(16, 6)
    dev.capture_with_gen.assert_called_once_with(
        rate_hz=10_020_000, nsamples=754, timeout=6, proto="SPI",
        spi_mosi_pin=16, spi_sclk_pin=6, spi_clk_div=50,
        spi_cs_pin=3, spi_miso_pin=4, spi_de_pin=15,
        spi_cs_channel=TWO_PIN_CS_LANE,
        spi_miso_channel=TWO_PIN_MISO_LANE,
        spi_symbols=_MAX6675_TWO_PIN_FRAME_SYMBOLS,
        fast_mode=False, reset_board=False)
    dev._aux_pins.assert_called_once_with()
    dev._set_gen_capture_aux.assert_called_once_with()


def _fake_clock(monkeypatch, times):
    import app.hardware.existing_host_adapter as module
    sleeps = []
    monkeypatch.setattr(module.time, "monotonic", Mock(side_effect=times))
    monkeypatch.setattr(module.time, "sleep", sleeps.append)
    return sleeps


def test_max6675_two_pin_read_waits_out_the_conversion_after_a_recent_read(monkeypatch):
    adapter, dev = _max6675_adapter(_max6675_capture_bytes(_bits(0x02A8)))
    # One-pin read ends at 100.0; the two-pin read starts at 100.1, so it
    # waits the remaining 0.15 s, then ends at 100.4.
    sleeps = _fake_clock(monkeypatch, [100.0, 100.1, 100.4])

    adapter.max6675_read(4, 3, 6, hold_cs_pins=(16,))
    dev.capture_with_gen.return_value = _max6675_two_pin_capture_bytes(_bits(0x02A8))
    assert adapter.max6675_read(4, 3, 6, hold_cs_pins=(16, 15)) == {
        "raw": 0x02A8, "clocks": 16}

    assert sleeps == [pytest.approx(0.15)]
    assert adapter._max6675_read_end == {3: 100.4}


def test_max6675_two_pin_read_does_not_wait_when_the_conversion_is_done(monkeypatch):
    adapter, dev = _max6675_adapter(_max6675_two_pin_capture_bytes(_bits(0x02A8)))
    sleeps = _fake_clock(monkeypatch, [100.0, 100.3, 100.4, 100.5])

    adapter.max6675_read(4, 3, 6, hold_cs_pins=(16, 15))
    adapter.max6675_read(4, 3, 6, hold_cs_pins=(16, 15))
    # A different CS pin has no previous read, so it never waits.
    adapter.max6675_read(4, 5, 6, hold_cs_pins=(16, 15))

    assert sleeps == []
    assert adapter._max6675_read_end == {3: 100.4, 5: 100.5}


def test_max6675_records_the_read_end_even_when_the_capture_fails(monkeypatch):
    adapter, _dev = _max6675_adapter(side_effect=RuntimeError("boom"))
    _fake_clock(monkeypatch, [7.0])

    with pytest.raises(HardwareError, match="boom"):
        adapter.max6675_read(4, 5, 6)
    assert adapter._max6675_read_end == {5: 7.0}


def test_max6675_two_pin_decode_ignores_sck_edges_outside_the_busy_window():
    adapter, _dev = _max6675_adapter(
        _max6675_two_pin_capture_bytes(_bits(0x02A8), stray_pulses=True))

    assert adapter.max6675_read(4, 3, 6, hold_cs_pins=(16, 15)) == {
        "raw": 0x02A8, "clocks": 16}


def test_max6675_pmod_cs_without_a_precharge_falls_back_to_the_slow_read():
    adapter, dev = _max6675_adapter(_max6675_capture_bytes(_bits(0x02A8)))

    # Hold pins (3, 16): the PMOD one is kept for the slow read's DE route.
    result = adapter.max6675_read(4, 15, 6, hold_cs_pins=(3, 16))

    assert result == {"raw": 0x02A8, "clocks": 16}
    call = dev.capture_with_gen.call_args.kwargs
    assert call["spi_symbols"] == _MAX6675_FRAME_SYMBOLS
    assert call["spi_clk_div"] == 50_000
    assert call["spi_mosi_pin"] == 15
    assert call["spi_de_pin"] == 16
    assert call["spi_cs_pin"] is None


@pytest.mark.parametrize("sck_hz,div,rate,samples", [
    (50_000, 1002, 501_000, 562),
    (500_000, 100, 5_010_000, 652),
    (2_000_000, 25, 20_040_000, 957),
])
def test_max6675_fast_reads_follow_the_requested_sck(sck_hz, div, rate, samples):
    adapter, dev = _max6675_adapter(
        _max6675_two_pin_capture_bytes(_bits(0x02A8)))

    adapter.max6675_read(4, 3, 6, hold_cs_pins=(16, 15), sck_hz=sck_hz)

    call = dev.capture_with_gen.call_args.kwargs
    assert (call["spi_clk_div"], call["rate_hz"], call["nsamples"]) == (div, rate, samples)


def test_max6675_slow_read_ignores_the_sck_choice():
    adapter, dev = _max6675_adapter(_max6675_capture_bytes(_bits(0x02A8)))

    adapter.max6675_read(4, 5, 6, sck_hz=2_000_000)

    call = dev.capture_with_gen.call_args.kwargs
    assert (call["spi_clk_div"], call["rate_hz"], call["nsamples"]) == (50_000, 10_000, 2850)


@pytest.mark.parametrize("sck_hz", [0, -5, 1.5, "1000000", True, 4_400_000, 10_000_000])
def test_max6675_rejects_an_unusable_sck(sck_hz):
    adapter, dev = _max6675_adapter(b"")

    with pytest.raises(HardwareError, match="SCK must be a positive whole number"):
        adapter.max6675_read(4, 5, 6, sck_hz=sck_hz)
    dev.capture_with_gen.assert_not_called()


def test_max6675_pmod_cs_fast_read_after_a_precharge(monkeypatch):
    adapter, dev = _max6675_adapter(b"\x00\x00")
    _fake_clock(monkeypatch, itertools.count(100.0, 0.01).__next__)
    adapter.max6675_precharge(6, (15, 16))
    dev.capture_with_gen.return_value = _max6675_capture_bytes(_bits(0x02A8))

    # Two holds were passed; a PMOD read keeps one (the PMOD pin) in DE.
    result = adapter.max6675_read(4, 15, 6, hold_cs_pins=(3, 16))

    assert result == {"raw": 0x02A8, "clocks": 16}
    dev.capture_with_gen.assert_called_with(
        rate_hz=10_020_000, nsamples=754, timeout=6, proto="SPI",
        spi_mosi_pin=15, spi_sclk_pin=6, spi_clk_div=50,
        spi_cs_pin=None, spi_miso_pin=4, spi_de_pin=16,
        spi_miso_channel=MAX6675_MISO_LANE,
        spi_symbols=_MAX6675_PRECHARGED_FRAME_SYMBOLS,
        fast_mode=False, reset_board=False)
    # The precharge covers one read: the pin floats again afterwards.
    assert 15 not in adapter._max6675_charged
    assert 16 in adapter._max6675_charged


def test_max6675_precharged_frame_is_the_slow_frame_with_a_short_preamble():
    assert len(_MAX6675_PRECHARGED_FRAME_SYMBOLS) == 16 + 4 + 32 + 3
    assert _MAX6675_PRECHARGED_FRAME_SYMBOLS[16:] == _MAX6675_FRAME_SYMBOLS[520:]
    assert set(_MAX6675_PRECHARGED_FRAME_SYMBOLS[:16]) == {0b11}


def test_max6675_pmod_cs_never_uses_the_auxiliary_cs_route():
    adapter, dev = _max6675_adapter(b"\x00\x00")
    adapter._max6675_charged[15] = time.monotonic()
    dev.capture_with_gen.return_value = _max6675_capture_bytes(_bits(0x02A8))

    adapter.max6675_read(4, 15, 6, hold_cs_pins=(16,))

    assert dev.capture_with_gen.call_args.kwargs["spi_cs_pin"] is None
    assert dev.capture_with_gen.call_args.kwargs["spi_symbols"] == _MAX6675_PRECHARGED_FRAME_SYMBOLS


def test_max6675_second_fast_read_of_a_pmod_cs_needs_a_new_precharge(monkeypatch):
    adapter, dev = _max6675_adapter(b"\x00\x00")
    _fake_clock(monkeypatch, itertools.count(100.0, 0.01).__next__)
    adapter.max6675_precharge(6, (15, 16))
    dev.capture_with_gen.return_value = _max6675_two_pin_capture_bytes(_bits(0x02A8))
    adapter.max6675_read(4, 15, 6, hold_cs_pins=(16, 3))
    dev.capture_with_gen.return_value = _max6675_capture_bytes(_bits(0x02A8))

    adapter.max6675_read(4, 15, 6, hold_cs_pins=(16, 3))

    assert dev.capture_with_gen.call_args.kwargs["spi_symbols"] == _MAX6675_FRAME_SYMBOLS


def test_max6675_an_old_precharge_no_longer_covers_a_pmod_cs(monkeypatch):
    adapter, dev = _max6675_adapter(b"\x00\x00")
    clock = iter([100.0, 102.5, 102.9])
    _fake_clock(monkeypatch, clock.__next__)
    adapter.max6675_precharge(6, (15,))
    dev.capture_with_gen.return_value = _max6675_capture_bytes(_bits(0x02A8))

    adapter.max6675_read(4, 15, 6, hold_cs_pins=(16, 3))

    assert dev.capture_with_gen.call_args.kwargs["spi_symbols"] == _MAX6675_FRAME_SYMBOLS


def test_max6675_failed_read_consumes_the_precharge(monkeypatch):
    adapter, dev = _max6675_adapter(b"\x00\x00")
    _fake_clock(monkeypatch, itertools.count(100.0, 0.01).__next__)
    adapter.max6675_precharge(6, (15, 16))
    dev.capture_with_gen.side_effect = RuntimeError("boom")

    with pytest.raises(HardwareError, match="boom"):
        adapter.max6675_read(4, 15, 6, hold_cs_pins=(16, 3))

    assert 15 not in adapter._max6675_charged


def test_max6675_precharge_holds_two_pins_high_without_clocking(monkeypatch):
    adapter, dev = _max6675_adapter(b"\x00\x00")
    _fake_clock(monkeypatch, itertools.count(100.0, 0.01).__next__)

    adapter.max6675_precharge(6, (15, 16))

    dev._gen_capture_output_channels.assert_called_once_with(15, 6)
    dev.capture_with_gen.assert_called_once_with(
        rate_hz=1_000, nsamples=260, timeout=6, proto="SPI",
        spi_mosi_pin=15, spi_sclk_pin=6, spi_clk_div=50_000,
        spi_cs_pin=None, spi_miso_pin=None, spi_de_pin=16,
        spi_miso_channel=0, spi_symbols=_MAX6675_PRECHARGE_FRAME_SYMBOLS,
        fast_mode=False, reset_board=False)
    assert len(_MAX6675_PRECHARGE_FRAME_SYMBOLS) == 540
    assert set(_MAX6675_PRECHARGE_FRAME_SYMBOLS) == {0b01}
    # 540 symbols at (50,000 - 1 + 1.25) / 100.2 MHz hold the pins about 0.27 s.
    assert 540 * 50_000 / 100.2e6 >= 0.26
    dev._aux_pins.assert_called_once_with()
    dev._set_gen_capture_aux.assert_called_once_with()
    assert set(adapter._max6675_charged) == {15, 16}


def test_max6675_precharge_of_one_pin_leaves_de_unused(monkeypatch):
    adapter, dev = _max6675_adapter(b"\x00\x00")
    _fake_clock(monkeypatch, itertools.count(100.0, 0.01).__next__)

    adapter.max6675_precharge(6, [16])

    assert dev.capture_with_gen.call_args.kwargs["spi_de_pin"] is None
    assert set(adapter._max6675_charged) == {16}


def test_max6675_precharge_failure_records_nothing():
    adapter, dev = _max6675_adapter(side_effect=RuntimeError("usb"))
    adapter._max6675_charged[15] = 1.0

    with pytest.raises(HardwareError, match="MAX6675 precharge failed: usb"):
        adapter.max6675_precharge(6, (15,))

    assert adapter._max6675_charged == {}
    dev._aux_pins.assert_called_once_with()


def test_max6675_precharge_propagates_hardware_errors_and_survives_cleanup_failure():
    adapter, dev = _max6675_adapter(side_effect=HardwareError("device busy"))
    dev._aux_pins = Mock(side_effect=RuntimeError("aux stuck"))

    with pytest.raises(HardwareError, match="device busy"):
        adapter.max6675_precharge(6, (15,))
    dev._set_gen_capture_aux.assert_not_called()


def test_max6675_precharge_with_no_capture_data_is_a_failure():
    adapter, _dev = _max6675_adapter(b"")

    with pytest.raises(HardwareError, match="returned no capture"):
        adapter.max6675_precharge(6, (15,))
    assert adapter._max6675_charged == {}


@pytest.mark.parametrize("pins", [(), (15, 16, 17), (15, 15), (15, 6), (23,), (-1,),
                                  (True,), ("15",)])
def test_max6675_precharge_rejects_bad_pins(pins):
    adapter, dev = _max6675_adapter(b"\x00\x00")

    with pytest.raises(HardwareError, match="one or two different external CS pins"):
        adapter.max6675_precharge(6, pins)
    dev.capture_with_gen.assert_not_called()


def test_max6675_precharge_rejects_a_bad_sck_pin_and_a_non_sequence():
    adapter, dev = _max6675_adapter(b"\x00\x00")

    with pytest.raises(HardwareError, match="one or two different"):
        adapter.max6675_precharge(23, (15,))
    with pytest.raises(HardwareError, match="tuple or list"):
        adapter.max6675_precharge(6, 15)
    dev.capture_with_gen.assert_not_called()


def test_max6675_precharge_requires_a_device_and_generation_4():
    adapter = ExistingHostAdapter()
    with pytest.raises(HardwareError, match="Device not connected"):
        adapter.max6675_precharge(6, (15,))

    adapter, dev = _max6675_adapter(b"\x00\x00")
    dev.gen_capture_unlimited = False
    with pytest.raises(HardwareError, match="generation 4"):
        adapter.max6675_precharge(6, (15,))
    dev.capture_with_gen.assert_not_called()


def test_max6675_two_pin_propagates_hardware_error_and_still_cleans_up():
    adapter, dev = _max6675_adapter(
        side_effect=HardwareError("device busy"))

    with pytest.raises(HardwareError, match="device busy"):
        adapter.max6675_read(4, 3, 6, hold_cs_pins=(16, 15))
    dev._aux_pins.assert_called_once_with()
    dev._set_gen_capture_aux.assert_called_once_with()


def test_max6675_two_pin_cleanup_failure_does_not_mask_the_result():
    adapter, dev = _max6675_adapter(
        _max6675_two_pin_capture_bytes(_bits(0x0123)))
    dev._aux_pins = Mock(side_effect=RuntimeError("aux stuck"))

    assert adapter.max6675_read(4, 3, 6, hold_cs_pins=(16, 15)) == {
        "raw": 0x0123, "clocks": 16}
    dev._set_gen_capture_aux.assert_not_called()


def test_digital_readback_defaults_to_rle_and_analog_or_packed_paths_force_raw():
    adapter = ExistingHostAdapter()
    assert CaptureSettings().readback_compression == "rle"
    assert adapter._digital_readback_compression(CaptureSettings()) == "rle"
    assert adapter._digital_readback_compression(
        CaptureSettings(mode="rolling", readback_compression="delta_rle")) == "delta_rle"
    assert adapter._digital_readback_compression(
        CaptureSettings(mode="single", packed_mode=True)) == "raw"
    assert adapter._digital_readback_compression(CaptureSettings(mode="mixed")) == "raw"
    assert adapter._digital_readback_compression(CaptureSettings(mode="analog_fast")) == "raw"


def test_max6675_capture_windows_cover_their_patterns():
    from app.hardware import existing_host_adapter as host
    symbol_s = (host._MAX6675_SPI_CLK_DIV - 1 + 1.25) / 100.2e6
    slow_window = host._MAX6675_CAPTURE_SAMPLES / host._MAX6675_CAPTURE_RATE_HZ
    assert slow_window >= len(host._MAX6675_FRAME_SYMBOLS) * symbol_s + 0.005
    assert host._MAX6675_CAPTURE_RATE_HZ * symbol_s >= 4          # samples per symbol
    # the precharge only has to hold CS high for one conversion (0.22 s max) plus margin
    precharge_window = (host._MAX6675_PRECHARGE_CAPTURE_SAMPLES
                        / host._MAX6675_PRECHARGE_CAPTURE_RATE_HZ)
    assert 0.25 <= precharge_window <= len(host._MAX6675_PRECHARGE_FRAME_SYMBOLS) * symbol_s


def test_no_trigger_does_not_reconnect_the_board():
    adapter = ExistingHostAdapter(); dev = FakeHostDevice(); adapter._dev = dev
    dev.capture.return_value = b""
    dev.last_capture_untriggered = True
    settings = CaptureSettings(num_samples=8, mode="triggered")
    settings.trigger.type = "rising"
    settings.trigger.channels = [1]
    with patch.object(adapter, "_recover_after_failed_capture") as recover:
        with pytest.raises(NoTriggerError, match="No trigger"):
            adapter.capture(settings)
    recover.assert_not_called()
    assert adapter.get_capabilities().supports_pre_trigger is False


@pytest.mark.parametrize("kind", ["rising", "falling"])
def test_an_edge_trigger_without_a_channel_is_refused(kind):
    adapter = ExistingHostAdapter(); adapter._dev = FakeHostDevice()
    settings = CaptureSettings(num_samples=8, mode="single")
    settings.trigger.type = kind
    findings = adapter.validate_settings(settings)
    assert any(f["level"] == "error" and "select channels" in f["message"] for f in findings)
