"""Every capture mode, once: which signals it takes and whether it streams.

The mode names are stored in saved sessions, so they never change. Ask these
sets rather than listing names at the call site.
"""

# mode: (source, live)
MODES = {
    "single": ("digital", False),
    "triggered": ("digital", False),
    "continuous": ("digital", True),
    "rolling": ("digital", True),
    "digital_narrow": ("digital_narrow", True),
    "digital_narrow_single": ("digital_narrow", False),
    "mixed": ("mixed", False),
    "mixed_continuous": ("mixed", True),
    "analog": ("analog_fast", False),
    "analog_fast": ("analog_fast", False),
    "analog_continuous": ("analog_fast", True),
    "analog_pair": ("analog_pair", False),
    "analog_pair_continuous": ("analog_pair", True),
    "analog_all": ("analog_all", False),
    "analog_all_continuous": ("analog_all", True),
}

LIVE_MODES = frozenset(m for m, (_, live) in MODES.items() if live)
NARROW_MODES = frozenset(
    m for m, (source, _) in MODES.items() if source == "digital_narrow")
MIXED_MODES = frozenset(m for m, (source, _) in MODES.items() if source == "mixed")
ANALOG_ONLY_MODES = frozenset(
    m for m, (source, _) in MODES.items() if source.startswith("analog"))
ANALOG_MODES = ANALOG_ONLY_MODES | MIXED_MODES
