"""Generator workflow: configure -> loopback capture -> auto-decode -> compare.

Works on mock (synthetic loopback) and real hardware (CMD_GEN_CAPTURE atomic
generator+capture path in the existing driver)."""
from __future__ import annotations

import logging
import threading
import time
from typing import NamedTuple, Optional

from ..capture.capture_manager import CaptureManager
from ..capture.sample_format import WaveformData
from ..capture.session import (CaptureSettings, DecoderInstance, Session,
                               default_digital_channels, new_id)
from ..decoders import registry as decoder_registry
from ..decoders.base import DecodeContext
from ..hardware.device_models import GeneratorConfig
from ..websocket.manager import manager
from . import swd
from .bitbang import expand_symbols
from .model import GeneratorSelfTestResult

log = logging.getLogger("msa.generator")

MAX_GENERATOR_PAYLOAD_BYTES = 256
UART_BITS_PER_BYTE = 10
UART_CAPTURE_GUARD_SAMPLES = 2_000
UART_CAPTURE_MARGIN = 1.20

def _swd_channels(cfg: GeneratorConfig) -> dict:
    swdio, swclk, _ = swd.capture_lanes(cfg.tx_pin, cfg.scl_pin)
    return {"swclk": f"d{swclk}", "swdio": f"d{swdio}"}


# decoder + channel mapping per generator protocol (mock pin layout)
_LOOPBACK_DECODE = {
    "uart": ("uart", lambda cfg: {"rx": f"d{cfg.tx_pin}"},
             lambda cfg: {"baud": cfg.baud}),
    "rs485": ("uart", lambda cfg: {"rx": f"d{cfg.tx_pin}"},
              lambda cfg: {"baud": cfg.baud}),
    "i2c": ("i2c", lambda cfg: {"scl": f"d{cfg.scl_pin}", "sda": f"d{cfg.tx_pin}"},
            lambda cfg: {}),
    "spi": ("spi", lambda cfg: {"sclk": "d4", "mosi": "d5", "miso": "d6", "cs": "d7"},
            lambda cfg: {}),
    "swd": ("swd", lambda cfg: _swd_channels(cfg),
            lambda cfg: {"glitch_filter": int(cfg.extra.get("glitch_filter", 0))}),
}


def generator_payload_bytes(cfg: GeneratorConfig) -> bytes:
    return bytes.fromhex(cfg.data_hex) if cfg.data_hex else b"\x55"


def validate_generator_payload(cfg: GeneratorConfig) -> bytes:
    data = generator_payload_bytes(cfg)
    if len(data) > MAX_GENERATOR_PAYLOAD_BYTES:
        raise ValueError(
            f"{cfg.protocol.upper()} generator payload is {len(data)} bytes; "
            f"current FPGA generator FIFO holds {MAX_GENERATOR_PAYLOAD_BYTES} bytes")
    if cfg.protocol == "rs485" and int(cfg.tx_pin) == int(cfg.scl_pin):
        raise ValueError("RS-485 generator A and B pins must be different")
    if cfg.protocol == "swd":
        swd.check_route(cfg.extra)
        swd.capture_lanes(cfg.tx_pin, cfg.scl_pin)  # raises on an unusable pair
        swd.check_clock(cfg.baud)
    if (cfg.protocol == "bitbang"
            and str(cfg.extra.get("encoding", "")).lower().strip() == "swd"):
        expand_symbols(cfg.extra, max(1, int(cfg.baud)))  # raises if it cannot be sent
    if cfg.protocol == "spi":
        # SPI packs 16 Bit_Engine symbols/byte vs UART's 10, so the shared
        # FIFO holds far fewer SPI bytes than the generic cap above allows.
        from driver import bit_bang as _bb  # imported via HOST_DIR shim
        limit = _bb.max_spi_bytes()
        if len(data) > limit:
            raise ValueError(
                f"SPI generator payload is {len(data)} bytes; the Bit_Engine "
                f"symbol FIFO holds at most {limit} SPI bytes")
    return data


