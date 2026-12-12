from typing import get_args

from app.capture import modes
from app.capture.session import CaptureSettings


def test_table_covers_exactly_the_modes_a_capture_accepts():
    accepted = get_args(CaptureSettings.model_fields["mode"].annotation)
    assert set(modes.MODES) == set(accepted)


def test_derived_sets_keep_their_meaning():
    assert modes.LIVE_MODES == {
        "continuous", "rolling", "digital_narrow", "mixed_continuous",
        "analog_continuous", "analog_pair_continuous", "analog_all_continuous"}
    assert modes.MIXED_MODES == {"mixed", "mixed_continuous"}
    assert modes.ANALOG_ONLY_MODES == {
        "analog", "analog_fast", "analog_continuous", "analog_pair",
        "analog_pair_continuous", "analog_all", "analog_all_continuous"}
