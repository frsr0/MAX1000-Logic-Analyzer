"""Channel setup carries over from one capture to the next (copy_channels_from)."""
from __future__ import annotations

import time
from unittest.mock import Mock

import numpy as np
import pytest
from pydantic import ValidationError

from app.api import capture as capture_api
from app.capture import capture_manager as capture_module
from app.capture.capture_manager import CaptureManager
from app.capture.session import (CaptureSettings, ChannelInfo, DecoderInstance,
                                 Session, default_analog_channels,
                                 default_digital_channels)
from app.capture.session_store import SessionStore
from app.hardware.mock_device import MockDevice
from app.waveform import analogue, digital
from app.waveform.derived import create_derived_channel


def _manager(tmp_path) -> CaptureManager:
    manager = CaptureManager(SessionStore(tmp_path))
    manager.device = MockDevice()
    manager.device.connect()
    manager.device_kind = "mock"
    return manager


def _source(manager, channels=None) -> Session:
    session = Session(name="source",
                      channels=channels if channels is not None
                      else default_digital_channels(16))
    manager.store.save(session)
    return session


def _capture(manager, source_id, **settings) -> Session:
    settings.setdefault("mock_scenario", "uart")
    manager._capture_worker(CaptureSettings(num_samples=64, **settings), "",
                            None, source_id)
    assert manager.capture_state == "done"
    return manager.store.get(manager.last_session_id)


def _by_id(session):
    return {c.id: c for c in session.channels}


def test_names_colours_and_hidden_lines_are_copied(tmp_path):
    manager = _manager(tmp_path)
    chans = default_digital_channels(16)
    chans[3].name, chans[3].color = "RX", "#ff0000"
    chans[5].enabled = False
    source = _source(manager, chans)
    new = _capture(manager, source.id)
    ch = _by_id(new)
    assert (ch["d3"].name, ch["d3"].color) == ("RX", "#ff0000")
    assert ch["d5"].enabled is False
    assert ch["d4"].name == chans[4].name
    # saved too
    assert _by_id(manager.store.get(new.id))["d3"].name == "RX"


def test_a_line_this_capture_leaves_off_stays_off(tmp_path):
    manager = _manager(tmp_path)
    source = _source(manager)  # everything shown
    new = _capture(manager, source.id, enabled_digital=[0, 1])
    ch = _by_id(new)
    assert ch["d0"].enabled and not ch["d9"].enabled


def test_lines_a_narrow_capture_never_recorded_are_not_hidden_next_time(tmp_path):
    manager = _manager(tmp_path)
    chans = default_digital_channels(16)
    for c in chans[2:]:
        c.enabled = False          # off because the source only took d0-d1
    chans[1].enabled = False       # off because the user hid it
    source = Session(name="narrow", channels=chans,
                     settings=CaptureSettings(enabled_digital=[0, 1]))
    manager.store.save(source)
    new = _capture(manager, source.id)
    ch = _by_id(new)
    assert ch["d9"].enabled and ch["d0"].enabled
    assert ch["d1"].enabled is False


def test_mixed_mode_with_no_line_list_recorded_every_line(tmp_path):
    chans = default_digital_channels(16) + default_analog_channels(1)
    source = Session(name="mixed", channels=chans,
                     settings=CaptureSettings(mode="mixed", enabled_digital=[]))
    captured = CaptureManager._captured_channel_ids(source)
    assert {f"d{i}" for i in range(16)} <= captured
    assert chans[-1].id in captured


def test_analog_settings_are_copied(tmp_path):
    manager = _manager(tmp_path)
    a = default_analog_channels(1, adc_channels=[3])[0]
    a.name, a.units, a.volts_per_div, a.offset = "Sense", "A", 0.2, 0.5
    a.probe_attenuation, a.cal_gain, a.cal_offset, a.threshold = 10.0, 1.1, 0.01, 2.5
    source = _source(manager, [a])
    new = Session(name="n", channels=default_analog_channels(1, adc_channels=[3]))
    manager.store.save(new)
    manager._carry_over_channels(new, source.id)
    c = _by_id(manager.store.get(new.id))["a3"]
    assert (c.name, c.units, c.volts_per_div, c.offset) == ("Sense", "A", 0.2, 0.5)
    assert (c.probe_attenuation, c.cal_gain, c.cal_offset, c.threshold) == (10.0, 1.1, 0.01, 2.5)


