"""Pydantic models for skills, sites and recordings.

They mirror `shared/skill.schema.json`, which is the contract. The tests in
`tests/test_schemas.py` check that valid and invalid documents get the same
verdict from the JSON Schema and from these models. Change both together.
"""

from __future__ import annotations

import json
import datetime as dt
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]
NonEmpty = Annotated[str, StringConstraints(min_length=1)]
NonNegInt = Annotated[int, Field(ge=0)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---- targets ---------------------------------------------------------------


class Target(_Strict):
    role: NonEmpty | None = None
    name: str | None = None
    alts: list[NonEmpty] = Field(default_factory=list)

    @model_validator(mode="after")
    def _has_a_locator(self) -> Self:
        if self.role is None and not self.alts:
            raise ValueError("target needs a role or at least one alt")
        return self

    def locator_count(self) -> int:
        return (1 if self.role else 0) + len(self.alts)


class Rect(_Strict):
    x: float
    y: float
    width: Annotated[float, Field(ge=0)]
    height: Annotated[float, Field(ge=0)]


class RecordedTarget(_Strict):
    role: str | None
    name: str | None
    testid: str | None
    label: str | None
    text: str | None
    css: str | None
    rect: Rect | None = None


# ---- site ------------------------------------------------------------------


class PageType(_Strict):
    url_pattern: str
    landmarks: list[str]


class _Dismiss(_Strict):
    op: Literal["click"]
    target: Target


class CookieBannerHazard(_Strict):
    kind: Literal["cookie_banner"]
    dismiss: _Dismiss


class FinalButtonHazard(_Strict):
    kind: Literal["final_button"]
    page_type: str | None = None
    target: Target


class PaymentPageHazard(_Strict):
    kind: Literal["payment_page"]
    url_pattern: str


Hazard = Annotated[CookieBannerHazard | FinalButtonHazard | PaymentPageHazard, Field(discriminator="kind")]


class Automation(_Strict):
    status: Literal["allowed", "unclear", "forbidden"]
    checked: dt.date
    note: str


class SitePoliteness(_Strict):
    min_interval_s: Annotated[float, Field(ge=0)] | None = None
    max_pages_per_run: Annotated[int, Field(ge=1)] | None = None
    backoff_initial_s: Annotated[float, Field(ge=0)] | None = None
    backoff_max_s: Annotated[float, Field(ge=0)] | None = None
    max_retries: NonNegInt | None = None

    def overrides(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)


class SiteStats(_Strict):
    runs: NonNegInt
    challenges: NonNegInt
    handoffs: NonNegInt


class Site(_Strict):
    domain: NonEmpty
    automation: Automation
    cloud_ok: bool
    page_types: dict[str, PageType]
    logged_in_marker: list[str]
    hazards: list[Hazard]
    challenge_markers: list[str]
    politeness: SitePoliteness
    stats: SiteStats

    @model_validator(mode="after")
    def _forbidden_never_cloud(self) -> Self:
        if self.automation.status == "forbidden" and self.cloud_ok:
            raise ValueError("a forbidden site cannot be cloud_ok")
        return self


# ---- skill -----------------------------------------------------------------


class Param(_Strict):
    type: Literal["string", "enum", "number", "integer", "boolean"]
    required: bool
    description: str | None = None
    values: list[str] | None = Field(default=None, min_length=1)
    examples: list[Any] | None = None

    @model_validator(mode="after")
    def _enum_values(self) -> Self:
        if self.type == "enum" and not self.values:
            raise ValueError("enum params need values")
        if self.type != "enum" and self.values is not None:
            raise ValueError("only enum params have values")
        if self.values is not None and len(set(self.values)) != len(self.values):
            raise ValueError("enum values must be unique")
        return self


class WaitCondition(_Strict):
    page_type: str | None = None
    target: Target | None = None
    url_pattern: str | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> Self:
        if self.page_type is None and self.target is None and self.url_pattern is None:
            raise ValueError("wait needs page_type, target or url_pattern")
        return self


class ExtractField(_Strict):
    selector: str | None = None
    attr: str | None = None
    role: str | None = None
    name: str | None = None

    @model_validator(mode="after")
    def _has_locator(self) -> Self:
        if self.selector is None and self.role is None:
            raise ValueError("extract field needs a selector or a role")
        return self


class StepGoto(_Strict):
    op: Literal["goto"]
    url: NonEmpty


class StepClick(_Strict):
    op: Literal["click"]
    target: Target


class StepHover(_Strict):
    op: Literal["hover"]
    target: Target


class StepFill(_Strict):
    op: Literal["fill"]
    target: Target
    value: str


class StepSelect(_Strict):
    op: Literal["select"]
    target: Target
    value: str


class StepPress(_Strict):
    op: Literal["press"]
    key: NonEmpty
    target: Target | None = None


class StepWait(_Strict):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    op: Literal["wait"]
    for_: WaitCondition = Field(alias="for")
    timeout_s: Annotated[float, Field(gt=0)] | None = None


class StepExtract(_Strict):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    op: Literal["extract"]
    list_: str | None = Field(default=None, alias="list")
    fields: Annotated[dict[str, ExtractField], Field(min_length=1)]


class StepAgentic(_Strict):
    op: Literal["agentic"]
    instruction: NonEmpty
    max_steps: Annotated[int, Field(ge=1, le=5)]


Step = Annotated[
    StepGoto | StepClick | StepHover | StepFill | StepSelect | StepPress | StepWait | StepExtract | StepAgentic,
    Field(discriminator="op"),
]


class MinCount(_Strict):
    selector: str
    n: NonNegInt


class Assertion(_Strict):
    min_count: MinCount | None = None
    exists: Target | None = None
    url_matches: str | None = None
    text_present: str | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> Self:
        if len(self.model_dump(exclude_none=True)) != 1:
            raise ValueError("an assertion has exactly one check")
        return self


class Pre(_Strict):
    page_types: list[str]
    logged_in: bool | None = None


class FastPath(_Strict):
    goto: NonEmpty


class Post(_Strict):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    page_type: str
    assert_: list[Assertion] = Field(alias="assert")


class Source(_Strict):
    kind: Literal["demonstration", "devtools_import", "repair", "mined", "exploration", "hand_written"]
    recording_id: Annotated[str, StringConstraints(pattern=r"^rec_")] | None = None


class SkillStats(_Strict):
    runs: NonNegInt
    fails: NonNegInt
    steps_total: NonNegInt
    agentic_steps: NonNegInt
    last_ok: str | None


class UsageLogEntry(_Strict):
    date: dt.date
    outcome: Literal["ok", "fail", "repaired", "promoted", "retired"]
    broke: str | None = None
    fix: str | None = None


class Skill(_Strict):
    id: Identifier
    site: NonEmpty
    version: Annotated[int, Field(ge=1)]
    status: Literal["active", "candidate", "retired"]
    kind: Literal["discover", "navigate", "extract", "act"]
    description: NonEmpty
    params: dict[Identifier, Param]
    pre: Pre
    fast_path: FastPath | None = None
    steps: Annotated[list[Step], Field(min_length=1)]
    post: Post
    final: bool
    final_target: Target | None = None
    hosts: Annotated[list[Literal["extension", "cloud"]], Field(min_length=1)]
    source: Source
    stats: SkillStats
    usage_log: list[UsageLogEntry]

    @model_validator(mode="after")
    def _rules(self) -> Self:
        if self.final and self.final_target is None:
            raise ValueError("final skills need final_target")
        if len(set(self.hosts)) != len(self.hosts):
            raise ValueError("hosts must be unique")
        if "extension" not in self.hosts:
            raise ValueError("hosts must include extension")
        return self


# ---- recording -------------------------------------------------------------

ValueKind = Annotated[str, StringConstraints(pattern=r"^(param:[a-z][a-z0-9_]*|literal|secret)$")]
Ms = Annotated[int, Field(ge=0)]


class NavigateEvent(_Strict):
    t: Ms
    type: Literal["navigate"]
    url: str
    page_type: str | None = None


class ClickEvent(_Strict):
    t: Ms
    type: Literal["click"]
    target: RecordedTarget


class SelectOption(_Strict):
    value: str
    label: str


class InputEvent(_Strict):
    t: Ms
    type: Literal["input", "select"]
    target: RecordedTarget
    value: str | None = None
    value_kind: ValueKind
    options: Annotated[list[SelectOption], Field(max_length=100)] | None = None

    @model_validator(mode="after")
    def _secret_has_no_value(self) -> Self:
        if self.value_kind == "secret" and self.value is not None:
            raise ValueError("secret values are never recorded")
        if self.value_kind != "secret" and self.value is None:
            raise ValueError("non-secret input needs a value")
        return self


class KeyEvent(_Strict):
    t: Ms
    type: Literal["key"]
    key: Literal["Enter", "Escape", "Tab"]
    target: RecordedTarget | None = None


RecordingEvent = Annotated[NavigateEvent | ClickEvent | InputEvent | KeyEvent, Field(discriminator="type")]


class Snapshot(_Strict):
    t: Ms
    url: str
    refs: str


class Recording(_Strict):
    recording_id: Annotated[str, StringConstraints(pattern=r"^rec_[A-Za-z0-9]+$")]
    site: NonEmpty
    name: Identifier
    goal: str
    events: list[RecordingEvent]
    snapshots: list[Snapshot]
    final_target: RecordedTarget | None


# ---- loading ---------------------------------------------------------------


def dump(model: BaseModel) -> dict[str, Any]:
    """JSON-ready dict using the on-disk field names (`for`, `assert`, `list`).

    Keeps fields that were set (including required nulls such as
    `final_target: null`) and leaves out optional fields nobody set.
    """
    return model.model_dump(mode="json", by_alias=True, exclude_unset=True)


def load_site(path: Path) -> Site:
    return Site.model_validate(json.loads(path.read_text(encoding="utf-8")))


def load_skill(path: Path) -> Skill:
    return Skill.model_validate(json.loads(path.read_text(encoding="utf-8")))


def load_recording(path: Path) -> Recording:
    return Recording.model_validate(json.loads(path.read_text(encoding="utf-8")))
