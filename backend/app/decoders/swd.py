"""ARM SWD decoder (SWCLK/SWDIO) on the Decoder plugin framework. The bit
stream parser is host/driver/swd_parse.py, shared with the host's decoder."""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

from ..hardware import protocol as _host_path  # noqa: F401  (puts host/ on sys.path)
from .base import ChannelRole, DecodeContext, Decoder, DecoderResult, SettingField
from driver.swd_parse import DATA_PHASE_MODES, parse_swd  # through the shim

_ACK_LABEL = {1: "OK", 2: "WAIT", 4: "FAULT", 7: "no target"}


def _sample_bits(swclk: List[int], swdio: List[int]) -> Tuple[List[int], List[int]]:
    """Sample SWDIO in the last sample before every SWCLK rising edge.

    A target changes SWDIO on the rising edge, so the bit of this clock is
    the level from just before it; the host changes it on the falling edge,
    so its bits are settled there too.

    Returns (bits, positions); positions are the sample index of each SWCLK
    rising edge.
    """
    n = min(len(swclk), len(swdio))
    bits: List[int] = []
    pos: List[int] = []
    for i in range(1, n):
        if swclk[i - 1] == 0 and swclk[i] == 1:
            bits.append(1 if swdio[i - 1] else 0)
            pos.append(i)
    return bits, pos


def _glitch_filter(signal: List[int], threshold: int) -> List[int]:
    if not signal:
        return []
    out = list(signal)
    stable = signal[0]
    cnt = 0
    for i, v in enumerate(signal):
        if v == stable:
            cnt = 0
            out[i] = stable
        else:
            cnt += 1
            if cnt >= threshold:
                stable = v
                cnt = 0
            out[i] = stable
    return out


class SwdDecoder(Decoder):
    id = "swd"
    name = "SWD"
    description = "ARM Serial Wire Debug: line reset, JTAG-to-SWD, request/ack/data transfers"

    def channel_roles(self) -> List[ChannelRole]:
        return [ChannelRole("swclk", "SWCLK", required=True),
                ChannelRole("swdio", "SWDIO", required=True)]

    def settings_schema(self) -> List[SettingField]:
        return [
            SettingField("glitch_filter", "Glitch filter (samples)", "int",
                         0, min=0, max=64,
                         help="Debounce SWCLK/SWDIO before decoding; 0 disables"),
            SettingField(
                "expected_no_target", "Expected no target", "bool", False,
                help="Treat released-line ACK/data as an open-loop fixture result"),
            SettingField(
                "wait_fault_data_phase", "Data phase after WAIT/FAULT", "enum",
                "auto", options=list(DATA_PHASE_MODES),
                help="always: overrun detection on; never: off; "
                     "auto: judged for each transfer"),
        ]

    def decode(self, ctx: DecodeContext, settings: Dict[str, Any]) -> DecoderResult:
        result = DecoderResult(columns=["apndp", "rnw", "addr", "ack", "data"])
        swclk = ctx.bits("swclk").tolist()
        swdio = ctx.bits("swdio").tolist()
        threshold = int(settings.get("glitch_filter", 0) or 0)
        expected_no_target = bool(settings.get("expected_no_target", False))
        data_phase = settings.get("wait_fault_data_phase")
        if data_phase not in DATA_PHASE_MODES:
            data_phase = "auto"
        if threshold > 0:
            swclk = _glitch_filter(swclk, threshold)
            swdio = _glitch_filter(swdio, threshold)

        bits, pos = _sample_bits(swclk, swdio)
        n = len(bits)
        total = max(1, n)

        def tick(i: int) -> None:
            ctx.check_cancelled()
            if i % 512 == 0:
                ctx.report(i / total)

        for item in parse_swd(bits, data_phase, tick):
            if item.kind == "linereset":
                result.events.append(ctx.event(
                    "swd_linereset", pos[item.start], pos[min(item.end, n - 1)],
                    "Line reset"))
                continue
            if item.kind == "jtag2swd":
                result.events.append(ctx.event(
                    "swd_jtag2swd", pos[item.start], pos[item.end - 1],
                    "JTAG-to-SWD select"))
                continue
            apndp, rnw, addr, ack = item.apndp, item.rnw, item.addr, item.ack
            data, parity_ok = item.data, item.parity_ok
            ack_label = _ACK_LABEL.get(ack, f"0x{ack:x}")
            label = (f"{'AP' if apndp else 'DP'} {'RD' if rnw else 'WR'} "
                     f"@0x{addr:X} {ack_label}")
            no_target = (ack == 7 and data == 0xFFFFFFFF
                         and parity_ok is False)
            if data is not None:
                label += f" data=0x{data:08X}"
                if parity_ok is False:
                    label += (" (expected no target; parity not driven)"
                              if expected_no_target and no_target
                              else " (parity error)")
            if item.end < n:
                end = pos[item.end]
            elif item.skipped:
                end = pos[n - 1] + 1
            else:
                end = pos[item.start] + 1
            result.events.append(ctx.event(
                "swd_xfer", pos[item.start], end, label,
                fields={"apndp": apndp, "rnw": rnw, "addr": addr, "ack": ack,
                        "data": data, "parity_ok": parity_ok},
                severity=("normal" if ack == 1
                          or (expected_no_target and no_target)
                          else "warning")))
        ctx.report(1.0)
        return result