def test_buses_and_derived_channels_follow_when_their_members_exist(tmp_path):
    manager = _manager(tmp_path)
    chans = default_digital_channels(16)
    chans += [
        ChannelInfo(id="bus_a", name="ADDR", type="bus", members=["d0", "d1"]),
        ChannelInfo(id="bus_gone", name="WIDE", type="bus", members=["d0", "d40"]),
        ChannelInfo(id="bus_empty", name="NONE", type="bus", members=[]),
        ChannelInfo(id="x_maj", name="Maj", type="derived", source="d2",
                    derive={"kind": "majority3"}),
        ChannelInfo(id="x_gone", name="Lost", type="derived", source="d40",
                    derive={"kind": "majority3"}),
        ChannelInfo(id="x_bare", name="Bare", type="derived"),
        ChannelInfo(id="bus_der", name="D", type="bus", members=["x_maj", "d1"]),
        ChannelInfo(id="bus_lost", name="L", type="bus", members=["x_gone"]),
        ChannelInfo(id="dec_row", name="Row", type="decoder"),
    ]
    source = _source(manager, chans)
    new = _capture(manager, source.id)
    ch = _by_id(new)
    assert ch["bus_a"].members == ["d0", "d1"] and ch["bus_a"].name == "ADDR"
    assert ch["x_maj"].derive == {"kind": "majority3"}
    assert ch["bus_der"].members == ["x_maj", "d1"]
    assert "x_maj" in manager.store.load_waveform(new.id).derived_digital
    # x_bare has nothing to be computed from
    for gone in ("bus_gone", "bus_empty", "bus_lost", "x_gone", "x_bare",
                 "dec_row"):
        assert gone not in ch
    assert not new.diagnostics
    # a copy, not shared with the source
    assert ch["bus_a"] is not chans[16]


def _analog_source(manager, build):
    """A mixed capture with derived channels added by *build(add, analog ids)*."""
    source = _capture(manager, None, mode="mixed", analog_enabled=True)
    wf = manager.store.load_waveform(source.id)

    def add(ref, **derive):
        return create_derived_channel(source, wf, ref, derive)

    build(add, [c.id for c in source.channels if c.type == "analog"])
    manager.store.save_waveform(source.id, wf)
    manager.store.save(source)
    return source


def test_every_derived_channel_is_computed_again(tmp_path):
    manager = _manager(tmp_path)
    made = {}

    def build(add, ids):
        made["filter"] = add(ids[0], kind="moving_average", window=3)
        made["twice"] = add(made["filter"].id, kind="median", window=3)
        made["math"] = add(made["filter"].id, kind="subtract", source2=ids[1])
        made["level"] = add(made["math"].id, kind="threshold", level=0.4,
                            hysteresis=0.2)
        made["auto"] = add(made["math"].id, kind="threshold")
        made["bits"] = add(made["math"].id, kind="majority3")
        made["digital"] = add("d0", kind="debounce", hold=2)
        made["again"] = add(made["digital"].id, kind="min_pulse", min_width=2)

    source = _analog_source(manager, build)
    math = next(c for c in source.channels if c.id == made["math"].id)
    math.threshold, math.volts_per_div = 0.5, 0.2
    made["filter"].name, made["filter"].color = "smooth", "#123456"
    made["digital"].enabled = False
    # dependants first
    source.channels.reverse()
    manager.store.save(source)
    new = _capture(manager, source.id, mode="mixed", analog_enabled=True)
    ch, wf = _by_id(new), manager.store.load_waveform(new.id)
    assert {c.id for c in made.values()} <= set(ch) and not new.diagnostics
    for info in made.values():
        data = wf.analog if ch[info.id].type == "analog" else wf.derived_digital
        assert len(data[info.id]) == new.num_samples
    assert (ch[made["filter"].id].name, ch[made["filter"].id].color) == (
        "smooth", "#123456")
    assert ch[made["digital"].id].enabled is False
    assert (math.threshold, math.volts_per_div) == (
        ch[math.id].threshold, ch[math.id].volts_per_div)
    a, b = "a0", "a1"
    smooth = analogue.moving_average(wf.analog[a], 3)
    np.testing.assert_allclose(wf.analog[math.id], smooth - wf.analog[b], atol=1e-6)
    diff = wf.analog[math.id]
    np.testing.assert_array_equal(
        wf.derived_digital[made["level"].id],
        analogue.threshold_to_digital(diff, 0.4, 0.2))
    # no level given: the carried level of its source, as its bits use too
    np.testing.assert_array_equal(wf.derived_digital[made["auto"].id], diff > 0.5)
    np.testing.assert_array_equal(
        wf.derived_digital[made["bits"].id],
        digital.majority3((diff >= 0.5).astype(np.uint8)))


