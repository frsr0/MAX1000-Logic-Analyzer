"""Session model — everything in the app is organised around capture sessions."""
from __future__ import annotations

import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Annotated, Any, Dict, Iterator, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from ..build_info import APP_COMMIT
from ..config import APP_VERSION

ChannelType = Literal["digital", "analog", "derived", "decoder", "bus"]
ReadbackCompression = Literal["raw", "delta_rle", "delta", "rle"]


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


class ChannelInfo(BaseModel):
    id: str                      # 'd0'..'d15', 'a0'.., 'x<id>' derived, 'bus<id>'
    name: str
    type: ChannelType = "digital"
    enabled: bool = True
    color: Optional[str] = None
    # analog display/calibration
    units: str = "V"
    volts_per_div: float = 1.0
    offset: float = 0.0
    probe_attenuation: float = 1.0
    cal_gain: float = 1.0
    cal_offset: float = 0.0
    threshold: float = 1.65
    coupling: Literal["dc", "ac", "unavailable"] = "unavailable"
    # bus channels
    members: List[str] = Field(default_factory=list)   # member digital channel ids
    display_base: Literal["bin", "hex", "dec", "ascii"] = "hex"
    # waveform row height multiplier (1.0 = default); UI display preference
    display_height_scale: float = 1.0
    # derived channels
    source: Optional[str] = None     # source channel id
    derive: Optional[Dict[str, Any]] = None  # e.g. {"kind":"threshold","level":1.6}
    # physical board mapping, when known
    board_label: Optional[str] = None
    fpga_pin: Optional[str] = None
    header: Optional[str] = None
    pin_index: Optional[int] = None
    adc_channel: Optional[int] = None
    physical_available: Optional[bool] = None


class TriggerConfig(BaseModel):
    type: Literal[
        "none", "rising", "falling", "any_edge", "high", "low", "pattern",
        "bus_value", "pulse_wider", "pulse_narrower", "timeout", "sequence",
        "uart_byte", "i2c_address", "i2c_nack", "spi_byte", "glitch",
        "decoder_error",
        "generic_pattern",
    ] = "none"
    channels: List[int] = Field(default_factory=list)   # digital channel indices
    channel_refs: List[str] = Field(default_factory=list)  # digital or derived ids for software search
    pattern: Optional[str] = None       # e.g. "1x0x" LSB first for pattern trigger
    value: Optional[int] = None         # bus value / byte match
    width_s: Optional[float] = None     # pulse width threshold
    baud: Optional[int] = None          # protocol trigger baud
    clock_source: str = "external_edge"
    clock_edge: str = "rising"
    start_mode: str = "edge_on_channel"
    start_channel: int = 0
    start_polarity: int = 0
    clock_channel: int = 0
    frame_width: int = 8
    match_mask: Optional[int] = 0xFFFFFFFF
    bit_order: str = "lsb_first"
    occurrence: int = 1                 # nth matching event for software search
    window_s: Optional[float] = None    # sequence/event qualification window
    sequence_steps: List[Dict[str, Any]] = Field(default_factory=list)
    min_duration_s: Optional[float] = None
    max_duration_s: Optional[float] = None
    consecutive: int = 1
    holdoff_s: Optional[float] = None
    rearm: bool = False
    pre_trigger_samples: int = 0
    position_pct: float = 0.0           # trigger position within capture, 0..100
    # filled in by the trigger capability model:
    execution: Literal["hardware", "post_capture", "unavailable"] = "hardware"


# Request bounds. The device adapters still apply the connected image's
# exact limits (validate_settings); these only keep nonsense out: zero,
# negative, NaN or infinite rates, absurd sample counts, out-of-range channels.
MAX_SAMPLE_RATE_HZ = 1e9
MAX_LOGICAL_SAMPLES = 1 << 27      # 16 x the 4 Mi SDRAM words (narrow packing)
MAX_REPEAT_COUNT = 100_000


