"""Validation jobs (SPEC §6.4 A step 4): run a candidate skill with >= 3 inputs.

The runner is a callable so the same logic validates fixture skills with the
DirectCdpDriver and real-site skills in a builder's browser (RelayDriver).
Each failure is classified into structured feedback for the builder model.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from brain.exec.executor import SkillResult
from brain.skills.schema import Skill

Feedback = Literal["selector_drift", "enum_gap", "timeout", "wrong_page", "blocked_by_guard", "challenge",
                   "login_needed", "bad_params", "other"]
MIN_INPUTS = 3

# run(skill, params, use_fast_path) -> SkillResult (from the right starting page)
Runner = Callable[[Skill, dict[str, Any], bool], Awaitable[SkillResult]]


def classify(skill: Skill, r: SkillResult) -> tuple[bool, Feedback | None]:
    if r.status == "ok":
        return True, None
    if r.status == "stopped_at_final":
        return (True, None) if skill.final else (False, "blocked_by_guard")
    if r.status == "challenge":
        return False, "challenge"
    if r.status == "login":
        return False, "login_needed"
    reason = r.reason
    if reason.startswith("bad params"):
        return False, "bad_params"
    if "no_such_option" in reason:
        return False, "enum_gap"
    if "no locator has exactly one visible match" in reason:
        return False, "selector_drift"
    if "timed out" in reason:
        return False, "timeout"
    if reason.startswith("verification failed") or reason.startswith("precondition"):
        return False, "wrong_page"
    return False, "other"


@dataclass
class InputResult:
    params: dict[str, Any]
    ok: bool
    status: str
    feedback: Feedback | None
    reason: str
    via: str | None


@dataclass
class ValidationReport:
    skill_id: str
    results: list[InputResult] = field(default_factory=list)
    fast_path_ok: bool | None = None  # None: the skill has none

    @property
    def ok(self) -> bool:
        return len(self.results) >= MIN_INPUTS and all(r.ok for r in self.results)

    def feedback(self) -> list[dict[str, Any]]:
        return [{"input": r.params, "feedback": r.feedback, "detail": r.reason[:300]} for r in self.results if not r.ok]


async def validate(skill: Skill, inputs: list[dict[str, Any]], run: Runner) -> ValidationReport:
    """Every input through the steps; the fast path (if any) checked separately on each."""
    if len(inputs) < MIN_INPUTS:
        inputs = (inputs * MIN_INPUTS)[:MIN_INPUTS] if inputs else [{}] * MIN_INPUTS
    report = ValidationReport(skill.id)
    steps_only = skill.model_copy(update={"fast_path": None})
    fast_ok: list[bool] = []
    for params in inputs:
        r = await run(steps_only, params, False)
        ok, fb = classify(skill, r)
        report.results.append(InputResult(params, ok, r.status, fb, r.reason, r.via))
        if ok and skill.fast_path is not None:
            fr = await run(skill, params, True)
            fast_ok.append(fr.ok and fr.via == "fast_path")
    if skill.fast_path is not None:
        report.fast_path_ok = bool(fast_ok) and all(fast_ok)
    return report