@pytest.mark.parametrize("error", [ValueError("bad"), RuntimeError("worse")])
def test_one_derived_channel_that_fails_loses_only_itself(tmp_path, monkeypatch, error):
    manager = _manager(tmp_path)
    made = []

    def build(add, ids):
        made.extend([add("d0", kind="majority3"), add("d1", kind="majority3")])
        made.append(add(made[0].id, kind="majority3"))

    source = _analog_source(manager, build)
    source.channels.append(ChannelInfo(id="bus_a", name="B", type="bus",
                                       members=["d0", "d1"]))
    source.channels[3].name = "kept"
    manager.store.save(source)

    def create(session, wf, ref, derive, name):
        if ref == "d0":
            raise error
        return create_derived_channel(session, wf, ref, derive, name)

    monkeypatch.setattr(capture_module, "create_derived_channel", create)
    new = _capture(manager, source.id, mode="mixed", analog_enabled=True)
    ch = _by_id(new)
    assert made[1].id in ch and "bus_a" in ch and ch["d3"].name == "kept"
    assert made[0].id not in ch and made[2].id not in ch
    (warning,) = new.diagnostics
    assert "not carried over" in warning["message"] and str(error) in warning["message"]


def test_an_input_this_capture_does_not_record_is_missing(tmp_path):
    manager = _manager(tmp_path)
    chans = default_digital_channels(16)
    chans += [
        ChannelInfo(id=f"x{i}", name=f"f{i}", type="derived", source=f"d{i}",
                    derive={"kind": "majority3"}) for i in (0, 9)]
    new = _capture(manager, _source(manager, chans).id, enabled_digital=[0, 1])
    assert "x0" in _by_id(new) and "x9" not in _by_id(new)


def test_live_lists_no_derived_channel_nor_a_bus_of_one(tmp_path):
    manager = _manager(tmp_path)
    chans = default_digital_channels(16) + [
        ChannelInfo(id="x_maj", name="Maj", type="derived", source="d2",
                    derive={"kind": "majority3"}),
        ChannelInfo(id="bus_der", name="D", type="bus", members=["x_maj", "d1"]),
        ChannelInfo(id="bus_raw", name="R", type="bus", members=["d0", "d1"])]
    source = _source(manager, chans)
    settings = CaptureSettings(mode="continuous", num_samples=64, mock_scenario="uart")
    result = manager.device.capture(settings)
    live = manager._result_to_live_session(settings, result, "r", 1, None, source.id)
    ids = set(_by_id(live))
    assert "bus_raw" in ids and not ids & {"x_maj", "bus_der"}


def test_a_decoder_on_a_derived_channel_finds_its_data(tmp_path):
    manager = _manager(tmp_path)
    source = _capture(manager, None)
    wf = manager.store.load_waveform(source.id)
    made = create_derived_channel(source, wf, "d0", {"kind": "majority3"})
    source.decoders = [DecoderInstance(id="old", decoder_id="uart",
                                       channels={"rx": made.id},
                                       settings={"baud": 115200})]
    manager.store.save(source)
    manager._capture_worker(
        CaptureSettings(num_samples=4000, mock_scenario="uart"), "",
        source.id, source.id)
    new_id = manager.last_session_id
    for _ in range(500):
        (inst,) = manager.store.get(new_id).decoders
        if inst.status in ("done", "error"):
            break
        time.sleep(0.02)
    assert (inst.status, inst.error) == ("done", None)
    assert inst.channels == {"rx": made.id} and inst.event_count > 0


def test_a_custom_order_is_followed_and_default_order_left_alone(tmp_path):
    manager = _manager(tmp_path)
    chans = default_digital_channels(16)
    reordered = [chans[2], chans[0]] + chans[3:] + [chans[1]]
    reordered.insert(0, ChannelInfo(id="bus_a", name="B", type="bus", members=["d0"]))
    source = _source(manager, reordered)
    new = _capture(manager, source.id)
    ids = [c.id for c in new.channels]
    assert ids[:3] == ["bus_a", "d2", "d0"] and ids[-1] == "d1"
    assert sorted(ids) == sorted([c.id for c in reordered])

    plain = _source(manager, default_digital_channels(16))
    new = _capture(manager, plain.id)
    assert [c.id for c in new.channels] == [f"d{i}" for i in range(16)]


def test_unknown_empty_or_missing_source_just_captures(tmp_path):
    manager = _manager(tmp_path)
    default = [c.name for c in _capture(manager, None).channels]
    assert [c.name for c in _capture(manager, "nope").channels] == default
    assert [c.name for c in _capture(manager, _source(manager, []).id).channels] == default


def test_a_failing_carry_over_never_fails_the_capture(tmp_path):
    manager = _manager(tmp_path)
    source = _source(manager)
    session = Session(name="n", channels=default_digital_channels(2))
    manager.store.save = Mock(side_effect=ValueError("boom"))
    manager._carry_over_channels(session, source.id)  # logged, not raised