class CaptureSettings(BaseModel):
    sample_rate: float = Field(default=1_000_000.0, gt=0, le=MAX_SAMPLE_RATE_HZ,
                               allow_inf_nan=False)
    num_samples: int = Field(default=10_000, ge=1, le=MAX_LOGICAL_SAMPLES)
    mode: Literal["single", "continuous", "rolling", "triggered", "digital_narrow", "analog", "mixed",
                  "digital_narrow_single",
                  "analog_fast", "analog_all", "analog_continuous",
                  "analog_all_continuous", "mixed_continuous",
                  "analog_pair", "analog_pair_continuous"] = "single"
    analog_enabled: bool = False
    # The two analog inputs of analog_pair modes, by analog channel number
    # (1..4 = a1..a4 = AIN3, AIN1, AIN4, AIN6, as in four-channel mode).
    analog_pair: List[int] = Field(default_factory=lambda: [1, 2])
    # Also return the 16 digital channels, on the analog time base (single
    # analog_pair captures only).
    analog_pair_digital: bool = False
    # The one input of the one-channel analog modes, numbered as analog_pair.
    analog_channel: int = Field(default=1, ge=1, le=4)
    enabled_digital: List[Annotated[int, Field(ge=0, le=15)]] = Field(
        default_factory=lambda: list(range(16)), max_length=16)
    trigger: TriggerConfig = Field(default_factory=TriggerConfig)
    auto_rearm: bool = False
    repeat_count: int = Field(default=1, ge=0, le=MAX_REPEAT_COUNT)
    auto_save: bool = False
    readback_compression: ReadbackCompression = "rle"
    # 16-channel Live above 1.5 MHz, up to 5 MHz: the ring is read back run-
    # length compressed. When the signals are too busy for that, Live goes on
    # at 1.5 MHz uncompressed (the session's sample_rate says so).
    fast_live: bool = False
    packed_mode: bool = False
    mock_scenario: Optional[str] = None   # mock device only

    @field_validator("analog_pair")
    @classmethod
    def _two_different_inputs(cls, pair: List[int]) -> List[int]:
        if len(pair) != 2 or pair[0] == pair[1] or not all(1 <= c <= 4 for c in pair):
            raise ValueError("analog_pair needs two different analog channels 1..4")
        return pair


class DecoderInstance(BaseModel):
    id: str
    decoder_id: str                       # registry id, e.g. 'uart'
    name: str = ""
    enabled: bool = True
    channels: Dict[str, str] = Field(default_factory=dict)  # role -> channel id
    settings: Dict[str, Any] = Field(default_factory=dict)
    region: Optional[List[int]] = None    # [start_sample, end_sample] or None=all
    status: Literal["idle", "running", "done", "error", "cancelled"] = "idle"
    error: Optional[str] = None
    event_count: int = 0
    warning_count: int = 0
    quality_score: Optional[float] = None  # 0..1 host-side confidence estimate


class MeasurementInstance(BaseModel):
    id: str
    type: str                              # registry measurement type id
    channels: List[str] = Field(default_factory=list)
    scope: Literal["capture", "cursors", "region"] = "capture"
    region: Optional[List[int]] = None
    settings: Dict[str, Any] = Field(default_factory=dict)
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None


class Marker(BaseModel):
    id: str
    sample: int
    label: str = ""
    note: str = ""
    kind: Literal["manual", "cursor_a", "cursor_b", "trigger", "error", "glitch"] = "manual"
    channel: Optional[str] = None
    color: Optional[str] = None


class ExportRecord(BaseModel):
    id: str
    format: str
    filename: str
    timestamp: float
    options: Dict[str, Any] = Field(default_factory=dict)


class DeviceMetadata(BaseModel):
    driver: str = ""
    device_name: str = ""
    connection: str = ""
    port: str = ""
    firmware_version: str = ""
    protocol_version: str = ""
    sys_clk_hz: float = 0
    sample_clk_hz: float = 0
    mock: bool = False
    extra: Dict[str, Any] = Field(default_factory=dict)


_loading_saved = ContextVar("loading_saved_session", default=False)


@contextmanager
def loading_saved_sessions() -> Iterator[None]:
    """Load saved sessions as they were saved: Session() stamps nothing."""
    token = _loading_saved.set(True)
    try:
        yield
    finally:
        _loading_saved.reset(token)


