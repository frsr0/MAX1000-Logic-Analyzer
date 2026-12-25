"""Session assertion endpoint for automated sweeps and CI."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from ..state import store
from ..validation import check_decoders, junit_xml
from .deps import get_session_or_404

router = APIRouter(tags=["validation"])


class ValidationRequest(BaseModel):
    # A rule put beside "spec" instead of inside it must not be dropped.
    model_config = ConfigDict(extra="forbid")

    spec: dict = {}
    decoder_instance: str | None = None
    junit: bool = False


@router.post("/api/sessions/{session_id}/validate")
def validate_session(session_id: str, req: ValidationRequest):
    """Check a session's decoded events against rules.

    ``spec`` keys, all optional (any other key is a 422):
    ``expected_events``: [{"type": "uart_byte", "fields": {"byte": 85}}], each
    must occur once; ``min_events``: int; ``max_errors``: int (0 when left
    out, so always checked); ``duration_bounds``: [{"type": "uart_byte",
    "min_s": 0, "max_s": 0.001}]. ``decoder_instance`` limits it to one
    decoder; ``junit`` adds ``junit_xml``.

    ``verdict`` is passed, failed or not_checked (no decoder, one not finished,
    or no events); ``passed`` is true only for "passed". ``rules`` has each
    rule's status, reason and the ``sample`` of the event concerned."""
    session = get_session_or_404(session_id)
    if req.decoder_instance:
        match = next((d for d in session.decoders
                      if d.id == req.decoder_instance), None)
        if match is None:
            raise HTTPException(
                404, f"Decoder instance not found: {req.decoder_instance}")
        decoders = [match]
    else:
        decoders = session.decoders
    try:
        result = check_decoders(
            decoders, lambda did: store.load_decoder_events(session_id, did),
            req.spec, chosen=bool(req.decoder_instance))
    except ValueError as e:
        raise HTTPException(422, str(e))
    if req.junit:
        result["junit_xml"] = junit_xml(result, session.name)
    return result