def test_live_session_gets_the_setup_when_first_created(tmp_path):
    manager = _manager(tmp_path)
    chans = default_digital_channels(16)
    chans[1].name = "CLK"
    source = _source(manager, chans)
    manager._capture_worker(
        CaptureSettings(mode="digital_narrow", num_samples=64,
                        mock_scenario="uart"), "", None, source.id)
    live = manager.store.get(manager.last_session_id)
    assert _by_id(live)["d1"].name == "CLK"


def test_rolling_live_carries_once(tmp_path):
    manager = _manager(tmp_path)
    chans = default_digital_channels(16)
    chans[1].name = "CLK"
    source = _source(manager, chans)
    settings = CaptureSettings(mode="continuous", num_samples=64, mock_scenario="uart")
    result = manager.device.capture(settings)
    first = manager._result_to_live_session(settings, result, "r", 1, None, source.id)
    assert _by_id(first)["d1"].name == "CLK"
    first.channels[1].name = "edited"
    second = manager._result_to_live_session(settings, result, "r", 2, first, source.id)
    assert _by_id(second)["d1"].name == "edited"


def test_queued_job_and_api_forward_copy_channels_from(tmp_path, monkeypatch):
    manager = _manager(tmp_path)
    chans = default_digital_channels(16)
    chans[3].name = "RX"
    source = _source(manager, chans)
    job = manager.submit_capture_job(
        CaptureSettings(num_samples=64, mock_scenario="uart"), "q",
        copy_channels_from=source.id)
    assert job["copy_channels_from"] == source.id
    manager._queue_thread.join(timeout=10)
    status = manager.job_status(job["id"])
    assert status["state"] == "done", status
    assert _by_id(manager.store.get(status["session_id"]))["d3"].name == "RX"

    api_manager = Mock()
    monkeypatch.setattr(capture_api, "capture_manager", api_manager)
    monkeypatch.setattr(capture_api, "require_control", lambda _: None)
    req = capture_api.CaptureRequest(settings=CaptureSettings(), name="n",
                                     copy_channels_from="s1")
    capture_api.start_capture(req, "c")
    api_manager.start_capture.assert_called_once_with(
        req.settings, "n", copy_decoders_from=None, copy_channels_from="s1")
    capture_api.submit_capture_job(req, "c")
    api_manager.submit_capture_job.assert_called_once_with(
        req.settings, "n", copy_decoders_from=None, copy_channels_from="s1")


@pytest.mark.parametrize("mode,auto_rearm", [
    ("analog", False), ("analog_fast", False), ("analog_continuous", True)])
def test_one_channel_analog_names_the_chosen_input(tmp_path, mode, auto_rearm):
    """Id, name and pins follow analog_channel, in the mock as on hardware."""
    manager = _manager(tmp_path)
    settings = CaptureSettings(mode=mode, num_samples=64, analog_channel=3,
                               auto_rearm=auto_rearm,
                               mock_scenario="analog_demo")
    if auto_rearm:      # a Live run goes on until stopped
        def one_chunk(*args, **kwargs):
            result = MockDevice.capture(manager.device, *args, **kwargs)
            manager._stop_evt.set()
            return result
        manager.device.capture = one_chunk
    manager._capture_worker(settings, "")
    session = manager.store.get(manager.last_session_id)
    (channel,) = session.channels
    assert (channel.id, channel.name, channel.adc_channel) == ("a3", "AIN4 J1 / 6", 3)
    assert list(manager.store.load_waveform(session.id).analog) == ["a3"]
    assert session.settings.analog_channel == 3


def test_another_input_does_not_take_over_the_last_ones_setup(tmp_path):
    manager = _manager(tmp_path)
    first = _capture(manager, None, mode="analog")
    first.channels[0].name = "Battery"
    manager.store.save(first)
    same = _capture(manager, first.id, mode="analog")
    assert [(c.id, c.name) for c in same.channels] == [("a1", "Battery")]
    other = _capture(manager, first.id, mode="analog", analog_channel=2)
    assert [(c.id, c.name) for c in other.channels] == [("a2", "AIN1 J1 / 3")]


def test_analog_channel_defaults_to_ain3_and_is_validated():
    assert CaptureSettings().analog_channel == 1
    # saved sessions and API requests from before the field
    saved = Session(name="old").model_dump()
    del saved["settings"]["analog_channel"]
    assert Session(**saved).settings.analog_channel == 1
    for bad in (0, 5, -1, 1.5):
        with pytest.raises(ValidationError):
            CaptureSettings(analog_channel=bad)
