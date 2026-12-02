"""Recording -> validated skill (SPEC §6.4 A).

    draft   = compile_recording(rec, site)       deterministic, complete, valid
    draft   = promote_url(draft, rec)            fast_path if the URL carries the inputs
    skill   = refine(draft)                      builder model (optional; draft kept if its answer is bad)
    inputs  = recorded + builder-proposed (>= 3)
    loop    static checks -> validation runs -> structured feedback -> builder fix (<= 4 attempts)
    result  `active` (written to <site>/skills/) or rejected (<site>/rejected/), plus a notes.md line

Without a model (llm=None) the pipeline still works: no refinement, deterministic
inputs, no fixes. Everything sent to the model is scrubbed first.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from brain.learn.compile import CompileError, compile_recording, promote_url
from brain.learn.validate import MIN_INPUTS, Runner, ValidationReport, validate
from brain.llm.client import LLMClient
from brain.llm.prompts import builder as prompts
from brain.skills.schema import NavigateEvent, Recording, Site, Skill, dump
from brain.skills.scrub import Scrubber
from brain.skills.static_checks import check_skill, errors

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 4
MAX_SNAPSHOT_CHARS = 3000


@dataclass
class BuildResult:
    skill_id: str
    status: str  # active | rejected
    skill: Skill | None = None
    reasons: list[str] = field(default_factory=list)
    attempts: int = 0
    inputs: list[dict[str, Any]] = field(default_factory=list)
    report: ValidationReport | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def active(self) -> bool:
        return self.status == "active"


def _start_url(rec: Recording) -> str:
    return next(e.url for e in rec.events if isinstance(e, NavigateEvent))


class SkillBuilder:
    def __init__(self, site: Site, run: Runner, *, llm: LLMClient | None = None,
                 scrubber: Scrubber | None = None) -> None:
        self.site = site
        self.run = run
        self.llm = llm
        self.scrubber = scrubber or Scrubber()

    # ---- model calls (all optional) -------------------------------------------------

    async def _ask(self, phase: str, prompt: str) -> dict[str, Any] | None:
        if self.llm is None:
            return None
        safe = self.scrubber.scrub(prompt)  # nothing personal goes to the model
        try:
            resp = await self.llm.complete(role="builder", phase=phase, system=prompts.SYSTEM,
                                           messages=[{"role": "user", "content": safe}], max_tokens=8000)
            out = resp.json()
            return out if isinstance(out, dict) else None
        except Exception as e:  # noqa: BLE001 - a bad model answer must not break the build
            log.warning("builder %s call failed: %s", phase, e)
            return None

    def _accept(self, candidate: Any, base: Skill) -> Skill | None:
        """A model-proposed skill, if valid and still the same skill."""
        if not isinstance(candidate, dict):
            return None
        try:
            s = Skill.model_validate(candidate)
        except Exception as e:  # noqa: BLE001
            log.info("model skill rejected by the schema: %s", e)
            return None
        if (s.id, s.site, s.final) != (base.id, base.site, base.final) or s.source != base.source:
            return None
        if s.final and s.final_target != base.final_target:
            return None  # the final target comes from the demonstration, not the model
        if errors(check_skill(s, self.site, self.scrubber)):
            return None
        return s.model_copy(update={"status": "candidate", "version": base.version})

    async def refine(self, draft: Skill, rec: Recording) -> Skill:
        snaps = [s.refs[:MAX_SNAPSHOT_CHARS] for s in rec.snapshots[-4:]]
        out = await self._ask("build", prompts.REFINE.format(
            page_types=json.dumps(dump(self.site)["page_types"]), draft=json.dumps(dump(draft)),
            goal=rec.goal, snapshots=json.dumps(snaps)))
        return self._accept((out or {}).get("skill"), draft) or draft

    async def inputs(self, skill: Skill) -> list[dict[str, Any]]:
        recorded = {p: spec.examples[0] for p, spec in skill.params.items() if spec.examples}
        sets = [recorded]
        out = await self._ask("build", prompts.INPUTS.format(n=MIN_INPUTS - 1, skill=json.dumps(dump(skill)),
                                                              recorded=json.dumps(recorded)))
        for cand in (out or {}).get("inputs", [])[: MIN_INPUTS - 1]:
            if isinstance(cand, dict) and set(cand) == set(skill.params):
                sets.append(cand)
        # deterministic top-up: the next enum values, otherwise the recorded input again
        i = 1
        while len(sets) < MIN_INPUTS:
            extra = dict(recorded)
            for p, spec in skill.params.items():
                if spec.type == "enum" and spec.values:
                    at = spec.values.index(recorded[p]) if recorded.get(p) in spec.values else 0
                    extra[p] = spec.values[(at + i) % len(spec.values)]
            sets.append(extra)
            i += 1
        return sets

    async def fix(self, skill: Skill, feedback: list[Any]) -> Skill | None:
        out = await self._ask("build", prompts.FIX.format(skill=json.dumps(dump(skill)), feedback=json.dumps(feedback),
                                                           page_types=json.dumps(dump(self.site)["page_types"])))
        if not out or "give_up" in out:
            return None
        return self._accept(out.get("skill"), skill)

    # ---- the pipeline -----------------------------------------------------------------

    async def build(self, rec: Recording) -> BuildResult:
        res = BuildResult(rec.name, "rejected")
        try:
            draft = promote_url(compile_recording(rec, self.site), rec)
        except CompileError as e:
            res.reasons.append(f"compile: {e}")
            return res
        skill = await self.refine(draft, rec)
        res.inputs = await self.inputs(skill)
        for attempt in range(1, MAX_ATTEMPTS + 1):
            res.attempts = attempt
            problems = errors(check_skill(skill, self.site, self.scrubber))
            if problems:
                res.reasons = [f"static: {p}" for p in problems]
                fixed = await self.fix(skill, [{"feedback": "static_check", "detail": str(p)} for p in problems])
                if fixed is None:
                    return res
                skill = fixed
                continue
            report = await validate(skill, res.inputs, self.run)
            res.report = report
            if report.fast_path_ok is False:
                res.notes.append(f"fast_path {skill.fast_path.goto if skill.fast_path else ''} did not work: dropped")
                skill = skill.model_copy(update={"fast_path": None})
            if report.ok:
                res.status, res.skill, res.reasons = "active", skill.model_copy(update={"status": "active"}), []
                return res
            res.reasons = [f"{f['feedback']}: {f['detail']}" for f in report.feedback()]
            fixed = await self.fix(skill, report.feedback())
            if fixed is None:
                return res
            skill = fixed
        return res


# ---- writing results ----------------------------------------------------------------------


def write_result(res: BuildResult, site_dir: Path, rec: Recording, today: dt.date | None = None) -> Path | None:
    """active -> <site_dir>/skills/<id>.json (version bumped over an existing one);
    rejected -> <site_dir>/rejected/<id>.json with reasons. Appends to notes.md."""
    today = today or dt.date.today()
    out: Path | None = None
    if res.active and res.skill is not None:
        path = site_dir / "skills" / f"{res.skill.id}.json"
        skill = res.skill
        if path.is_file():
            old = json.loads(path.read_text(encoding="utf-8"))
            skill = skill.model_copy(update={"version": int(old.get("version", 1)) + 1})
        doc = dump(skill)
        doc["usage_log"] = [*doc.get("usage_log", []), {"date": today.isoformat(), "outcome": "promoted"}]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        out = path
    else:
        path = site_dir / "rejected" / f"{res.skill_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"skill_id": res.skill_id, "recording_id": rec.recording_id,
                                    "date": today.isoformat(), "attempts": res.attempts, "reasons": res.reasons},
                                   indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        out = path
    append_note(site_dir, today, res, rec)
    return out


def append_note(site_dir: Path, today: dt.date, res: BuildResult, rec: Recording) -> None:
    """notes.md: a plain-language line per build (no parameter values, no personal data)."""
    notes = site_dir / "notes.md"
    if not notes.is_file():
        notes.write_text(f"# {site_dir.name}: notes\n\n", encoding="utf-8")
    if res.active and res.skill is not None:
        fp = "with a URL shortcut" if res.skill.fast_path else "no URL shortcut"
        line = (f"- {today}: `{res.skill_id}` built from {rec.recording_id}, validated with "
                f"{len(res.inputs)} inputs, {fp}, {len(res.skill.steps)} steps.")
    else:
        why = res.reasons[0] if res.reasons else "unknown"
        line = f"- {today}: `{res.skill_id}` from {rec.recording_id} rejected after {res.attempts} attempt(s): {why[:200]}"
    for n in res.notes:
        line += f" Note: {n}."
    with notes.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
