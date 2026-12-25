"""Notes, marker editing, unusual widths, sequence steps and session checks."""
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import cli
from app.capture.sample_format import WaveformData
from app.capture.session import (DecoderInstance, Session, TriggerConfig,
                                 default_digital_channels)
from app.exports.pdf_export import pdf_report
from app.exports.report_export import html_report
from app.main import app
from app.measurements.timing import find_unusual_widths
from app.state import store
from app.triggers.software_trigger import find_software_trigger
from app.validation import check_spec, junit_xml, validate_events

HDR = {"Authorization": "Bearer test-token", "X-Client-Id": "completions"}


@pytest.fixture(scope="module")
def client():
    # no lifespan: it can run only once per process, and no route here needs it
    return TestClient(app, base_url="http://localhost:8000", headers=HDR)


@pytest.fixture
def session():
    made = Session(name="completions", sample_rate=1000, num_samples=100,
                   channels=default_digital_channels(2))
    store.save(made)
    yield made
    store.delete(made.id)


def reloaded(session_id):
    """The session as a restart would read it from disk."""
    text = (store.root / session_id / "session.json").read_text(encoding="utf-8")
    return Session.model_validate_json(text)


# ── notes ────────────────────────────────────────────────────────────

def test_notes_are_saved_searched_cleared_and_not_overwritten_by_a_stale_editor(client, session):
    url = f"/api/sessions/{session.id}"
    notes = "first line\nbrown-out at the second burst"
    assert client.patch(url, json={"notes": notes, "notes_base": ""}).status_code == 200
    assert reloaded(session.id).notes == notes
    found = client.get("/api/sessions", params={"search": "BROWN-OUT"}).json()
    assert [s["id"] for s in found["sessions"]] == [session.id]

    # somebody else's editor still holds the empty notes
    stale = client.patch(url, json={"notes": "mine", "notes_base": "", "name": "new"})
    assert stale.status_code == 409
    assert (session.notes, session.name) == (notes, "completions")
    # saving the same text again is no conflict, and other patches leave notes alone
    assert client.patch(url, json={"notes": notes, "notes_base": ""}).status_code == 200
    assert client.patch(url, json={"tags": ["x"]}).status_code == 200
    assert session.notes == notes
    assert client.patch(url, json={"notes": "", "notes_base": notes}).status_code == 200
    assert reloaded(session.id).notes == ""


def test_exports_keep_the_line_breaks_of_notes(session):
    session.notes = "one\ntwo"
    assert "white-space:pre-wrap\">one\ntwo</p>" in html_report(session, None, {})
    pdf = pdf_report(session, None, {})
    assert b"(one) Tj" in pdf and b"(two) Tj" in pdf


# ── markers ──────────────────────────────────────────────────────────

def add_marker(client, session, **body):
    return client.post(f"/api/sessions/{session.id}/markers", json={"sample": 5, **body})


def test_marker_fields_are_changed_and_cleared(client, session):
    made = add_marker(client, session, label="a", note="n", color="#ff0000").json()
    url = f"/api/sessions/{session.id}/markers/{made['id']}"
    changed = client.patch(url, json={"kind": "glitch", "sample": 99}).json()
    assert (changed["kind"], changed["sample"], changed["label"], changed["color"]) == (
        "glitch", 99, "a", "#ff0000")
    cleared = client.patch(url, json={"label": None, "note": "", "color": None}).json()
    assert (cleared["label"], cleared["note"], cleared["color"]) == ("", "", None)
    assert client.patch(url, json={"color": "#abc"}).json()["color"] == "#abc"
    assert client.patch(url, json={"color": ""}).json()["color"] is None


@pytest.mark.parametrize("patch", [
    {"color": "red"}, {"color": "#12"}, {"sample": -1}, {"sample": 100}, {"sample": None},
    {"sample": 1.5}, {"kind": "bogus"}, {"kind": None},
])
def test_a_refused_marker_patch_stores_nothing_and_the_session_still_loads(client, session, patch):
    made = add_marker(client, session, label="keep").json()
    response = client.patch(f"/api/sessions/{session.id}/markers/{made['id']}",
                            json={"label": "changed", **patch})
    assert response.status_code == 422, response.text
    assert reloaded(session.id).markers[0].model_dump() == made


def test_adding_a_marker_is_validated_the_same_way(client, session):
    for body in ({"sample": 100}, {"kind": "bogus"}, {"color": "blue"}):
        assert add_marker(client, session, **body).status_code == 422
    assert reloaded(session.id).markers == []
    # a tracking session has no samples, so only a negative position is wrong
    session.num_samples = 0
    assert add_marker(client, session, sample=10_000).status_code == 200


