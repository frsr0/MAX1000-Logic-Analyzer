"""Fully functional mock device — exercises the entire app without hardware.

Scenario waveforms are deterministic so decoder/measurement tests can assert
exact results. Mock analog channels exist ONLY here; the real-hardware adapter
never fabricates analog data.
"""
from __future__ import annotations

import threading
import time
from typing import Dict, List, Optional

import numpy as np

from ..capture.modes import ANALOG_MODES, ANALOG_ONLY_MODES, MIXED_MODES, MODES
from ..capture.session import CaptureSettings, DeviceMetadata
from .base import CaptureResult, HardwareDevice, HardwareError, ProgressCb
from .max1000_board import DEFAULT_DIGITAL_PIN_INDEX, DIGITAL_PIN_MAP
from .device_models import (DebugInfo, DeviceCapabilities, GeneratorConfig,
                            GeneratorRouteCapability, GeneratorStatus,
                            TriggerCapability)
from . import mock_signals as ms

SCENARIOS = [
    {"id": "demo_mixed", "name": "Demo: counters + UART + I2C + SPI + PWM"},
    {"id": "square_waves", "name": "Square waves (per-channel frequencies)"},
    {"id": "uart", "name": "UART frames on CH0 ('Hello MAX1000!')"},
    {"id": "i2c", "name": "I2C transaction (SCL=CH1, SDA=CH2)"},
    {"id": "i2c_nack", "name": "I2C transaction with NACK injection"},
    {"id": "spi", "name": "SPI transaction (SCLK/MOSI/MISO/CS = CH4-7)"},
    {"id": "rs485", "name": "RS-485 differential UART (A/B = CH0/CH1)"},
    {"id": "onewire", "name": "1-Wire reset/presence/read slots on CH0"},
    {"id": "manchester", "name": "Manchester encoded data on CH0"},
    {"id": "differential_manchester", "name": "Differential Manchester data on CH0"},
    {"id": "nrz", "name": "Clocked NRZ data on CH0"},
    {"id": "ps2", "name": "PS/2 clock/data on CH0/CH1"},
    {"id": "midi", "name": "MIDI serial data on CH0"},
    {"id": "lin", "name": "LIN break/sync/data on CH0"},
    {"id": "swd", "name": "SWDIO/SWCLK exerciser on CH0/CH1"},
    {"id": "uart_fault", "name": "UART wrong-parity fault on CH0"},
    {"id": "pwm", "name": "PWM sweep on CH3"},
    {"id": "pwm_fault", "name": "PWM shortened-pulse fault on CH3"},
    {"id": "glitchy", "name": "Noisy/glitchy square on CH0"},
    {"id": "edge_cases", "name": "All-zero CH14, all-one CH15, slow CH0"},
    {"id": "analog_demo", "name": "Analog: sine/square/ramp/noise (mixed mode)"},
    {"id": "long_stress", "name": "Long capture stress test"},
]


