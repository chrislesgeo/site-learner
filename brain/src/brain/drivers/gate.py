"""The relay gate: what the extension relay allows, enforced by DirectCdpDriver too.

`shared/relay-allowlist.json` is the contract (SPEC §4.4). A command passes
only if its method is listed **and** each of the method's checks passes.
Unknown checks fail closed: loading an allowlist with a check this module does
not implement is an error.

The final-action check here uses the page helpers' own verdict (`final` from
hitTest / focusInfo), the same one the extension uses. The brain's executor
has a separate guard (`exec/guard.py`).
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

from brain.exec.guard import Fingerprint
from brain.exec.pacing import Pacer, PacingError


class DriverError(Exception):
    code = "driver_error"

    def __init__(self, message: str = "", **info: Any) -> None:
        super().__init__(message or self.code)
        self.info = info


class NotAllowed(DriverError):
    code = "not_allowed"


class OriginNotGranted(NotAllowed):
    code = "origin_not_granted"


class OutsideViewport(NotAllowed):
    code = "point_outside_viewport"


class PasswordField(NotAllowed):
    code = "password_field"


class PaymentField(NotAllowed):
    code = "payment_field"


class FocusMoved(NotAllowed):
    code = "focus_moved"


class FinalActionBlocked(NotAllowed):
    code = "final_action_blocked"


class PacingRefused(NotAllowed):
    code = "pacing"


class RunPaused(DriverError):
    """The run is paused (off_origin, dialog, ...): no more commands until it resumes."""

    code = "run_paused"


def origin_of(url: str) -> str:
    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}"


class ApprovalStore:
    """Approval tokens. Only the user's Approve click in the side panel creates
    one (here: `grant`, which tests call in its place). Each is bound to a
    fingerprint and good for one press."""

    def __init__(self) -> None:
        self._tokens: list[Fingerprint] = []
        self.used: list[Fingerprint] = []

    def grant(self, fp: Fingerprint) -> None:
        self._tokens.append(fp)

    def consume(self, fp: Fingerprint) -> bool:
        if fp in self._tokens:
            self._tokens.remove(fp)
            self.used.append(fp)
            return True
        return False


@dataclass
class RunGuardState:
    """Per-run state the relay checks against."""

    run_id: str
    mode: Literal["validate", "run"]
    granted_origins: set[str]
    pacer: Pacer
    hazards: list[dict[str, Any]] = field(default_factory=list)  # final_button targets
    approvals: ApprovalStore = field(default_factory=ApprovalStore)
    blocked: list[dict[str, Any]] = field(default_factory=list)  # log of refused commands


class GatePage(Protocol):
    """What the gate needs to look at the page (internal, not relayed)."""

    async def current_url(self) -> str: ...
    async def history_url(self, entry_id: int) -> str | None: ...
    async def viewport(self) -> dict[str, Any]: ...
    async def hit_test(self, x: float, y: float) -> dict[str, Any]: ...
    async def focus_info(self) -> dict[str, Any]: ...


Check = Callable[["RelayGate", str, dict[str, Any], GatePage], Awaitable[None]]

ENTER_SPACE_KEYS = {"Enter", " ", "Spacebar", "Space"}
ENTER_SPACE_CODES = {"Enter", "NumpadEnter", "Space"}
KEY_DOWN_TYPES = {"keyDown", "rawKeyDown", "char"}


class RelayGate:
    def __init__(self, allowlist: dict[str, Any], run: RunGuardState) -> None:
        self.allowlist = allowlist
        self.run = run
        self.commands: dict[str, list[str]] = {m: list(c["checks"]) for m, c in allowlist["commands"].items()}
        self.events: set[str] = set(allowlist["events"])
        self.never_domains = set(allowlist["never"]["domains"])
        self.never_methods = set(allowlist["never"]["methods"])
        unknown = {c for checks in self.commands.values() for c in checks} - set(CHECKS)
        if unknown:
            raise ValueError(f"allowlist uses checks this gate does not implement: {sorted(unknown)}")

    @classmethod
    def load(cls, path: Path, run: RunGuardState) -> RelayGate:
        return cls(json.loads(path.read_text(encoding="utf-8")), run)

    def _refuse(self, err: DriverError, method: str, params: dict[str, Any]) -> None:
        self.run.blocked.append({"method": method, "code": err.code, "reason": str(err)})
        raise err

    async def check(self, method: str, params: dict[str, Any], page: GatePage,
                    expect_focus: dict[str, Any] | None = None) -> None:
        self.expect_focus = expect_focus
        domain = method.split(".", 1)[0]
        if domain in self.never_domains or method in self.never_methods or method not in self.commands:
            self._refuse(NotAllowed(f"{method} is not on the relay allowlist"), method, params)
        for name in self.commands[method]:
            try:
                await CHECKS[name](self, method, params, page)
            except DriverError as e:
                self._refuse(e, method, params)

    def forwards_event(self, method: str) -> bool:
        return method in self.events

    # -- shared guard logic --

    async def _final_guard(self, el: dict[str, Any] | None, page: GatePage, what: str) -> None:
        if not el or not el.get("final"):
            return
        fp = Fingerprint.for_element(self.run.run_id, await page.current_url(), el)
        if self.run.mode == "validate":
            raise FinalActionBlocked(f"{what} on a final element in validate mode: {el.get('name')!r}",
                                     fingerprint=fp, reasons=el.get("final_reasons"))
        if not self.run.approvals.consume(fp):
            raise FinalActionBlocked(f"{what} on {el.get('name')!r} needs the user's approval",
                                     fingerprint=fp, reasons=el.get("final_reasons"))


# ---- checks (names match shared/relay-allowlist.json) -------------------------


async def _origin_granted(gate: RelayGate, method: str, params: dict[str, Any], page: GatePage) -> None:
    if method == "Page.navigate":
        url = params.get("url")
        if not isinstance(url, str):
            raise NotAllowed("Page.navigate needs a url")
    elif method == "Page.navigateToHistoryEntry":
        url = await page.history_url(int(params.get("entryId", -1)))
        if url is None:
            raise NotAllowed("unknown history entry")
    else:  # Page.reload
        url = await page.current_url()
    if origin_of(url) not in gate.run.granted_origins:
        raise OriginNotGranted(f"origin {origin_of(url)} is not granted for this run")


async def _pacing(gate: RelayGate, method: str, params: dict[str, Any], page: GatePage) -> None:
    try:
        gate.run.pacer.check_navigation()
    except PacingError as e:
        raise PacingRefused(str(e), pacing=e.code) from None
    gate.run.pacer.note_navigation_command()


async def _point_in_viewport(gate: RelayGate, method: str, params: dict[str, Any], page: GatePage) -> None:
    x, y = params.get("x"), params.get("y")
    if not isinstance(x, int | float) or not isinstance(y, int | float):
        raise OutsideViewport("mouse event needs numeric x, y")
    vp = await page.viewport()
    if not (0 <= x < vp["width"] and 0 <= y < vp["height"]):
        raise OutsideViewport(f"({x}, {y}) is outside the {vp['width']}x{vp['height']} viewport")


async def _final_guard_on_mouse_pressed(gate: RelayGate, method: str, params: dict[str, Any], page: GatePage) -> None:
    if params.get("type") != "mousePressed" or params.get("button", "none") != "left":
        return
    await gate._final_guard(await page.hit_test(params["x"], params["y"]), page, "click")


async def _final_guard_on_enter_space(gate: RelayGate, method: str, params: dict[str, Any], page: GatePage) -> None:
    if params.get("type") not in KEY_DOWN_TYPES:
        return
    key, code, text = params.get("key"), params.get("code"), params.get("text")
    vk = params.get("windowsVirtualKeyCode")
    enter = key == "Enter" or code in ("Enter", "NumpadEnter") or text in ("\r", "\n") or vk == 13
    space = key in ENTER_SPACE_KEYS - {"Enter"} or code == "Space" or text == " " or vk == 32
    if not (enter or space):
        return
    fi = await page.focus_info()
    target = fi.get("enter_target") if enter else fi.get("space_target")
    await gate._final_guard(target, page, "Enter" if enter else "Space")


def focus_identity(el: dict[str, Any]) -> tuple[str | None, str, str | None]:
    """(role, name, tag): how the brain and the relay name "the element that has focus"."""
    return el.get("role"), el.get("name") or "", el.get("tag")


async def _focus_matches_expectation(gate: RelayGate, method: str, params: dict[str, Any], page: GatePage) -> None:
    want = getattr(gate, "expect_focus", None)
    if want is None:
        return
    if method == "Input.dispatchKeyEvent" and params.get("type") not in KEY_DOWN_TYPES:
        return
    fi = await page.focus_info()
    if not fi.get("found") or focus_identity(fi) != focus_identity(want):
        raise FocusMoved(f"focus is on {fi.get('role') or fi.get('tag')} {fi.get('name')!r}, "
                         f"not {want.get('role') or want.get('tag')} {want.get('name')!r}")


async def _not_secret_field(gate: RelayGate, method: str, params: dict[str, Any], page: GatePage) -> None:
    fi = await page.focus_info()
    if fi.get("is_password"):
        raise PasswordField("refusing to type into a password field")
    if fi.get("is_payment"):
        raise PaymentField("refusing to type into a payment field")


async def _depth_at_most_1(gate: RelayGate, method: str, params: dict[str, Any], page: GatePage) -> None:
    depth = params.get("depth", 1)
    if not isinstance(depth, int) or not 0 <= depth <= 1:
        raise NotAllowed("DOM.getDocument depth must be 0 or 1")


CHECKS: dict[str, Check] = {
    "origin_granted": _origin_granted,
    "pacing": _pacing,
    "point_in_viewport": _point_in_viewport,
    "final_guard_on_mouse_pressed": _final_guard_on_mouse_pressed,
    "final_guard_on_enter_space": _final_guard_on_enter_space,
    "focus_matches_expectation": _focus_matches_expectation,
    "not_secret_field": _not_secret_field,
    "depth_at_most_1": _depth_at_most_1,
}
