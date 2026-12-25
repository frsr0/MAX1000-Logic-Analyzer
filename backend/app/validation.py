"""Machine-readable session assertions for CI and regression runs.

A check has three verdicts. "failed": a rule was broken. "not_checked": no
rule was broken, but there was nothing (or not everything) to check: no
decoder, one that has not finished, no events. Only "passed" sets ``passed``."""
from __future__ import annotations

import html
import math
from typing import Callable, Iterable, Optional

# What a spec may hold: rule list -> the keys its entries may have.
_LISTS = {"expected_events": ("type", "fields"),
          "duration_bounds": ("type", "min_s", "max_s")}
_COUNTS = ("min_events", "max_errors")


def check_spec(spec: dict) -> None:
    """ValueError naming the first thing in ``spec`` that would not be checked.
    A misspelt key used to be ignored, so the check passed without its rule."""
    def known(keys, allowed, where):
        unknown = sorted(str(k) for k in keys if k not in allowed)
        if unknown:
            raise ValueError(f"Unknown key {', '.join(unknown)} in {where}: "
                             f"known are {', '.join(allowed)}")

    if not isinstance(spec, dict):
        raise ValueError("The spec must be a JSON object")
    known(spec, (*_LISTS, *_COUNTS), "the spec")
    for key in _COUNTS:
        if key in spec and (type(spec[key]) is not int or spec[key] < 0):
            raise ValueError(f"{key} must be a whole number, 0 or more")
    for key, allowed in _LISTS.items():
        entries = spec.get(key, [])
        if not isinstance(entries, list):
            raise ValueError(f"{key} must be a list")
        for i, entry in enumerate(entries):
            where = f"{key}[{i}]"
            if not isinstance(entry, dict):
                raise ValueError(f"{where} must be an object")
            known(entry, allowed, where)
            if not isinstance(entry.get("type"), str) or not entry["type"]:
                raise ValueError(f"{where} needs a \"type\" (an event type)")
            if not isinstance(entry.get("fields", {}), dict):
                raise ValueError(f"{where}.fields must be an object")
            if key != "duration_bounds":
                continue
            bounds = [entry[k] for k in ("min_s", "max_s") if entry.get(k) is not None]
            if not bounds:
                raise ValueError(f"{where} needs min_s or max_s")
            if not all(type(b) in (int, float) and math.isfinite(b) for b in bounds):
                raise ValueError(f"{where}: min_s and max_s must be numbers")


def _time(seconds: float) -> str:
    """A duration in the unit it reads best in."""
    size = abs(seconds)
    for scale, unit in ((1, "s"), (1e3, "ms"), (1e6, "\u00b5s"), (1e9, "ns")):
        if size * scale >= 1:
            break
    return f"{seconds * scale:.6g} {unit}" if size else "0 s"


def _rule(rule: str, index: int, label: str, status: str, reason: str,
          event: Optional[dict] = None) -> dict:
    """One rule's outcome; ``event`` is the one to jump to."""
    event = event or {}
    return {"rule": rule, "index": index, "label": label, "status": status,
            "reason": reason, "sample": event.get("start_sample"),
            "event_id": event.get("id"), "decoder_id": event.get("decoder_id")}