class MockDevice(HardwareDevice):
    SAMPLE_CLK = 200e6

    def __init__(self) -> None:
        self._connected = False
        self._gen_cfg: Optional[GeneratorConfig] = None
        self._gen_running = False
        self._gen_live = False
        self._gen_error: Optional[str] = None
        self._last_command = ""
        self._command_log: List[dict] = []
        self._capture_count = 0
        # the simulated I2C bus: a 256-byte memory at 0x50 (the value at each
        # address is that address until written) and an ID register at 0x68
        self._i2c_memory = bytearray(range(256))
        self._i2c_pointers = {0x50: 0, 0x68: 0}
        # the simulated MCP4725: DAC register and EEPROM (code, power-down)
        self._dac = [0x800, 0]
        self._dac_eeprom = [0x800, 0]       # the factory value
        # the simulated LIS3DH at 0x19, with the datasheet's defaults
        self._lis3dh = bytearray(64)
        self._lis3dh[0x0F], self._lis3dh[0x1E] = 0x33, 0x10
        self._lis3dh[0x20] = 0x07
        # the simulated SPI device: register N starts as N
        self._spi_memory = bytearray(range(128))

    # ── simulated external I2C bus (any pins, any speed) ─────────────

    MOCK_I2C_ID_REGISTER = 0x75     # of the device at 0x68; reads 0x68

    @staticmethod
    def _is_dac(sda_pin, scl_pin, address) -> bool:
        # on any pins but the bus tool's default pair, which keeps its two
        return address == 0x60 and {sda_pin, scl_pin} != {15, 16}

    def external_i2c_write(self, sda_pin, scl_pin, frame, speed=None) -> tuple:
        address, data = frame[0] >> 1, frame[1:]
        if self._is_dac(sda_pin, scl_pin, address):
            if data and data[0] >> 5 in (0b010, 0b011):     # register / EEPROM
                value = [(data[1] << 4) | (data[2] >> 4), (data[0] >> 1) & 3]
                self._dac = value
                if data[0] >> 5 == 0b011:
                    self._dac_eeprom = list(value)
            elif data:                                      # fast write
                self._dac = [((data[0] & 0x0F) << 8) | data[1],
                             (data[0] >> 4) & 3]
            return (True,) * len(frame)
        answers = address in self._i2c_pointers
        if answers and data:
            self._i2c_pointers[address] = data[0]
            for value in data[1:]:
                pointer = self._i2c_pointers[address]
                if address == 0x50:     # the ID device ignores writes
                    self._i2c_memory[pointer] = value
                self._i2c_pointers[address] = (pointer + 1) % 256
        return (answers,) * len(frame)

    def external_i2c_read(self, sda_pin, scl_pin, write_frame, read_len,
                          address, speed=None) -> tuple:
        sent = 1 + (len(write_frame) + 1 if write_frame else 0)
        if self._is_dac(sda_pin, scl_pin, address):
            (code, pd), (stored, stored_pd) = self._dac, self._dac_eeprom
            data = bytes([0xC0 | (pd << 1), code >> 4, (code & 0x0F) << 4,
                          (stored_pd << 5) | (stored >> 8), stored & 0xFF])
            return data[:read_len], (True,) * sent
        if address not in self._i2c_pointers:
            return None, (False,) * sent
        if write_frame:
            self.external_i2c_write(
                sda_pin, scl_pin, bytes([address << 1]) + write_frame)
        data = bytearray()
        for _ in range(read_len):
            pointer = self._i2c_pointers[address]
            if address == 0x50:
                data.append(self._i2c_memory[pointer])
            else:
                data.append(0x68 if pointer == self.MOCK_I2C_ID_REGISTER else 0)
            self._i2c_pointers[address] = (pointer + 1) % 256
        return bytes(data), (True,) * sent

    def external_i2c_line_check(self, sda_pin, scl_pin, speed=None) -> tuple:
        return True, True

    def external_i2c_bus_clear(self, sda_pin, scl_pin, speed=None) -> bool:
        return True

    def external_i2c_release(self) -> None:
        pass

    # ── simulated on-board LIS3DH (at rest, Z up) ────────────────────

    def accelerometer_probe(self) -> int:
        return 0x19

    def accelerometer_read_register(self, address: int, register: int) -> int:
        fifo_on = self._lis3dh[0x24] & 0x40 and self._lis3dh[0x2E] >> 6
        running = self._lis3dh[0x20] >> 4
        if register == 0x27:
            return 0x0F if running else 0
        if register == 0x2F:
            return 0x08 if fifo_on and running else 0x20
        if 0x28 <= register <= 0x2D:
            return self._mock_xyz()[register - 0x28]
        return self._lis3dh[register]

    def accelerometer_write_register(self, address: int, register: int,
                                     value: int) -> None:
        self._lis3dh[register] = value & (0x7F if register == 0x24 else 0xFF)

    def accelerometer_configure(self, address: int, config=None) -> None:
        from ..mil.accelerometer import (AccelerometerConfig,
                                         app_register_values)
        for register, value in app_register_values(
                config or AccelerometerConfig()):
            self.accelerometer_write_register(address, register, value)

    def accelerometer_fifo_configure(self, address: int, enabled=True,
                                     mode="stream", threshold=31) -> dict:
        self.accelerometer_write_register(address, 0x24, 0x40)
        self.accelerometer_write_register(address, 0x2E, 0x80 | threshold)
        return {"enabled": True}

    def accelerometer_read_fifo(self, address: int, max_samples: int = 4,
                                speed: int = 400_000) -> bytes:
        return self._mock_xyz() * min(max_samples, 8)

    def _mock_xyz(self) -> bytes:
        """1 g on Z in the sensor's present resolution, range and byte order."""
        ctrl1, ctrl4 = self._lis3dh[0x20], self._lis3dh[0x23]
        mode = 2 if ctrl1 & 0x08 else 0 if ctrl4 & 0x08 else 1
        shift = (4, 6, 8)[mode]
        mg = ((1, 2, 4, 12), (4, 8, 16, 48), (16, 32, 64, 192))[mode]
        z = round(1000 / mg[(ctrl4 >> 4) & 3]) << shift
        order = "big" if ctrl4 & 0x40 else "little"
        return bytes(4) + z.to_bytes(2, order, signed=True)

    # ── simulated SPI device (any pins, mode, clock and bit order) ───

    MOCK_SPI_ID = bytes([0x5A, 0x49, 0x10])     # reply to command 0x9F

    def external_spi_transfer(self, sclk_pin, tx=b"", read_len=0,
                              mosi_pin=None, miso_pin=None, cs_pin=None,
                              mode=0, sclk_hz=1_000_000, fill=0xFF,
                              lsb_first=False):
        """A memory with an ID: 9F reads the ID, 80|reg reads from reg,
        any other first byte writes the following bytes from that address.

        Without MOSI it is a read-only part that shifts out its ID.
        """
        frame = bytes(tx) + bytes([fill]) * read_len
        if mosi_pin is None:
            reply = (self.MOCK_SPI_ID * len(frame))[:len(frame)]
        else:
            command = frame[0]
            reply = bytearray([0xFF] * len(frame))  # nothing during a command
            if command == 0x9F:
                reply[1:4] = self.MOCK_SPI_ID[:len(frame) - 1]
            elif command & 0x80:
                for i in range(1, len(frame)):
                    reply[i] = self._spi_memory[(command + i - 1) & 0x7F]
            else:
                for i, value in enumerate(frame[1:]):
                    self._spi_memory[(command + i) & 0x7F] = value
        return None if miso_pin is None else bytes(reply[:len(frame)])

    def external_spi_release(self) -> None:
        pass

    # ── lifecycle ────────────────────────────────────────────────────

    def connect(self) -> DeviceMetadata:
        self._connected = True
        self._log("connect")
        return self.get_metadata()

    def disconnect(self) -> None:
        self._connected = False
        self._log("disconnect")

    def is_connected(self) -> bool:
        return self._connected

    def get_metadata(self) -> DeviceMetadata:
        return DeviceMetadata(
            driver="mock", device_name="Mock MAX1000 Analyser",
            connection="mock", port="mock://0",
            firmware_version="mock-2.0", protocol_version="2",
            sys_clk_hz=100e6, sample_clk_hz=self.SAMPLE_CLK, mock=True,
            extra={"scenarios": SCENARIOS},
        )

    def get_capabilities(self) -> DeviceCapabilities:
        hw = [("rising", "hardware"), ("falling", "hardware"),
              ("any_edge", "hardware"), ("none", "hardware"),
              ("high", "post_capture"), ("low", "post_capture"),
              ("pattern", "post_capture"), ("bus_value", "post_capture"),
              ("pulse_wider", "post_capture"), ("pulse_narrower", "post_capture"),
              ("timeout", "post_capture"), ("sequence", "post_capture"),
              ("uart_byte", "hardware"), ("i2c_address", "post_capture"),
              ("i2c_nack", "post_capture"), ("spi_byte", "post_capture"),
              ("glitch", "post_capture"), ("decoder_error", "post_capture")]
        return DeviceCapabilities(
            digital_channels=16, analog_channels=4,
            max_sample_rate=self.SAMPLE_CLK, min_sample_rate=10.0,
            max_samples=2_000_000, bram_samples=1024,
            sample_clk_hz=self.SAMPLE_CLK,
            image_generation=4,
            read_compensation_active=False,
            image_features={
                "has_true_read_data": True,
                "has_drop_counter": True,
                "rle_flush_fixed": True,
                "continuous_no_host_loss": True,
                "narrow_no_loss": True,
                "narrow_lanes": True,
                "packed_analog_stream": True,
                "fast_adc": True,
                "packed_pair": True,
                "gen_capture_unlimited": True,
            },
            digital_pin_map=DIGITAL_PIN_MAP,
            capture_channel_pins=DEFAULT_DIGITAL_PIN_INDEX,
            pin_map_fixed=True,
            supports_pre_trigger=True, supports_rolling=True,
            supports_continuous=True, supports_analog=True,
            analog_rate_note="Mock analog channels (real hardware: ~99.5 kS/s single-channel or ~24 kS/s per lane 4-input packed scan)",
            generator_protocols=["uart", "rs485", "i2c", "spi", "swd", "pwm", "square",
                                 "pattern", "counter", "prbs", "bitbang"],
            generator_routes=[
                GeneratorRouteCapability(
                    protocol="uart", name="UART TX", outputs={"tx": "d0"},
                    features=["capture_loopback"],
                ),
                GeneratorRouteCapability(
                    protocol="rs485", name="RS-485 A/B", outputs={"a": "d1", "b": "d0", "de": "d2"},
                    features=["capture_loopback", "de_timing", "de_pin", "direction_changes"],
                ),
                GeneratorRouteCapability(
                    protocol="i2c", name="I²C", outputs={"sda": "d2", "scl": "d1"},
                    features=["external_slave", "clock_stretching"],
                ),
                GeneratorRouteCapability(
                    protocol="spi", name="SPI SCLK/MOSI/MISO/CS",
                    outputs={"sclk": "d4", "mosi": "d5", "miso": "d6", "cs": "d7"},
                    features=["capture_loopback", "cs", "miso"],
                ),
                GeneratorRouteCapability(
                    protocol="swd", name="SWD transaction fixture",
                    outputs={"swclk": "d0", "swdio": "d1"},
                    features=["transaction_capture"],
                ),
            ],
            triggers=[TriggerCapability(type=t, execution=e) for t, e in hw],
            notes=["Mock device — all data is synthetic"],
        )

    # ── capture ──────────────────────────────────────────────────────

    def capture(self, settings: CaptureSettings,
                progress: Optional[ProgressCb] = None,
                stop_evt: Optional[threading.Event] = None) -> CaptureResult:
        if not self._connected:
            raise HardwareError("Mock device not connected")
        self._log(f"capture {settings.num_samples}@{settings.sample_rate:.0f}Hz "
                  f"scenario={settings.mock_scenario}")
        n = int(settings.num_samples)
        rate = float(settings.sample_rate)
        scenario = settings.mock_scenario or "demo_mixed"

        analog_req = settings.analog_enabled or settings.mode in ANALOG_MODES
        digital, analog = self._build_scenario(scenario, n, rate, analog_req)
        # One-channel analog returns the chosen input only, keyed as hardware
        # keys it; each input gets its own of the scenario's signals.
        if MODES.get(settings.mode, ("",))[0] == "analog_fast" and analog:
            channel = settings.analog_channel
            analog = {f"a{channel}": list(analog.values())[channel - 1]}
        # Analog-only modes carry no digital; mixed (incl. continuous) keeps it.
        if settings.mode not in MIXED_MODES and (
                settings.analog_enabled or settings.mode in ANALOG_ONLY_MODES):
            digital = None
        # simulate capture time (bounded so tests stay fast)
        total_time = min(n / rate, 1.5)
        steps = 10
        for i in range(steps):
            if stop_evt is not None and stop_evt.is_set():
                raise HardwareError("Capture cancelled")
            time.sleep(total_time / steps)
            if progress:
                phase = "capturing" if i < steps - 2 else "reading"
                progress(int(n * (i + 1) / steps), n, phase)

        # Live generator: a repeating pattern stays on its pin for the whole
        # capture (mirrors the real Bit_Engine GEN_FLAG_REPEAT re-kick), so
        # rolling/live captures show the generator output.
        if digital is not None and self._gen_running and self._gen_live \
                and self._gen_cfg is not None:
            cfg = self._gen_cfg
            pin = int(cfg.scl_pin if cfg.protocol == "i2c" else cfg.tx_pin)
            if cfg.protocol == "bitbang" and "divider" in cfg.extra:
                # A replayed pattern: show the pattern itself, at its divider.
                clock, _ = self.generator_clock()
                symbols = np.asarray(cfg.extra["symbols"], dtype=np.uint16)
                index = (np.arange(n) / rate * clock
                         / (cfg.extra["divider"] + 1.25)).astype(np.int64)
                played = symbols[index % len(symbols)]
                for bit, out in enumerate((cfg.tx_pin, cfg.scl_pin)):
                    if 0 <= out < 16 and (bit == 0 or out != cfg.tx_pin):
                        digital &= np.uint16(0xFFFF ^ (1 << out))
                        digital |= ((played >> bit) & 1) << out
            elif 0 <= pin < 16:
                baud = max(1, int(cfg.baud))
                freq = min(baud / 2.0, rate / 8.0)
                wave = ms.square(n, rate, max(1.0, freq), duty=0.5)
                digital |= wave.astype(np.uint16) << pin

        trigger_sample = None
        trig = settings.trigger
        if digital is not None and trig.type in ("rising", "falling", "any_edge") and trig.channels:
            ch = trig.channels[0]
            bits = ((digital >> ch) & 1).astype(np.int8)
            d = np.diff(bits)
            want = d > 0 if trig.type == "rising" else (
                d < 0 if trig.type == "falling" else d != 0)
            hits = np.nonzero(want)[0]
            if len(hits):
                trigger_sample = int(hits[0] + 1)

        self._capture_count += 1
        return CaptureResult(sample_rate=rate, digital=digital, analog=analog,
                             trigger_sample=trigger_sample,
                             divider=max(0, int(self.SAMPLE_CLK / rate / 2) - 1),
                             dropped_samples=0 if settings.mode in (
                                 "continuous", "rolling", "digital_narrow") else None)

    def _build_scenario(self, scenario: str, n: int, rate: float,
                        analog_enabled: bool):
        digital = np.zeros(n, dtype=np.uint16)
        analog: Dict[str, np.ndarray] = {}

        def put(ch: int, bits: np.ndarray) -> None:
            digital_ref = bits.astype(np.uint16) << ch
            np.bitwise_or(digital, digital_ref, out=digital)

        if scenario in ("demo_mixed", "long_stress"):
            put(0, ms.uart_signal(n, rate, max(9600, int(rate / 87)),
                                  b"Hello MAX1000!", start_sample=n // 20))
            scl, sda = ms.i2c_signal(n, rate, max(1000.0, rate / 220), 0x3C, True,
                                     b"\x10\xA5", start_sample=n // 3)
            put(1, scl)
            put(2, sda)
            put(3, ms.square(n, rate, rate / 160, duty=0.30))
            sclk, mosi, miso, cs = ms.spi_signal(
                n, rate, max(1000.0, rate / 64), b"\xDE\xAD\xBE\xEF",
                b"\x12\x34\x56\x78", start_sample=int(n * 0.62))
            put(4, sclk); put(5, mosi); put(6, miso); put(7, cs)
            for i in range(8, 14):
                put(i, ms.square(n, rate, rate / (2 ** (i - 2))))
            put(15, np.ones(n, dtype=np.uint8))
        elif scenario == "square_waves":
            for i in range(16):
                put(i, ms.square(n, rate, rate / (8 * (i + 1))))
        elif scenario == "uart":
            put(0, ms.uart_signal(n, rate, max(300, int(rate / 100)),
                                  b"Hello MAX1000!", start_sample=n // 10))
            put(1, ms.square(n, rate, rate / 100))
        elif scenario == "i2c":
            scl, sda = ms.i2c_signal(n, rate, max(100.0, rate / 200), 0x3C, True,
                                     b"\x10\xA5\x42", start_sample=n // 10,
                                     ack_per_byte=[True, True, True, False])
            put(1, scl)
            put(2, sda)
        elif scenario == "i2c_nack":
            scl, sda = ms.i2c_signal(n, rate, max(100.0, rate / 200), 0x3C, True,
                                     b"\x10\xA5\x42", start_sample=n // 10,
                                     ack_per_byte=[True, True, False, True])
            put(1, scl)
            put(2, sda)
        elif scenario in {
            "rs485", "onewire", "manchester", "differential_manchester",
            "nrz", "ps2", "midi", "lin", "swd", "uart_fault", "pwm_fault",
        }:
            from ..generator.protocols import encode
            protocol = "uart" if scenario == "uart_fault" else (
                "pwm" if scenario == "pwm_fault" else scenario)
            options = {
                "fault": "wrong_parity" if scenario == "uart_fault" else (
                    "shortened_pulse" if scenario == "pwm_fault" else None),
                "parity": "even", "frequency_hz": max(500.0, rate / 300),
                "duty_pct": 50, "cycles": 6, "read_slots": 2,
                "requests": [{"read": True, "addr": 0, "data": 0x2BA01477}],
            }
            options = {key: value for key, value in options.items() if value is not None}
            symbols = encode(protocol, b"\x55\xA5", max(1, int(rate / 20)), options)
            spb = max(1, int(rate / max(1, int(rate / 20))))
            start = n // 10
            tx = np.ones(n, dtype=np.uint8)
            clk = np.ones(n, dtype=np.uint8)
            for index, symbol in enumerate(symbols):
                a = start + index * spb
                if a >= n:
                    break
                b = min(n, a + spb)
                tx[a:b] = int(symbol) & 1
                clk[a:b] = (int(symbol) >> 1) & 1
            put(0, tx)
            put(1, clk)
            if scenario == "rs485":
                put(1, 1 - tx)
            if scenario == "pwm_fault":
                put(3, tx)
        elif scenario == "spi":
            sclk, mosi, miso, cs = ms.spi_signal(
                n, rate, max(100.0, rate / 40), b"\xDE\xAD\xBE\xEF",
                b"\xCA\xFE\xBA\xBE", start_sample=n // 10)
            put(4, sclk); put(5, mosi); put(6, miso); put(7, cs)
        elif scenario == "pwm":
            third = n // 3
            duties = [0.2, 0.5, 0.8]
            sig = np.concatenate([
                ms.square(third if k < 2 else n - 2 * third, rate, rate / 120,
                          duty=duties[k]) for k in range(3)])
            put(3, sig[:n])
        elif scenario == "glitchy":
            put(0, ms.glitchy_signal(n, rate, rate / 130))
            put(1, ms.square(n, rate, rate / 130))
        elif scenario == "edge_cases":
            put(0, ms.square(n, rate, max(2.0, rate / max(4, n))))
            put(15, np.ones(n, dtype=np.uint8))
            # CH14 stays all-zero
        elif scenario == "analog_demo":
            analog_enabled = True
        else:
            put(0, ms.square(n, rate, rate / 100))

        if analog_enabled or scenario == "analog_demo":
            analog["a0"] = ms.sine_wave(n, rate, rate / 240, noise=0.01)
            analog["a1"] = ms.analog_square(n, rate, rate / 300)
            analog["a2"] = ms.ramp_wave(n, rate, rate / 500)
            analog["a3"] = ms.sine_wave(n, rate, rate / 180, amplitude=0.4,
                                        offset=1.0, noise=0.15, seed=7)
            if scenario == "analog_demo":
                put(0, ms.square(n, rate, rate / 240))     # aligned with a0
                put(1, (analog["a0"] > 1.65).astype(np.uint8))
        return digital, analog

    # ── generator (loopback simulation) ──────────────────────────────

    def generator_clock(self) -> tuple[float, int]:
        return float(self.get_metadata().sys_clk_hz), 0xFFFFFF

    def generator_status(self) -> GeneratorStatus:
        return GeneratorStatus(busy=self._gen_running, running=self._gen_running,
                               protocol=self._gen_cfg.protocol if self._gen_cfg else None,
                               last_error=self._gen_error, supported=True,
                               detail="Mock generator — loopback into capture")

    def generator_configure(self, cfg: GeneratorConfig) -> None:
        self._gen_cfg = cfg
        self._gen_error = None
        self._log(f"gen_configure {cfg.protocol}")

    def generator_start(self, live: bool = False) -> None:
        if self._gen_cfg is None:
            raise HardwareError("Generator not configured")
        self._gen_running = True
        self._gen_live = bool(live)
        self._log(f"gen_start live={live}")
        # One-shot sends stop after a short burst; live mode (repeating
        # pattern) keeps running until generator_stop(), matching the real
        # Bit_Engine GEN_FLAG_REPEAT behavior.
        if not self._gen_cfg.continuous and not live:
            def stop_later():
                time.sleep(0.3)
                self._gen_running = False
            threading.Thread(target=stop_later, daemon=True).start()

    def generator_stop(self) -> None:
        self._gen_running = False
        self._gen_live = False
        self._log("gen_stop")

    def capture_with_generator(self, settings: CaptureSettings, cfg: GeneratorConfig,
                               progress: Optional[ProgressCb] = None,
                               stop_evt: Optional[threading.Event] = None) -> CaptureResult:
        """Loopback: render the configured generator output into the capture."""
        if not self._connected:
            raise HardwareError("Mock device not connected")
        self._log(f"gen_capture {cfg.protocol}")
        n = int(settings.num_samples)
        rate = float(settings.sample_rate)
        digital = np.zeros(n, dtype=np.uint16)
        data = bytes.fromhex(cfg.data_hex) if cfg.data_hex else b"\x55"

        def put(ch, bits):
            np.bitwise_or(digital, bits.astype(np.uint16) << ch, out=digital)

        start = n // 10
        if cfg.protocol == "uart":
            put(cfg.tx_pin, ms.uart_signal(n, rate, cfg.baud, data, start))
        elif cfg.protocol == "rs485":
            b_line = ms.uart_signal(n, rate, cfg.baud, data, start)
            put(cfg.tx_pin, b_line)
            put(cfg.scl_pin, 1 - b_line)
        elif cfg.protocol == "i2c":
            scl, sda = ms.i2c_signal(n, rate, cfg.baud, cfg.i2c_address, True,
                                     bytes([cfg.i2c_register]) + data, start)
            put(cfg.scl_pin, scl)
            put(cfg.tx_pin, sda)
        elif cfg.protocol == "spi":
            sclk, mosi, miso, cs = ms.spi_signal(n, rate, cfg.baud, data,
                                                 start_sample=start)
            put(4, sclk); put(5, mosi); put(6, miso); put(7, cs)
        elif cfg.protocol == "swd":
            from ..generator import swd
            # the lanes of the hardware route: the SWDIO pin with a simulated
            # target on it, SWCLK, and what the host alone drives
            lanes = swd.capture_lanes(cfg.tx_pin, cfg.scl_pin)
            line = swd.mock_symbols(cfg.extra)
            host = swd.host_symbols(cfg.extra)
            # two symbols per SWCLK cycle, as the hardware driver sends them
            spb = max(1, int(rate / (2 * max(1, int(cfg.baud)))))
            swdio, swclk, echo = (np.ones(n, dtype=np.uint8),
                                  np.zeros(n, dtype=np.uint8),
                                  np.ones(n, dtype=np.uint8))
            for i, (symbol, driven) in enumerate(zip(line, host)):
                a = start + i * spb
                if a >= n:
                    break
                b = min(n, a + spb)
                swdio[a:b] = int(symbol) & 1
                swclk[a:b] = (int(symbol) >> 1) & 1
                echo[a:b] = int(driven) & 1
            for lane, bits in zip(lanes, (swdio, swclk, echo)):
                put(lane, bits)
        elif cfg.protocol in ("pwm", "square"):
            put(cfg.tx_pin, ms.square(n, rate, cfg.freq_hz, cfg.duty_pct / 100))
        elif cfg.protocol == "counter":
            counter = (np.arange(n, dtype=np.uint32) // 16) & 0xFFFF
            digital = counter.astype(np.uint16)
        elif cfg.protocol == "prbs":
            rng = np.random.default_rng(12345)
            put(cfg.tx_pin, rng.integers(0, 2, n).astype(np.uint8))
        elif cfg.protocol == "pattern":
            bits = np.zeros(n, dtype=np.uint8)
            spb = max(1, int(rate / max(1, cfg.baud)))
            for i, byte in enumerate(data):
                for b in range(8):
                    a = start + (i * 8 + b) * spb
                    if a >= n:
                        break
                    bits[a:a + spb] = (byte >> (7 - b)) & 1
            put(cfg.tx_pin, bits)
        elif cfg.protocol == "bitbang":
            from ..generator.bitbang import expand_symbols
            symbols = expand_symbols(cfg.extra, max(1, int(cfg.baud)))
            spb = max(1, int(rate / max(1, cfg.baud)))
            tx = np.ones(n, dtype=np.uint8)
            scl = np.ones(n, dtype=np.uint8)
            for i, symbol in enumerate(symbols):
                a = i * spb
                if a >= n:
                    break
                b = min(n, a + spb)
                tx[a:b] = int(symbol) & 1
                scl[a:b] = (int(symbol) >> 1) & 1
            put(cfg.tx_pin, tx)
            put(cfg.scl_pin, scl)
        else:
            raise HardwareError(f"Unknown generator protocol: {cfg.protocol}")

        time.sleep(min(0.3, n / rate))
        if progress:
            progress(n, n, "reading")
        return CaptureResult(sample_rate=rate, digital=digital,
                             trigger_sample=None)

    # ── diagnostics ──────────────────────────────────────────────────

    def read_health(self, may_read: bool = True) -> dict:
        # only what the mock really tracks; the rest reads "not available"
        return {"source": "live", "age_s": 0.0, "reply": True,
                "hw": {"capture_state": "idle",
                       "capture_seq": self._capture_count,
                       "gen_busy": self._gen_running},
                "host": {"link_errors": 0},
                "info": {"sample_clock_hz": self.SAMPLE_CLK,
                         "image_generation": 4, "readback_codec": "raw"}}

    def get_debug_info(self) -> DebugInfo:
        return DebugInfo(
            raw_metadata="mock device, protocol v2, sample_clk=200 MHz",
            raw_status={"connected": self._connected,
                        "captures_run": self._capture_count,
                        "gen_running": self._gen_running},
            last_command=self._last_command,
            command_log=self._command_log[-50:],
        )

    def self_test(self) -> dict:
        checks = [
            {"name": "connectivity", "passed": self._connected,
             "detail": "mock link ok" if self._connected else "not connected"},
            {"name": "memory", "passed": True, "detail": "synthetic buffers ok"},
            {"name": "generator", "passed": True, "detail": "loopback path ok"},
        ]
        return {"passed": all(c["passed"] for c in checks), "checks": checks,
                "message": "Mock self-test complete"}

    def _log(self, cmd: str) -> None:
        self._last_command = cmd
        self._command_log.append({"t": time.time(), "cmd": cmd})
        if len(self._command_log) > 500:
            self._command_log = self._command_log[-250:]