def required_uart_capture_samples(cfg: GeneratorConfig, capture_rate: float) -> int:
    data = validate_generator_payload(cfg)
    baud = max(1, int(cfg.baud))
    payload_samples = len(data) * UART_BITS_PER_BYTE * float(capture_rate) / baud
    return int(payload_samples * UART_CAPTURE_MARGIN) + UART_CAPTURE_GUARD_SAMPLES


def normalized_loopback_samples(cfg: GeneratorConfig, capture_rate: float,
                                requested_samples: int) -> int:
    if cfg.protocol == "swd":
        return max(int(requested_samples), swd.required_capture_samples(
            cfg.extra, cfg.baud, capture_rate))
    if cfg.protocol not in ("uart", "rs485"):
        return requested_samples
    return max(int(requested_samples), required_uart_capture_samples(cfg, capture_rate))


def loopback_self_test(mgr: CaptureManager, cfg: GeneratorConfig,
                       capture_rate: float, capture_samples: int,
                       expected_hex: Optional[str] = None) -> GeneratorSelfTestResult:
    """Send a pattern through the generator while capturing, decode the
    capture, and compare against the sent/expected bytes."""
    mgr.check_generator_free()
    dev = mgr.require_device()
    validate_route = getattr(dev, "validate_generator_config", None)
    if callable(validate_route):
        validate_route(cfg)
    sent = validate_generator_payload(cfg)
    expected = bytes.fromhex(expected_hex) if expected_hex else sent
    capture_samples = normalized_loopback_samples(cfg, capture_rate, capture_samples)

    settings = CaptureSettings(sample_rate=capture_rate,
                               num_samples=capture_samples)
    # One retry covers an occasional generator/capture arming race; the
    # capture data itself is reliable since the firmware CDC fixes.
    outcome = _loopback_attempt(mgr, dev, cfg, settings, expected)
    if not outcome.passed:
        outcome = _loopback_attempt(mgr, dev, cfg, settings, expected)
    for warning in outcome.warnings:
        manager.publish_threadsafe("capture", "warning", {"message": warning})
    return outcome


def _loopback_attempt(mgr: CaptureManager, dev, cfg: GeneratorConfig,
                      settings: CaptureSettings,
                      expected: bytes) -> GeneratorSelfTestResult:
    sent = generator_payload_bytes(cfg)
    result = dev.capture_with_generator(settings, cfg)
    warnings = list(result.warnings)
    wf = WaveformData(sample_rate=result.sample_rate, digital=result.digital,
                      analog=result.analog)
    session = loopback_session(f"Generator self-test ({cfg.protocol})",
                               ["generator", "self-test"], dev.get_metadata(),
                               cfg, settings, wf, expected, warnings)
    mgr.last_session_id = session.id
    save_session(mgr, session, wf)

    if cfg.protocol not in _LOOPBACK_DECODE:
        return GeneratorSelfTestResult(
            passed=True, sent_hex=sent.hex(), decoded_hex="",
            session_id=session.id,
            detail=f"Pattern sent and captured; no decoder defined for "
                   f"'{cfg.protocol}' — inspect the waveform manually",
            warnings=warnings)

    judged = judge_loopback(mgr.device_kind, cfg, wf, expected)
    save_decoded(mgr, session, judged.decoder, judged.events)
    log.info("Generator self-test %s: %s", cfg.protocol, judged.detail)
    return GeneratorSelfTestResult(
        passed=judged.passed, sent_hex=expected.hex(),
        decoded_hex=judged.decoded.hex(), detail=judged.detail,
        session_id=session.id, mismatches=judged.mismatches[:64],
        warnings=warnings, swd=judged.swd)


def loopback_session(name: str, tags: list, device, cfg: GeneratorConfig,
                     settings: CaptureSettings, wf: WaveformData,
                     expected: bytes, warnings: list) -> Session:
    """The session a loopback capture is saved as. Nothing is stored yet."""
    session = Session(name=name, device=device, settings=settings,
                      sample_rate=wf.sample_rate, num_samples=wf.num_samples,
                      tags=tags,
                      generator={"config": cfg.model_dump(),
                                 "expected_hex": expected.hex(),
                                 "sent_hex": generator_payload_bytes(cfg).hex()})
    session.channels = default_digital_channels(16)
    for warning in warnings:
        session.diagnostics.append(
            {"level": "warning", "message": warning, "ts": time.time()})
    return session


