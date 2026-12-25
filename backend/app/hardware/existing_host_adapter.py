"""Adapter wrapping the existing, known-working OLSDeviceSPI host driver,
delegating capture modes to mode-specific CaptureStrategy classes.

The strategies live in hardware/strategies/ and implement a common interface:
each receives a CaptureDevice protocol and CaptureSettings, performs one
capture attempt, and the base class handles retry/recovery.

Raw hardware access requires the FTDI D2XX driver (ftd2xx). Import failures
are reported as 'device unavailable' rather than crashing the server.
"""
from __future__ import annotations

import math
import queue
import threading
import time
from typing import Any, Callable, Dict, List, Optional

import numpy as np

from ..capture.modes import ANALOG_ONLY_MODES, LIVE_MODES, NARROW_MODES
from ..generator import swd
from ..capture.session import CaptureSettings, DeviceMetadata
from ..capture.sample_format import adc_to_volts
from .max6675_clock import DEFAULT_SCK_HZ, MAX_CHIP_SCK_HZ, actual_sck_hz, fast_capture
from .base import CaptureResult, HardwareDevice, HardwareError, ProgressCb, NoTriggerError
from .device_models import (DebugInfo, DeviceCapabilities, GeneratorConfig,
                            GeneratorRouteCapability, GeneratorStatus,
                            TriggerCapability)
from .max1000_board import (
    BOARD_ANALOG_INPUTS,
    DEFAULT_DIGITAL_PIN_INDEX,
    DIGITAL_PIN_MAP,
    MAPPED_DIGITAL_PIN_INDEX,
    exposed_analog_count_for_current_rtl,
)
from .protocol import import_host_driver
from .strategies.base import CaptureDevice, CaptureStrategy
from .strategies import (
    digital as _digital_strategy,
    mixed as _mixed_strategy,
    analog as _analog_strategy,
    analog_all as _analog_all_strategy,
    analog_pair as _analog_pair_strategy,
    narrow_digital as _narrow_digital_strategy,
)
from .packed_decoder import decode as packed_decode
from .stream_decode import (
    MixedStreamDecoder,
    decode_analog_fast_words,
    decode_digital_words,
)
from .strategies.analog_all import (
    PACKED_ADC_CHANNELS,
    PACKED_WORDS_PER_SAMPLE,
)
from .strategies.analog_pair import PAIR_NEEDS_IMAGE, pair_analog, pair_flags
from .adc_rates import (
    ANALOG_DECIMATION_MASK,
    adc_frame_rate_hz,
    decimation_flags,
    decimation_for,
    fast_adc,
    packed_lane_rate_hz,
    packed_pair,
    pair_rate_hz,
    scan_frame_rate_hz,
)
from driver.mso_packed import (
    REG_FLAGS_PACKED_ANALOG_ONLY_MASK,
    REG_FLAGS_PACKED_PAIR_LANES_MASK,
    REG_FLAGS_PACKED_PAIR_MASK,
    PackedAnalogStream,
)
from driver.wire_format import (
    MODE_ANALOG_FAST,
    MODE_MIXED,
    MODE_PACKED_MSO,
    NARROW_FLAGS_MASK,
    narrow_digital_flags,
    narrow_group,
    unpack_narrow_digital_words,
)
from ..triggers.hardware_support import to_register_config
from ..triggers.software_trigger import project_generic_pattern_for_hardware

# Analog frame rates are ADC-paced and depend on the image: see adc_rates.
# Live (auto-rearm) capture streams the SDRAM ring with raw readback and keeps
# every sample only while the host link keeps up. Queued raw reads sustain
# 1.66 M words/s on the board, the FTDI link's own ceiling, so 16-channel Live
# is capped at 1.5 MS/s, about 10% below that. Narrow
# mode packs 16 / lanes samples of 1, 2, 4 or 8 channels per word, so the
# same 1.5 M words/s carry 24 MS/s on one channel, 12 MS/s on two, 6 MS/s
# on four and 3 MS/s on eight. Faster rates must use single-shot capture.
LIVE_DIGITAL_MAX_RATE_HZ = 1_500_000.0
LIVE_NARROW_MAX_RATE_HZ = 24_000_000.0
# Fast Live (CaptureSettings.fast_live) reads the same 16-channel ring back RLE
# compressed, with the requests queued on the wire. On the board (2026-12-22) that
# carried 7.5 MS/s of quiet signals. Each change of any line costs 4 bytes, so
# busy signals can still need more than the link has, at every compressed rate
# alike: the stream then moves to raw readback at LIVE_DIGITAL_MAX_RATE_HZ, which
# keeps every sample of any signal.
LIVE_FAST_MAX_RATE_HZ = 5_000_000.0
# Fast Live chunks still cover about 50 ms. At the 65,536 cap a 4 Mi-sample
# window was copied 76 times a second, and the reader fell behind.
LIVE_FAST_WINDOW_MAX = 262_144
# What compressed readback costs, measured on the board: the link moves 3.33 MB/s,
# a sample takes at least 0.435 bytes (the FPGA's encoding speed) and a run of
# equal samples 4 bytes, plus about 5% for the read budget and request framing.
LIVE_FAST_LINK_BYTES_S = 3_330_000.0
LIVE_FAST_MIN_BYTES_PER_SAMPLE = 0.435
# Windows read from the ring before the consumer asks for them, and the ring
# words per second above which that is done. Slower streams leave the link idle
# long enough to unpack and store a window, and keep the device lock free then.
LIVE_READ_AHEAD = 4
# A long single analog capture gives up when the ring stream is silent this long.
LONG_ANALOG_STALL_S = 3.0
LIVE_READ_AHEAD_MIN_WORDS_S = 1_300_000.0
# Unread samples (half the ring) at which a busy fast Live stream gives up.
LIVE_FAST_BACKLOG_MAX = 2_097_152
# Live ring-stream window in samples (words; frames for analog): about 50 ms of
# data, never below 1024 and never above 65536 (each chunk carries a fixed
# session save and event cost, so small windows make the stream lossy),
# independent of the retention window.
LIVE_WINDOW_MIN = 1024
LIVE_WINDOW_MAX = 65536
LIVE_WINDOW_SECONDS = 0.05
# Ring indices are 32-bit counters (the driver's RING_INDEX_MASK).
RING_INDEX_MASK = 0xFFFFFFFF
DIGITAL_FAST_BRAM_SAMPLES = 1024
# Full 64 Mbit x16 SDRAM = 4,194,304 words. Raised from 1M after the deep-capture
# write-path fix: hardware-validated end-to-end (1M/2M/4M captures all return 100%
# of samples with 0 drops). 1M was the conservative pre-fix ceiling.
DIGITAL_SDRAM_WORDS = 4_194_304
DIGITAL_NARROW_LOGICAL_SAMPLES = DIGITAL_SDRAM_WORDS * 16


def narrow_layout(settings) -> tuple[int, int]:
    """(base, lanes) of the narrow group for *settings.enabled_digital*.

    The smallest aligned group of 1, 2, 4 or 8 channels that holds every
    enabled channel (D0 when none is enabled). Raises ValueError when they
    span both halves.
    """
    return narrow_group(settings.enabled_digital or [0])


def narrow_lane_mask(settings) -> int:
    """Bit mask of the enabled channels inside the narrow group."""
    base, lanes = narrow_layout(settings)
    group = ((1 << lanes) - 1) << base
    enabled = 0
    for ch in settings.enabled_digital or [base]:
        enabled |= 1 << int(ch)
    return group & enabled
# MAX6675 read timing. Symbols are (SCLK << 1) | CS.
# The slow read and the precharge need long patterns (the generator FIFO holds
# 1,024 symbols), so they run the generator at a symbol period of about 0.5 ms.
_MAX6675_SPI_CLK_DIV = 50_000
_MAX6675_PREAMBLE_SYMBOLS = 520        # CS held high about 0.26 s: one full conversion (0.22 s max)
_MAX6675_CAPTURE_RATE_HZ = 10_000      # 5 samples per symbol
_MAX6675_CAPTURE_SAMPLES = 2850        # 0.285 s window covers the whole 559-symbol read (0.279 s);
                                       # 2750 (0.275 s) already cut the frame, so keep the margin
# The precharge decodes nothing, so its capture only times the burst. The window
# is the 0.26 s CS high of the slow read's preamble (one conversion is 0.22 s
# max); the capture rate does not change the time, so 1 kHz keeps the readback tiny.
_MAX6675_PRECHARGE_CAPTURE_RATE_HZ = 1_000
_MAX6675_PRECHARGE_CAPTURE_SAMPLES = 260
# The chip converts only while CS is high, so the frame starts with CS and SCLK
# high for one conversion time. SCLK then falls while CS is still high (ignored
# by the chip), CS goes low, 16 clocks are sent, and CS is driven high again.
_MAX6675_CLOCK_SYMBOLS = ([0b01, 0b01, 0b00, 0b00]
                          + [0b10, 0b00] * 16
                          + [0b01, 0b01, 0b11])
_MAX6675_FRAME_SYMBOLS = [0b11] * _MAX6675_PREAMBLE_SYMBOLS + _MAX6675_CLOCK_SYMBOLS
# A precharged PMOD-CS read uses the same frame with a short preamble: the
# generator data output (TX) drives CS, so CS rises at the start of the burst
# (the sensor sees a clean CS high-to-low edge, and the conversion it starts
# is aborted by the fall, which returns the result the precharge completed).
# The auxiliary CS route would not give that edge: a PMOD CS floats between
# bursts and can float low, and the chip then shifts out one bit early
# (measured: about 1 read in 50 returned a frame shifted by one bit).
_MAX6675_PRECHARGED_PREAMBLE_SYMBOLS = 16
_MAX6675_PRECHARGED_FRAME_SYMBOLS = ([0b11] * _MAX6675_PRECHARGED_PREAMBLE_SYMBOLS
                                     + _MAX6675_CLOCK_SYMBOLS)
# A two-pin read clocks a sensor whose CS is on D0-D14, so the sensor
# converted while the FPGA pull-up held CS high between reads and no
# conversion preamble is needed. The auxiliary CS route drives that CS low
# for the whole run, the generator data output (bit 0, always 1) holds one
# other CS high and the DE route holds a second. After the auxiliary CS
# falls SCK stays low for 8 symbols (about 80 us), then 16 clocks
# ([0b11, 0b01]: SCK rises to sample, falls to shift), then SCK stays low.
# The low tail is 4 symbols, not 2: pack_symbols pads the final partial
# byte with idle 0b11 symbols, and 42 symbols would be padded to 44 with a
# 0b11 that raises SCK while the auxiliary CS is still low, adding a
# spurious 17th clock. 44 symbols is exactly 11 FIFO bytes and needs no
# padding.
_MAX6675_TWO_PIN_FRAME_SYMBOLS = ([0b01] * 8 + [0b11, 0b01] * 16
                                  + [0b01] * 4)
# The two-pin pattern (44 symbols) and the precharged pattern (55 symbols) are
# short, so the caller picks their SCK (``sck_hz`` of ``max6675_read``, default
# DEFAULT_SCK_HZ = 1 MHz; the chip allows 4.3 MHz) and max6675_clock turns it
# into the generator divider (a symbol lasts (div - 1 + 1.25) / 100.2 MHz and a
# clock period is 2 symbols), a capture rate with at least 5 samples a symbol,
# and a window of 2x the longer pattern plus 20 us for the generator start.
# A read leaves the sensor's CS high, which starts a conversion (0.22 s max).
# A two-pin read pulls CS low as the generator starts; if that conversion has
# not finished the chip aborts it and returns the previous result. Measured on
# the bench: a two-pin read straight after another read of the same sensor
# repeated its raw frame 12 times in 12, one 0.3 s later 3 in 12 (noise).
_MAX6675_CONVERSION_WAIT_S = 0.25
# Precharge: PMOD pins (15..22) have no pull-up, so a PMOD CS line floats
# between generator bursts and its sensor stops converting. A precharge burst
# holds up to two CS lines high (generator data output and DE route, SCK low,
# no clocking) for 540 symbols, about 0.27 s, one conversion plus margin. The
# sensor then holds that finished result, which a precharged read can clock out.
_MAX6675_PRECHARGE_SYMBOLS = 540
_MAX6675_PRECHARGE_FRAME_SYMBOLS = [0b01] * _MAX6675_PRECHARGE_SYMBOLS
# A precharge covers a fast read only for this long, so a sweep that stalls
# cannot clock out a result that is seconds old.
_MAX6675_PRECHARGE_VALID_S = 2.0


def _decode_max6675_words(words: list, sclk_lane: int, cs_lane: int,
                          miso_lane: int) -> dict:
    """Decode SCK-rising-edge samples framed by *cs_lane* low."""
    bits = []
    for i in range(1, len(words)):
        if (not (words[i - 1] >> sclk_lane) & 1
                and (words[i] >> sclk_lane) & 1
                and not (words[i] >> cs_lane) & 1):
            # The MISO bit is valid on the rising edge; sample the following
            # word so the decode is robust to edge timing.
            sample = words[min(i + 1, len(words) - 1)]
            bits.append((sample >> miso_lane) & 1)
    value = 0
    for bit in bits[:16]:
        value = (value << 1) | bit
    value <<= 16 - len(bits[:16])
    return {"raw": value, "clocks": len(bits)}


def _adapt_driver_progress(progress: Optional[ProgressCb]) -> Optional[Callable[..., None]]:
    """Translate the host driver's raw-buffer callback to the backend contract.

    The host driver reports ``(partial_bytes, samples_read, buffer_samples)``.
    Backend devices report ``(samples_read, samples_total, phase)``.  Keeping
    this conversion at the hardware boundary prevents raw sample buffers from
    leaking into API status and WebSocket progress messages.  The host driver's
    callback contract is explicit here; do not infer a contract from payload
    types because a byte count can be numeric too.
    """
    if progress is None:
        return None

    def report(_partial: Any, total: Any, buffer_samples: Any) -> None:
        progress(int(total), int(buffer_samples), "capturing")

    return report


def hardware_available() -> bool:
    try:
        ols_spi_device, _ = import_host_driver()
        return bool(ols_spi_device.find_spi_device())
    except Exception:
        return False


def _read_ahead(step, depth: int = LIVE_READ_AHEAD):
    """Yield what *step* returns, up to None, while a thread runs the next step.

    The link then carries the next window while the consumer unpacks and stores
    this one. Up to *depth* results wait. The device belongs to the thread until
    this generator is closed.
    """
    results: queue.Queue = queue.Queue(depth)
    closed = threading.Event()

    def run() -> None:
        try:
            while not closed.is_set():
                result = step()
                results.put((result, None))
                if result is None:
                    return
                # Other callers wait for the device lock step() just released.
                time.sleep(0.001)
        except BaseException as exc:   # noqa: BLE001 - raised by the consumer
            results.put((None, exc))

    thread = threading.Thread(target=run, name="live-read-ahead", daemon=True)
    thread.start()
    try:
        while True:
            result, error = results.get()
            if error is not None:
                raise error
            if result is None:
                return
            yield result
    finally:
        closed.set()
        while thread.is_alive():
            try:                       # make room for a blocked put()
                results.get(timeout=0.01)
            except queue.Empty:
                pass


