"""Pydantic models for brain <-> extension messages.

They mirror `shared/protocol.schema.json` (the contract; SPEC §5). The tests
check that both accept and reject the same messages. Change both together.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator

RequestId = Annotated[int, Field(ge=0)]
RunId = Annotated[str, StringConstraints(min_length=1)]
Origin = Annotated[str, StringConstraints(pattern=r"^https?://[^/]+$")]
ErrorValue = Annotated[str, StringConstraints(min_length=1)]
NonEmpty = Annotated[str, StringConstraints(min_length=1)]
HandoffKind = Literal["login", "challenge", "payment", "dialog", "unexpected"]
HelperName = Literal["snapshot", "resolve", "hitTest", "focusInfo", "read", "setSelect", "pageState"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Fingerprint(_Strict):
    origin: Origin
    path: str
    role: str
    name: str


class _ResultOrError(_Strict):
    @model_validator(mode="after")
    def _one_of(self) -> Self:
        has_result = "result" in self.model_fields_set
        has_error = self.error is not None  # type: ignore[attr-defined]
        if has_result == has_error:
            raise ValueError("exactly one of result / error")
        return self


# ---- extension -> brain ----------------------------------------------------


class Auth(_Strict):
    type: Literal["auth"]
    token: NonEmpty


class Consent(_Strict):
    share_traces: bool


class Hello(_Strict):
    type: Literal["hello"]
    device_id: NonEmpty
    ext_version: str
    chrome_version: str
    granted_origins: list[Origin]
    consent: Consent
    role: Literal["user", "builder"]


class Ping(_Strict):
    type: Literal["ping"]


class CdpResult(_ResultOrError):
    type: Literal["cdp_result"]
    id: RequestId
    result: dict[str, Any] | None = None
    error: ErrorValue | None = None


class CdpEvent(_Strict):
    type: Literal["cdp_event"]
    run_id: RunId
    method: str
    params: dict[str, Any]


class HelperResult(_ResultOrError):
    type: Literal["helper_result"]
    id: RequestId
    result: Any = None
    error: ErrorValue | None = None


class UserTask(_Strict):
    type: Literal["user_task"]
    text: NonEmpty
    active_origin: Origin | None = None


class Approval(_Strict):
    type: Literal["approval"]
    run_id: RunId
    fingerprint: Fingerprint
    decision: Literal["approve", "deny"]


class HandoffDone(_Strict):
    type: Literal["handoff_done"]
    run_id: RunId
    kind: HandoffKind


class RunPaused(_Strict):
    type: Literal["run_paused"]
    run_id: RunId
    reason: Literal["user_stop", "banner_cancel", "tab_closed", "devtools_opened", "off_origin", "final_blocked"]


class RunStarted(_Strict):
    type: Literal["run_started"]
    run_id: RunId


class RunRefused(_Strict):
    type: Literal["run_refused"]
    run_id: RunId
    reason: Literal["origin_not_granted", "forbidden_site", "busy", "attach_failed", "bad_request"]
    message: str | None = None


class RecordingUpload(_Strict):
    type: Literal["recording"]
    recording: dict[str, Any]  # validated as skills.schema.Recording on receipt


class JobAccept(_Strict):
    type: Literal["job_accept"]
    job_ids: list[NonEmpty]


ExtensionMessage = Annotated[
    Auth | Hello | Ping | CdpResult | CdpEvent | HelperResult | UserTask | Approval
    | HandoffDone | RunPaused | RunStarted | RunRefused | RecordingUpload | JobAccept,
    Field(discriminator="type"),
]


# ---- brain -> extension ----------------------------------------------------


class HazardTarget(_Strict):
    role: str | None = None
    name: str | None = None
    alts: list[NonEmpty] | None = None


class RunPoliteness(_Strict):
    min_interval_s: Annotated[float, Field(ge=0)] | None = None
    max_pages_per_run: Annotated[int, Field(ge=1)] | None = None


class RunStart(_Strict):
    type: Literal["run_start"]
    run_id: RunId
    origin: Origin
    mode: Literal["run", "validate"]
    site_status: Literal["allowed", "unclear", "forbidden"]
    title: str
    hazards: list[HazardTarget] | None = None
    politeness: RunPoliteness | None = None


class ExpectFocus(_Strict):
    role: str | None
    name: str
    tag: str | None


class Cdp(_Strict):
    type: Literal["cdp"]
    id: RequestId
    run_id: RunId
    method: Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Za-z]*\.[a-zA-Z]+$")]
    params: dict[str, Any]
    expect_focus: ExpectFocus | None = None


class Helper(_Strict):
    type: Literal["helper"]
    id: RequestId
    run_id: RunId
    name: HelperName
    args: dict[str, Any]


class Step(_Strict):
    type: Literal["step"]
    run_id: RunId
    text: str


class RequestApproval(_Strict):
    type: Literal["request_approval"]
    run_id: RunId
    fingerprint: Fingerprint
    summary: str


class Handoff(_Strict):
    type: Literal["handoff"]
    run_id: RunId
    kind: HandoffKind
    text: str


class RunEnd(_Strict):
    type: Literal["run_end"]
    run_id: RunId
    status: Literal["ok", "failed", "aborted", "stopped_at_final"]
    summary: str


class Job(_Strict):
    job_id: NonEmpty
    site: str
    skill: str
    inputs: Annotated[int, Field(ge=1)]
    estimated_pages: Annotated[int, Field(ge=0)]


class JobOffer(_Strict):
    type: Literal["job_offer"]
    jobs: list[Job]


BrainMessage = Annotated[
    RunStart | Cdp | Helper | Step | RequestApproval | Handoff | RunEnd | JobOffer,
    Field(discriminator="type"),
]

extension_message = TypeAdapter(ExtensionMessage)
brain_message = TypeAdapter(BrainMessage)


def parse_extension_message(data: dict[str, Any]) -> BaseModel:
    return extension_message.validate_python(data)


def parse_brain_message(data: dict[str, Any]) -> BaseModel:
    return brain_message.validate_python(data)
