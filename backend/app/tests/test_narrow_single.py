"""digital_narrow_single: the finite capture of 1, 2, 4 or 8 packed channels."""
import time
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from app.capture.capture_manager import SINGLE_MODES, CaptureManager
from app.capture.modes import LIVE_MODES, NARROW_MODES
from app.capture.session import CaptureSettings, DeviceMetadata, TriggerConfig
from app.capture.session_store import SessionStore
from app.hardware.base import HardwareError, NoTriggerError
from app.hardware.existing_host_adapter import DIGITAL_SDRAM_WORDS, ExistingHostAdapter
from app.hardware.mock_device import MockDevice
from app.hardware.strategies.digital import NO_PRE_TRIGGER
from app.hardware.strategies.narrow_digital import NarrowDigitalCaptureStrategy
from app.mil import service as mil_service
from app.tests.test_existing_host_adapter import FakeHostDevice
from driver.wire_format import MODE_NARROW_DIGITAL, narrow_digital_flags

MODE = "digital_narrow_single"


def _settings(channels=(3,), num_samples=64, mode=MODE, **kw):
    kw.setdefault("sample_rate", 200_000_000)
    return CaptureSettings(mode=mode, num_samples=num_samples,
                           enabled_digital=list(channels), **kw)


def _device(data=b"\xff\xff" * 4):
    dev = FakeHostDevice()
    dev.narrow_lanes = True
    dev.capture = Mock(return_value=data)
    return dev


def _adapter(dev):
    adapter = ExistingHostAdapter()
    adapter._dev = dev
    adapter._meta = DeviceMetadata()
    return adapter


def _errors(adapter, settings):
    return [f["message"] for f in adapter.validate_settings(settings)
            if f["level"] == "error"]


def test_the_single_mode_is_not_a_live_mode():
    assert MODE not in LIVE_MODES and MODE in SINGLE_MODES
    assert NARROW_MODES == {"digital_narrow", MODE}
    assert ExistingHostAdapter()._strategy_for(_settings()) is not None


@pytest.mark.parametrize("auto_rearm", [False, True])
def test_it_never_streams(auto_rearm):
    adapter = _adapter(_device())
    assert not CaptureManager._use_ring_stream(
        adapter, _settings(auto_rearm=auto_rearm))
    assert CaptureManager._use_ring_stream(adapter, _settings(mode="digital_narrow"))


@pytest.mark.parametrize("mil_running, accelerometer", [(True, False), (False, True)])
def test_mil_and_accelerometer_live_routes_leave_it_alone(
        tmp_path, monkeypatch, mil_running, accelerometer):
    emulator = SimpleNamespace(status=lambda: SimpleNamespace(running=mil_running),
                               start_live_capture=Mock())
    monkeypatch.setattr(mil_service, "emulator", emulator)
    accel = SimpleNamespace(status=lambda: {"running": accelerometer},
                            live_capture_active=False, start_live_capture=Mock())
    dev = _device()
    dev.stream_ring_capture = Mock(side_effect=AssertionError("streamed"))
    manager = CaptureManager(SessionStore(tmp_path))
    manager.device = _adapter(dev)
    monkeypatch.setattr(manager, "require_device", lambda: manager.device)
    manager._accelerometer_service = accel

    manager.start_capture(_settings(), "once")
    manager._cap_thread.join(10)

    emulator.start_live_capture.assert_not_called()
    accel.start_live_capture.assert_not_called()
    dev.capture.assert_called_once()
    assert manager.capture_state == "done"
    session = manager.store.get(manager.last_session_id)
    assert session.settings.mode == MODE and session.num_samples == 64
    # only the captured line is on; the others were never recorded
    assert [c.id for c in session.channels if c.enabled] == ["d3"]
    assert manager._captured_channel_ids(session) == {"d3"}


