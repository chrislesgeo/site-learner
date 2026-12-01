"""Final-action guard (CLAUDE.md hard rule 1).

Before a click or an Enter press, the element that would be activated is
classified. It counts as final if:
- its label / test id matches FINAL_LABEL_RE, or
- it submits a form that has a password or payment field, or
- it is one of the profile's `hazards[kind=final_button]` targets.

Modes:
- explore, validate: final actions are refused (FinalActionBlocked) and logged
  as `stopped_at_final`.
- run: final actions need the approval callback to return True.
"""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from playwright.async_api import ElementHandle, Page

from site_learner.browser.dom_js import DESCRIBE_JS
from site_learner.browser.errors import FinalActionBlocked
from site_learner.browser.target import Target

GuardMode = Literal["explore", "validate", "run"]

FINAL_LABEL_RE = re.compile(
    r"\b(pay|pay now|buy|buy now|place order|order now|checkout|check out|book|reserve|confirm|"
    r"send|submit|delete|remove account|post|publish|transfer|purchase|complete purchase|subscribe)\b",
    re.IGNORECASE,
)


@dataclass
class GuardDecision:
    final: bool
    reasons: list[str] = field(default_factory=list)
    label: str = ""


def classify(info: dict[str, Any], *, is_hazard: bool = False) -> GuardDecision:
    """Pure decision from an element description (see dom_js.describe)."""
    reasons: list[str] = []
    label = info.get("name") or ""
    testid_words = (info.get("testid") or "").replace("-", " ").replace("_", " ")
    for source, text in (("label", label), ("test id", testid_words)):
        m = FINAL_LABEL_RE.search(text)
        if m:
            reasons.append(f"{source} matches {m.group(0)!r}")
    if info.get("is_submit") or info.get("tag") == "form":
        if info.get("form_has_password"):
            reasons.append("submits a form with a password field")
        if info.get("form_has_payment"):
            reasons.append("submits a form with a payment field")
    if is_hazard:
        reasons.append("profile final_button hazard")
    return GuardDecision(final=bool(reasons), reasons=reasons, label=label)


@dataclass
class GuardEvent:
    ts: str
    mode: str
    action: str
    url: str
    label: str
    reasons: list[str]
    outcome: Literal["stopped_at_final", "approved", "denied"]


Approver = Callable[[GuardDecision], bool | Awaitable[bool]]


class Guard:
    def __init__(
        self,
        mode: GuardMode,
        *,
        hazards: Sequence[Target] = (),
        approve: Approver | None = None,
        log_path: Path | None = None,
    ) -> None:
        self.mode = mode
        self.hazards = list(hazards)
        self.approve = approve
        self.log_path = log_path
        self.events: list[GuardEvent] = []

    @property
    def blocking(self) -> bool:
        return self.mode in ("explore", "validate")

    async def _is_hazard(self, page: Page, handle: ElementHandle) -> bool:
        for t in self.hazards:
            for _, loc in t.candidates(page):
                try:
                    if await loc.evaluate_all("(els, h) => els.includes(h)", handle):
                        return True
                except Exception:
                    continue
        return False

    async def check(self, page: Page, handle: ElementHandle, action: str) -> GuardDecision:
        """Raise FinalActionBlocked unless the action may go ahead."""
        info = await handle.evaluate(DESCRIBE_JS)
        decision = classify(info, is_hazard=await self._is_hazard(page, handle))
        if not decision.final:
            return decision

        if self.blocking:
            self._log(action, page.url, decision, "stopped_at_final")
            raise FinalActionBlocked("; ".join(decision.reasons), decision.label)

        ok = False
        if self.approve is not None:
            res = self.approve(decision)
            ok = bool(await res) if inspect.isawaitable(res) else bool(res)
        self._log(action, page.url, decision, "approved" if ok else "denied")
        if not ok:
            raise FinalActionBlocked("not approved: " + "; ".join(decision.reasons), decision.label)
        return decision

    def _log(self, action: str, url: str, d: GuardDecision, outcome: str) -> None:
        ev = GuardEvent(
            ts=datetime.now(UTC).isoformat(timespec="seconds"),
            mode=self.mode, action=action, url=url, label=d.label,
            reasons=d.reasons, outcome=outcome,  # type: ignore[arg-type]
        )
        self.events.append(ev)
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(asdict(ev)) + "\n")

    @property
    def stopped_at_final(self) -> list[GuardEvent]:
        return [e for e in self.events if e.outcome == "stopped_at_final"]
