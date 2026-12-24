"""Waveform replay: play a captured digital range back out of a pin."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..generator.replay import Lane, Replay, ReplayError, plan_replay
from ..hardware.base import HardwareError
from ..hardware.device_models import GeneratorConfig
from ..state import capture_manager
from .deps import (client_id_header, get_session_or_404, get_waveform_or_404,
                   require_control, require_free_generator)

router = APIRouter(tags=["generator"])

# The clock of the current image, used to preview when no device is connected.
_ASSUMED_SYS_CLK = 100_000_000.0
_ASSUMED_DIVIDER_MAX = 0xFFFFFF


class ReplayRequest(BaseModel):
    session_id: str
    channel: str
    channel2: Optional[str] = None
    start: Optional[int] = None        # first sample; the capture's start if left out
    end: Optional[int] = None          # one past the last sample; the whole capture
    loop: bool = False


class ReplayPlayRequest(ReplayRequest):
    # external pins only: 23-25 are wired to the on-board sensor
    pin: int = Field(ge=0, le=22)
    pin2: Optional[int] = Field(default=None, ge=0, le=22)


def _lane(session, wf, ref: str) -> Lane:
    info = next((c for c in session.channels if c.id == ref), None)
    if (info is not None and info.type == "analog") or ref in wf.analog:
        raise ReplayError(f"Channel {ref} is analog: replay takes digital channels")
    if ref in wf.derived_digital:
        return Lane(ref, wf.derived_digital[ref])
    if (ref[:1] == "d" and ref[1:].isdecimal() and int(ref[1:]) < 16
            and wf.digital is not None
            and (info is not None or not session.channels)):
        return Lane(ref, wf.digital, int(ref[1:]))
    raise ReplayError(f"The session has no digital channel {ref}")


def _device():
    try:
        return capture_manager.require_device()
    except HardwareError:
        return None


def _plan(req: ReplayRequest, dev) -> tuple[Replay, dict]:
    session = get_session_or_404(req.session_id)
    wf = get_waveform_or_404(req.session_id)
    if req.channel2 == req.channel:
        raise ReplayError("The second channel is the same as the first")
    refs = [req.channel] + ([req.channel2] if req.channel2 else [])
    lanes = [_lane(session, wf, ref) for ref in refs]
    start = 0 if req.start is None else req.start
    end = wf.num_samples if req.end is None else req.end
    if dev is None:
        sys_clk = float(session.device.sys_clk_hz) or _ASSUMED_SYS_CLK
        divider_max = _ASSUMED_DIVIDER_MAX
    else:
        sys_clk, divider_max = dev.generator_clock()
    replay = plan_replay(lanes, wf.sample_rate, start, end, sys_clk, divider_max,
                         req.loop)
    context = {"session_id": req.session_id, "channels": refs, "start": start,
               "end": end, "clock_assumed": dev is None,
               "simulated": bool(dev is not None and dev.get_metadata().mock)}
    return replay, context


def preview_replay(req: ReplayRequest) -> dict:
    """The fidelity report and the two waveforms. Touches no hardware."""
    replay, context = _plan(req, _device())
    return {**context, **replay.report, "lanes": replay.lanes}


def play_replay(req: ReplayPlayRequest) -> dict:
    """Plan again from the capture and send it. The caller holds control."""
    dev = capture_manager.require_device()
    replay, context = _plan(req, dev)
    if (req.pin2 is None) != (req.channel2 is None):
        raise ReplayError("A second channel and a second output pin go together")
    if req.pin2 == req.pin:
        raise ReplayError("The two output pins must be different")
    rate = replay.report["symbol_rate_hz"]
    cfg = GeneratorConfig(
        protocol="bitbang", tx_pin=req.pin,
        scl_pin=req.pin if req.pin2 is None else req.pin2,
        baud=max(1, round(rate)), continuous=req.loop,
        extra={"symbols": replay.symbols, "divider": replay.divider})
    dev.validate_generator_config(cfg)
    # A loop still armed would be started again by the next capture.
    dev.generator_stop()
    dev.generator_configure(cfg)
    dev.generator_start(live=req.loop)
    pins = [req.pin] + ([] if req.pin2 is None else [req.pin2])
    return {"playing": True, "pins": pins, **context, **replay.report,
            "lanes": replay.lanes}


@router.post("/api/generator/replay/preview")
def replay_preview(req: ReplayRequest):
    try:
        return preview_replay(req)
    except ReplayError as e:
        raise HTTPException(400, str(e))


@router.post("/api/generator/replay/play")
def replay_play(req: ReplayPlayRequest,
                client_id: str = Depends(client_id_header)):
    require_control(client_id)
    require_free_generator()
    try:
        return play_replay(req)
    except ReplayError as e:
        raise HTTPException(400, str(e))
    except HardwareError as e:
        raise HTTPException(502, str(e))
