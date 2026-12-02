"""The JSON Schemas in shared/ are the contract; the pydantic models must agree with them.

Every case below is checked against both. A case marked valid must pass both;
a case marked invalid must fail both.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import BaseModel, TypeAdapter, ValidationError

from brain.api import protocol
from brain.skills.schema import Recording, Site, Skill, dump

ROOT = Path(__file__).resolve().parents[2]
SKILL_SCHEMA = json.loads((ROOT / "shared" / "skill.schema.json").read_text(encoding="utf-8"))
PROTOCOL_SCHEMA = json.loads((ROOT / "shared" / "protocol.schema.json").read_text(encoding="utf-8"))
EXAMPLES = {n: json.loads((ROOT / "shared" / "examples" / f"{n}.json").read_text(encoding="utf-8"))
            for n in ("site", "skill", "recording")}


def _validator(schema: dict[str, Any], ref: str | None) -> Draft202012Validator:
    s = {**schema, "$ref": ref} if ref else schema
    if ref:
        s.pop("oneOf", None)
    return Draft202012Validator(s, format_checker=FormatChecker())


SKILL_V = {name: _validator(SKILL_SCHEMA, f"#/$defs/{name}") for name in ("Site", "Skill", "Recording")}
MODELS: dict[str, type[BaseModel]] = {"Site": Site, "Skill": Skill, "Recording": Recording}


def _schema_ok(name: str, doc: Any) -> bool:
    return SKILL_V[name].is_valid(doc)


def _model_ok(name: str, doc: Any) -> bool:
    try:
        MODELS[name].model_validate(doc)
        return True
    except ValidationError:
        return False


# ---- the schema files ------------------------------------------------------


@pytest.mark.parametrize("schema", [SKILL_SCHEMA, PROTOCOL_SCHEMA], ids=["skill", "protocol"])
def test_schema_files_are_valid_draft_2020_12(schema: dict[str, Any]) -> None:
    Draft202012Validator.check_schema(schema)


# ---- SPEC §7 examples ------------------------------------------------------


@pytest.mark.parametrize(("name", "example"), [("Site", "site"), ("Skill", "skill"), ("Recording", "recording")])
def test_spec_examples_validate_and_round_trip(name: str, example: str) -> None:
    doc = EXAMPLES[example]
    errors = [e.message for e in SKILL_V[name].iter_errors(doc)]
    assert not errors, errors
    model = MODELS[name].model_validate(doc)
    assert dump(model) == doc  # no field renamed, dropped or invented


# ---- agreement cases -------------------------------------------------------

Mut = Callable[[dict[str, Any]], None]


def _set(path: str, value: Any) -> Mut:
    def f(d: dict[str, Any]) -> None:
        *head, last = path.split(".")
        for k in head:
            d = d[int(k)] if isinstance(d, list) else d[k]  # type: ignore[index]
        if isinstance(d, list):
            d[int(last)] = value
        else:
            d[last] = value
    return f


def _del(path: str) -> Mut:
    def f(d: dict[str, Any]) -> None:
        *head, last = path.split(".")
        for k in head:
            d = d[int(k)] if isinstance(d, list) else d[k]  # type: ignore[index]
        del d[last]
    return f


def _append(path: str, value: Any) -> Mut:
    def f(d: dict[str, Any]) -> None:
        for k in path.split("."):
            d = d[int(k)] if isinstance(d, list) else d[k]  # type: ignore[index]
        d.append(value)  # type: ignore[attr-defined]
    return f


CASES: list[tuple[str, str, str, Mut, bool]] = [
    # (id, def, example, mutation, valid?)
    ("skill-final-with-target", "Skill", "skill", lambda d: d.update(
        final=True, final_target={"role": "button", "name": "Place order", "alts": ["[data-testid=checkout]"]}), True),
    ("skill-final-without-target", "Skill", "skill", _set("final", True), False),
    ("skill-unknown-field", "Skill", "skill", _set("extra", 1), False),
    ("skill-bad-id", "Skill", "skill", _set("id", "Search-Products"), False),
    ("skill-version-0", "Skill", "skill", _set("version", 0), False),
    ("skill-bad-status", "Skill", "skill", _set("status", "draft"), False),
    ("skill-no-steps", "Skill", "skill", _set("steps", []), False),
    ("skill-bad-op", "Skill", "skill", _append("steps", {"op": "eval", "js": "1"}), False),
    ("skill-agentic-ok", "Skill", "skill", _append("steps", {"op": "agentic", "instruction": "x", "max_steps": 5}), True),
    ("skill-agentic-too-long", "Skill", "skill", _append("steps", {"op": "agentic", "instruction": "x", "max_steps": 6}), False),
    ("skill-extract", "Skill", "skill", _append("steps", {"op": "extract", "list": "[data-testid=result]",
                                                          "fields": {"title": {"selector": "a"},
                                                                     "url": {"selector": "a", "attr": "href"}}}), True),
    ("skill-extract-no-fields", "Skill", "skill", _append("steps", {"op": "extract", "fields": {}}), False),
    ("skill-wait-empty", "Skill", "skill", _append("steps", {"op": "wait", "for": {}}), False),
    ("skill-target-no-locator", "Skill", "skill", _set("steps.0.target", {"name": "Search"}), False),
    ("skill-target-alts-only", "Skill", "skill", _set("steps.0.target", {"alts": ["#q", "input[name=q]"]}), True),
    ("skill-enum-without-values", "Skill", "skill", _del("params.sort.values"), False),
    ("skill-string-with-values", "Skill", "skill", _set("params.query.values", ["a"]), False),
    ("skill-bad-param-name", "Skill", "skill", _set("params.Query", {"type": "string", "required": False}), False),
    ("skill-hosts-cloud-only", "Skill", "skill", _set("hosts", ["cloud"]), False),
    ("skill-hosts-both", "Skill", "skill", _set("hosts", ["extension", "cloud"]), True),
    ("skill-hosts-dup", "Skill", "skill", _set("hosts", ["extension", "extension"]), False),
    ("skill-assert-two-checks", "Skill", "skill", _set("post.assert", [{"url_matches": "x", "text_present": "y"}]), False),
    ("skill-assert-text", "Skill", "skill", _set("post.assert", [{"text_present": "results"}]), True),
    ("skill-usage-log", "Skill", "skill", _append("usage_log", {"date": "2026-12-02", "outcome": "repaired",
                                                                "broke": "search box renamed", "fix": "new alt"}), True),
    ("skill-usage-log-bad-outcome", "Skill", "skill", _append("usage_log", {"date": "2026-12-02", "outcome": "meh"}), False),
    ("skill-no-fast-path", "Skill", "skill", _del("fast_path"), True),
    ("site-forbidden-cloud", "Site", "site", lambda d: (d["automation"].update(status="forbidden"),
                                                        d.update(cloud_ok=True)), False),
    ("site-forbidden", "Site", "site", lambda d: d["automation"].update(status="forbidden"), True),
    ("site-bad-status", "Site", "site", lambda d: d["automation"].update(status="maybe"), False),
    ("site-unknown-hazard", "Site", "site", _append("hazards", {"kind": "popup", "url_pattern": "x"}), False),
    ("site-final-hazard-no-page-type", "Site", "site", _append("hazards", {"kind": "final_button",
                                                                          "target": {"role": "button", "name": "Pay"}}), True),
    ("site-negative-interval", "Site", "site", _set("politeness.min_interval_s", -1), False),
    ("site-missing-stats", "Site", "site", _del("stats"), False),
    ("rec-secret-without-value", "Recording", "recording", lambda d: d["events"][1].update(
        value_kind="secret") or d["events"][1].pop("value"), True),
    ("rec-secret-with-value", "Recording", "recording", _set("events.1.value_kind", "secret"), False),
    ("rec-literal", "Recording", "recording", _set("events.1.value_kind", "literal"), True),
    ("rec-bad-value-kind", "Recording", "recording", _set("events.1.value_kind", "param:Query"), False),
    ("rec-input-missing-value", "Recording", "recording", _del("events.1.value"), False),
    ("rec-bad-key", "Recording", "recording", _set("events.2.key", "a"), False),
    ("rec-bad-id", "Recording", "recording", _set("recording_id", "abc"), False),
    ("rec-target-missing-css", "Recording", "recording", _del("events.1.target.css"), False),
    ("rec-final-target", "Recording", "recording", _set("final_target", {
        "role": "button", "name": "Place order", "testid": "checkout", "label": None, "text": "Place order",
        "css": "form > button", "rect": {"x": 1, "y": 2, "width": 80, "height": 30}}), True),
]


@pytest.mark.parametrize(("name", "example", "mutate", "valid"),
                         [c[1:] for c in CASES], ids=[c[0] for c in CASES])
def test_schema_and_models_agree(name: str, example: str, mutate: Mut, valid: bool) -> None:
    doc = copy.deepcopy(EXAMPLES[example])
    mutate(doc)
    assert _schema_ok(name, doc) is valid, "JSON Schema verdict"
    assert _model_ok(name, doc) is valid, "pydantic verdict"


# ---- protocol --------------------------------------------------------------

PROTO_V = Draft202012Validator(PROTOCOL_SCHEMA)
FP = {"origin": "https://example-shop.test", "path": "/cart", "role": "button", "name": "Place order"}

VALID_MESSAGES: list[dict[str, Any]] = [
    {"type": "auth", "token": "t0k"},
    {"type": "hello", "device_id": "d1", "ext_version": "0.1.0", "chrome_version": "131.0",
     "granted_origins": ["https://example-shop.test"], "consent": {"share_traces": False}, "role": "builder"},
    {"type": "ping"},
    {"type": "cdp_result", "id": 1, "result": {}},
    {"type": "cdp_result", "id": 2, "error": "not_allowed"},
    {"type": "cdp_event", "run_id": "r1", "method": "Page.loadEventFired", "params": {"timestamp": 1.0}},
    {"type": "helper_result", "id": 3, "result": {"count": 1}},
    {"type": "helper_result", "id": 4, "result": None},
    {"type": "helper_result", "id": 5, "error": "unknown_helper"},
    {"type": "user_task", "text": "find running shoes under 3000"},
    {"type": "user_task", "text": "x", "active_origin": "https://example-shop.test"},
    {"type": "approval", "run_id": "r1", "fingerprint": FP, "decision": "approve"},
    {"type": "handoff_done", "run_id": "r1", "kind": "login"},
    {"type": "run_paused", "run_id": "r1", "reason": "banner_cancel"},
    {"type": "recording", "recording": EXAMPLES["recording"]},
    {"type": "job_accept", "job_ids": ["j1", "j2"]},
    {"type": "run_started", "run_id": "r1"},
    {"type": "cdp", "id": 3, "run_id": "r1", "method": "Input.insertText", "params": {"text": "shoes"},
     "expect_focus": {"role": "searchbox", "name": "Search", "tag": "input"}},
    {"type": "run_refused", "run_id": "r1", "reason": "origin_not_granted", "message": "grant the site first"},
    {"type": "run_start", "run_id": "r1", "origin": "http://127.0.0.1:8700", "mode": "run", "site_status": "unclear",
     "title": "Checkout", "hazards": [{"role": "button", "name": "Place order", "alts": ["#checkout"]}],
     "politeness": {"min_interval_s": 3.0, "max_pages_per_run": 10}},
    {"type": "run_start", "run_id": "r1", "origin": "https://example-shop.test", "mode": "validate",
     "site_status": "allowed", "title": "Search"},
    {"type": "cdp", "id": 1, "run_id": "r1", "method": "Page.navigate", "params": {"url": "https://example-shop.test/"}},
    {"type": "helper", "id": 2, "run_id": "r1", "name": "resolve", "args": {"target": {"role": "searchbox"}}},
    {"type": "step", "run_id": "r1", "text": "Searching for running shoes"},
    {"type": "request_approval", "run_id": "r1", "fingerprint": FP, "summary": "Place order for ₹420"},
    {"type": "handoff", "run_id": "r1", "kind": "payment", "text": "Pay in the Agent tab"},
    {"type": "run_end", "run_id": "r1", "status": "stopped_at_final", "summary": "Stopped before Place order"},
    {"type": "job_offer", "jobs": [{"job_id": "j1", "site": "example-shop.test", "skill": "search_products",
                                    "inputs": 3, "estimated_pages": 6}]},
]

INVALID_MESSAGES: list[dict[str, Any]] = [
    {"type": "nope"},
    {"token": "no type"},
    {"type": "auth", "token": ""},
    {"type": "ping", "extra": 1},
    {"type": "cdp_result", "id": 1},
    {"type": "cdp_result", "id": 1, "result": {}, "error": "x"},
    {"type": "cdp_result", "id": -1, "result": {}},
    {"type": "helper_result", "id": 1},
    {"type": "hello", "device_id": "d", "ext_version": "1", "chrome_version": "1",
     "granted_origins": ["https://a.test/path"], "consent": {"share_traces": True}, "role": "user"},
    {"type": "hello", "device_id": "d", "ext_version": "1", "chrome_version": "1",
     "granted_origins": [], "consent": {"share_traces": True}, "role": "admin"},
    {"type": "approval", "run_id": "r1", "fingerprint": FP, "decision": "maybe"},
    {"type": "approval", "run_id": "r1", "fingerprint": {**FP, "origin": "example-shop.test"}, "decision": "approve"},
    {"type": "run_paused", "run_id": "r1", "reason": "bored"},
    {"type": "run_refused", "run_id": "r1", "reason": "nope"},
    {"type": "run_started"},
    {"type": "cdp", "id": 3, "run_id": "r1", "method": "Input.insertText", "params": {}, "expect_focus": {"name": "x"}},
    {"type": "run_start", "run_id": "r1", "origin": "https://a.test", "mode": "run", "site_status": "allowed",
     "title": "x", "politeness": {"max_pages_per_run": 0}},
    {"type": "run_start", "run_id": "r1", "origin": "https://a.test", "mode": "run", "site_status": "allowed",
     "title": "x", "hazards": [{"role": "button", "js": "alert(1)"}]},
    {"type": "run_start", "run_id": "r1", "origin": "https://a.test", "mode": "explore",
     "site_status": "allowed", "title": "x"},
    {"type": "cdp", "id": 1, "run_id": "r1", "method": "navigate", "params": {}},
    {"type": "helper", "id": 1, "run_id": "r1", "name": "evaluate", "args": {}},
    {"type": "handoff", "run_id": "r1", "kind": "captcha_solve", "text": "x"},
    {"type": "run_end", "run_id": "r1", "status": "done", "summary": ""},
    {"type": "job_offer", "jobs": [{"job_id": "j1", "site": "s", "skill": "k", "inputs": 0, "estimated_pages": 1}]},
]

_any_message = TypeAdapter(protocol.ExtensionMessage | protocol.BrainMessage)


def _proto_model_ok(msg: dict[str, Any]) -> bool:
    try:
        _any_message.validate_python(msg)
        return True
    except ValidationError:
        return False


@pytest.mark.parametrize("msg", VALID_MESSAGES, ids=[m["type"] for m in VALID_MESSAGES])
def test_valid_messages_pass_both(msg: dict[str, Any]) -> None:
    errors = [e.message for e in PROTO_V.iter_errors(msg)]
    assert not errors, errors
    assert _proto_model_ok(msg)


@pytest.mark.parametrize("msg", INVALID_MESSAGES, ids=[str(i) for i in range(len(INVALID_MESSAGES))])
def test_invalid_messages_fail_both(msg: dict[str, Any]) -> None:
    assert not PROTO_V.is_valid(msg), "JSON Schema verdict"
    assert not _proto_model_ok(msg), "pydantic verdict"


def _schema_types(group: str) -> set[str]:
    defs = PROTOCOL_SCHEMA["$defs"]
    return {defs[r["$ref"].split("/")[-1]]["properties"]["type"]["const"] for r in defs[group]["oneOf"]}


def _model_types(adapter: TypeAdapter[Any]) -> set[str]:
    return set(adapter.core_schema["choices"].keys()) if "choices" in adapter.core_schema else {
        k for k in adapter.core_schema["schema"]["choices"]}


def test_every_message_type_is_modelled_on_the_right_side() -> None:
    assert _schema_types("ExtensionMessage") == _model_types(protocol.extension_message)
    assert _schema_types("BrainMessage") == _model_types(protocol.brain_message)
    assert _schema_types("ExtensionMessage").isdisjoint(_schema_types("BrainMessage"))
    covered = {m["type"] for m in VALID_MESSAGES}
    assert covered == _schema_types("ExtensionMessage") | _schema_types("BrainMessage")


def test_recording_inside_a_message_is_validated_by_the_brain() -> None:
    msg = protocol.parse_extension_message({"type": "recording", "recording": EXAMPLES["recording"]})
    assert isinstance(msg, protocol.RecordingUpload)
    Recording.model_validate(msg.recording)