def test_there_is_one_marker_per_cursor(client, session):
    a = add_marker(client, session, kind="cursor_a").json()
    other = add_marker(client, session).json()
    base = f"/api/sessions/{session.id}/markers"
    assert client.patch(f"{base}/{other['id']}", json={"kind": "cursor_a"}).status_code == 409
    assert client.patch(f"{base}/{other['id']}", json={"kind": "cursor_b"}).status_code == 200
    assert client.patch(f"{base}/{a['id']}", json={"kind": "cursor_a"}).status_code == 200


# ── unusual widths ───────────────────────────────────────────────────

def runs(pairs):
    return np.concatenate([np.full(int(n), v, np.uint8) for v, n in pairs])


def uart(data, samples_per_bit, gap=lambda: 0):
    out, t = [(1, 200)], 0.0
    for byte in data:
        for bit in [0] + [(byte >> i) & 1 for i in range(8)] + [1]:
            start, t = int(round(t)), t + samples_per_bit
            out.append((bit, int(round(t)) - start))
        out.append((1, gap()))
    return runs(out + [(1, 200)])


def spi(data, half, gap):
    clock, mosi = [(0, 100)], [(0, 100)]
    for byte in data:
        for i in range(8):
            mosi.append(((byte >> (7 - i)) & 1, 2 * half))
            clock += [(0, half), (1, half)]
        g = gap()
        clock.append((0, g))
        mosi.append((0, g))
    return runs(clock), runs(mosi)


def pwm(n, high, low, jitter=0, seed=2):
    rng = np.random.default_rng(seed)
    return runs([pair for _ in range(n) for pair in
                 ((1, high + rng.integers(-jitter, jitter + 1)),
                  (0, low + rng.integers(-jitter, jitter + 1)))])


def ordinary_signals():
    rng = np.random.default_rng(1)
    data = bytes(rng.integers(0, 256, 300).tolist())
    clock, mosi = spi(data, 10, lambda: int(rng.integers(40, 60)))
    return {
        "uart back to back": uart(data, 1e6 / 115200),
        "uart with idle gaps": uart(data[:100], 104.2, lambda: int(rng.integers(0, 4000))),
        "spi clock": clock, "spi data": mosi,
        "pwm": pwm(500, 300, 700), "jittery pwm": pwm(500, 300, 700, jitter=12),
        "duty sweep": runs([pair for d in range(100, 900, 2)
                            for pair in ((1, d), (0, 1000 - d))]),
        "square with sampling jitter": pwm(1000, 50, 50, jitter=1),
    }


@pytest.mark.parametrize("name", list(ordinary_signals()))
def test_ordinary_signals_are_not_flagged_en_masse(name):
    bits = ordinary_signals()[name]
    found = find_unusual_widths(bits)
    assert found["count"] <= 2, (name, found["suspects"][:5])


@pytest.mark.parametrize("name,width", [("pwm", 4), ("uart back to back", 2),
                                        ("spi clock", 2), ("square with sampling jitter", 5)])