def save_session(mgr: CaptureManager, session: Session, wf: WaveformData) -> None:
    mgr.store.save(session)
    mgr.store.save_waveform(session.id, wf)
    manager.publish_threadsafe("status", "session_created", session.summary())


def save_decoded(mgr: CaptureManager, session: Session, inst: DecoderInstance,
                 events: list) -> None:
    session.decoders.append(inst)
    mgr.store.save(session)
    mgr.store.save_decoder_events(session.id, inst.id, events)


class Judged(NamedTuple):
    passed: bool
    decoded: bytes
    mismatches: list
    detail: str
    swd: Optional[dict]
    decoder: DecoderInstance
    events: list
    decoder_warnings: list


def judge_loopback(device_kind: Optional[str], cfg: GeneratorConfig,
                   wf: WaveformData, expected: bytes,
                   rx_baud: Optional[float] = None) -> Judged:
    """Decode a loopback capture and compare it with ``expected``. ``rx_baud``
    is the UART receiver's baud; by default the generator's own."""
    dec_id, ch_fn, set_fn = _LOOPBACK_DECODE[cfg.protocol]
    decoder = decoder_registry.get(dec_id)
    decoder_settings = {**decoder.defaults(), **set_fn(cfg)}
    if rx_baud is not None:
        decoder_settings["baud"] = rx_baud
    if cfg.protocol == "swd":
        # The built-in generator is open-loop unless the caller explicitly
        # asks to validate a real target response. Keep that distinction in
        # the decoder event so an expected released-line read is not reported
        # as a protocol warning.
        decoder_settings["expected_no_target"] = not bool(
            cfg.extra.get("expect_target_response", False))
        # This route clocks a data phase after every ACK, so say so instead
        # of leaving the decoder to judge it.
        decoder_settings["wait_fault_data_phase"] = "always"
    if cfg.protocol == "spi" and device_kind != "mock":
        # Real hardware maps the configured MOSI/SCLK route and, when
        # requested, auxiliary CS/MISO channels onto the capture stream.
        channels = {"sclk": f"d{cfg.scl_pin}", "mosi": f"d{cfg.tx_pin}"}
        if cfg.extra.get("miso_pin") is not None:
            channels["miso"] = f"d{int(cfg.extra.get('miso_capture_channel', 15))}"
        if (cfg.extra.get("cs_pin") is not None
                and cfg.extra.get("cs_capture_channel") is not None):
            channels["cs"] = f"d{int(cfg.extra['cs_capture_channel'])}"
    else:
        channels = ch_fn(cfg)
    inst = DecoderInstance(id=new_id("dec"), decoder_id=dec_id,
                           name=f"{dec_id} (self-test)",
                           channels=channels, settings=decoder_settings)
    ctx = DecodeContext(wf, inst.channels)
    dec_result = decoder.decode(ctx, inst.settings)
    for ev in dec_result.events:
        ev["decoder_id"] = inst.id
    inst.status = "done"
    inst.event_count = len(dec_result.events)
    inst.warning_count = (
        len(dec_result.warnings)
        + sum(1 for event in dec_result.events
              if event.get("severity") == "warning"))

    if cfg.protocol in ("uart", "rs485"):
        nacked = []
        decoded = bytes(e["fields"]["byte"] for e in dec_result.events
                        if e["type"] == "uart_byte")
    elif cfg.protocol == "i2c":
        i2c_events = [
            e for e in dec_result.events
            if e["type"] in ("i2c_address", "i2c_byte")
        ]
        nacked = [
            e for e in i2c_events
            if not e["fields"].get("ack", False)
            and (e["type"] == "i2c_address" or e["fields"].get("rw") != "read")
        ]
        decoded = bytes(e["fields"]["byte"] for e in dec_result.events
                        if e["type"] == "i2c_byte")
        # mock loopback prepends the register byte; tolerate prefix match
        if cfg.i2c_register is not None and decoded[:1] == bytes([cfg.i2c_register]):
            decoded = decoded[1:]
    elif cfg.protocol == "spi":
        nacked = []
        # The atomic hardware capture window can end on a clock edge.  The
        # decoder deliberately reports that tail as a partial SPI word so the
        # waveform remains inspectable, but it is not a transmitted payload
        # byte and must not make a loopback self-test fail.
        decoded = bytes(e["fields"]["mosi"] & 0xFF for e in dec_result.events
                        if e["type"] == "spi_word"
                        and e["fields"]["mosi"] is not None
                        and int(e["fields"].get("bits", 8)) == 8)
    else:  # SWD is the only remaining protocol in _LOOPBACK_DECODE.
        nacked = []
        decoded = b""
        swdio_lane = swd.capture_lanes(cfg.tx_pin, cfg.scl_pin)[0]
        stuck_low = not ((wf.digital >> swdio_lane) & 1).any()
    if cfg.protocol in ("uart", "rs485"):
        passed, mismatches, detail = _compare_uart_loopback(expected, decoded)
    elif cfg.protocol == "swd":
        transfers = sum(1 for event in dec_result.events
                        if event["type"] == "swd_xfer")
        expect_target = bool(cfg.extra.get("expect_target_response", False))
        target_failures = [
            event for event in dec_result.events
            if event["type"] == "swd_xfer"
            and (event["fields"].get("ack") != 1
                 or event["fields"].get("parity_ok") is False)
        ]
        held = stuck_low or any(
            event["type"] == "swd_xfer" and event["fields"].get("ack") == 0
            for event in dec_result.events)
        passed = (transfers > 0 and not held
                  and (not expect_target or not target_failures))
        mismatches = []
        if held:
            detail = f"FAIL - {swd.STUCK_LOW}"
        elif not transfers:
            detail = "FAIL - no SWD transactions decoded"
        elif expect_target and target_failures:
            detail = (f"FAIL - {len(target_failures)} SWD transaction(s) "
                      "did not receive a valid target response")
        elif expect_target:
            detail = (f"PASS - captured and validated {transfers} SWD "
                      "transaction(s)")
        else:
            detail = (f"PASS - captured and decoded {transfers} SWD "
                      "transaction(s); target response not required")
    else:
        mismatches = [i for i, (a, b) in enumerate(zip(expected, decoded)) if a != b]
        if len(expected) != len(decoded):
            mismatches += list(range(min(len(expected), len(decoded)),
                                     max(len(expected), len(decoded))))
        passed = not mismatches
        detail = ("PASS - decoded output matches sent pattern" if passed else
                  f"FAIL - {len(mismatches)} byte mismatch(es); "
                  f"expected {expected.hex()} got {decoded.hex()}")
    if cfg.protocol == "i2c" and nacked:
        passed = False
        nack_labels = ", ".join(e.get("label", e["type"]) for e in nacked[:4])
        detail = ("FAIL - I2C slave did not ACK the transaction "
                  f"({len(nacked)} NACK event(s): {nack_labels}); "
                  f"expected {expected.hex()} got {decoded.hex()}")
    report = None
    if cfg.protocol == "swd":
        report = swd.build_report(swd.parse_requests(cfg.extra.get("requests", [])),
                                  dec_result.events, device_kind == "mock",
                                  stuck_low)
    return Judged(passed, decoded, mismatches, detail, report, inst,
                  dec_result.events, list(dec_result.warnings))


def _compare_uart_loopback(expected: bytes, decoded: bytes) -> tuple[bool, list[int], str]:
    if decoded == expected:
        return True, [], "PASS - decoded output matches sent pattern"

    offset = decoded.find(expected)
    if offset >= 0:
        prefix = offset
        suffix = len(decoded) - offset - len(expected)
        detail = "PASS - decoded UART stream contains sent pattern"
        # Exact equality returned above, so a contained pattern necessarily
        # has at least one leading or trailing byte.
        detail += f" (ignored {prefix} leading/{suffix} trailing decoded byte(s))"
        return True, [], detail

    mismatches = [i for i, (a, b) in enumerate(zip(expected, decoded)) if a != b]
    if len(expected) != len(decoded):
        mismatches += list(range(min(len(expected), len(decoded)),
                                 max(len(expected), len(decoded))))
    return (
        False,
        mismatches,
        f"FAIL - {len(mismatches)} byte mismatch(es); "
        f"expected {expected.hex()} got {decoded.hex()}",
    )