class Session(BaseModel):
    """A complete capture session. Raw samples live next to this in NPZ files;
    everything else is serialised here."""
    id: str = Field(default_factory=lambda: new_id("ses"))
    name: str = "Untitled capture"
    created_at: float = Field(default_factory=time.time)
    modified_at: float = Field(default_factory=time.time)
    # The app that made the session: its version and the commit it was built
    # from (build_info.build_id: full hash, "-dirty" for uncommitted changes;
    # "" for a session older than the field or an unknown build).
    app_version: str = ""
    app_commit: str = ""
    device: DeviceMetadata = Field(default_factory=DeviceMetadata)
    # capture configuration as run
    settings: CaptureSettings = Field(default_factory=CaptureSettings)
    sample_rate: float = 0.0
    divider: Optional[int] = None
    sample_clk_hz: float = 0.0
    num_samples: int = 0
    trigger_sample: Optional[int] = None
    channels: List[ChannelInfo] = Field(default_factory=list)
    # analysis state
    decoders: List[DecoderInstance] = Field(default_factory=list)
    measurements: List[MeasurementInstance] = Field(default_factory=list)
    markers: List[Marker] = Field(default_factory=list)
    notes: str = ""
    tags: List[str] = Field(default_factory=list)
    exports: List[ExportRecord] = Field(default_factory=list)
    diagnostics: List[Dict[str, Any]] = Field(default_factory=list)
    generator: Optional[Dict[str, Any]] = None

    def __init__(self, **data: Any) -> None:
        # A new session records the app that made it. Pydantic runs this when
        # it loads a saved session too, so loaders use loading_saved_sessions()
        # and a session keeps what it was saved with.
        if not _loading_saved.get():
            data.setdefault("app_version", APP_VERSION)
            data.setdefault("app_commit", APP_COMMIT)
        super().__init__(**data)

    def touch(self) -> None:
        self.modified_at = time.time()

    def summary(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "created_at": self.created_at,
            "modified_at": self.modified_at,
            "num_samples": self.num_samples,
            "sample_rate": self.sample_rate,
            "duration_s": self.num_samples / self.sample_rate if self.sample_rate else 0,
            "channel_count": len(self.channels),
            "has_analog": any(c.type == "analog" for c in self.channels),
            "decoder_count": len(self.decoders),
            "marker_count": len(self.markers),
            "tags": self.tags,
            "notes": self.notes[:200],
            "device": self.device.device_name,
            "mock": self.device.mock,
            "mode": self.settings.mode,
        }


def default_digital_channels(count: int = 16) -> List[ChannelInfo]:
    from ..hardware.max1000_board import default_digital_channel_pin_info

    palette = ["#4fc3f7", "#81c784", "#ffb74d", "#e57373", "#ba68c8",
               "#4db6ac", "#fff176", "#a1887f", "#90a4ae", "#f06292",
               "#7986cb", "#aed581", "#ff8a65", "#9575cd", "#4dd0e1", "#dce775"]
    channels = []
    for i in range(count):
        pin = default_digital_channel_pin_info(i)
        label = pin.get("board_label", f"PIN{pin.get('pin_index', i)}")
        channels.append(
            ChannelInfo(id=f"d{i}", name=f"CH{i} {label}", type="digital",
                        color=palette[i % len(palette)],
                        board_label=label,
                        fpga_pin=pin.get("fpga_pin"),
                        header=pin.get("header"),
                        pin_index=pin.get("pin_index"),
                        physical_available=True)
        )
    return channels


def default_analog_channels(count: int = 4,
                            adc_channels: Optional[List[int]] = None) -> List[ChannelInfo]:
    from ..hardware.max1000_board import analog_channel_info

    palette = ["#ffd54f", "#4fc3f7", "#81c784", "#e57373",
               "#ba68c8", "#4db6ac", "#ff8a65", "#90a4ae"]
    channels = []
    for i in range(count):
        adc_channel = adc_channels[i] if adc_channels and i < len(adc_channels) else i
        pin = analog_channel_info(adc_channel)
        label = pin["board_label"]
        suffix = f" {pin['header']}" if pin.get("available") else " unmapped"
        channels.append(
            ChannelInfo(id=f"a{adc_channel}", name=f"{label}{suffix}", type="analog",
                        color=palette[i % len(palette)], coupling="dc",
                        volts_per_div=0.5, threshold=1.65,
                        board_label=label,
                        fpga_pin=pin.get("fpga_pin"),
                        header=pin.get("header"),
                        adc_channel=pin.get("adc_channel"),
                        physical_available=bool(pin.get("available")))
        )
    return channels