def test_a_planted_glitch_is_found(name, width):
    bits = ordinary_signals()[name].copy()
    edges = np.flatnonzero(np.diff(bits.astype(np.int8))) + 1
    k = next(i for i in range(len(edges) // 2, len(edges) - 1)
             if edges[i + 1] - edges[i] >= 8)
    at = int(edges[k] + (edges[k + 1] - edges[k] - width) // 2)
    bits[at:at + width] ^= 1
    found = find_unusual_widths(bits)
    assert at in [s["start_sample"] for s in found["suspects"]]
    assert found["count"] <= 5


def test_cut_off_ends_rare_stalls_and_short_lines():
    # the long first and last levels are cut off by the capture: not pulses
    bits = runs([(0, 900)] + [(1, 10), (0, 10)] * 20 + [(1, 900)])
    assert find_unusual_widths(bits)["suspects"] == []
    stall = runs([(1, 30), (0, 70)] * 20 + [(1, 30), (0, 900)] + [(1, 30), (0, 70)] * 20)
    found = find_unusual_widths(stall)
    assert found["count"] == 1
    assert found["suspects"][0]["expected_samples"] == 70
    assert found["suspects"][0]["duration_samples"] == 900
    assert find_unusual_widths(runs([(0, 5), (1, 5), (0, 5)])) is None
    assert find_unusual_widths(np.zeros(1000, np.uint8)) is None
    # too few pulses of either level, or no width that repeats: nothing to compare
    assert find_unusual_widths(runs([(0, 5), (1, 5), (0, 50), (1, 5), (0, 5)]))["count"] == 0
    scattered = runs([(i % 2, 10 * 2 ** (i // 2)) for i in range(16)])
    assert find_unusual_widths(scattered)["count"] == 0


def test_the_endpoint_counts_everything_and_lists_up_to_the_limit(client):
    bits = runs([(1, 30), (0, 30)] * 200 + [(1, 3), (0, 30)] * 3).astype(np.uint16)
    made = Session(sample_rate=1000, num_samples=len(bits), channels=default_digital_channels(2))
    store.save(made)
    store.save_waveform(made.id, WaveformData(sample_rate=1000, digital=bits))
    try:
        url = f"/api/sessions/{made.id}/timing-suspects"
        found = client.get(url, params={"channel": "d0", "limit": 1}).json()
        assert found["count"] == 3 and len(found["suspects"]) == 1
        assert found["suspects"][0]["duration_s"] == 0.003
        idle = client.get(url, params={"channel": "d1"}).json()
        assert (idle["count"], idle["median_samples"], idle["suspects"]) == (0, None, [])
    finally:
        store.delete(made.id)


# ── sequence trigger ─────────────────────────────────────────────────

def event(sample, value, kind="uart_byte"):
    return {"type": kind, "start_sample": sample, "start_time": sample / 1000,
            "fields": {"byte": value}}


def sequence(*steps, window=None):
    return TriggerConfig(type="sequence", sequence_steps=list(steps), window_s=window)


def test_each_sequence_step_needs_its_own_event():
    step = {"type": "uart_byte", "value": 0x55}
    wf = WaveformData(sample_rate=1000, digital=np.zeros(4, np.uint16))
    once = [event(10, 0x55), event(20, 1)]
    assert find_software_trigger(wf, sequence(step, step), once) is None
    assert find_software_trigger(wf, sequence(step, step), once + [event(30, 0x55)]) == 10


def test_sequence_ignores_unknown_step_keys_and_survives_unreadable_values():
    wf = WaveformData(sample_rate=1000, digital=np.zeros(4, np.uint16))
    events = [event(10, 0x55)]
    kept = {"type": "uart_byte", "value": 0x55, "note": "from a newer version"}
    assert find_software_trigger(wf, sequence(kept), events) == 10
    assert find_software_trigger(wf, sequence({"type": "uart_byte", "value": "0x55"}), events) is None


# ── checks ───────────────────────────────────────────────────────────

@pytest.fixture
def decoded(session):
    session.decoders = [DecoderInstance(id="u", decoder_id="uart", name="Console", status="done")]
    store.save(session)
    store.save_decoder_events(session.id, "u", [
        {"id": "e2", "type": "uart_byte", "severity": "error", "start_sample": 20,
         "start_time": 0.02, "end_time": 0.05, "fields": {"byte": 2}, "decoder_id": "u"},
        {"id": "e1", "type": "uart_byte", "severity": "normal", "start_sample": 10,
         "start_time": 0.01, "end_time": 0.011, "fields": {"byte": 1}, "decoder_id": "u"},
    ])
    return session


def check(client, session, spec=None, **body):
    return client.post(f"/api/sessions/{session.id}/validate",
                       json={"spec": spec or {}, **body})


def test_every_rule_reports_its_outcome_and_the_event_to_look_at(client, decoded):
    result = check(client, decoded, {
        "expected_events": [{"type": "uart_byte", "fields": {"byte": 2}},
                            {"type": "uart_byte", "fields": {"byte": 9}}],
        "min_events": 2, "max_errors": 0,
        "duration_bounds": [{"type": "uart_byte", "max_s": 0.01}],
    }, junit=True).json()
    assert result["verdict"] == "failed" and not result["passed"]
    assert [(r["rule"], r["status"], r["sample"]) for r in result["rules"]] == [
        ("expected_events", "passed", 20), ("expected_events", "failed", None),
        ("min_events", "passed", None), ("max_errors", "failed", 20),
        ("duration_bounds", "failed", 20)]
    assert 'tests="5" failures="3" errors="0"' in result["junit_xml"]
    assert result["decoders"] == [{"id": "u", "name": "Console", "status": "done"}]


def test_no_rules_passes_only_with_a_warning(client, decoded):
    store.save_decoder_events(decoded.id, "u", [{"type": "uart_byte", "start_sample": 1}])
    result = check(client, decoded).json()
    assert result["verdict"] == "passed" and result["passed"]
    assert "No rules given" in result["warnings"][0]
    assert check(client, decoded, {"max_errors": 0}).json()["warnings"] == []


def test_a_check_with_no_decoder_is_not_a_pass(client, session):
    result = check(client, session, junit=True).json()
    assert (result["passed"], result["verdict"]) == (False, "not_checked")
    assert result["failures"] == ["No decoder on this session: nothing was checked"]
    assert 'errors="2"' in result["junit_xml"]     # the data, and the error rule


@pytest.mark.parametrize("status,error,said", [
    ("running", None, "Decoder Console is still running"),
    ("error", "bad baud", "Decoder Console failed: bad baud"),
    ("cancelled", None, "Decoder Console was cancelled"),
    ("idle", None, "Decoder Console has not run"),
])
def test_an_unfinished_decoder_is_not_a_pass(client, decoded, status, error, said):
    decoded.decoders[0].status = status
    decoded.decoders[0].error = error
    result = check(client, decoded, {"max_errors": 5}).json()
    assert result["verdict"] == "not_checked" and not result["passed"]
    assert result["problems"] == [said]
    assert check(client, decoded, {}, decoder_instance="u").json()["passed"] is False


def test_zero_events_and_an_unused_duration_rule_are_not_a_pass(client, decoded):
    bound = {"duration_bounds": [{"type": "spi_word", "min_s": 0}]}
    result = check(client, decoded, {**bound, "max_errors": 1}, junit=True).json()
    # the rule that could not be checked is one case, not two
    assert 'tests="2" failures="0" errors="1"' in result["junit_xml"]
    assert result["verdict"] == "not_checked"
    assert result["rules"][-1]["status"] == "not_checked"
    store.save_decoder_events(decoded.id, "u", [])
    empty = check(client, decoded).json()
    assert empty["verdict"] == "not_checked"
    assert empty["problems"] == ["No decoded events: there was nothing to check"]


def test_a_disabled_decoder_that_never_ran_does_not_block(client, decoded):
    decoded.decoders.append(DecoderInstance(id="off", decoder_id="spi", enabled=False))
    assert check(client, decoded, {"max_errors": 1}).json()["passed"] is True
    assert check(client, decoded, {}, decoder_instance="off").json()["verdict"] == "not_checked"


@pytest.mark.parametrize("spec,said", [
    ({"expected_event": []}, "Unknown key expected_event"),
    ({"expected_events": [{"type": "a", "feilds": {}}]}, "Unknown key feilds"),
    ({"expected_events": [{}]}, "needs a \"type\""),
    ({"expected_events": [{"type": "a", "fields": 1}]}, "fields must be an object"),
    ({"expected_events": {}}, "must be a list"),
    ({"expected_events": [1]}, "must be an object"),
    ({"max_errors": "0"}, "whole number"),
    ({"min_events": -1}, "whole number"),
    ({"duration_bounds": [{"type": "a"}]}, "needs min_s or max_s"),
    ({"duration_bounds": [{"type": "a", "min_s": "1"}]}, "must be numbers"),
])
def test_a_spec_that_would_not_be_checked_is_refused(client, session, spec, said):
    response = check(client, session, spec)
    assert response.status_code == 422
    assert said in response.json()["detail"]


def test_spec_must_be_an_object_and_sit_inside_spec(client, session):
    with pytest.raises(ValueError, match="JSON object"):
        check_spec([])
    response = client.post(f"/api/sessions/{session.id}/validate", json={"max_errors": 0})
    assert response.status_code == 422


def test_junit_escapes_and_names_each_rule():
    result = validate_events([{"type": "<x>"}], {"expected_events": [{"type": "<y>"}]})
    xml = junit_xml(result, "a&b")
    assert 'name="a&amp;b"' in xml and "Expect a &lt;y&gt; event" in xml and "<failure" in xml


def test_cli_refuses_a_bad_spec(tmp_path, capsys, decoded):
    spec = tmp_path / "spec.json"
    spec.write_text('{"min_event": 1}', encoding="utf-8")
    assert cli.main(["assert", decoded.id, "--spec", str(spec)]) == 2
    assert "Unknown key min_event" in capsys.readouterr().err
    spec.write_text(json.dumps({"max_errors": 1}), encoding="utf-8")
    junit = tmp_path / "out.xml"
    assert cli.main(["assert", decoded.id, "--spec", str(spec), "--junit", str(junit)]) == 0
    assert "testsuite" in junit.read_text(encoding="utf-8")
