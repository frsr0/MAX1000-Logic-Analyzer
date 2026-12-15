"""Full JSON session export/import — round-trippable."""
from __future__ import annotations

import base64
import json
from typing import Optional, Tuple

import numpy as np

from ..capture.sample_format import WaveformData
from ..capture.session import Session, loading_saved_sessions
from ..config import MAX_SAMPLES

# Imported arrays: plain numeric types, one dimension, at most MAX_SAMPLES
# values. dtype and shape come from the file, so check them before numpy
# allocates anything (an object dtype or a huge shape would be a DoS).
_IMPORT_DTYPES = {"bool", "uint8", "uint16", "uint32", "int8", "int16",
                  "int32", "float32", "float64"}

FORMAT_VERSION = 1


def _b64(arr: np.ndarray) -> dict:
    return {"dtype": str(arr.dtype), "shape": list(arr.shape),
            "data": base64.b64encode(np.ascontiguousarray(arr).tobytes()).decode()}


def _unb64(obj: dict) -> np.ndarray:
    dtype = str(obj.get("dtype", ""))
    if dtype not in _IMPORT_DTYPES:
        raise ValueError(f"Unsupported array dtype in import: {dtype!r}")
    shape = obj.get("shape")
    if (not isinstance(shape, list) or len(shape) != 1
            or not isinstance(shape[0], int) or not 0 <= shape[0] <= MAX_SAMPLES):
        raise ValueError(f"Imported arrays must be 1-D with at most "
                         f"{MAX_SAMPLES:,} values (shape {shape!r})")
    raw = base64.b64decode(obj["data"])
    if len(raw) != shape[0] * np.dtype(dtype).itemsize:
        raise ValueError("Imported array data does not match its shape")
    return np.frombuffer(raw, dtype=dtype).copy()


def session_to_json(session: Session, wf: Optional[WaveformData],
                    decoder_events: Optional[dict] = None,
                    include_raw: bool = True) -> str:
    doc = {
        "format": "msa-session",
        "format_version": FORMAT_VERSION,
        "session": json.loads(session.model_dump_json()),
        "decoder_events": decoder_events or {},
    }
    if wf is not None and include_raw:
        wave = {"sample_rate": wf.sample_rate}
        if wf.digital is not None:
            wave["digital"] = _b64(wf.digital)
        wave["analog"] = {k: _b64(v) for k, v in wf.analog.items()}
        wave["derived"] = {k: _b64(v) for k, v in wf.derived_digital.items()}
        doc["waveform"] = wave
    return json.dumps(doc)


def session_from_json(text: str) -> Tuple[Session, Optional[WaveformData], dict]:
    doc = json.loads(text)
    if doc.get("format") != "msa-session":
        raise ValueError("Not an MSA session JSON export")
    with loading_saved_sessions():
        session = Session.model_validate(doc["session"])
    wf = None
    if "waveform" in doc:
        wave = doc["waveform"]
        wf = WaveformData(sample_rate=float(wave["sample_rate"]))
        if "digital" in wave:
            wf.digital = _unb64(wave["digital"])
        for k, v in wave.get("analog", {}).items():
            wf.analog[k] = _unb64(v)
        for k, v in wave.get("derived", {}).items():
            wf.derived_digital[k] = _unb64(v)
    return session, wf, doc.get("decoder_events", {})
