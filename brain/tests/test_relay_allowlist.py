"""shared/relay-allowlist.json must match SPEC §4.4 exactly and never open a forbidden domain.

The extension has the same test in TypeScript (extension/tests/unit/relay-allowlist.test.ts).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
ALLOW: dict[str, Any] = json.loads((ROOT / "shared" / "relay-allowlist.json").read_text(encoding="utf-8"))
SPEC = (ROOT / "docs" / "SPEC.md").read_text(encoding="utf-8")

# CLAUDE.md hard rule 3
HARD_RULE_DOMAINS = {"Runtime", "Network", "Storage", "Fetch", "Emulation", "Debugger", "Browser"}
HARD_RULE_METHODS = {"Page.captureScreenshot", "DOM.setFileInputFiles"}


def _section_4_4() -> str:
    start = SPEC.index("### 4.4 Relay and allowlist")
    return SPEC[start:SPEC.index("### 4.5", start)]


def _spec_table_methods() -> set[str]:
    rows = [ln for ln in _section_4_4().splitlines() if ln.startswith("| `")]
    out: set[str] = set()
    for row in rows:
        out |= set(re.findall(r"`([A-Z][A-Za-z]+\.[a-zA-Z]+)`", row.split("|")[1]))
    return out


def _spec_paragraph(label: str) -> str:
    sec = _section_4_4()
    start = sec.index(label)
    return sec[start:sec.index("\n\n", start)]


def test_commands_match_spec_table() -> None:
    assert set(ALLOW["commands"]) == _spec_table_methods()


def test_events_match_spec() -> None:
    spec_events = set(re.findall(r"`(Page\.[a-zA-Z]+)`", _spec_paragraph("Events forwarded:")))
    assert set(ALLOW["events"]) == spec_events


def test_never_list_matches_spec() -> None:
    para = _spec_paragraph("Explicitly never forwarded:")
    assert set(ALLOW["never"]["domains"]) == set(re.findall(r"`([A-Z][A-Za-z]+)\.\*`", para))
    assert set(ALLOW["never"]["methods"]) == set(re.findall(r"`([A-Z][A-Za-z]+\.[a-zA-Z]+)`", para))


def test_hard_rule_3_domains_and_methods_are_never_forwarded() -> None:
    assert HARD_RULE_DOMAINS <= set(ALLOW["never"]["domains"])
    assert HARD_RULE_METHODS <= set(ALLOW["never"]["methods"])


@pytest.mark.parametrize("method", sorted(ALLOW["commands"]))
def test_no_allowed_command_is_in_a_forbidden_domain(method: str) -> None:
    assert method.split(".")[0] not in ALLOW["never"]["domains"]
    assert method not in ALLOW["never"]["methods"]


def test_no_allowed_event_is_in_a_forbidden_domain() -> None:
    for ev in ALLOW["events"]:
        assert ev.split(".")[0] not in ALLOW["never"]["domains"]


def test_parameter_checks_match_spec() -> None:
    cmds = ALLOW["commands"]
    for m in ("Page.navigate", "Page.reload", "Page.navigateToHistoryEntry"):
        assert cmds[m]["checks"] == ["origin_granted", "pacing"]
    assert cmds["Input.dispatchMouseEvent"]["checks"] == ["point_in_viewport", "final_guard_on_mouse_pressed"]
    assert cmds["Input.dispatchKeyEvent"]["checks"] == ["focus_matches_expectation", "final_guard_on_enter_space"]
    assert cmds["Input.insertText"]["checks"] == ["focus_matches_expectation", "not_secret_field"]
    assert cmds["DOM.getDocument"]["checks"] == ["depth_at_most_1"]


def test_every_check_is_described() -> None:
    used = {c for spec in ALLOW["commands"].values() for c in spec["checks"]}
    assert used == set(ALLOW["check_descriptions"])