@pytest.mark.parametrize("lanes", [1, 2, 4, 8])
def test_validation_takes_the_sample_clock_and_the_packed_depth(lanes):
    adapter = _adapter(_device())
    depth = DIGITAL_SDRAM_WORDS * (16 // lanes)
    channels = range(lanes)
    assert not _errors(adapter, _settings(channels, depth))
    errors = _errors(adapter, _settings(channels, depth + 1))
    assert errors == [f"{depth + 1} narrow samples exceeds packed capture depth {depth}"]
    maximum = adapter.get_capabilities().max_sample_rate
    assert maximum > 24e6
    assert not _errors(adapter, _settings(channels, sample_rate=maximum))
    assert any("exceeds device maximum" in e for e in _errors(
        adapter, _settings(channels, sample_rate=maximum * 1.1)))
    # the Live mode keeps its own ceiling
    assert any("MHz limit" in e for e in _errors(
        adapter, _settings(channels, mode="digital_narrow")))


def test_validation_applies_the_lane_layout_rules():
    adapter = _adapter(_device())
    assert any("at most 8 channels" in e for e in _errors(adapter, _settings([7, 8])))
    del adapter._dev.narrow_lanes
    assert any("generation 5" in e for e in _errors(adapter, _settings([0, 1])))


@pytest.mark.parametrize("lanes", [1, 2, 4, 8])
def test_a_sample_count_between_words_is_returned_exactly(lanes):
    per_word = 16 // lanes
    wanted = 3 * per_word + 1
    dev = _device(b"\xff\xff" * 4)
    result = _adapter(dev).capture(_settings(range(lanes), wanted))
    assert dev.capture.call_args.kwargs["nsamples"] == 4
    assert dev.capture.call_args.kwargs["pre_trigger"] == 0
    assert len(result.digital) == wanted
    assert np.all(result.digital == (1 << lanes) - 1)
    assert not result.truncated
    assert not any("requested" in w for w in result.warnings)


def test_truncation_is_reported_in_samples():
    dev = _device(b"\xff\xff" * 2)
    dev.last_capture_truncated = True
    result = _adapter(dev).capture(_settings(num_samples=64))
    assert result.truncated and len(result.digital) == 32
    assert any("committed 32 of 64 requested samples" in w for w in result.warnings)


def test_a_short_read_is_reported_in_samples():
    result = _adapter(_device(b"\xff\xff")).capture(_settings(num_samples=40))
    assert any("returned 16 effective samples for 40 requested" in w
               for w in result.warnings)


@pytest.mark.parametrize("codec", ["rle", "delta_rle", "raw"])
def test_the_chosen_readback_codec_is_used(codec):
    dev = _device()
    _adapter(dev).capture(_settings(readback_compression=codec))
    dev.set_readback_compression.assert_called_once_with(codec)


def test_packed_transfer_does_not_apply_to_it():
    dev = _device()
    result = _adapter(dev).capture(_settings(packed_mode=True))
    dev.set_packed_mode.assert_called_once_with(False)
    assert len(result.digital) == 64 and not result.analog


@pytest.mark.parametrize("fails", [False, True])
def test_the_narrow_flags_are_set_for_the_capture_and_restored(fails):
    dev = _device()
    dev._raw_flags = 0x10
    seen = []

    def capture(**kwargs):
        seen.append(dev._raw_flags)
        if fails:
            raise RuntimeError("link lost")
        return b"\xff\xff" * 4

    dev.capture = Mock(side_effect=capture)
    adapter = _adapter(dev)
    adapter._recover_after_failed_capture = Mock()
    if fails:
        with pytest.raises(HardwareError, match="link lost"):
            adapter.capture(_settings())
    else:
        adapter.capture(_settings())
    assert seen[0] == 0x10 | narrow_digital_flags(3, 1)
    assert seen[0] & MODE_NARROW_DIGITAL
    assert dev._raw_flags == 0x10


@pytest.mark.parametrize("kind", ["rising", "falling", "high", "low", "pattern"])
def test_a_register_trigger_is_passed_through_and_starts_the_capture(kind):
    dev = _device()
    result = _adapter(dev).capture(_settings(
        trigger=TriggerConfig(type=kind, channels=[3], pattern="1")))
    assert dev.capture.call_args.kwargs["trigger"] is not None
    assert result.trigger_sample == 0


def test_a_pre_trigger_request_is_refused_with_the_usual_warning():
    dev = _device()
    result = _adapter(dev).capture(_settings(trigger=TriggerConfig(
        type="rising", channels=[3], pre_trigger_samples=8)))
    assert dev.capture.call_args.kwargs["pre_trigger"] == 0
    assert NO_PRE_TRIGGER in result.warnings


def test_a_software_trigger_is_found_after_the_capture(tmp_path):
    dev = _device(b"\x00\xff" * 4)     # low for 8 samples, high for 8, ...
    manager = CaptureManager(SessionStore(tmp_path))
    manager.device = _adapter(dev)
    settings = _settings(trigger=TriggerConfig(
        type="pulse_wider", channels=[3], width_s=2e-8, execution="post_capture"))
    manager._capture_worker(settings, "")
    assert dev.capture.call_args.kwargs["trigger"] is None
    assert manager.store.get(manager.last_session_id).trigger_sample == 8


def test_no_trigger_within_the_timeout_says_so():
    dev = _device(b"")
    dev.last_capture_untriggered = True
    with pytest.raises(NoTriggerError, match="No trigger within 10 s"):
        _adapter(dev).capture(_settings(
            trigger=TriggerConfig(type="rising", channels=[3])))
    dev.capture.assert_called_once()


def test_the_timeout_outlasts_a_slow_deep_capture():
    dev = _device()
    NarrowDigitalCaptureStrategy()._do_capture(
        dev, _settings(num_samples=DIGITAL_SDRAM_WORDS * 16, sample_rate=10_000))
    assert dev.capture.call_args.kwargs["timeout"] > DIGITAL_SDRAM_WORDS * 16 / 10_000


def test_progress_counts_samples_not_words():
    seen = []
    dev = _device()

    def capture(**kwargs):
        kwargs["progress_cb"](b"", 4, 4)
        return b"\xff\xff" * 4

    dev.capture = Mock(side_effect=capture)
    _adapter(dev).capture(_settings(num_samples=60),
                          progress=lambda *a: seen.append(a[:2]))
    assert seen == [(60, 60)]


def test_the_live_mode_capture_is_unchanged():
    dev = _device()
    progress = Mock()
    result = NarrowDigitalCaptureStrategy()._do_capture(
        dev, _settings(mode="digital_narrow", trigger=TriggerConfig(
            type="rising", channels=[3], pre_trigger_samples=8)),
        trigger=(1, 1), progress=progress)
    assert result.trigger_sample is None and len(result.warnings) == 1
    assert dev.capture.call_args.kwargs["timeout"] == 3
    assert dev.capture.call_args.kwargs["progress_cb"] is progress


def test_the_mock_device_captures_it():
    device = MockDevice()
    # the page offers it at the full sample clock first
    assert not _errors(device, _settings([0], sample_rate=200e6))
    device.connect()
    settings = _settings(num_samples=4096, sample_rate=1_000_000)
    assert not [f for f in device.validate_settings(settings) if f["level"] == "error"]
    result = device.capture(settings)
    assert len(result.digital) == 4096 and result.dropped_samples is None


def test_the_capture_tool_accepts_and_documents_it(monkeypatch):
    from app.mcp import server

    submitted = []
    monkeypatch.setattr(server, "_claim_control", lambda force: None)
    monkeypatch.setattr(server.capture_manager, "require_device", lambda: None)
    monkeypatch.setattr(server.capture_manager, "submit_capture_job",
                        lambda settings, *a, **kw: submitted.append(settings) or {})
    server.capture(mode=MODE, enabled_digital=[0], num_samples=64)
    assert submitted[0].mode == MODE
    assert MODE in server.capture.__doc__
