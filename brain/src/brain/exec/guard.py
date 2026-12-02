"""Server-side final-action guard (CLAUDE.md hard rules 1, 2 and 5; SPEC §4.6, §6.2).

This is the brain's own guard. The extension (and DirectCdpDriver, which
mirrors it) has a second, independent guard, so neither has to trust the other.
This one classifies from the raw facts `hitTest` / `focusInfo` report (name,
text, submit flags, form contents, hazard match) with its own copy of the
SPEC regex; it does not use the in-page `final` verdict.

Modes:
- validate: final actions are always refused -> `stopped_at_final`.
- run: a final action needs an approval. Phase 4 wires the approver to the side
  panel; the extension then still demands its own approval token.
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlsplit

Mode = Literal["validate", "run"]
CONTAINER_TEXT_LENGTH = 60  # same as the page helpers

# Exactly the list in SPEC §4.6. Changing it needs the human's yes.
FINAL_RE = re.compile(
    r"\b(pay|buy|place order|checkout|book|reserve|confirm|send|submit|delete|post|transfer)\b", re.IGNORECASE
)


@dataclass(frozen=True)
class Fingerprint:
    """What an approval is bound to (SPEC §4.6)."""

    run_id: str
    origin: str
    path: str
    role: str
    name: str

    @classmethod
    def for_element(cls, run_id: str, url: str, el: Mapping[str, Any]) -> Fingerprint:
        u = urlsplit(url)
        return cls(run_id, f"{u.scheme}://{u.netloc}", u.path or "/", el.get("role") or el.get("tag") or "",
                   el.get("name") or "")


@dataclass
class GuardDecision:
    final: bool
    reasons: list[str] = field(default_factory=list)
    label: str = ""


def classify(el: Mapping[str, Any] | None) -> GuardDecision:
    """Is activating this element (a hitTest / focusInfo target) a final action?"""
    if not el or not el.get("found", True):
        return GuardDecision(False)
    reasons: list[str] = []
    # A plain container's small print is not a label (ISSUES #24, approved 2026-12-02).
    judge_text = el.get("actionable", True) or el.get("text_length", 0) <= CONTAINER_TEXT_LENGTH
    for what in ("name", "text") if judge_text else ():
        m = FINAL_RE.search(el.get(what) or "")
        if m:
            reasons.append(f"{what} matches {m.group(0)!r}")
    form = el.get("form") or {}
    if el.get("is_submit") and form.get("has_payment"):
        reasons.append("submits a form with payment fields")
    if el.get("is_submit") and form.get("has_password"):
        reasons.append("submits a form with a password field")
    if el.get("hazard"):
        reasons.append("site final_button hazard")
    return GuardDecision(bool(reasons), list(dict.fromkeys(reasons)), el.get("name") or el.get("text") or "")


def refuses_typing(el: Mapping[str, Any]) -> str | None:
    """Hard rule 5: never type into password or payment fields. Returns the reason, or None."""
    if el.get("is_password"):
        return "password field"
    if el.get("is_payment"):
        return "payment field"
    return None


Approver = Callable[[GuardDecision, Fingerprint], bool | Awaitable[bool]]


class FinalActionStopped(Exception):
    """The executor stops here: record `stopped_at_final`."""

    def __init__(self, decision: GuardDecision, fingerprint: Fingerprint, why: str) -> None:
        super().__init__(f"{why}: {decision.label!r} ({'; '.join(decision.reasons)})")
        self.decision = decision
        self.fingerprint = fingerprint
        self.why = why


@dataclass
class GuardEvent:
    fingerprint: Fingerprint
    reasons: list[str]
    outcome: Literal["stopped_at_final", "approved", "denied"]


class ServerGuard:
    def __init__(self, mode: Mode, approver: Approver | None = None) -> None:
        self.mode = mode
        self.approver = approver
        self.events: list[GuardEvent] = []

    async def check(self, el: Mapping[str, Any] | None, fingerprint: Fingerprint, *,
                    also_final: str | None = None) -> GuardDecision:
        """Raise FinalActionStopped unless the action is not final, or approved in run mode.

        `also_final` marks the action final whatever the element looks like (a
        final skill's `final_target`), with that reason.
        """
        decision = classify(el)
        if also_final:
            decision = GuardDecision(True, [*decision.reasons, also_final], decision.label or fingerprint.name)
        if not decision.final:
            return decision
        if self.mode == "validate":
            self.events.append(GuardEvent(fingerprint, decision.reasons, "stopped_at_final"))
            raise FinalActionStopped(decision, fingerprint, "final action in validate mode")
        approved = False
        if self.approver is not None:
            res = self.approver(decision, fingerprint)
            approved = bool(await res) if inspect.isawaitable(res) else bool(res)
        self.events.append(GuardEvent(fingerprint, decision.reasons, "approved" if approved else "denied"))
        if not approved:
            raise FinalActionStopped(decision, fingerprint, "final action not approved")
        return decision