def validate_events(events: Iterable[dict], spec: dict,
                    problems: Iterable[str] = ()) -> dict:
    """Check ``events`` against ``spec``. ``problems`` are reasons the events
    are incomplete; with any, the answer cannot be "passed"."""
    check_spec(spec)
    events = sorted(events, key=lambda e: e.get("start_sample", 0))
    problems = list(problems)
    if not events and not problems:
        problems.append("No decoded events: there was nothing to check")
    failures: list[str] = []
    rules: list[dict] = []
    for i, wanted in enumerate(spec.get("expected_events", [])):
        match = next((e for e in events if e.get("type") == wanted["type"]
                      and all(e.get("fields", {}).get(k) == v
                              for k, v in wanted.get("fields", {}).items())), None)
        label = f"Expect a {wanted['type']} event" + "".join(
            f", {k} = {v!r}" for k, v in wanted.get("fields", {}).items())
        if match is None:
            failures.append(f"missing event {wanted}")
            rules.append(_rule("expected_events", i, label, "failed",
                               "No decoded event matches"))
        else:
            rules.append(_rule("expected_events", i, label, "passed",
                               "Found", match))
    if "min_events" in spec:
        least = spec["min_events"]
        ok = len(events) >= least
        if not ok:
            failures.append(f"expected at least {least} events, got {len(events)}")
        rules.append(_rule("min_events", 0, f"At least {least} events",
                           "passed" if ok else "failed", f"{len(events)} decoded"))
    errors = [e for e in events if e.get("severity") == "error"]
    most = spec.get("max_errors", 0)
    if len(errors) > most:
        failures.append(f"expected at most {most} errors, got {len(errors)}")
    rules.append(_rule(
        "max_errors", 0, f"At most {most} error events",
        "failed" if len(errors) > most else "passed" if events else "not_checked",
        f"{len(errors)} error events",
        errors[most] if len(errors) > most else None))
    for i, bound in enumerate(spec.get("duration_bounds", [])):
        low, high = bound.get("min_s"), bound.get("max_s")
        matching = [e for e in events if e.get("type") == bound["type"]]
        broken, first = [], None
        for event in matching:
            duration = float(event.get("end_time", 0)) - float(event.get("start_time", 0))
            if low is not None and duration < float(low):
                broken.append(f"{bound['type']} duration below minimum: {_time(duration)}")
            if high is not None and duration > float(high):
                broken.append(f"{bound['type']} duration above maximum: {_time(duration)}")
            if broken and first is None:
                first = event
        failures.extend(broken)
        limits = " and ".join(f"{word} {_time(value)}" for word, value in
                              (("at least", low), ("at most", high)) if value is not None)
        label = f"Every {bound['type']} lasts {limits}"
        if not matching:
            reason = f"No {bound['type']} events: the duration was not checked"
            problems.append(reason)
            rules.append(_rule("duration_bounds", i, label, "not_checked", reason))
        else:
            rules.append(_rule(
                "duration_bounds", i, label, "failed" if broken else "passed",
                f"{len(broken)} outside the limits (first: {broken[0]})" if broken
                else f"{len(matching)} events within", first))
    verdict = "failed" if failures else "not_checked" if problems else "passed"
    own_rules = (spec.get("expected_events") or spec.get("duration_bounds")
                 or any(key in spec for key in _COUNTS))
    return {"passed": verdict == "passed", "verdict": verdict,
            "event_count": len(events), "error_count": len(errors),
            # what stops a pass, so that printing this list always says why
            "failures": failures + problems, "problems": problems,
            "warnings": [] if own_rules else
            ["No rules given: only checked that there are no error events"],
            "rules": rules}


_UNFINISHED = {"idle": "has not run", "running": "is still running",
               "error": "failed", "cancelled": "was cancelled"}


def check_decoders(decoders: list, load: Callable[[str], list], spec: dict,
                   chosen: bool = False) -> dict:
    """Check the events of ``decoders`` (DecoderInstance), read with ``load``.
    ``chosen`` marks a decoder asked for by id: it counts even when disabled."""
    events: list = []
    problems = [] if decoders else ["No decoder on this session: nothing was checked"]
    for decoder in decoders:
        if decoder.status == "done":
            events.extend(load(decoder.id))
        elif decoder.enabled or chosen:
            why = f": {decoder.error}" if decoder.error else ""
            problems.append(f"Decoder {decoder.name or decoder.decoder_id} "
                            f"{_UNFINISHED[decoder.status]}{why}")
    result = validate_events(events, spec, problems)
    result["decoders"] = [{"id": d.id, "name": d.name or d.decoder_id,
                           "status": d.status} for d in decoders]
    return result


def junit_xml(result: dict, name: str = "session-validation") -> str:
    """One test case per rule; "not checked" is an error, not a pass."""
    cases = []
    for rule in result["rules"]:
        cases.append((rule["label"], rule["status"], rule["reason"]))
    told = {rule["reason"] for rule in result["rules"]}
    for problem in result["problems"]:
        if problem not in told:
            cases.append(("data to check", "not_checked", problem))
    tags = {"failed": "failure", "not_checked": "error"}
    body = "".join(
        f'<testcase name="{html.escape(label)}">'
        + (f'<{tags[status]} message="{html.escape(reason)}"></{tags[status]}>'
           if status in tags else "")
        + "</testcase>"
        for label, status, reason in cases)
    count = lambda wanted: sum(status == wanted for _, status, _ in cases)
    return (f'<testsuite name="{html.escape(name)}" tests="{len(cases)}" '
            f'failures="{count("failed")}" errors="{count("not_checked")}">'
            f'{body}</testsuite>\n')
