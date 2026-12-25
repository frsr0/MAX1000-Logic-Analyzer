"""Shared hardware-facing models."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, model_validator


class DeviceDescriptor(BaseModel):
    id: str
    name: str
    driver: str                  # 'ols_spi' | 'mock'
    connection: str = ""         # 'FTDI MPSSE SPI' | 'mock'
    available: bool = True
    mock: bool = False
    detail: str = ""


class TriggerCapability(BaseModel):
    type: str
    execution: str               # hardware | post_capture | unavailable
    description: str = ""


class GeneratorRouteCapability(BaseModel):
    """A concrete generator/capture wiring route exposed by a device.

    Protocol support alone is not enough to describe a physical route.  For
    example, the MAX1000 SPI path has MOSI/SCLK plus optional GPIO CS/MISO
    auxiliary routes, while the fixed sensor CS/SDO route remains available
    as a board-specific fallback.  Keep this additive and data-driven so the
    UI can advertise only what the connected target actually provides.
    """

    protocol: str
    name: str = ""
    available: bool = True
    physical: bool = False
    outputs: Dict[str, str] = Field(default_factory=dict)
    features: List[str] = Field(default_factory=list)
    detail: str = ""


class DeviceCapabilities(BaseModel):
    digital_channels: int = 16
    analog_channels: int = 0
    max_sample_rate: float = 100e6
    min_sample_rate: float = 10.0
    max_samples: int = 4_194_304
    bram_samples: int = 1024
    sample_clk_hz: float = 200e6
    image_generation: Optional[int] = None
    image_features: Dict[str, bool] = Field(default_factory=dict)
    read_compensation_active: bool = False
    supports_pre_trigger: bool = True
    supports_rolling: bool = True
    supports_continuous: bool = True
    supports_analog: bool = False
    analog_rate_note: str = ""
    generator_protocols: List[str] = Field(default_factory=list)
    generator_routes: List[GeneratorRouteCapability] = Field(default_factory=list)
    triggers: List[TriggerCapability] = Field(default_factory=list)
    notes: List[str] = Field(default_factory=list)
    digital_pin_map: List[Dict[str, Any]] = Field(default_factory=list)
    analog_pin_map: List[Dict[str, Any]] = Field(default_factory=list)
    # pool pin of each capture channel, and whether the image ignores changes
    capture_channel_pins: List[int] = Field(default_factory=list)
    pin_map_fixed: bool = False


class CaptureProgress(BaseModel):
    state: str                   # idle | armed | capturing | reading | done | error | cancelled
    samples_read: int = 0
    samples_total: int = 0
    message: str = ""


class GeneratorConfig(BaseModel):
    protocol: str = "uart"       # protocol ids are device-specific; MAX1000 hardware exposes uart | rs485 | i2c | spi | swd | bitbang
    data_hex: str = ""           # payload bytes as hex string
    # bounds keep nonsense out; adapters apply each image's exact limits
    baud: int = Field(default=115200, ge=1, le=100_000_000)
    tx_pin: int = Field(default=3, ge=0, le=63)
    scl_pin: int = Field(default=1, ge=0, le=63)
    i2c_address: int = Field(default=0x19, ge=0, le=0x7F)
    i2c_register: int = Field(default=0x0F, ge=0, le=0xFF)
    i2c_read_len: int = Field(default=0, ge=0, le=255)
    freq_hz: float = Field(default=100000.0, gt=0, le=1e9, allow_inf_nan=False)
    duty_pct: float = Field(default=50.0, ge=0, le=100, allow_inf_nan=False)
    repeat: int = Field(default=1, ge=0, le=1_000_000)
    continuous: bool = False
    extra: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _swd_clock_default(self):
        # baud is SWCLK for swd, and its open-drain lines want it slow
        if self.protocol == "swd" and "baud" not in self.model_fields_set:
            self.baud = 100_000
        return self


class GeneratorStatus(BaseModel):
    busy: bool = False
    running: bool = False
    protocol: Optional[str] = None
    config: Optional[Dict[str, Any]] = None
    last_error: Optional[str] = None
    supported: bool = True
    detail: str = ""
    actual_symbol_rate: Optional[float] = None  # exact on-wire rate (div+1.25 model)
    below_floor: bool = False                  # requested rate unrepresentable in the divider
    divider_width: int = 16                    # REG_GEN_BAUD width of the flashed bitstream


class DebugInfo(BaseModel):
    raw_metadata: str = ""
    raw_status: Dict[str, Any] = Field(default_factory=dict)
    last_command: str = ""
    last_response: str = ""
    last_error: str = ""
    command_log: List[Dict[str, Any]] = Field(default_factory=list)
    timings: Dict[str, float] = Field(default_factory=dict)
    extra: Dict[str, Any] = Field(default_factory=dict)
