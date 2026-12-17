"""Decoders carry over from one capture to the next (copy_decoders_from)."""
from __future__ import annotations

from unittest.mock import Mock

from app.api import capture as capture_api
from app.capture.capture_manager import CaptureManager
from app.capture.session import (CaptureSettings, DecoderInstance, Session,
                                 default_digital_channels)
from app.capture.session_store import SessionStore
from app.hardware.mock_device import MockDevice


def _manager(tmp_path) -> CaptureManager:
    manager = CaptureManager(SessionStore(tmp_path))
    manager.device = MockDevice()
    manager.device.connect()
    manager.device_kind = "mock"
    manager.run_decoder = Mock()
    return manager


def _source(manager, *decoders: DecoderInstance) -> Session:
    session = Session(name="source", channels=default_digital_channels(16),
                      decoders=list(decoders))
    manager.store.save(session)
    return session


def _uart(**extra) -> DecoderInstance:
    fields = dict(id="old-uart", decoder_id="uart", name="Serial", channels={"rx": "d3"},
                  settings={"baud": 9600}, region=[1, 2], status="done", event_count=7,
                  warning_count=2, quality_score=0.5, error="x")
    fields.update(extra)
    return DecoderInstance(**fields)


def _capture(manager, source_id) -> Session:
    manager._capture_worker(CaptureSettings(num_samples=64, mock_scenario="uart"), "", source_id)
    assert manager.capture_state == "done"
    return manager.store.get(manager.last_session_id)


def test_decoders_are_copied_fresh_and_run(tmp_path):
    manager = _manager(tmp_path)
    off = DecoderInstance(id="old-spi", decoder_id="spi", enabled=False,
                          channels={"sclk": "d0", "mosi": "d1"}, status="done")
    source = _source(manager, _uart(), off)
    new = _capture(manager, source.id)

    assert [d.decoder_id for d in new.decoders] == ["uart", "spi"]
    uart, spi = new.decoders
    assert uart.id.startswith("dec") and uart.id != "old-uart"
    assert (uart.name, uart.channels, uart.settings, uart.enabled) == (
        "Serial", {"rx": "d3"}, {"baud": 9600}, True)
    assert (uart.region, uart.status, uart.error, uart.event_count, uart.warning_count,
            uart.quality_score) == (None, "idle", None, 0, 0, None)
    assert spi.enabled is False
    # the copy owns its settings, and only the enabled decoder is run
    assert uart.settings is not source.decoders[0].settings
    manager.run_decoder.assert_called_once()
    assert manager.run_decoder.call_args.args[1].id == uart.id
    # the saved session has them too, and the source is untouched
    assert manager.store.get(new.id).decoders[0].id == uart.id
    assert manager.store.get(source.id).decoders[0].id == "old-uart"
    assert not [d for d in new.diagnostics if "carried over" in d["message"]]


def test_decoders_with_missing_channels_are_skipped_and_noted(tmp_path):
    manager = _manager(tmp_path)
    source = _source(
        manager, _uart(),
        DecoderInstance(id="wide", decoder_id="spi", name="", channels={"sclk": "d0", "mosi": "d20", "miso": ""}),
        DecoderInstance(id="mystery", decoder_id="no-such-type", channels={}))
    new = _capture(manager, source.id)

    assert [d.decoder_id for d in new.decoders] == ["uart"]
    notes = [d["message"] for d in new.diagnostics]
    assert "Decoder not carried over: spi (no channel d20)" in notes
    assert "Decoder not carried over: no-such-type (unknown decoder type)" in notes
    assert all(d["level"] == "warning" for d in new.diagnostics if "carried over" in d["message"])


def test_missing_or_empty_source_just_captures(tmp_path):
    manager = _manager(tmp_path)
    assert _capture(manager, "no-such-session").decoders == []
    assert _capture(manager, _source(manager).id).decoders == []
    assert _capture(manager, None).decoders == []
    manager.run_decoder.assert_not_called()


def test_stacked_decoders_follow_their_upstream_decoder(tmp_path):
    manager = _manager(tmp_path)
    stacked = DecoderInstance(id="modbus", decoder_id="modbus_rtu", channels={})
    source = _source(manager, stacked, _uart())
    new = _capture(manager, source.id)
    # upstream first, so the stacked one can find it when it runs
    assert [d.decoder_id for d in new.decoders] == ["uart", "modbus_rtu"]
    assert [c.args[1].decoder_id for c in manager.run_decoder.call_args_list] == ["uart", "modbus_rtu"]

    # its upstream is not carried over (missing channel), so neither is it
    manager.run_decoder.reset_mock()
    source = _source(manager, stacked, _uart(channels={"rx": "d99"}))
    new = _capture(manager, source.id)
    assert new.decoders == []
    assert any("modbus_rtu (its 'uart' decoder was not carried over)" in d["message"]
               for d in new.diagnostics)
    manager.run_decoder.assert_not_called()


def test_a_failing_carry_over_never_fails_the_capture(tmp_path):
    manager = _manager(tmp_path)
    manager.run_decoder = Mock(side_effect=ValueError("boom"))
    source = _source(manager, _uart())
    new = _capture(manager, source.id)
    assert new.id and manager.capture_state == "done"


def test_queued_job_carries_decoders_over(tmp_path):
    manager = _manager(tmp_path)
    source = _source(manager, _uart())
    job = manager.submit_capture_job(
        CaptureSettings(num_samples=64, mock_scenario="uart"), "q",
        copy_decoders_from=source.id)
    assert job["copy_decoders_from"] == source.id
    manager._queue_thread.join(timeout=10)
    status = manager.job_status(job["id"])
    assert status["state"] == "done", status
    assert [d.decoder_id for d in manager.store.get(status["session_id"]).decoders] == ["uart"]


def test_the_decoders_really_run_on_the_new_capture(tmp_path):
    manager = _manager(tmp_path)
    del manager.run_decoder  # use the real one
    source = _source(manager, _uart())
    new = _capture(manager, source.id)
    for _ in range(200):
        if manager.store.get(new.id).decoders[0].status in ("done", "error"):
            break
        import time
        time.sleep(0.05)
    assert manager.store.get(new.id).decoders[0].status == "done"


def test_the_api_forwards_copy_decoders_from(monkeypatch):
    manager = Mock()
    monkeypatch.setattr(capture_api, "capture_manager", manager)
    monkeypatch.setattr(capture_api, "require_control", lambda _: None)
    req = capture_api.CaptureRequest(settings=CaptureSettings(), name="n", copy_decoders_from="s1")
    capture_api.start_capture(req, "c")
    manager.start_capture.assert_called_once_with(
        req.settings, "n", copy_decoders_from="s1", copy_channels_from=None)
    capture_api.submit_capture_job(req, "c")
    manager.submit_capture_job.assert_called_once_with(
        req.settings, "n", copy_decoders_from="s1", copy_channels_from=None)
    assert capture_api.CaptureRequest(settings=CaptureSettings()).copy_decoders_from is None