class _StallStop(threading.Event):
    """A stop event that also sets itself when no data came for *stall_s*.

    The driver waits for ring data for ever, but it polls its stop event.
    """

    def __init__(self, stop_evt: Optional[threading.Event], stall_s: float):
        super().__init__()
        self._stop_evt = stop_evt
        self._stall_s = stall_s
        self.feed()

    def feed(self) -> None:
        self._deadline = time.monotonic() + self._stall_s

    def is_set(self) -> bool:
        return ((self._stop_evt is not None and self._stop_evt.is_set())
                or time.monotonic() > self._deadline)

    def wait(self, timeout: Optional[float] = None) -> bool:
        if not self.is_set():
            time.sleep(timeout or 0)
        return self.is_set()


class _CaptureStopped(HardwareError):
    """The user stopped the capture; the device needs no recovery."""


class ExistingHostAdapter(HardwareDevice):
    """HardwareDevice implementation backed by host/driver/ols_spi_device.py."""

    def __init__(self) -> None:
        self._dev = None
        self._meta: Optional[DeviceMetadata] = None
        self._gen_cfg: Optional[GeneratorConfig] = None
        self._last_command = ""
        self._last_error = ""
        self._command_log: List[dict] = []
        self._timings: Dict[str, float] = {}
        self._lock = threading.RLock()
        # Monotonic time each MAX6675 CS pin's last read ended.
        self._max6675_read_end: Dict[int, float] = {}
        # Monotonic time each PMOD CS pin's last precharge ended. A read of
        # that pin (or a failed read) removes the entry: the pin then floats.
        self._max6675_charged: Dict[int, float] = {}
        # (driver object, board answered, status values, monotonic time) of
        # the last health read.
        self._health_cache: Optional[tuple] = None

    # ── lifecycle ────────────────────────────────────────────────────

    def connect(self) -> DeviceMetadata:
        with self._lock:
            ols_spi_device, _ = import_host_driver()
            try:
                t0 = time.time()
                self._dev = ols_spi_device.OLSDeviceSPI()
                self._dev.open()
                self._timings["open_s"] = time.time() - t0
                self._log("open")
                t1 = time.time()
                self._reset_after_connect()
                self._timings["connect_reset_s"] = time.time() - t1
            except Exception as e:
                if self._dev is not None:
                    try:
                        self._dev.close()
                    except Exception:
                        pass
                self._dev = None
                self._last_error = str(e)
                raise HardwareError(
                    f"Failed to open/reset FTDI SPI device: {e}") from e
            meta_raw = b""
            try:
                meta_raw = self._dev.get_metadata()
            except Exception:
                pass
            self._meta = DeviceMetadata(
                driver="ols_spi", device_name="MAX1000 OLS Logic Analyzer",
                connection="FTDI FT2232H MPSSE SPI (Channel B)",
                port="ftdi://channel-b",
                firmware_version=meta_raw.hex() if meta_raw else "unknown",
                protocol_version=str(meta_raw[0]) if meta_raw else "unknown",
                sys_clk_hz=float(self._dev.sys_clk),
                sample_clk_hz=float(self._dev.sample_clk),
                mock=False,
            )
            return self._meta

    def _reset_after_connect(self) -> None:
        """Leave a newly opened FPGA connection in a known idle state."""
        assert self._dev is not None
        # A loop left by a process that died must end its pass before reset.
        if self._dev.finish_orphan_loop():
            self._log("finished a generator loop left running")
        self._dev.reset()
        self._dev.set_analog_config(0)
        self._dev.set_schmitt(False)
        self._dev.spi.flush()
        self._log("connect_reset")

    def disconnect(self) -> None:
        with self._lock:
            if self._dev is not None:
                try:
                    self._dev.close()
                except Exception:
                    pass
                self._dev = None
            self._meta = None
            self._log("close")

    def is_connected(self) -> bool:
        # Not until connect() has read the metadata: /api/status asks this,
        # then get_metadata(), and must not fail while a connect is under way.
        return self._dev is not None and self._meta is not None

    def get_metadata(self) -> DeviceMetadata:
        if self._meta is None:
            raise HardwareError("Device not connected")
        return self._meta

    # ── accelerometer bus seam ─────────────────────────────────────

    def accelerometer_probe(self) -> Optional[int]:
        """Find the LIS3DH address while owning the shared SPI link."""
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            for address in (0x19, 0x18):
                try:
                    if self._dev.accel_read_i2c(0x0F, dev_addr=address) == 0x33:
                        return address
                except Exception:
                    continue
            return None

    def accelerometer_configure(self, address: int, config=None) -> None:
        """Configure the LIS3DH atomically with respect to captures."""
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            writer = getattr(self._dev, "accel_write_i2c", None)
            if not callable(writer):
                raise HardwareError("Connected hardware cannot configure LIS3DH")
            # Keep the adapter's hardware write path identical to the
            # service's readback decoder. In particular, CTRL_REG1 code 9
            # is 1.344 kHz in normal/HR mode but 5.376 kHz in low power.
            # Import lazily to avoid coupling host adapter construction to
            # the MIL service module's process-global instance.
            from ..mil.accelerometer import (AccelerometerConfig,
                                             app_register_values)
            for register, value in app_register_values(
                    config or AccelerometerConfig()):
                if writer(register, value, dev_addr=address) is False:
                    raise HardwareError(
                        f"Failed to configure LIS3DH register 0x{register:02x}")

    def accelerometer_read_register(self, address: int, register: int) -> int:
        """One LIS3DH register; a NACK or a dead bus is an error, not a value."""
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            value = self._dev.accel_read_i2c(register, dev_addr=address)
            if not isinstance(value, int):
                raise HardwareError(
                    f"LIS3DH did not answer the read of register "
                    f"0x{register:02X} (NACK or bus fault)")
            return value & 0xFF

    def accelerometer_write_register(self, address: int, register: int,
                                     value: int) -> None:
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            if self._dev.accel_write_i2c(register, value,
                                         dev_addr=address) is not True:
                raise HardwareError(
                    f"LIS3DH did not acknowledge the write to register "
                    f"0x{register:02X} (NACK or bus fault)")

    def accelerometer_read_xyz(self, address: int) -> bytes:
        """Read one coherent six-byte XYZ burst while holding the link lock."""
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            try:
                payload = self._dev.accel_read_i2c(
                    0x28, dev_addr=address, read_len=6)
            except TypeError:
                payload = bytes(
                    self._dev.accel_read_i2c(0x28 + offset, dev_addr=address)
                    for offset in range(6))
            if not isinstance(payload, (bytes, bytearray)) or len(payload) != 6:
                raise HardwareError("LIS3DH returned an invalid XYZ sample")
            return bytes(payload)

    def accelerometer_fifo_configure(self, address: int, enabled: bool = True,
                                     mode: str = "stream",
                                     threshold: int = 31,
                                     speed: int = 400_000):
        """Configure the optional LIS3DH FIFO through the host driver.

        Older host driver images do not expose this seam.  Returning ``None``
        in that case lets the MIL service retain its atomic six-byte fallback
        instead of treating an optional acceleration feature as a hard device
        failure.
        """
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            configure = getattr(self._dev, "accel_fifo_configure", None)
            if not callable(configure):
                return None
            return configure(
                enabled=bool(enabled), dev_addr=int(address), mode=mode,
                threshold=int(threshold), speed=int(speed))

    def accelerometer_capture_cleanup(self) -> None:
        """Clear the persistent live-capture attach route after teardown."""
        with self._lock:
            if self._dev is None:
                return
            cleanup = getattr(self._dev, "accel_capture_cleanup", None)
            if callable(cleanup):
                cleanup()

    def accelerometer_read_fifo(self, address: int, max_samples: int = 4,
                                speed: int = 400_000):
        """Drain a bounded batch of FIFO XYZ frames, if supported."""
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            reader = getattr(self._dev, "accel_read_fifo", None)
            if not callable(reader):
                return None
            try:
                payload = reader(
                    dev_addr=int(address), max_samples=max(1, int(max_samples)),
                    speed=int(speed))
            except TypeError:
                # Older out-of-tree host drivers may not accept the optional
                # speed keyword; preserve their original FIFO seam.
                payload = reader(
                    dev_addr=int(address), max_samples=max(1, int(max_samples)))
            if payload is None:
                return None
            if not isinstance(payload, (bytes, bytearray)) \
                    or len(payload) % 6:
                raise HardwareError("LIS3DH returned an invalid FIFO payload")
            return bytes(payload)

    def accelerometer_fifo_status(self, address: int):
        """Return the last/read LIS3DH FIFO status when the seam exists."""
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            reader = getattr(self._dev, "accel_fifo_status", None)
            if not callable(reader):
                return None
            return reader(dev_addr=int(address))

    def accelerometer_read_config(self, address: int) -> dict[str, int]:
        """Read back LIS3DH control registers after configuration."""
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            reader = getattr(self._dev, "accel_read_i2c", None)
            if not callable(reader):
                raise HardwareError("Connected hardware cannot read LIS3DH config")
            ctrl1 = reader(0x20, dev_addr=address)
            ctrl4 = reader(0x23, dev_addr=address)
            if not isinstance(ctrl1, int) or not isinstance(ctrl4, int):
                raise HardwareError("LIS3DH returned invalid configuration registers")
            return {"ctrl1": ctrl1 & 0xFF, "ctrl4": ctrl4 & 0xFF}

    def get_capabilities(self) -> DeviceCapabilities:
        sample_clk = float(self._dev.sample_clk) if self._dev else 200e6
        trig = [
            ("none", "hardware", ""),
            ("rising", "hardware", "REG_TRIGGER_MASK edge trigger, any channel set"),
            ("falling", "hardware", "REG_TRIGGER_MASK edge trigger, any channel set"),
            ("uart_byte", "post_capture", "UART byte match, decoded after capture (no FPGA protocol-trigger block)"),
            ("generic_pattern", "hardware", "Selectable coarse hardware trigger with full-channel software refinement"),
            ("any_edge", "post_capture", "Software search after capture"),
            ("high", "hardware", "REG_TRIGGER_MASK level trigger: all selected channels high"),
            ("low", "hardware", "REG_TRIGGER_MASK level trigger: all selected channels low"),
            ("pattern", "hardware", "REG_TRIGGER_MASK level trigger with masked bits"),
            ("bus_value", "hardware", "REG_TRIGGER_MASK level trigger on selected bus bits"),
            ("pulse_wider", "post_capture", ""), ("pulse_narrower", "post_capture", ""),
            ("timeout", "post_capture", ""), ("sequence", "post_capture", ""),
            ("i2c_address", "post_capture", ""), ("i2c_nack", "post_capture", ""),
            ("spi_byte", "post_capture", ""), ("glitch", "post_capture", ""),
            ("decoder_error", "post_capture", ""),
        ]
        # FAST_SPEED images (about 200 MHz) sample the pool directly and
        # ignore set_pin_map; the driver tells them apart the same way.
        clock = getattr(self._dev, "sample_clk", None)
        fixed_map = clock is None or 190e6 <= float(clock) <= 210e6
        return DeviceCapabilities(
            digital_channels=16,
            analog_channels=exposed_analog_count_for_current_rtl(),
            max_sample_rate=sample_clk, min_sample_rate=6.0,
            max_samples=DIGITAL_SDRAM_WORDS, bram_samples=1024,
            sample_clk_hz=sample_clk,
            image_generation=getattr(self._dev, "image_generation", None),
            read_compensation_active=bool(getattr(
                self._dev, "read_compensation_active", False)),
            image_features={
                "has_true_read_data": bool(getattr(self._dev, "has_true_read_data", False)),
                "has_drop_counter": bool(getattr(self._dev, "has_drop_counter", False)),
                "rle_flush_fixed": bool(getattr(self._dev, "rle_flush_fixed", False)),
                "continuous_no_host_loss": bool(getattr(
                    self._dev, "continuous_no_host_loss", False)),
                "narrow_no_loss": bool(getattr(self._dev, "narrow_no_loss", False)),
                "narrow_lanes": bool(getattr(self._dev, "narrow_lanes", False)),
                "packed_analog_stream": bool(getattr(
                    self._dev, "packed_analog_only", False)),
                "fast_adc": fast_adc(self._dev),
                "packed_pair": packed_pair(self._dev),
                "gen_capture_unlimited": bool(getattr(
                    self._dev, "gen_capture_unlimited", False)),
            },
            supports_pre_trigger=False, supports_rolling=True,
            supports_continuous=True, supports_analog=True,
            analog_rate_note=(
                f"One-channel analog at {adc_frame_rate_hz(self._dev):,.0f} S/s, "
                f"mixed at {scan_frame_rate_hz(self._dev):,.0f} frames/s and "
                f"four-channel analog at {packed_lane_rate_hz(self._dev):,.0f} "
                "S/s per lane"
                + (f", two-channel analog at {pair_rate_hz(self._dev):,.0f} S/s "
                   "per channel" if packed_pair(self._dev) else "")
                + " on this image (the MAX 10 ADC is rated for "
                "1 MS/s); lower one-channel and mixed rates keep one ADC frame "
                "in N."),
            generator_protocols=["uart", "rs485", "i2c", "spi", "swd", "bitbang"],
            generator_routes=[
                GeneratorRouteCapability(
                    protocol="uart", name="UART TX", physical=True,
                    outputs={"tx": "configurable"},
                    features=["capture_loopback"],
                ),
                GeneratorRouteCapability(
                    protocol="rs485", name="RS-485 A/B", physical=True,
                    outputs={"a": "configurable", "b": "configurable",
                             "de": "configurable_gpio"},
                    features=["capture_loopback", "internal_de_timing", "de_pin"],
                    detail="DE is driven high for the active Bit_Engine burst; omit it when using the on-board transceiver direction path.",
                ),
                GeneratorRouteCapability(
                    protocol="i2c", name="I²C", physical=True,
                    outputs={"sda": "configurable", "scl": "configurable"},
                    features=["external_slave"],
                ),
                GeneratorRouteCapability(
                    protocol="spi", name="SPI MOSI/SCLK/CS/MISO", physical=True,
                    outputs={"mosi": "configurable", "sclk": "configurable",
                             "cs": "configurable_gpio", "miso": "configurable_input"},
                    features=["capture_loopback", "cs", "miso", "cs_pin", "miso_pin", "fixed_sensor_cs_miso"],
                    detail="CS can use a GPIO or the on-board sensor CS; MISO can use a GPIO input or the on-board sensor SDO (pin 23).",
                ),
                GeneratorRouteCapability(
                    protocol="bitbang", name="Two-output Bit Banger", physical=True,
                    outputs={"data": "configurable", "clock": "configurable"},
                    features=["raw_symbols"],
                ),
                GeneratorRouteCapability(
                    protocol="swd", name="SWD SWCLK/SWDIO", physical=True,
                    outputs={"swclk": "configurable", "swdio": "configurable"},
                    features=["transaction_capture"],
                    detail="Send + capture only. SWDIO and SWCLK are open drain: both need a pull-up to the target's supply (about 2.2 kohm, never above 3.3 V) and a shared ground. The capture records the SWDIO pin, so it shows the target's answers.",
                ),
            ],
            triggers=[TriggerCapability(type=t, execution=e, description=d)
                      for t, e, d in trig],
            notes=[
                "Host-side digital glitch filter (a.k.a. Schmitt) is available; Bit Engine PWM provides an internal waveform source for capture self-tests.",
                "The MAX1000 has 64 Mbit SDRAM. This bitstream exposes a "
                f"{DIGITAL_SDRAM_WORDS:,}-word 16-bit SDRAM capture ring "
                f"({DIGITAL_NARROW_LOGICAL_SAMPLES:,} logical samples in "
                "packed one-channel narrow mode; 2, 4 or 8 packed channels "
                "give 8, 4 or 2 times the depth).",
                # rates follow the connected image (generation 7 runs the ADC
                # ten times faster); a fixed figure here went stale
                "Maximum analog scans AIN3, AIN1, AIN4, and AIN6 at "
                f"{packed_lane_rate_hz(self._dev):,.0f} S/s per lane via the "
                "packed MSO path. Mixed mode streams 16 digital bits plus the "
                "reduced two-result ADC frame (ADC1/AIN3 and ADC2/AIN1) at "
                f"{scan_frame_rate_hz(self._dev):,.0f} frames/s.",
            ],
            digital_pin_map=DIGITAL_PIN_MAP,
            capture_channel_pins=(DEFAULT_DIGITAL_PIN_INDEX if fixed_map
                                  else MAPPED_DIGITAL_PIN_INDEX),
            pin_map_fixed=fixed_map,
            analog_pin_map=BOARD_ANALOG_INPUTS,
        )

    # ── strategy dispatch ────────────────────────────────────────────

    _STRATEGY_REGISTRY: list[type[CaptureStrategy]] = [
        _digital_strategy.DigitalCaptureStrategy,
        _mixed_strategy.MixedCaptureStrategy,
        _analog_strategy.AnalogCaptureStrategy,
        _analog_all_strategy.AnalogAllCaptureStrategy,
        _analog_pair_strategy.AnalogPairCaptureStrategy,
        _narrow_digital_strategy.NarrowDigitalCaptureStrategy,
    ]

    @classmethod
    def _strategy_for(cls, settings: CaptureSettings) -> Optional[CaptureStrategy]:
        """Return the strategy handling *settings.mode*, or None if no match."""
        for stype in cls._STRATEGY_REGISTRY:
            if settings.mode in stype.modes:
                return stype()
        return None

    # ── capture (mirrors OLS_Console._capture exactly) ───────────────

    def validate_settings(self, settings: CaptureSettings) -> list:
        findings = super().validate_settings(settings)
        if settings.mode in NARROW_MODES:
            findings = [
                f for f in findings
                if "exceeds capture depth" not in f.get("message", "")
            ]
            try:
                _base, lanes = narrow_layout(settings)
            except ValueError as exc:
                lanes = 1
                findings.append({"level": "error", "message": str(exc)})
            depth = DIGITAL_SDRAM_WORDS * (16 // lanes)
            if settings.num_samples > depth:
                findings.append({
                    "level": "error",
                    "message": f"{settings.num_samples} narrow samples exceeds "
                               f"packed capture depth {depth}",
                })
            if (lanes > 1 and self._dev is not None
                    and not getattr(self._dev, "narrow_lanes", False)):
                findings.append({
                    "level": "error",
                    "message": f"Packing {lanes} channels needs FPGA image "
                               "generation 5 or later; this image packs one "
                               "channel only",
                })
        limit = self._finite_analog_limit(settings)
        blocker = self._long_analog_blocker(settings) if limit else None
        if limit and blocker and settings.num_samples > limit:
            findings.append({
                "level": "warning",
                "message": f"Only about {limit:,} of the {settings.num_samples:,} "
                           "samples per input will be captured: a packed analog "
                           "capture ends after about 21 ms, and it cannot run "
                           f"longer because {blocker}",
            })
        sample_clk = float(self._dev.sample_clk) if self._dev else 200_000_000.0
        # without this an edge trigger with no channel captures straight away
        if (settings.trigger.type in {"rising", "falling", "high", "low", "pattern",
                                      "bus_value"}
                and to_register_config(settings.trigger) is None):
            findings.append({
                "level": "error",
                "message": f"Invalid {settings.trigger.type} hardware trigger: "
                           "select channels and provide a valid matching value",
            })
        if settings.mode in ("mixed", "mixed_continuous"):
            findings.append({
                "level": "info",
                "message": "Mixed mode captures 16 digital bits plus the current "
                           "two-result ADC path as a single time-correlated "
                           "packed frame at up to "
                           f"{int(scan_frame_rate_hz(self._dev)):,} Hz. Digital is "
                           "sampled once per ADC frame; use digital-only mode "
                           "for higher digital sample rates.",
            })
        elif settings.analog_enabled or settings.mode in ANALOG_ONLY_MODES:
            findings.append({
                "level": "info",
                "message": "Analog mode uses RTL analog-only frames. "
                           "High-speed analog captures one selected ADC mux "
                           "channel; maximum analog captures the documented "
                           "physical analog profile.",
            })
        if (settings.mode in ("analog_pair", "analog_pair_continuous")
                and self._dev is not None and not packed_pair(self._dev)):
            findings.append({"level": "error", "message": PAIR_NEEDS_IMAGE})
        # validation must not touch the hardware: it runs in an API thread,
        # possibly while a capture owns the SPI link, and writing the pattern
        # trigger registers here would also overwrite a running capture's setup
        ceiling = self._live_rate_ceiling(settings)
        if ceiling is not None and self._live_rate(settings) > ceiling:
            findings.append({
                "level": "error",
                "message": self._live_ceiling_message(
                    settings, ceiling, self._live_rate(settings)),
            })
        return findings

    def _live_rate(self, settings: CaptureSettings) -> float:
        """The rate a Live request actually runs at.

        Digital rates are as requested. Analog frames are ADC-paced: the full
        ADC rate of the connected image divided by the frame decimation the
        request maps to (a request at or above the full rate gets it).
        """
        if settings.mode == "analog_continuous":
            full = adc_frame_rate_hz(self._dev)
        elif settings.mode == "mixed_continuous":
            full = scan_frame_rate_hz(self._dev)
        else:
            return float(settings.sample_rate)
        return full / decimation_for(self._dev, full, float(settings.sample_rate))

    @staticmethod
    def _live_ceiling_message(settings: CaptureSettings, ceiling: float,
                              rate: Optional[float] = None) -> str:
        rate = float(settings.sample_rate) if rate is None else rate
        if settings.mode in ("analog_continuous", "mixed_continuous"):
            what = ("one-channel analog" if settings.mode == "analog_continuous"
                    else "mixed digital + analog")
            return (
                f"Live {what} at {rate / 1000:g} kHz exceeds the "
                f"{ceiling / 1000:g} kHz it can stream without gaps "
                f"({LIVE_DIGITAL_MAX_RATE_HZ / 1_000_000:g} M words/s; a mixed "
                "frame is three words). Pick a lower rate (one frame kept in N) "
                "or use single-shot capture.")
        if settings.mode == "digital_narrow":
            lanes = round(LIVE_NARROW_MAX_RATE_HZ / ceiling)
            what = ("one-channel narrow digital" if lanes == 1
                    else f"{lanes}-channel packed digital")
        elif settings.fast_live:
            return (
                f"Live capture at {rate / 1_000_000:g} MHz exceeds the "
                f"{ceiling / 1_000_000:g} MHz limit for fast (compressed) "
                "16-channel live mode. Lower the live rate or use single-shot "
                "capture for faster rates.")
        else:
            what = "16-channel digital"
        return (
            f"Live capture at {settings.sample_rate / 1_000_000:g} MHz exceeds "
            f"the {ceiling / 1_000_000:g} MHz limit for {what}"
            " live mode, which keeps every sample (16 channels up to "
            f"{LIVE_DIGITAL_MAX_RATE_HZ / 1_000_000:g} MHz; 8, 4, 2 or 1 packed "
            "channels up to 3, 6, 12 or "
            f"{LIVE_NARROW_MAX_RATE_HZ / 1_000_000:g} MHz). Lower the live rate, "
            "turn on fast Live (16 channels up to "
            f"{LIVE_FAST_MAX_RATE_HZ / 1_000_000:g} MHz while the signals "
            "compress well), or use single-shot capture for faster rates.")

    def _digital_readback_compression(self, settings: CaptureSettings) -> str:
        # Packed capture produces compressed data in SDRAM — readback must
        # be raw to avoid double-compression (RLE on top of packed).
        if settings.packed_mode:
            return "raw"
        if (settings.mode in NARROW_MODES
                or settings.mode in ("single", "continuous", "rolling", "triggered")):
            return settings.readback_compression
        return "raw"

    def capture(self, settings: CaptureSettings,
                progress: Optional[ProgressCb] = None,
                stop_evt: Optional[threading.Event] = None) -> CaptureResult:
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            dev = self._dev

            # Narrow words are not the packed analog stream: decoding them as
            # one would corrupt the capture.
            if settings.mode == "digital_narrow_single" and settings.packed_mode:
                settings = settings.model_copy(update={"packed_mode": False})

            dev.set_readback_compression(
                self._digital_readback_compression(settings))
            dev.set_packed_mode(settings.packed_mode)
            # The pair sweep's lanes share REG_FLAGS bits 11:8 with the
            # one-channel ADC select: left over, they made the next capture
            # read the wrong input. The pair strategy sets them again.
            dev.raw_flags &= ~(REG_FLAGS_PACKED_ANALOG_ONLY_MASK
                               | REG_FLAGS_PACKED_PAIR_MASK
                               | REG_FLAGS_PACKED_PAIR_LANES_MASK)

            # Build trigger (may configure hardware via dev.trigger_decode)
            trigger = self._build_trigger(settings)

            # Resolve capture strategy
            strategy = self._strategy_for(settings)
            if strategy is None:
                raise HardwareError(f"No capture strategy for mode: {settings.mode}")

            t0 = time.time()
            self._log(f"capture rate={settings.sample_rate:.0f} "
                      f"nsamp={settings.num_samples} mode={settings.mode}")
            limit = self._finite_analog_limit(settings)
            long_analog = bool(limit and settings.num_samples > limit
                               and not self._long_analog_blocker(settings))
            try:
                if long_analog:
                    result = self._capture_long_analog(settings, progress,
                                                       stop_evt)
                else:
                    driver_progress = _adapt_driver_progress(progress)
                    result = strategy.capture(dev, settings, trigger=trigger,
                                              progress=driver_progress,
                                              stop_evt=stop_evt)
            except (NoTriggerError, _CaptureStopped):
                raise  # the driver already disarmed; nothing to recover
            except HardwareError:
                self._recover_after_failed_capture()
                raise
            except Exception as e:
                self._last_error = str(e)
                self._recover_after_failed_capture()
                raise HardwareError(f"Capture failed: {e}") from e
            self._timings["last_capture_s"] = time.time() - t0
            if long_analog:
                # exact length or already warned; the driver's finite-capture
                # flags below would be left over from an earlier capture
                return result
            if settings.mode in ("continuous", "rolling"):
                try:
                    result.dropped_samples = dev.read_dropped_samples()
                except Exception:
                    result.dropped_samples = None
            # A finite capture that outruns the SDRAM write pump is aborted by
            # the FPGA: the driver returns only the committed prefix and sets
            # last_capture_truncated. The dropped-sample counter only counts in
            # continuous mode, so without this the user would see a short
            # capture that looks healthy. Packed readback is a compressed
            # stream: its committed word count is naturally below the requested
            # sample count and the driver never flags it, so both comparisons
            # are skipped there (packed_decode below yields the requested
            # length).
            result.truncated = bool(getattr(dev, "last_capture_truncated", False))
            # Nor for a pair capture's digital pins: they follow the analog
            # sample count, which has its own limit.
            if (result.digital is not None and not settings.packed_mode
                    and not settings.analog_pair_digital):
                requested = int(settings.num_samples)
                committed = int(len(result.digital))
                if result.truncated:
                    result.warnings.append(
                        f"Truncated capture: the FPGA committed {committed} of "
                        f"{requested} requested samples because the input "
                        "outran the SDRAM write pump; only the committed "
                        "prefix is returned")
                if not result.truncated and committed < requested:
                    result.warnings.append(
                        f"Device returned {committed} effective samples for "
                        f"{requested} requested")
            # Analog-only single captures have no digital words to count.
            if (settings.mode in ("analog", "analog_fast", "analog_all",
                                  "analog_pair") and result.analog):
                requested = int(settings.num_samples)
                got = min(len(values) for values in result.analog.values())
                normal = (strategy.normal_shortfall(dev)
                          if limit is not None else 0)
                if got < requested - normal:
                    note = (f"Short capture: {got:,} of {requested:,} requested "
                            "samples per input returned")
                    if limit and requested > limit:
                        note += (". A packed analog capture ends after about "
                                 "21 ms, and it cannot run longer because "
                                 f"{self._long_analog_blocker(settings)}")
                    result.warnings.append(note)
            # If packed capture mode was active, decode the compressed stream.
            # packed_decode returns (16, N) uint8 bit-planes and raw 12-bit ADC
            # codes; CaptureResult.digital is a 1-D bit-packed uint16 per
            # sample and .analog is volts (see base.py), matching every other
            # capture strategy, so both need converting before they leave here.
            if settings.packed_mode and result.digital is not None:
                total_samples = int(settings.num_samples)
                dig, ana = packed_decode(result.digital, total_samples)
                packed = np.zeros(total_samples, dtype=np.uint16)
                for ch in range(dig.shape[0]):
                    packed |= dig[ch].astype(np.uint16) << ch
                result.digital = packed
                result.analog = {f"a{c[3:]}": adc_to_volts(codes)
                                 for c, codes in ana.items()}
            return result

    def _finite_analog_limit(self, settings: CaptureSettings) -> Optional[int]:
        """Samples per input one packed analog capture holds; None for
        modes without that limit."""
        if settings.mode not in ("analog_all", "analog_pair") or self._dev is None:
            return None
        if settings.mode == "analog_pair" and not packed_pair(self._dev):
            return None     # no capture at all: that has its own error
        return self._strategy_for(settings).finite_limit(self._dev)

    def _long_analog_blocker(self, settings: CaptureSettings) -> Optional[str]:
        """Why a single analog capture cannot be read from the ring stream,
        which is how it gets past one packed capture; None when it can."""
        if settings.trigger.type != "none":
            return "it uses a trigger"
        if settings.mode == "analog_pair":
            if settings.analog_pair_digital:
                return "it also records the digital pins"
        elif not self.supports_packed_analog_stream:
            return "this FPGA image cannot stream it"
        return None

    def _capture_long_analog(self, settings: CaptureSettings,
                             progress: Optional[ProgressCb],
                             stop_evt: Optional[threading.Event]) -> CaptureResult:
        """Exactly num_samples per input from the gap-free ring stream.

        The caller holds self._lock throughout, so no other capture can
        interleave. The stream is read on this thread: a reader thread would
        wait for that lock for ever.
        """
        wanted = int(settings.num_samples)
        watch = _StallStop(stop_evt, LONG_ANALOG_STALL_S)
        stream = self._stream_ring(
            settings.model_copy(update={"mode": f"{settings.mode}_continuous"}),
            None, watch, {}, read_ahead=False)
        parts: Dict[str, list] = {}
        got = gaps = 0
        dropped: Optional[int] = None
        rate = 0.0
        try:
            for chunk in stream:
                watch.feed()
                for key, values in chunk.analog.items():
                    parts.setdefault(key, []).append(values)
                got = min(sum(map(len, lane)) for lane in parts.values())
                rate = chunk.sample_rate
                gaps += chunk.gaps
                if chunk.dropped_samples is not None:
                    dropped = (dropped or 0) + chunk.dropped_samples
                if progress:
                    progress(min(got, wanted), wanted, "capturing")
                if got >= wanted or watch.is_set():
                    break
        finally:
            stream.close()
        if stop_evt is not None and stop_evt.is_set():
            raise _CaptureStopped("Capture cancelled")
        if not got:
            raise HardwareError("The analog ring stream delivered no samples")
        warnings: List[str] = []
        if got < wanted:
            warnings.append(
                f"Short capture: the ring stream ended after {got:,} of "
                f"{wanted:,} requested samples per input")
        if gaps:
            warnings.append(
                f"The samples are not continuous: the ring stream skipped data "
                f"{gaps} time(s) during this capture")
        if dropped:
            warnings.append(f"The FPGA reported {dropped} dropped samples")
        length = min(got, wanted)
        return CaptureResult(
            sample_rate=rate, divider=0, warnings=warnings, gaps=gaps,
            dropped_samples=dropped,
            analog={key: np.concatenate(lane)[:length]
                    for key, lane in parts.items()})

    # Modes the SDRAM ring can stream (Live). analog_all_continuous streams
    # only on images that can drop the packed digital packets (generation 6,
    # see supports_packed_analog_stream); older images repeat captures.
    STREAM_MODES = LIVE_MODES

    @property
    def supports_packed_analog_stream(self) -> bool:
        """True when four-channel analog Live can stream the ring."""
        return bool(getattr(self._dev, "packed_analog_only", False))

    @staticmethod
    def _stream_window(rate_per_second: float, multiple: int = 1,
                       largest: int = LIVE_WINDOW_MAX) -> int:
        """Window in samples (words; frames * *multiple* for mixed).

        About 50 ms of data, clamped to 1024..*largest*, and deliberately
        independent of the retention window: tiny windows add per-chunk
        overhead that makes the stream lossy.
        """
        frames = min(largest, max(
            LIVE_WINDOW_MIN, int(rate_per_second * LIVE_WINDOW_SECONDS)))
        return frames * multiple

    @staticmethod
    def _too_busy_to_compress(digital: np.ndarray, sample_rate: float) -> bool:
        """True when RLE readback of such samples needs more than the link has."""
        runs = 1 + int(np.count_nonzero(digital[1:] != digital[:-1]))
        per_sample = max(LIVE_FAST_MIN_BYTES_PER_SAMPLE,
                         4.0 * runs / max(1, len(digital)))
        return per_sample * 1.05 * sample_rate > LIVE_FAST_LINK_BYTES_S

    @staticmethod
    def _slow_factor(dev, rate: float) -> int:
        """Whole divisor that takes *rate* to one raw readback can carry.

        1 when the image cannot change the rate of a running capture.
        """
        if getattr(dev, "running_rate_change", False) is not True:
            return 1
        # 1% over, because dividers can round a rate up a little.
        return math.ceil(rate / (LIVE_DIGITAL_MAX_RATE_HZ * 1.01))

    def stream_capture(self, settings: CaptureSettings,
                       progress: Optional[ProgressCb] = None,
                       stop_evt: Optional[threading.Event] = None):
        """Stream the SDRAM ring as a sequence of gap-free CaptureResult chunks.

        Fast Live starts compressed. Signals too busy for that from the start
        run at LIVE_DIGITAL_MAX_RATE_HZ, uncompressed, before anything is
        shown. Signals that turn busy later slow the sampling down without
        stopping it; images before generation 14 cannot do that and restart at
        the lower rate instead, which costs one flagged gap.
        """
        handover: dict = {}
        yield from self._stream_ring(settings, progress, stop_evt, handover)
        if handover:
            yield from self._stream_ring(
                settings.model_copy(update={
                    "fast_live": False, "sample_rate": LIVE_DIGITAL_MAX_RATE_HZ}),
                progress, stop_evt, handover)

    def _stream_ring(self, settings: CaptureSettings,
                     progress: Optional[ProgressCb],
                     stop_evt: Optional[threading.Event], handover: dict,
                     read_ahead: bool = True):
        """One ring stream at one rate and codec.

        Raw readback, except fast Live above the raw ceiling, which is RLE.
        16-channel digital, one-channel narrow digital, one-channel analog and
        mixed digital+analog are decoded with numpy.

        A compressed stream that the link cannot carry ends early and fills
        *handover*; the stream started with a filled one accounts for the time
        between the two.
        """
        mode = settings.mode
        if mode not in self.STREAM_MODES:
            raise HardwareError(
                "stream_capture is only implemented for digital_narrow, "
                "rolling, continuous, analog_continuous, mixed_continuous, "
                "analog_all_continuous and analog_pair_continuous")
        # Fast streams are advanced by a thread of their own (_read_ahead).
        # The adapter lock is held only while the driver advances the stream
        # (and for setup/teardown), never while a chunk is handed to the
        # consumer: holding it for the whole stream blocked every other
        # adapter call (generator start/stop/status, status polls) until the
        # stream ended.
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            dev = self._dev
            if mode in ("rolling", "continuous"):
                ceiling = self._live_digital_ceiling(settings)
            else:
                ceiling = self._live_rate_ceiling(settings)
            if ceiling is not None and self._live_rate(settings) > ceiling:
                raise HardwareError(self._live_ceiling_message(
                    settings, ceiling, self._live_rate(settings)))
            old_flags = getattr(dev, "_raw_flags", 0)
            old_analog = getattr(dev, "analog_mode", 0)
            old_channel = getattr(dev, "analog_channel", None)
            # RLE throughput is data dependent (as low as 0.6 MS/s on busy
            # signals), so Live reads back raw whenever raw keeps up and
            # compresses only where the user chose fast Live above that.
            compressed = (mode in ("rolling", "continuous")
                          and settings.fast_live
                          and float(settings.sample_rate) > LIVE_DIGITAL_MAX_RATE_HZ)
            dev.set_readback_compression("rle" if compressed else "raw")
            digital_flags = (old_flags & ~NARROW_FLAGS_MASK & ~MODE_PACKED_MSO
                             & ~REG_FLAGS_PACKED_ANALOG_ONLY_MASK
                             & ~REG_FLAGS_PACKED_PAIR_MASK
                             & ~REG_FLAGS_PACKED_PAIR_LANES_MASK
                             & ~ANALOG_DECIMATION_MASK)
            # Words per second of covered real time for a ring whose words
            # map linearly to time; None for the compressed packed stream.
            words_per_s: Optional[float] = None
            divider: Optional[int] = None
            warnings: List[str] = []
            if mode == "digital_narrow":
                try:
                    base, lanes = narrow_layout(settings)
                except ValueError as exc:
                    raise HardwareError(str(exc)) from exc
                lane_mask = np.uint16(narrow_lane_mask(settings))
                per_word = 16 // lanes
                divider, result_rate = self._actual_sample_rate(
                    dev, float(settings.sample_rate))
                rate_hz = float(settings.sample_rate)
                window_samples = self._stream_window(rate_hz / per_word)
                words_per_s = result_rate / per_word
                warnings = [_narrow_digital_strategy.narrow_mode_note(base, lanes)]
                # digital_flags, not old_flags: packing left by an analog
                # capture would fill the ring with compressed analog words
                dev._raw_flags = digital_flags | narrow_digital_flags(base, lanes)
                dev.set_analog_config(0)

                def decode(data, window_samp, gap):
                    sample_count = min(len(data) // 2 * per_word,
                                       window_samp * per_word)
                    digital = unpack_narrow_digital_words(
                        data, channel=base, sample_count=sample_count,
                        lanes=lanes)
                    if lanes > 1:
                        digital &= lane_mask
                    return digital, {}
            elif mode in ("rolling", "continuous"):
                divider, result_rate = self._actual_sample_rate(
                    dev, float(settings.sample_rate))
                rate_hz = float(settings.sample_rate)
                window_samples = self._stream_window(
                    rate_hz, largest=(LIVE_FAST_WINDOW_MAX if compressed
                                      else LIVE_WINDOW_MAX))
                words_per_s = result_rate
                dev._raw_flags = digital_flags
                dev.set_analog_config(0)

                def decode(data, window_samp, gap):
                    return decode_digital_words(data), {}
            elif mode == "analog_all_continuous":
                if not self.supports_packed_analog_stream:
                    raise HardwareError(
                        "Four-channel analog Live streaming needs FPGA image "
                        "generation 6 or later")
                packed = PackedAnalogStream()
                result_rate = packed_lane_rate_hz(dev)
                # The packed ring is compressed: about 0.61 words per analog
                # sample on the board. This paces the window and the reader's
                # lap guard only.
                rate_hz = PACKED_WORDS_PER_SAMPLE * 4 * result_rate
                window_samples = self._stream_window(rate_hz)
                dev._raw_flags = (digital_flags | MODE_PACKED_MSO
                                  | REG_FLAGS_PACKED_ANALOG_ONLY_MASK)
                dev.set_analog_config(0)

                def decode(data, window_samp, gap):
                    lanes = packed.feed(data, gap)
                    return None, {
                        f"a{adc}": adc_to_volts(np.asarray(lanes[i], dtype=np.uint16))
                        for i, adc in enumerate(PACKED_ADC_CHANNELS)}
            elif mode == "analog_pair_continuous":
                if not packed_pair(dev):
                    raise HardwareError(PAIR_NEEDS_IMAGE)
                packed = PackedAnalogStream()
                result_rate = pair_rate_hz(dev)
                # Same compressed packed ring as four-channel Live, carrying
                # the same total samples per second.
                rate_hz = PACKED_WORDS_PER_SAMPLE * 2 * result_rate
                window_samples = self._stream_window(rate_hz)
                dev._raw_flags = (digital_flags | MODE_PACKED_MSO
                                  | pair_flags(settings))
                dev.set_analog_config(0)

                def decode(data, window_samp, gap):
                    return None, pair_analog(packed.feed(data, gap), settings)
            elif mode == "analog_continuous":
                full = adc_frame_rate_hz(dev)
                keep = decimation_for(dev, full, float(settings.sample_rate))
                result_rate = rate_hz = words_per_s = full / keep
                window_samples = self._stream_window(rate_hz)
                dev._raw_flags = digital_flags | decimation_flags(keep)
                channel = int(settings.analog_channel)
                dev.set_analog_config(MODE_ANALOG_FAST, adc_channel=channel)

                def decode(data, window_samp, gap):
                    return None, {f"a{channel}": adc_to_volts(
                        decode_analog_fast_words(data))}
            else:
                mixed = MixedStreamDecoder()
                full = scan_frame_rate_hz(dev)
                keep = decimation_for(dev, full, float(settings.sample_rate))
                result_rate = full / keep
                # The ring gains three words per mixed frame.
                rate_hz = words_per_s = result_rate * 3
                window_samples = self._stream_window(result_rate, multiple=3)
                dev._raw_flags = digital_flags | decimation_flags(keep)
                dev.set_analog_config(MODE_MIXED)

                def decode(data, window_samp, gap):
                    digital, adc1, adc2 = mixed.feed(data, gap)
                    return digital, {"a1": adc_to_volts(adc1),
                                     "a2": adc_to_volts(adc2)}
            driver_progress = _adapt_driver_progress(progress)
            slow_factor = (self._slow_factor(dev, result_rate)
                           if compressed else 1)
            stream = dev.stream_ring_capture(
                rate_hz=rate_hz,
                window_samples=window_samples,
                stop_evt=stop_evt or threading.Event(),
                progress_cb=driver_progress,
                include_cursor=True,
                **({"slow_factor": slow_factor} if slow_factor > 1 else {}))
        slowed = False
        full_rate_left = True     # samples from before a slow-down still come
        previous_dropped: Optional[int] = None
        previous_overrun = 0
        first_chunk = True
        # Real time each chunk covers, from the ring cursor: the previous
        # chunk's end to this chunk's end, so samples skipped in a lap (a
        # gap) count as covered but not kept. Kept / covered is then exactly
        # 1.0 for a gap-free stream, independent of read latency.
        previous_end: Optional[int] = None
        pending_span = 0.0
        # The packed stream is compressed, so its words do not map linearly
        # to time: covered time is the decoded time plus skipped words at the
        # stream's observed seconds per word.
        kept_words = 0
        kept_seconds = 0.0

        def read_window():
            nonlocal previous_overrun
            with self._lock:
                item = next(stream, None)
                if item is None:
                    return None
                # A NEW discontinuity: the driver flags it, and its
                # cumulative overrun count rises. ``overrun`` alone stays
                # non-zero for the rest of the stream.
                new_gap = (bool(dev.consume_stream_gap())
                           or item[3] > previous_overrun)
                previous_overrun = item[3]
                return item, new_gap

        windows = (_read_ahead(read_window)
                   if (read_ahead
                       and (words_per_s or 0.0) > LIVE_READ_AHEAD_MIN_WORDS_S)
                   else (window for window in iter(read_window, None)))
        try:
            for item, new_gap in windows:
                data, total, window_samp, overrun = item[:4]
                words = len(data) // 2
                covered: Optional[int] = None
                if len(item) > 4 and item[4] is not None:
                    end = (int(item[4]) + words) & RING_INDEX_MASK
                    covered = (words if previous_end is None
                               else (end - previous_end) & RING_INDEX_MASK)
                    previous_end = end
                digital, analog = decode(data, window_samp, new_gap)
                length = (len(digital) if digital is not None
                          else len(next(iter(analog.values()))))
                if compressed and self._too_busy_to_compress(digital, result_rate):
                    backlog = int(item[5].get("source_backlog_samples", 0))
                    if first_chunk or (slow_factor == 1 and (
                            new_gap or backlog >= LIVE_FAST_BACKLOG_MAX)):
                        # Before the first chunk is shown nothing is lost yet.
                        handover.update(
                            rate=result_rate, at=time.monotonic(),
                            lost=(None if first_chunk
                                  else (length + backlog) / result_rate))
                        break
                slow_from = item[5].get("slow_from") if slow_factor > 1 else None
                if slow_from is not None:
                    # Samples from slow_from on were taken at 1/slow_factor of
                    # the rate. Holding each that long keeps one time base.
                    ahead = (slow_from - int(item[4])) & RING_INDEX_MASK
                    if not full_rate_left or ahead > RING_INDEX_MASK // 2:
                        ahead = 0
                    # Remembered: the 32-bit index laps the change in an hour.
                    full_rate_left = ahead >= words
                    digital = np.concatenate((
                        digital[:ahead], np.repeat(digital[ahead:], slow_factor)))
                    # covered real time in samples of the first rate
                    covered = len(digital) + (covered - words) * slow_factor
                    length = len(digital)
                    if not slowed:
                        slowed = True
                        warnings.append(
                            ("These signals change too often for "
                             if item[5].get("slow_busy") else
                             "The computer could not keep up with ")
                            + f"{result_rate / 1_000_000:.3g} MHz, so Live now "
                            f"samples at {result_rate / slow_factor / 1e6:.3g} MHz. "
                            "No samples were lost in the change")
                if covered is not None:
                    if words_per_s is not None:
                        pending_span += covered / words_per_s
                    else:
                        decoded = length / result_rate
                        kept_words += words
                        kept_seconds += decoded
                        per_word = kept_seconds / kept_words if kept_words else 0.0
                        pending_span += decoded + (covered - words) * per_word
                if length == 0:
                    continue
                # The mode note goes on the first chunk only: every warning is
                # appended to the session's diagnostics and the session JSON is
                # rewritten per chunk, so a per-chunk note grew that list (and
                # each rewrite) without bound and starved a long narrow stream.
                chunk_warnings = list(warnings)
                warnings = []
                if first_chunk and handover:
                    chunk_warnings.append(
                        "These signals change too often for "
                        f"{handover['rate'] / 1_000_000:.3g} MHz, so Live runs at "
                        f"{result_rate / 1_000_000:.3g} MHz, which keeps every sample")
                    if handover["lost"] is not None:
                        new_gap = True
                        pending_span += handover["lost"] + max(
                            0.0, time.monotonic() - handover["at"]
                            - length / result_rate)
                elif new_gap:
                    chunk_warnings.append(
                        f"Streaming ring overrun count is {overrun}")
                dropped = getattr(dev, "dropped_samples", None)
                chunk_dropped = None
                if dropped is not None:
                    chunk_dropped = (
                        dropped - previous_dropped
                        if previous_dropped is not None and dropped >= previous_dropped
                        else dropped)
                    previous_dropped = dropped
                yield CaptureResult(
                    sample_rate=result_rate,
                    digital=digital,
                    analog=analog,
                    divider=divider,
                    warnings=chunk_warnings,
                    dropped_samples=chunk_dropped,
                    gaps=1 if new_gap else 0,
                    span_seconds=(pending_span if previous_end is not None
                                  else None),
                    held_from_rate=(result_rate / slow_factor if slowed
                                    else None))
                pending_span = 0.0
                first_chunk = False
        finally:
            windows.close()            # the reader lets go of the device first
            with self._lock:
                try:
                    close = getattr(stream, "close", None)
                    if close is not None:
                        close()
                finally:
                    dev._raw_flags = old_flags
                    dev.set_analog_config(old_analog, adc_channel=old_channel)
                    if compressed:
                        # what every other Live run leaves behind
                        dev.set_readback_compression("raw")

    @staticmethod
    def _actual_sample_rate(dev, requested_rate: float) -> tuple[int, float]:
        divider = max(0, round(dev.sample_clk / requested_rate) - 1)
        return divider, float(dev.sample_clk) / float(divider + 1)

    @staticmethod
    def _live_digital_ceiling(settings: CaptureSettings) -> float:
        return (LIVE_FAST_MAX_RATE_HZ if settings.fast_live
                else LIVE_DIGITAL_MAX_RATE_HZ)

    @classmethod
    def _live_rate_ceiling(cls, settings: CaptureSettings) -> Optional[float]:
        """Highest rate this Live request may run at.

        Every sample is kept up to it, except with fast Live, where that
        depends on how well the signals compress.

        None for anything that is not a rate-limited digital Live mode:
        single-shot captures are clean to the full sample clock, packed MSO
        runs through the repeated-capture path, and analog frames are
        ADC-paced whatever rate is requested.
        """
        if settings.mode == "digital_narrow":
            try:
                _base, lanes = narrow_layout(settings)
            except ValueError:
                lanes = 1
            return LIVE_NARROW_MAX_RATE_HZ / lanes
        if (settings.mode in ("continuous", "rolling") and settings.auto_rearm
                and not settings.packed_mode):
            return cls._live_digital_ceiling(settings)
        # Analog frames: one word per one-channel frame, three per mixed
        # frame, against the same 1.5 M words/s link budget. Both fit
        # at the full ADC rate (full-rate mixed is 1.488 M words/s).
        if settings.mode == "analog_continuous":
            return LIVE_DIGITAL_MAX_RATE_HZ
        if settings.mode == "mixed_continuous":
            return LIVE_DIGITAL_MAX_RATE_HZ / 3
        return None

    def _rolling_single_shot_capture(self, dev, *, rate: float, nsamp: int,
                                     progress: Optional[ProgressCb],
                                     stop_evt: Optional[threading.Event]) -> tuple[bytes, int]:
        from driver.spi_protocol import CMD_ABORT_CAPTURE

        div = max(0, round(dev.sample_clk / rate) - 1)
        dev.reset()
        time.sleep(0.02)
        dev.spi.flush()
        dev._write_capture_config(
            div=div, samples=nsamp, delay_count=nsamp,
            mask=0, value=0, flags=dev._raw_flags,
            fast_mode=True, continuous=True)
        dev.set_bitbang_pwm(dev.debug_ch0_enabled)
        dev.spi.flush()
        status = dev.pkt.arm_capture()
        if status < 0:
            return b"", 0

        self._last_rolling_status = {}
        expected_seq = None
        start_sample = 0
        deadline = time.time() + max(3, nsamp // 10000 + 2)
        last_status = {}
        data = b""
        frozen = False
        try:
            while time.time() < deadline:
                if stop_evt and stop_evt.is_set():
                    return b"", 0
                st = dev.pkt.get_status()
                last_status = st
                self._last_rolling_status = dict(st)
                expected_seq = st.get("capture_seq", expected_seq)
                producer = st.get("producer_index")
                oldest = st.get("oldest_index")
                if producer is not None and oldest is not None:
                    available = int(producer) - int(oldest)
                    if progress:
                        progress(min(available, nsamp), nsamp, "capturing")
                    if available >= nsamp:
                        start_sample = max(int(oldest), int(producer) - nsamp)
                        break
                time.sleep(0.002)
            else:
                raise HardwareError(
                    "High-rate rolling capture timed out waiting for producer index")

            # Freeze the continuous writer before indexed readback. Reading the
            # SDRAM ring while the FPGA is still writing can splice live/old
            # regions into one waveform; the symptom is a clean CH0 PWM that
            # turns into a second apparent frequency mid-capture.
            try:
                dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)
                frozen = True
            except Exception:
                pass
            time.sleep(0.005)

            data = dev.read_capture_range(start_sample, nsamp)[: nsamp * 2]
            if len(data) < nsamp * 2:
                raise HardwareError(
                    f"High-rate rolling capture returned {len(data) // 2} "
                    f"samples for {nsamp} requested")
            if expected_seq is not None:
                dev.ack_capture_done(expected_seq)
            if progress and data:
                progress(len(data) // 2, nsamp, "capturing")
            return data, start_sample
        finally:
            if not frozen:
                try:
                    dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)
                except Exception:
                    pass
            overrun = last_status.get("overrun_count")
            if overrun:
                self._log(f"rolling_overrun count={overrun}")

    def _repair_rolling_boundary_glitches(
            self, data: bytes, start_sample: int = 0) -> tuple[bytes, int]:
        if len(data) < 6:
            return data, 0
        samples = np.frombuffer(data[:len(data) - (len(data) % 2)],
                                dtype="<u2").copy()
        repaired = 0
        for idx in range(1, len(samples) - 1):
            if ((start_sample + idx) & 0xFF) != 0:
                continue
            prev = int(samples[idx - 1])
            cur = int(samples[idx])
            nxt = int(samples[idx + 1])
            same_neighbors = ~(prev ^ nxt) & 0xFFFF
            glitch_bits = (cur ^ prev) & same_neighbors
            if glitch_bits:
                samples[idx] = (cur & ~glitch_bits) | (prev & glitch_bits)
                repaired += int(glitch_bits.bit_count())
        if repaired == 0:
            return data, 0
        fixed = samples.astype("<u2").tobytes()
        if len(data) % 2:
            fixed += data[-1:]
        return fixed, repaired

    def _build_trigger(self, settings: CaptureSettings, configure: bool = True):
        """Trigger for ``settings``; with ``configure`` False no hardware access."""
        trig = settings.trigger
        dev = self._dev
        if trig.type == "generic_pattern":
            pattern = project_generic_pattern_for_hardware(trig).model_dump()
            if pattern.get("clock_source") == "internal_baud" and dev is not None:
                pattern["baud_div"] = max(1, round(dev.sample_clk / max(1, trig.baud or 115200)))
            if configure:
                dev.configure_pattern_trigger(pattern)
            return None
        if configure:
            dev.configure_pattern_trigger(None)
        register_trigger = to_register_config(trig)
        if register_trigger is not None:
            return register_trigger
        if trig.type == "uart_byte" and trig.value is not None:
            # Configured via trigger_decode just before arm
            if configure:
                dev = self._dev
                ch = trig.channels[0] if trig.channels else 0
                dev.trigger_decode(match_byte=trig.value & 0xFF, channel=ch,
                                   baud=trig.baud or 115200, enable=True)
            return None
        return None

    def _recover_after_failed_capture(self) -> None:
        if self._dev is None:
            return
        try:
            self._dev.set_analog_config(0)
            self._dev.reset()
            self._dev.spi.flush()
            self._log("capture_recovery_reset")
        except Exception as e:
            self._last_error = str(e)
        try:
            close = getattr(self._dev, "close", None)
            open_ = getattr(self._dev, "open", None)
            if callable(close) and callable(open_):
                close()
                time.sleep(0.05)
                open_()
                self._reset_after_connect()
                self._log("capture_recovery_reopen")
        except Exception as e:
            self._last_error = str(e)

    # ── generator ────────────────────────────────────────────────────

    def generator_status(self) -> GeneratorStatus:
        busy = False
        live_armed = False
        actual_rate = None
        below_floor = False
        with self._lock:
            if self._dev is not None:
                try:
                    st = self._dev.pkt.get_status()
                    busy = bool(st.get("gen_busy", False))
                except Exception:
                    pass
                # A repeating live generator loops in hardware; the FPGA's
                # gen_busy bit may not be set until the first capture re-kick,
                # so report the armed pattern as running too.
                live_armed = bool(getattr(self._dev, "live_gen_active", False))
                if self._gen_cfg is not None and self._gen_cfg.protocol in (
                        "uart", "rs485", "bitbang"):
                    try:
                        exact = self._bitbang_divider(self._dev, self._gen_cfg)
                        if exact:
                            actual_rate = self._dev.sys_clk / (exact["divider"] + 1.25)
                        else:
                            rate = max(1, int(self._gen_cfg.baud))
                            actual_rate = self._dev.actual_symbol_rate(rate)
                            below_floor = self._dev._uart_baud_div(rate) > \
                                self._dev.gen_div_mask
                    except Exception:
                        pass
        running = busy or live_armed
        return GeneratorStatus(busy=running, running=running,
                               protocol=self._gen_cfg.protocol if self._gen_cfg else None,
                               config=self._gen_cfg.model_dump() if self._gen_cfg else None,
                               actual_symbol_rate=actual_rate,
                               below_floor=below_floor,
                               divider_width=getattr(self._dev, "_gen_div_width", 16),
                               supported=True,
                               detail="UART/RS-485/I2C/SPI/SWD/raw Bit Banger generator (FPGA); SWD and SPI use send + capture")

    def generator_configure(self, cfg: GeneratorConfig) -> None:
        if cfg.protocol not in ("uart", "rs485", "i2c", "spi", "swd", "bitbang"):
            raise HardwareError(
                f"Generator protocol '{cfg.protocol}' is not supported by the "
                "current FPGA firmware (supported: uart, rs485, i2c, spi, swd, bitbang)")
        self._check_uart_length(
            cfg.protocol, bytes.fromhex(cfg.data_hex) if cfg.data_hex else b"")
        self._gen_cfg = cfg

    @staticmethod
    def _check_uart_length(protocol: str, data: bytes) -> None:
        """Refuse a UART or RS-485 payload that does not fit the generator.

        The driver would load the head of it and drop the rest without a word,
        which puts a broken message on the wire.
        """
        if protocol not in ("uart", "rs485"):
            return
        from driver import bit_bang

        limit = bit_bang.max_uart_bytes()
        if len(data) > limit:
            raise HardwareError(
                f"The {protocol.upper()} payload is {len(data)} bytes and the "
                f"generator holds {limit}: nothing was sent")

    def generator_start(self, live: bool = False) -> None:
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            cfg = self._gen_cfg
            if cfg is None:
                raise HardwareError("Generator not configured")
            self._log(f"gen_start {cfg.protocol} live={live}")
            if live:
                self._start_live_generator(self._dev, cfg)
                return
            # A loop still armed would be started again by the next capture.
            self._dev.clear_live_gen()
            data = bytes.fromhex(cfg.data_hex) if cfg.data_hex else b"\x55"
            if cfg.protocol == "uart":
                self._dev.send_uart(data, baud=cfg.baud, tx_pin=cfg.tx_pin)
            elif cfg.protocol == "rs485":
                self._dev.send_rs485(data, baud=cfg.baud,
                                     b_pin=cfg.tx_pin, a_pin=cfg.scl_pin,
                                     repeat=cfg.continuous or cfg.repeat != 1)
            elif cfg.protocol == "i2c":
                self._dev.i2c_read_setup(cfg.i2c_address, cfg.i2c_register,
                                         read_len=cfg.i2c_read_len,
                                         speed=cfg.baud, tx_pin=cfg.tx_pin,
                                         scl_pin=cfg.scl_pin)
                self._dev.start_gen()
            elif cfg.protocol == "spi":
                # The SPI generator only exists on the atomic CMD_GEN_CAPTURE
                # path (it loops MOSI/SCLK straight into the capture stream);
                # there is no free-running send-without-capture mode.
                raise HardwareError(
                    "SPI generator requires 'Send + capture' on this "
                    "firmware; standalone send is not supported")
            elif cfg.protocol == "swd":
                raise HardwareError(
                    "SWD transaction capture requires 'Send + capture' on this firmware")
            elif cfg.protocol == "bitbang":
                from ..generator.bitbang import expand_symbols
                symbols = expand_symbols(cfg.extra, max(1, int(cfg.baud)))
                self._dev.send_raw_symbols(
                    symbols, symbol_rate=max(1, int(cfg.baud)),
                    tx_pin=int(cfg.tx_pin), scl_pin=int(cfg.scl_pin),
                    flags=self._second_output_flags(
                        self._dev, int(cfg.tx_pin), int(cfg.scl_pin)),
                    **self._bitbang_divider(self._dev, cfg))
            else:
                raise HardwareError(
                    f"Generator protocol '{cfg.protocol}' is not supported")

    @staticmethod
    def _bitbang_divider(dev, cfg: GeneratorConfig) -> dict:
        """The exact symbol divider a Bit Banger pattern asks for, if it does.

        ``extra.divider`` overrides ``baud``: a whole number of hertz cannot
        name every divider (waveform replay needs the one it planned with).
        """
        divider = cfg.extra.get("divider") if cfg.protocol == "bitbang" else None
        if divider is None:
            return {}
        if type(divider) is not int or not 1 <= divider <= dev.gen_div_mask:
            raise HardwareError(
                f"Bit Banger divider must be 1..{dev.gen_div_mask}, not {divider!r}")
        return {"divider": divider}

    def generator_actual_rate(self, cfg: GeneratorConfig) -> float:
        dev = self._dev
        if dev is None:
            raise HardwareError("Device not connected")
        rate = max(1, int(cfg.baud))
        self._check_uart_length(cfg.protocol, bytes.fromhex(cfg.data_hex))
        # the divider each driver loader writes, and symbols per bit or clock
        if cfg.protocol == "spi":
            symbols = 2
            divider = max(1, int(dev.sys_clk // (2 * rate)) - 1)
        elif cfg.protocol == "i2c":
            symbols = 4
            divider = max(1, int(dev.sys_clk // (4 * rate)))
        else:
            symbols = 2 if cfg.protocol == "swd" else 1
            divider = max(1, int(round(dev.sys_clk / (symbols * rate) - 1.25)))
        slowest = dev.sys_clk / (symbols * (dev.gen_div_mask + 1.25))
        fastest = dev.sys_clk / (symbols * 2.25)
        if divider > dev.gen_div_mask:
            raise HardwareError(
                f"{rate} is below the generator's divider floor "
                f"(slowest about {slowest:.0f})")
        if rate > fastest * 1.02:
            raise HardwareError(
                f"{rate} is above the fastest the generator can send "
                f"(about {fastest:.0f})")
        return dev.sys_clk / (symbols * (divider + 1.25))

    def capture_actual_rate(self, rate: float) -> float:
        dev = self._dev
        if dev is None:
            raise HardwareError("Device not connected")
        # generated captures truncate the sample clock divider
        return dev.sample_clk / max(1, int(dev.sample_clk / rate))

    def generator_clock(self) -> tuple[float, int]:
        dev = self._dev
        if dev is None:
            raise HardwareError("Device not connected")
        return float(dev.sys_clk), int(dev.gen_div_mask)

    @staticmethod
    def _second_output_flags(dev, tx_pin: int, scl_pin: Optional[int]) -> int:
        """Generator flags that make the pin mux drive the second output.

        Without one of the SPI, I2C or pair flags the SCL/SCLK pin floats.
        The SPI flag also drives a chip-select left routed by an earlier
        capture, so the auxiliary routes are cleared first. Nothing is set
        when the second output has no pin of its own.
        """
        from driver.spi_protocol import GEN_FLAG_SPI_TEST

        if scl_pin is None or scl_pin == tx_pin:
            return 0
        clear_routes = getattr(dev, "_aux_pins", None)
        if callable(clear_routes):
            clear_routes()
        return GEN_FLAG_SPI_TEST

    def _start_live_generator(self, dev, cfg: GeneratorConfig) -> None:
        """Arm a repeating generator pattern that survives capture resets.

        The pattern loops in hardware and the driver re-kicks it after every
        capture chunk's reset, so a rolling/live capture continuously shows
        the generator output on its pin (the one-shot path used to always
        play in the inter-chunk gap and was never sampled).
        """
        from driver import bit_bang
        from driver.spi_protocol import GEN_FLAG_RS485_PAIR

        if cfg.protocol == "bitbang":
            from ..generator.bitbang import expand_symbols
            symbols = expand_symbols(cfg.extra, max(1, int(cfg.baud)))
            dev.set_live_gen(
                bit_bang.pack_symbols(symbols),
                symbol_rate=max(1, int(cfg.baud)),
                tx_pin=int(cfg.tx_pin), scl_pin=int(cfg.scl_pin),
                flags=self._second_output_flags(
                    dev, int(cfg.tx_pin), int(cfg.scl_pin)),
                **self._bitbang_divider(dev, cfg))
            return
        if cfg.protocol not in ("uart", "rs485"):
            raise HardwareError(
                f"{cfg.protocol.upper()} generator cannot stream standalone; "
                "use uart, rs485, or bitbang live mode (or Send + capture)")
        data = bytes.fromhex(cfg.data_hex) if cfg.data_hex else b"\x55"
        packed = bit_bang.pack_symbols(bit_bang.uart_symbols(data))
        kwargs = {
            "packed_symbols": packed,
            "symbol_rate": max(1, int(cfg.baud)),
            "tx_pin": int(cfg.tx_pin),
        }
        if cfg.protocol == "rs485":
            kwargs["scl_pin"] = int(cfg.scl_pin)
            kwargs["flags"] = GEN_FLAG_RS485_PAIR
        dev.set_live_gen(**kwargs)

    def generator_stop(self) -> None:
        with self._lock:
            if self._dev is None:
                return
            self._log("gen_stop")
            # Live mode loops in hardware until CMD_GEN_STOP; one-shot sends
            # finish on their own, so only live mode needs the explicit stop.
            self._dev.clear_live_gen()

    def rs485_module_drive(self, symbols: list, symbol_rate: int,
                           out0_pin: int, out1_pin: Optional[int] = None,
                           de_pin: Optional[int] = None,
                           repeat: bool = True) -> None:
        """Play *symbols* on up to two pins, holding *de_pin* high with them.

        A repeating pattern survives the reset at the start of a capture; the
        caller ends it with rs485_module_release. With repeat False it plays
        once, and the pins float when it has finished.
        """
        from driver import bit_bang
        from driver.ols_spi_device import GEN_SCL_PARK

        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            try:
                flags = self._second_output_flags(self._dev, out0_pin, out1_pin)
                # The DE route drives its pin high whenever the engine is busy,
                # so stop the pattern now playing before routing it: otherwise
                # the driver comes on with DI still floating.
                if de_pin is not None or not repeat:
                    self._dev.clear_live_gen()
                self._dev._aux_pins(de_pin=de_pin)
                scl_pin = GEN_SCL_PARK if out1_pin is None else out1_pin
                if repeat:
                    self._dev.set_live_gen(
                        bit_bang.pack_symbols(symbols),
                        symbol_rate=symbol_rate, tx_pin=out0_pin,
                        scl_pin=scl_pin, flags=flags)
                else:
                    # A one-shot send only logs a divider overflow and would
                    # play far too fast.
                    clock = getattr(self._dev, "sys_clk", None)
                    if isinstance(clock, int) and clock:
                        floor = clock / (self._dev.gen_div_mask + 1.25)
                        if symbol_rate < floor:
                            raise HardwareError(
                                f"This image cannot send below {floor:.0f} baud")
                    self._dev.send_raw_symbols(
                        symbols, symbol_rate=symbol_rate, tx_pin=out0_pin,
                        scl_pin=scl_pin, flags=flags)
            except (RuntimeError, ValueError) as exc:
                raise HardwareError(str(exc)) from exc

    def rs485_module_release(self) -> None:
        """Stop the pattern and drop the DE route, floating all driven pins."""
        with self._lock:
            if self._dev is None:
                return
            self._dev.clear_live_gen()
            self._dev._aux_pins()

    def mcp4725_write_and_measure(self, address: int, code: int,
                                  sda_pin: int = 5, scl_pin: int = 4,
                                  adc_channel: int = 3) -> np.ndarray:
        """Write the external DAC, then sample its held analog output.

        The ordinary I2C generator route is a LIS3DH register read and does
        not send ``data_hex``. Use the driver's write-only Bit Engine frame
        explicitly so the two DAC data bytes reach the wired board.
        """
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            if (sda_pin == scl_pin or not 0 <= sda_pin <= 22
                    or not 0 <= scl_pin <= 22):
                raise HardwareError("SDA and SCL must be different external digital pins")
            if adc_channel not in (1, 2, 3, 4):
                raise HardwareError("Analog input must use ADC channel 1, 2, 3, or 4")
            dev = self._dev
            frame = bytes([(address << 1) & 0xFE, (code >> 8) & 0x0F,
                           code & 0xFF])
            physical_channels = {pin for pin in (sda_pin, scl_pin)
                                 if pin < 16}
            spare_channels = [ch for ch in range(16)
                              if ch not in physical_channels]
            _tx_capture_channel, scl_capture_channel, sda_capture_channel = \
                spare_channels[:3]
            dev.set_analog_config(0)
            # Analog capture selects an analog-only raw flag in the driver.
            # Clear that cached mode before the next digital generator
            # capture, or subsequent writes return only a short trace.
            dev.raw_mode(False)
            # SDA on the TX lane is a generator echo. The spare MISO lane is
            # routed from the physical pin, allowing the real ACK slots to be
            # distinguished from the master releasing SDA high.
            # capture_with_gen writes the generator's internal SCL echo and
            # physical SDA sampler to the configured spare capture channels.
            # The user pin numbers are FPGA output selectors, not capture
            # channel numbers; reading those lanes would inspect mapped/raw
            # inputs (or the TX echo) instead of the real bus response.
            scl_channel = scl_capture_channel
            sda_channel = sda_capture_channel
            rising_scl_sda = []
            for _attempt in range(3):
                try:
                    raw = dev.capture_with_gen(
                        rate_hz=1_000_000, nsamples=2048, timeout=6,
                        proto="I2C", i2c_speed=100_000, i2c_frame=frame,
                        i2c_tx_pin=sda_pin, i2c_scl_pin=scl_pin,
                        i2c_read_len=0, fast_mode=True,
                    )
                except HardwareError:
                    raise
                except Exception as exc:
                    raise HardwareError(
                        f"MCP4725 I2C capture failed: {exc}") from exc
                samples_digital = [
                    int.from_bytes(raw[index:index + 2], "little")
                    for index in range(0, len(raw) - 1, 2)]
                rising_scl_sda = []
                for previous, current in zip(samples_digital,
                                             samples_digital[1:]):
                    if (not (previous & (1 << scl_channel))
                            and current & (1 << scl_channel)):
                        rising_scl_sda.append(
                            bool(current & (1 << sda_channel)))
                # A three-byte write has 27 data/ACK clocks plus one STOP
                # cleanup edge. Retry truncated captures, not a real NACK.
                if len(rising_scl_sda) >= 27:
                    break
            ack_indices = (8, 17, 26)
            self._mcp4725_last_acknowledgements = tuple(
                not rising_scl_sda[index] for index in ack_indices
                if index < len(rising_scl_sda))
            self._mcp4725_last_ack_count = len(rising_scl_sda)
            # The DAC retains the volatile output after the I2C STOP. Capture
            # after the write because this bitstream's analog capture uses a
            # separate ADC mode from the atomic digital generator capture.
            try:
                result = self.capture(CaptureSettings(
                    mode="analog_all", analog_enabled=True,
                    sample_rate=24_000, num_samples=64,
                ))
            except HardwareError:
                raise
            except Exception as exc:
                raise HardwareError(
                    f"MCP4725 analog measurement failed: {exc}") from exc
            samples = result.analog.get(f"a{adc_channel}")
            if samples is None or len(samples) == 0:
                raise HardwareError(
                    f"ADC{adc_channel} returned no analog samples")
            return samples

    def mcp4725_last_acknowledgements(self) -> tuple[bool, ...]:
        """Return physical SDA ACK bits captured during the last DAC write."""
        return tuple(getattr(self, "_mcp4725_last_acknowledgements", ()))

    def max6675_read(self, so_pin: int, cs_pin: int, sck_pin: int,
                     hold_cs_pins: tuple = (),
                     sck_hz: int = DEFAULT_SCK_HZ) -> dict:
        """Clock one 16-bit frame out of a MAX6675 thermocouple converter.

        Returns {"raw": int, "clocks": int}. "raw" is the first 16 bits sampled
        on SCK rising edges, first bit as the most significant bit; "clocks" is
        how many SCK rising edges were captured (16 for a complete frame).

        Without a held pin, CS is the generator data output and the explicit
        symbols (``_MAX6675_FRAME_SYMBOLS``) drive it high for one conversion
        time (about 0.26 s) before clocking, then high again; that read takes
        about 0.33 s on the bench. One held pin names another sensor's CS on a
        shared SO line: the DE route drives it high for the whole read, with
        the same timing.

        There are two fast modes, both without a conversion preamble, so the
        sensor must have converted already. Both clock at *sck_hz* (default 1
        MHz, at most 4.3 MHz, the chip limit): ``max6675_clock.fast_capture``
        gives the divider, capture rate and capture length. A read took about
        0.03 s on the bench (the clocking itself is under 1 ms at 50 kHz and
        up). The slow read always clocks at divider 50_000.

        - Two held pins and a CS on D0-D14: the FPGA pull-up held CS high
          between reads. The auxiliary CS route drives the read sensor's CS
          low for the whole run, the generator data output (symbol bit 0 is
          always 1) holds the first pin high and DE holds the second. SCK
          stays low for 8 symbols after the auxiliary CS falls, then clocks 16
          bits; the auxiliary CS capture lane frames the decode because the
          data output never falls. The read first waits until 0.25 s have
          passed since the last read of the same CS pin ended, so the
          conversion is complete instead of being aborted (which returns the
          previous value).
        - A CS on a PMOD pin (15-22, no pull-up): the line floats between
          bursts, so the sensor only converts after ``max6675_precharge``.
          After a precharge of that pin (since its last read, and not older
          than ``_MAX6675_PRECHARGE_VALID_S``) the read is the slow frame with
          a 16-symbol preamble (``_MAX6675_PRECHARGED_FRAME_SYMBOLS``): CS is
          the generator data output and DE holds at most one other CS (a
          second pin passed is dropped, PMOD pins kept first). Without that
          precharge the read is the full slow read instead of returning a
          stale frame that looks valid.
        """
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            pins = (so_pin, cs_pin, sck_pin)
            if (len(set(pins)) != 3
                    or any(not isinstance(pin, int) or not 0 <= pin <= 22
                           for pin in pins)):
                raise HardwareError(
                    "SO, CS and SCK must be different external digital pins")
            if not isinstance(hold_cs_pins, (tuple, list)):
                raise HardwareError(
                    "Held CS pins must be a tuple or list of pin numbers")
            if (type(sck_hz) is not int or sck_hz <= 0
                    or actual_sck_hz(sck_hz) > MAX_CHIP_SCK_HZ):
                raise HardwareError(
                    "SCK must be a positive whole number of Hz of at most "
                    f"{MAX_CHIP_SCK_HZ} Hz")
            hold_pins = tuple(hold_cs_pins)
            if len(hold_pins) > 2:
                raise HardwareError("At most two held CS pins are supported")
            if any(type(pin) is not int or not 0 <= pin <= 22
                   for pin in hold_pins):
                raise HardwareError(
                    "Held CS pins must be external digital pins")
            if len(set(hold_pins)) != len(hold_pins) or any(
                    pin in pins for pin in hold_pins):
                raise HardwareError(
                    "Held CS pins must not repeat or match SO, CS and SCK")
            # A PMOD CS (15-22) has no pull-up. It never uses the auxiliary CS
            # route (see _MAX6675_PRECHARGED_FRAME_SYMBOLS), so only one other
            # CS can be held, through DE; keep the pin most likely to float
            # (a PMOD pin) if two were passed.
            two_pin = len(hold_pins) == 2 and cs_pin <= 14
            if len(hold_pins) == 2 and not two_pin:
                hold_pins = tuple(sorted(
                    hold_pins, key=lambda pin: pin <= 14))[:1]
            # Without a precharge since its last read a PMOD-CS sensor is not
            # converting and would return a stale frame that looks valid, so
            # that read is the slow one, with its own conversion preamble.
            precharged = cs_pin > 14 and self._max6675_precharged(cs_pin)
            dev = self._dev
            if not getattr(dev, "gen_capture_unlimited", False):
                raise HardwareError(
                    "MAX6675 reads need FPGA image generation 4 or newer "
                    "(the read holds chip-select high for a 0.26 s conversion)")
            dev.set_analog_config(0)
            dev.raw_mode(False)
            if two_pin:
                # TX holds the first CS high (bit 0 is 1 throughout); the
                # auxiliary CS route drives the read sensor low for the whole
                # run. The lowest free lanes carry the auxiliary CS and MISO.
                tx_lane, sclk_lane = dev._gen_capture_output_channels(
                    hold_pins[0], sck_pin)
                free = [ch for ch in range(16)
                        if ch not in (tx_lane, sclk_lane)]
                cs_lane, miso_lane = free[0], free[1]
                tx_pin, de_pin, spi_cs_pin = (hold_pins[0], hold_pins[1],
                                              cs_pin)
                symbols = _MAX6675_TWO_PIN_FRAME_SYMBOLS
                clk_div, rate_hz, nsamples = fast_capture(sck_hz)
            else:
                # CS is the generator data output, so the explicit symbols
                # frame the transaction: CS high, 16 SCK clocks with CS low,
                # then CS high again before the outputs are released.
                cs_lane, sclk_lane = dev._gen_capture_output_channels(
                    cs_pin, sck_pin)
                miso_lane = next(ch for ch in range(16)
                                 if ch not in (cs_lane, sclk_lane))
                tx_pin = cs_pin
                de_pin = hold_pins[0] if hold_pins else None
                spi_cs_pin = None
                if precharged:
                    symbols = _MAX6675_PRECHARGED_FRAME_SYMBOLS
                    clk_div, rate_hz, nsamples = fast_capture(sck_hz)
                else:
                    symbols = _MAX6675_FRAME_SYMBOLS
                    nsamples = _MAX6675_CAPTURE_SAMPLES
                    clk_div = _MAX6675_SPI_CLK_DIV
                    rate_hz = _MAX6675_CAPTURE_RATE_HZ
            call = dict(rate_hz=rate_hz, nsamples=nsamples,
                        timeout=6, proto="SPI", spi_mosi_pin=tx_pin,
                        spi_sclk_pin=sck_pin, spi_clk_div=clk_div,
                        spi_cs_pin=spi_cs_pin, spi_miso_pin=so_pin,
                        spi_de_pin=de_pin, spi_miso_channel=miso_lane,
                        spi_symbols=symbols, fast_mode=False, reset_board=False)
            if two_pin:
                call["spi_cs_channel"] = cs_lane
                last_end = self._max6675_read_end.get(cs_pin)
                if last_end is not None:
                    wait = _MAX6675_CONVERSION_WAIT_S - (time.monotonic() - last_end)
                    if wait > 0:
                        time.sleep(wait)
            dev._gen_data = b"\x00\x00"
            try:
                raw = dev.capture_with_gen(**call)
            except HardwareError:
                raise
            except Exception as exc:
                raise HardwareError(
                    f"MAX6675 SPI capture failed: {exc}") from exc
            finally:
                # Leave no generator route enabled for later captures. A
                # cleanup failure must not mask the real capture error.
                try:
                    dev._aux_pins()
                    dev._set_gen_capture_aux()
                except Exception:
                    pass
                # Either mode ends with this CS released high, which starts a
                # conversion, even when the capture failed partway.
                self._max6675_read_end[cs_pin] = time.monotonic()
                # The read consumed the precharged result and released the
                # pin: a PMOD CS floats again until the next precharge.
                self._max6675_charged.pop(cs_pin, None)
            if not raw:
                return {"raw": 0, "clocks": 0}
            words = [int.from_bytes(raw[i:i + 2], "little")
                     for i in range(0, len(raw) - 1, 2)]
            return _decode_max6675_words(words, sclk_lane, cs_lane, miso_lane)

    def _max6675_precharged(self, cs_pin: int) -> bool:
        """True when *cs_pin* was precharged recently and not read since."""
        charged_at = self._max6675_charged.get(cs_pin)
        return (charged_at is not None
                and time.monotonic() - charged_at <= _MAX6675_PRECHARGE_VALID_S)

    def max6675_precharge(self, sck_pin: int, cs_pins: tuple) -> None:
        """Hold one or two CS lines high for a full conversion, without clocking.

        PMOD pins (15..22) have no pull-up, so between generator bursts the CS
        of a PMOD sensor floats and the sensor stops converting; reading it
        then returns the last stored result, which looks valid but is stale.
        This burst drives the first pin from the generator data output (symbol
        bit 0 is always 1) and the second through the DE route, with SCK low,
        for about 0.27 s (``_MAX6675_PRECHARGE_SYMBOLS``). Each pin is then
        recorded as precharged, which lets ``max6675_read`` use the preamble-free
        read on it, once. A failed precharge records nothing.
        """
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            if not isinstance(cs_pins, (tuple, list)):
                raise HardwareError(
                    "Precharged CS pins must be a tuple or list of pin numbers")
            pins = tuple(cs_pins)
            if (not 1 <= len(pins) <= 2
                    or any(type(pin) is not int or not 0 <= pin <= 22
                           for pin in pins + (sck_pin,))
                    or len(set(pins + (sck_pin,))) != len(pins) + 1):
                raise HardwareError(
                    "Precharge needs one or two different external CS pins "
                    "that differ from SCK")
            dev = self._dev
            if not getattr(dev, "gen_capture_unlimited", False):
                raise HardwareError(
                    "MAX6675 reads need FPGA image generation 4 or newer "
                    "(the precharge holds chip-select high for a 0.27 s "
                    "conversion)")
            dev.set_analog_config(0)
            dev.raw_mode(False)
            tx_lane, sclk_lane = dev._gen_capture_output_channels(
                pins[0], sck_pin)
            miso_lane = next(ch for ch in range(16)
                             if ch not in (tx_lane, sclk_lane))
            call = dict(rate_hz=_MAX6675_PRECHARGE_CAPTURE_RATE_HZ,
                        nsamples=_MAX6675_PRECHARGE_CAPTURE_SAMPLES, timeout=6,
                        proto="SPI", spi_mosi_pin=pins[0],
                        spi_sclk_pin=sck_pin, spi_clk_div=_MAX6675_SPI_CLK_DIV,
                        spi_cs_pin=None, spi_miso_pin=None,
                        spi_de_pin=pins[1] if len(pins) == 2 else None,
                        spi_miso_channel=miso_lane,
                        spi_symbols=_MAX6675_PRECHARGE_FRAME_SYMBOLS,
                        fast_mode=False, reset_board=False)
            dev._gen_data = b"\x00\x00"
            for pin in pins:
                self._max6675_charged.pop(pin, None)
            try:
                raw = dev.capture_with_gen(**call)
            except HardwareError:
                raise
            except Exception as exc:
                raise HardwareError(
                    f"MAX6675 precharge failed: {exc}") from exc
            finally:
                try:
                    dev._aux_pins()
                    dev._set_gen_capture_aux()
                except Exception:
                    pass
            if not raw:
                raise HardwareError("MAX6675 precharge returned no capture")
            # The 0.26 s capture window ends about 10 ms before the 0.27 s
            # burst, so by now both pins have been high for at least the
            # window (the DE pin is released by the cleanup above, the data
            # output when the burst ends): more than one 0.22 s conversion.
            ended = time.monotonic()
            for pin in pins:
                self._max6675_charged[pin] = ended

    def mcp4725_prepare_fast(self, sda_pin: int, scl_pin: int) -> None:
        """Set up the external I2C RX path for timed DAC writes."""
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            if (sda_pin == scl_pin or not 0 <= sda_pin <= 22
                    or not 0 <= scl_pin <= 22):
                raise HardwareError("SDA and SCL must be different external digital pins")
            try:
                self._dev.external_i2c_prepare(sda_pin, scl_pin)
            except (RuntimeError, ValueError) as exc:
                raise HardwareError(str(exc)) from exc

    def mcp4725_write_fast(self, address: int, code: int) -> tuple[bool, ...]:
        """Send one DAC code and read ACKs without a full scope capture."""
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            frame = bytes([(address << 1) & 0xFE, (code >> 8) & 0x0F,
                           code & 0xFF])
            try:
                acks = self._dev.external_i2c_write(frame)
            except (RuntimeError, ValueError) as exc:
                raise HardwareError(str(exc)) from exc
            self._mcp4725_last_acknowledgements = tuple(acks)
            return tuple(acks)

    def external_i2c_write(self, sda_pin: int, scl_pin: int, frame: bytes,
                           speed: Optional[int] = None) -> tuple[bool, ...]:
        """Write *frame* (address byte first) to an external I2C device.

        Returns one physical ACK bit per byte. The route is set up on every
        call, so captures may run between writes. *speed* is the SCL clock in
        Hz; without it the driver's 100 kHz.
        """
        return self._external_i2c(
            sda_pin, scl_pin, speed,
            lambda dev: tuple(dev.external_i2c_write(frame)))

    def external_i2c_read(self, sda_pin: int, scl_pin: int,
                          write_frame: bytes, read_len: int, address: int,
                          speed: Optional[int] = None) -> tuple:
        """(data or None, ACKs) of one write, repeated START and read."""
        return self._external_i2c(
            sda_pin, scl_pin, speed,
            lambda dev: dev.external_i2c_read(write_frame, read_len, address))

    def external_i2c_line_check(self, sda_pin: int, scl_pin: int,
                                speed: Optional[int] = None) -> tuple:
        """(SDA, SCL): whether each line goes high when it is released."""
        return self._external_i2c(
            sda_pin, scl_pin, speed,
            lambda dev: dev.external_i2c_line_check(sda_pin, scl_pin))

    def external_i2c_bus_clear(self, sda_pin: int, scl_pin: int,
                               speed: Optional[int] = None) -> bool:
        """Clock a stuck device free; True when SDA ends high."""
        return self._external_i2c(
            sda_pin, scl_pin, speed,
            lambda dev: dev.external_i2c_bus_clear())

    def external_i2c_release(self) -> None:
        """Take the generator off the external pins again."""
        self._release_external("external_i2c_release")

    def external_spi_release(self) -> None:
        """The same after SPI: no route, flag or pin stays."""
        self._release_external("external_release")

    def _release_external(self, name: str) -> None:
        with self._lock:
            if self._dev is None:
                return
            try:
                getattr(self._dev, name)()
            except (RuntimeError, ValueError) as exc:
                raise HardwareError(str(exc)) from exc

    def external_spi_transfer(self, sclk_pin: int, tx: bytes = b"",
                              read_len: int = 0,
                              mosi_pin: Optional[int] = None,
                              miso_pin: Optional[int] = None,
                              cs_pin: Optional[int] = None, mode: int = 0,
                              sclk_hz: int = 1_000_000, fill: int = 0xFF,
                              lsb_first: bool = False) -> Optional[bytes]:
        """Clock bytes on external pins; see the driver's method.

        One received byte per byte clocked, None without a MISO pin.
        """
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            pins = [pin for pin in (sclk_pin, mosi_pin, miso_pin, cs_pin)
                    if pin is not None]
            if (sclk_pin is None or len(set(pins)) != len(pins)
                    or not all(0 <= pin <= 22 for pin in pins)):
                raise HardwareError(
                    "SPI pins must be different external digital pins")
            try:
                return self._dev.external_spi_transfer(
                    sclk_pin, tx, read_len, mosi_pin=mosi_pin,
                    miso_pin=miso_pin, cs_pin=cs_pin, mode=mode,
                    sclk_hz=sclk_hz, fill=fill, lsb_first=lsb_first)
            except (RuntimeError, ValueError) as exc:
                raise HardwareError(str(exc)) from exc

    def _external_i2c(self, sda_pin: int, scl_pin: int, speed: Optional[int],
                      action):
        """One prepared transaction on external pins, under the device lock."""
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            if (sda_pin == scl_pin or not 0 <= sda_pin <= 22
                    or not 0 <= scl_pin <= 22):
                raise HardwareError("SDA and SCL must be different external digital pins")
            try:
                self._dev.external_i2c_prepare(
                    sda_pin, scl_pin,
                    *(() if speed is None else (speed,)))
                return action(self._dev)
            except (RuntimeError, ValueError) as exc:
                raise HardwareError(str(exc)) from exc

    def start_i2c_pattern(self, sda_pin: int, scl_pin: int, frames: list,
                          step_symbols: int, frequency_hz: float) -> float:
        """Loop the I2C writes *frames* in the FPGA; returns the real rate.

        Each write gets *step_symbols* quarter-clock symbols, the rest idle, so
        the steps are evenly spaced. No ACKs are read while it loops.
        """
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            if (sda_pin == scl_pin or not 0 <= sda_pin <= 22
                    or not 0 <= scl_pin <= 22):
                raise HardwareError("SDA and SCL must be different external digital pins")
            import_host_driver()   # puts the host driver on the path
            from driver import bit_bang
            if not self._dev.graceful_stop:
                raise HardwareError(
                    "This FPGA image can only cut a pattern off part way, which "
                    "can hang the module. Load image generation 11 or later.")
            symbols: list = []
            for frame in frames:
                one = bit_bang.i2c_symbols(frame)
                if len(one) > step_symbols:
                    raise HardwareError("An I2C write does not fit its step")
                symbols += one + [0b11] * (step_symbols - len(one))
            try:
                self._dev.external_i2c_prepare(sda_pin, scl_pin)
                self._dev.set_live_gen(
                    bit_bang.pack_symbols(symbols),
                    frequency_hz * len(symbols),
                    tx_pin=sda_pin, scl_pin=scl_pin, proto=1, hold=True)
                if not self._dev.pkt.get_status().get("gen_busy"):
                    self._dev.clear_live_gen()
                    raise HardwareError("The pattern did not start")
            except (RuntimeError, ValueError) as exc:
                self._dev.clear_live_gen()
                raise HardwareError(str(exc)) from exc
            divider = self._dev._live_gen["div"]
            # one extra clock per tick, and one more per loaded byte (4 symbols)
            return self._dev.sys_clk / (divider + 1.25) / len(symbols)

    def stop_i2c_pattern(self) -> None:
        """Stop after the pass in progress, so no write is cut off."""
        with self._lock:
            # the rest of the pass at 100 kHz SCL: at most a few milliseconds
            if self._dev is not None and not self._dev.finish_live_gen(400_000):
                raise HardwareError(
                    "The pattern did not finish its pass and was cut off. If the "
                    "output stays at zero, power cycle the module.")

    def analog_trace(self, adc_channel: int, duration_s: float) -> tuple:
        """(volts, sample rate) of one input over *duration_s* seconds.

        AIN3 and AIN1 use the mixed capture, which can slow its frame rate to
        cover seconds. The other two inputs are not in it: an image with frame
        decimation captures the one input and can slow that the same way; an
        older one has only the four-input capture, held here under the about
        21 ms one capture lasts.
        """
        if adc_channel not in (1, 2, 3, 4):
            raise HardwareError("Analog input must use ADC channel 1, 2, 3, or 4")
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            if adc_channel <= 2 or fast_adc(self._dev):
                mode, full = (("mixed", scan_frame_rate_hz(self._dev))
                              if adc_channel <= 2 else
                              ("analog_fast", adc_frame_rate_hz(self._dev)))
                rate = full / decimation_for(self._dev, full, 1000.0 / duration_s)
            else:
                mode, rate = "analog_all", packed_lane_rate_hz(self._dev)
                duration_s = min(duration_s, 0.02)
            result = self.capture(CaptureSettings(
                mode=mode, analog_enabled=True, analog_channel=adc_channel,
                sample_rate=rate, num_samples=max(64, int(duration_s * rate)),
            ))
        samples = result.analog.get(f"a{adc_channel}")
        if samples is None or len(samples) == 0:
            raise HardwareError(f"ADC{adc_channel} returned no analog samples")
        return samples, float(result.sample_rate)

    def measure_analog(self, adc_channel: int) -> np.ndarray:
        """A short four-channel capture; the samples of one input, in volts."""
        if adc_channel not in (1, 2, 3, 4):
            raise HardwareError("Analog input must use ADC channel 1, 2, 3, or 4")
        result = self.capture(CaptureSettings(
            mode="analog_all", analog_enabled=True,
            sample_rate=24_000, num_samples=64,
        ))
        samples = result.analog.get(f"a{adc_channel}")
        if samples is None or len(samples) == 0:
            raise HardwareError(f"ADC{adc_channel} returned no analog samples")
        return samples

    def capture_with_generator(self, settings: CaptureSettings, cfg: GeneratorConfig,
                               progress: Optional[ProgressCb] = None,
                               stop_evt: Optional[threading.Event] = None) -> CaptureResult:
        """Atomic generator+capture via the proven CMD_GEN_CAPTURE path."""
        with self._lock:
            if self._dev is None:
                raise HardwareError("Device not connected")
            dev = self._dev
            data = bytes.fromhex(cfg.data_hex) if cfg.data_hex else b"\x55"
            self._check_uart_length(cfg.protocol, data)
            rate = float(settings.sample_rate)
            nsamp = int(settings.num_samples)
            self._log(f"gen_capture {cfg.protocol} nsamp={nsamp}")
            # Generator loopback is digital-only; a previous mixed-analog
            # capture leaves the device in MODE_MIXED, which would make the
            # FPGA stream 5-byte mixed frames that stride-4 parsing turns
            # into garbage. Force digital mode first.
            dev.set_analog_config(0)
            # A two- or four-input analog capture leaves its packing flags set,
            # and the pins would come back as a short packed analog record.
            dev.raw_mode(False)

            cb = _adapt_driver_progress(progress)

            if cfg.protocol == "i2c":
                raw = self._capture_sensor_i2c(dev, cfg, rate, nsamp)
            elif cfg.protocol == "uart":
                dev._gen_data = data
                dev._gen_baud = cfg.baud
                dev._gen_tx_pin = cfg.tx_pin
                # UART loopback is an internal generator-to-capture check. Use
                # the mapped capture path so d{tx_pin} sees the generated bit
                # stream directly; the raw fast path samples physical pins and
                # can decode shifted bytes after earlier pin-map exercises.
                raw = dev.capture_with_gen(rate_hz=rate, nsamples=nsamp,
                                           stop_evt=stop_evt, progress_cb=cb,
                                           fast_mode=False)
            elif cfg.protocol == "rs485":
                dev._gen_data = data
                dev._gen_baud = cfg.baud
                dev._gen_tx_pin = cfg.tx_pin
                raw = dev.capture_with_gen(rate_hz=rate, nsamples=nsamp,
                                           stop_evt=stop_evt, progress_cb=cb,
                                           proto='RS485',
                                           rs485_b_pin=cfg.tx_pin,
                                           rs485_a_pin=cfg.scl_pin,
                                           rs485_de_pin=cfg.extra.get("de_pin"),
                                           fast_mode=False)
            elif cfg.protocol == "spi":
                # SPI generator loops MOSI/SCLK and optional auxiliary
                # CS/MISO routes into the capture stream directly.
                # cfg.baud is reused here as the SPI clock rate in Hz.
                dev._gen_data = data
                spi_clk_div = max(1, int(dev.sys_clk // (2 * max(1, int(cfg.baud)))))
                raw = dev.capture_with_gen(rate_hz=rate, nsamples=nsamp,
                                           stop_evt=stop_evt, progress_cb=cb,
                                           proto='SPI',
                                           spi_mosi_pin=cfg.tx_pin,
                                           spi_sclk_pin=cfg.scl_pin,
                                           spi_cs_pin=cfg.extra.get("cs_pin"),
                                           spi_miso_pin=cfg.extra.get("miso_pin", 23),
                                           spi_cs_channel=cfg.extra.get("cs_capture_channel"),
                                           spi_miso_channel=int(cfg.extra.get("miso_capture_channel", 15)),
                                           spi_clk_div=spi_clk_div,
                                           fast_mode=False)
            elif cfg.protocol == "swd":
                try:
                    ops = swd.driver_ops(swd.check_route(cfg.extra))
                    swd.check_clock(cfg.baud)
                    seconds = swd.burst_symbols(cfg.extra) / (2 * cfg.baud)
                    # older images cut the internal capture lanes at 50 ms
                    if seconds > 0.045 and not getattr(
                            dev, "gen_capture_unlimited", False):
                        raise ValueError(
                            f"This SWD burst lasts {seconds * 1000:.0f} ms and this "
                            "FPGA image captures at most 50 ms: raise SWCLK")
                    raw = dev.capture_with_gen(
                        rate_hz=rate, nsamples=nsamp,
                        stop_evt=stop_evt, progress_cb=cb,
                        proto="SWD", swd_ops=ops,
                        swd_clk_hz=int(cfg.baud),
                        swd_swdio_pin=int(cfg.tx_pin),
                        swd_swclk_pin=int(cfg.scl_pin),
                        swd_connect=swd.jtag_to_swd(cfg.extra),
                        fast_mode=False)
                except ValueError as exc:
                    # the driver refuses a rate or pin pair it cannot do
                    raise HardwareError(str(exc)) from None
            elif cfg.protocol == "bitbang":
                raise HardwareError(
                    "Bit Banger raw mode currently supports standalone send; "
                    "use a protocol-specific loopback capture for verification")
            else:
                raise HardwareError(
                    f"Loopback capture not supported for '{cfg.protocol}' on hardware")
            if not raw:
                raise HardwareError("Generator capture returned no data")
            n2 = len(raw) - (len(raw) % 2)
            digital = np.frombuffer(raw[:n2], dtype="<u2").astype(np.uint16)
            warnings: list = []
            if getattr(dev, "last_gen_capture_error", None) is True:
                warnings.append(
                    "The FPGA generator-capture state machine reported an "
                    "error: the generator burst did not finish within its "
                    "50 ms window (or nothing was loaded), so channels that "
                    "mirror the generator internally may be cut off; channels "
                    "wired to a physical pin are unaffected. Use a shorter "
                    "burst or a faster baud rate.")
            return CaptureResult(sample_rate=self.capture_actual_rate(rate),
                                 digital=digital, warnings=warnings)

    @staticmethod
    def _capture_sensor_i2c(dev, cfg: GeneratorConfig, rate: float,
                            nsamp: int) -> bytes:
        """The I2C loopback: a transfer with the on-board LIS3DH, recorded on
        its real bus. No other device answers, so an echo of the generator
        would only ever show a NACK. tx_pin and scl_pin name the channels that
        show SDA and SCL; the sensor's own lines arrive on channels 13 and 14
        (images with the fast input path ignore the pin map)."""
        from driver import bit_bang

        sda_ch, scl_ch = int(cfg.tx_pin), int(cfg.scl_pin)
        if sda_ch == scl_ch or max(sda_ch, scl_ch) > 15:
            raise HardwareError(
                "I2C needs two different capture channels (0-15) for SDA and SCL")
        dev_w = (int(cfg.i2c_address) << 1) & 0xFE
        frame = bytes([dev_w, int(cfg.i2c_register) & 0xFF])
        if cfg.i2c_read_len:
            symbols = bit_bang.i2c_read_symbols(
                frame, min(int(cfg.i2c_read_len),
                           bit_bang.max_i2c_read_bytes(len(frame))), dev_w | 1)
        else:
            symbols = bit_bang.i2c_symbols(frame)
        divider = max(1, int(dev.sys_clk // (4 * max(1, int(cfg.baud)))))
        raw = dev.accel_capture_dialogue(symbols, divider, rate_hz=rate,
                                         nsamples=nsamp)
        words = np.frombuffer(raw[:len(raw) & ~1], dtype="<u2")
        sda, scl = (words >> 13) & 1, (words >> 14) & 1
        rest = words & (0xFFFF ^ (1 << sda_ch) ^ (1 << scl_ch))
        return (rest | (sda << sda_ch) | (scl << scl_ch)).astype("<u2").tobytes()

    # ── diagnostics ──────────────────────────────────────────────────

    def get_debug_info(self) -> DebugInfo:
        raw_meta = ""
        raw_status: Dict = {}
        timings = dict(self._timings)
        extra: Dict[str, Any] = {}
        with self._lock:
            if self._dev is not None:
                try:
                    raw_meta = self._dev.get_metadata().hex()
                    raw_status = self._dev.pkt.get_status()
                    child_timings = getattr(self._dev, "_timings", None)
                    if isinstance(child_timings, dict):
                        timings.update(child_timings)
                    extra["readback_codec"] = getattr(self._dev, "_readback_codec",
                                                       lambda: "unknown")()
                    fifo_config = getattr(self._dev, "last_accel_fifo_config", None)
                    fifo_status = getattr(self._dev, "last_accel_fifo_status", None)
                    fifo_stats = getattr(self._dev, "accel_fifo_stats", None)
                    if fifo_config is not None or fifo_status is not None or fifo_stats is not None:
                        extra["accelerometer_fifo"] = {
                            "config": fifo_config,
                            "status": fifo_status,
                            "stats": dict(fifo_stats) if isinstance(fifo_stats, dict) else fifo_stats,
                        }
                except Exception as e:
                    self._last_error = str(e)
        return DebugInfo(raw_metadata=raw_meta, raw_status=raw_status,
                         last_command=self._last_command,
                         last_error=self._last_error,
                         command_log=self._command_log[-50:],
                         timings=timings, extra=extra)

    def read_health(self, may_read: bool = True) -> dict:
        """Counters for the health panel, without ever waiting for the board.

        Both locks are only tried: during a held-CS stream the link lock
        belongs to the reader thread, and waiting for it here while holding
        the device lock would stall the stream.
        """
        dev = self._dev
        if dev is None:
            return {}
        fresh = may_read and self._refresh_health()
        cache = self._health_cache
        data: Dict[str, Any] = {"source": "none", "age_s": None, "reply": None,
                                "hw": {}}
        if cache is not None and cache[0] is dev:
            data = {"source": "live" if fresh else "cached",
                    "age_s": 0.0 if fresh else time.monotonic() - cache[3],
                    "reply": cache[1], "hw": cache[2]}
        # plain host-side attributes: reading them sends nothing
        pkt = getattr(dev, "pkt", None)
        stats = getattr(dev, "accel_fifo_stats", None)
        codec = getattr(dev, "_readback_codec", None)
        data["host"] = {
            "link_errors": getattr(pkt, "_link_errors", None),
            "read_starved": getattr(pkt, "last_read_starved", None),
            "generator_capture_error": getattr(dev, "last_gen_capture_error",
                                               None),
            "i2c_recoveries": getattr(dev, "accel_i2c_recoveries", None),
            "fifo_stats": dict(stats) if stats is not None else None,
            "fifo_status": getattr(dev, "last_accel_fifo_status", None),
        }
        data["info"] = {
            "image_generation": getattr(dev, "image_generation", None),
            "sample_clock_hz": getattr(dev, "sample_clk", None),
            "readback_codec": codec() if codec is not None else None,
            "last_error": self._last_error,
        }
        return data

    def _refresh_health(self) -> bool:
        """Read the board's status if it is free right now."""
        from driver.spi_protocol import _LINK_LOCK
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if not _LINK_LOCK.acquire(blocking=False):
                return False
            try:
                dev = self._dev
                if dev is None:
                    return False
                reply, values = self._read_health_registers(dev)
                self._health_cache = (dev, reply, values, time.monotonic())
                return True
            finally:
                _LINK_LOCK.release()
        finally:
            self._lock.release()

    @staticmethod
    def _read_health_registers(dev) -> tuple:
        """(answered, values) from the status packet and two counters; none of
        these reads changes anything in the FPGA."""
        from driver import spi_protocol as proto
        values: Dict[str, Any] = {}
        try:
            values = dict(dev.pkt.get_status())
            if not values:
                return False, {}
            values["capture_state"] = {
                proto.ST_CAPTURE_ARMED: "armed",
                proto.ST_CAPTURE_BUSY: "capturing",
                proto.ST_CAPTURE_DONE: "done",
                proto.ST_CAPTURE_IDLE: "idle",
            }.get(values.pop("capture_status", None))
            # images without a version number may not have the counter
            if getattr(dev, "image_generation", 0):
                count = dev.pkt.read_register(proto.REG_PUMP_OVERFLOW_COUNT)
                if count >= 0:
                    values["overflow_count"] = count & 0xFF
            if getattr(dev, "has_drop_counter", False):
                count = dev.pkt.read_register(proto.REG_DROPPED_SAMPLES)
                if count >= 0:
                    values["dropped_register"] = count & 0xFFFF
        except Exception:
            # unplugged: what was read before the failure is kept
            return "capture_state" in values, (
                values if "capture_state" in values else {})
        return True, values

    def self_test(self) -> dict:
        checks = []
        if self._dev is None:
            return {"passed": False, "checks": [],
                    "message": "Connect the device first"}
        with self._lock:
            try:
                meta = self._dev.get_metadata()
                checks.append({"name": "metadata", "passed": len(meta) >= 2,
                               "detail": meta.hex() or "empty"})
            except Exception as e:
                checks.append({"name": "metadata", "passed": False, "detail": str(e)})
            try:
                st = self._dev.pkt.get_status()
                checks.append({"name": "status", "passed": bool(st),
                               "detail": str(st)})
            except Exception as e:
                checks.append({"name": "status", "passed": False, "detail": str(e)})
            try:
                st = self._dev.pkt.get_status()
                ok = "gen_busy" in st and "capture_seq" in st
                checks.append({
                    "name": "generator_control_plane",
                    "passed": ok,
                    "detail": ("generator/capture status fields visible"
                               if ok else str(st)),
                })
            except Exception as e:
                checks.append({"name": "generator_control_plane",
                               "passed": False, "detail": str(e)})
        return {"passed": all(c["passed"] for c in checks), "checks": checks,
                "message": "Hardware self-test complete "
                           "(full loopback coverage now lives in the generator and bit-banger/MIL tests)"}

    def _log(self, cmd: str) -> None:
        self._last_command = cmd
        self._command_log.append({"t": time.time(), "cmd": cmd})
        if len(self._command_log) > 500:
            self._command_log = self._command_log[-250:]
