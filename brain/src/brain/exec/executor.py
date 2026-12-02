"""Run one skill (SPEC §6.2). Lives on the brain; the extension only relays.

Flow: bind params -> `fast_path` (navigate, then verify `post`) -> on failure,
`steps` in order -> verify `post` (exec/verify.py, independent of this file).

- Targets: `resolve` with every locator in preference order; the first locator
  with exactly one visible match wins. Scroll into view with the mouse wheel,
  check nothing covers it, click at the rect centre with Input.* mouse events.
- Before every click / Enter / Space the server guard (exec/guard.py) classifies
  what would be activated. The driver's relay gate checks again on its own.
- Pacing (exec/pacing.py) before anything that may navigate; backoff on 429/503.
- Waits poll `pageState` / `resolve`; there are no fixed sleeps.
- Challenge, login, payment pages, dialogs and leaving the granted origin stop
  the run with a handoff status: the user takes over (hard rules 5, 6).

Final skills (`final: true`): `post` describes the page *before* the final
action. The executor verifies it, then stops at `final_target`: in validate
mode always (`stopped_at_final`), in run mode only an approval lets the click
through (and the relay still wants its own approval token).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

from brain.drivers.gate import (
    DriverError, FinalActionBlocked, FocusMoved, OutsideViewport, PacingRefused, RunPaused, origin_of,
)
from brain.exec.guard import Fingerprint, FinalActionStopped, ServerGuard, refuses_typing
from brain.exec.pacing import Pacer, PageBudgetExceeded
from brain.exec.params import ParamError, Unbound, bind, fill, fill_obj, fill_url, placeholders_in
from brain.exec.verify import VerifyResult, final_hazards, relative_url, site_args, verify
from brain.skills.schema import Site, Skill, dump

Status = Literal[
    "ok", "failed", "stopped_at_final", "needs_agent",
    "challenge", "login", "payment", "dialog", "off_origin",  # handoffs to the user
    "rate_limited", "budget_exceeded",
]


def trace_url(url: str) -> str:
    """Path plus query keys, values masked: traces keep no parameter values (SPEC §7.4)."""
    u = urlsplit(url)
    if u.scheme == "about":
        return url
    q = urlencode([(k, "*") for k, _ in parse_qsl(u.query, keep_blank_values=True)], safe="*")
    return (u.path or "/") + (f"?{q}" if q else "")


log = logging.getLogger(__name__)

HANDOFFS = frozenset({"challenge", "login", "payment", "dialog", "off_origin"})
NAV_KEYS = frozenset({"Enter", "Space"})


class ExecDriver(Protocol):
    """What the executor needs from a driver (DirectCdpDriver now, RelayDriver in phase 2)."""

    paused: str | None

    @property
    def navigations(self) -> int: ...
    @property
    def relay_calls(self) -> int: ...
    @property
    def bytes(self) -> int: ...
    async def helper(self, name: str, **args: Any) -> dict[str, Any]: ...
    async def navigate(self, url: str, timeout_s: float = ...) -> dict[str, Any]: ...
    async def reload(self, timeout_s: float = ...) -> None: ...
    async def click(self, x: float, y: float) -> None: ...
    async def hover(self, x: float, y: float) -> None: ...
    async def scroll(self, x: float, y: float, delta_y: float) -> None: ...
    async def insert_text(self, text: str) -> None: ...
    async def press(self, key: str) -> None: ...
    async def current_url(self) -> str: ...


@dataclass
class StepTrace:
    """One line of the run trace (SPEC §7.4). Never holds parameter values."""

    index: int | None  # None: fast_path, hazard handling, final target
    op: str
    outcome: str = "ok"  # ok | skipped | failed | stopped
    locators_tried: list[str] = field(default_factory=list)
    matched: str | None = None
    value_kind: str | None = None
    url_before: str = ""
    url_after: str = ""
    page_type_after: str | None = None
    agentic: bool = False
    ms: int = 0
    relay_calls: int = 0
    bytes: int = 0
    note: str = ""


@dataclass
class SkillResult:
    skill_id: str
    status: Status
    reason: str = ""
    via: Literal["fast_path", "steps"] | None = None
    data: dict[str, Any] = field(default_factory=dict)
    trace: list[StepTrace] = field(default_factory=list)
    verify: VerifyResult | None = None
    fingerprint: Fingerprint | None = None

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @property
    def handoff(self) -> bool:
        return self.status in HANDOFFS


async def _first_then(it: Any, then: Any) -> Any:
    """The next item of `it`, then `then()` once it is used up."""
    nxt = next(it, None)
    return nxt if nxt is not None else await then()


def _expect(ident: tuple[str | None, str, str | None]) -> dict[str, Any]:
    return {"role": ident[0], "name": ident[1], "tag": ident[2]}


def _identity(el: dict[str, Any]) -> tuple[str | None, str, str | None]:
    """(role, name, tag) of a resolve match or a focusInfo result."""
    return el.get("role"), el.get("name") or "", el.get("tag")


class SiteForbidden(Exception):
    """Hard rule 8: the site's terms forbid automation; it is never supported."""


class _Stop(Exception):
    def __init__(self, status: Status, reason: str, **data: Any) -> None:
        super().__init__(reason)
        self.status: Status = status
        self.reason = reason
        self.data = data


@dataclass
class _Match:
    info: dict[str, Any]
    locator: str
    tried: list[str]

    @property
    def center(self) -> tuple[float, float]:
        r = self.info["rect"]
        return r["x"] + r["width"] / 2, r["y"] + r["height"] / 2


class Executor:
    def __init__(
        self,
        driver: ExecDriver,
        *,
        site: Site,
        origin: str,
        run_id: str,
        guard: ServerGuard,
        pacer: Pacer,
        granted_origins: set[str] | None = None,
        target_timeout_s: float = 5.0,
        wait_timeout_s: float = 10.0,
        verify_timeout_s: float = 6.0,
        fast_path_verify_timeout_s: float = 3.0,
        poll_s: float = 0.15,
        allow_forbidden: str | None = None,
    ) -> None:
        if site.automation.status == "forbidden":
            if not allow_forbidden:
                raise SiteForbidden(f"{site.domain}: the site's terms forbid automation (hard rule 8)")
            log.warning("running on forbidden site %s: override %r", site.domain, allow_forbidden)
        self.driver = driver
        self.site = site
        self.origin = origin.rstrip("/")
        self.run_id = run_id
        self.guard = guard
        self.pacer = pacer
        self.granted = granted_origins or {origin_of(self.origin)}
        self.target_timeout_s = target_timeout_s
        self.wait_timeout_s = wait_timeout_s
        self.verify_timeout_s = verify_timeout_s
        self.fast_path_verify_timeout_s = fast_path_verify_timeout_s
        self.poll_s = poll_s
        self._site_args = site_args(site)
        self._hazards = final_hazards(site)
        self._last_state: dict[str, Any] = {}
        self._before_action: tuple[int, str, str | None] | None = None
        self._res: SkillResult | None = None
        self._focused: tuple[str | None, str, str | None] | None = None  # field we last typed into

    # ---- entry point ---------------------------------------------------------------

    async def run(self, skill: Skill, params: dict[str, Any] | None = None) -> SkillResult:
        res = SkillResult(skill.id, "failed")
        self._res = res
        self._focused = None
        try:
            values = bind(skill.params, params or {})
        except ParamError as e:
            res.reason = f"bad params: {e}"
            return res
        try:
            await self._run(skill, values, res)
        except _Stop as s:
            res.status, res.reason = s.status, s.reason
            res.data.update(s.data)
        except FinalActionStopped as e:
            res.status, res.reason, res.fingerprint = "stopped_at_final", str(e), e.fingerprint
        except FinalActionBlocked as e:  # the relay's own guard refused
            res.status, res.reason = "stopped_at_final", f"relay guard: {e}"
            res.fingerprint = e.info.get("fingerprint")
        except PageBudgetExceeded as e:
            res.status, res.reason = "budget_exceeded", str(e)
        except RunPaused as e:
            res.status = self._paused_status(e.info.get("reason"))
            res.reason = str(e)
        except DriverError as e:
            res.status, res.reason = "failed", f"{e.code}: {e}"
        if res.trace and res.status != "ok" and res.trace[-1].outcome == "ok":
            res.trace[-1].outcome = "stopped" if res.status != "failed" else "failed"
        return res

    async def _run(self, skill: Skill, values: dict[str, str], res: SkillResult) -> None:
        await self._handle_banners()
        if skill.fast_path:
            try:
                url = fill_url(skill.fast_path.goto, values)
            except Unbound:
                url = None
            if url is not None:
                await self._traced(res, None, "goto", lambda t: self._goto(url, t), note="fast_path")
                v = await verify(self.driver, self.site, skill.post, values,
                                 timeout_s=self.fast_path_verify_timeout_s, poll_s=self.poll_s)
                self._handoff_check(v.state)
                if v.ok:
                    res.via, res.verify = "fast_path", v
                if not v.ok:
                    res.trace[-1].note = "fast_path: " + "; ".join(v.failures)
        if res.via is None:
            await self._check_pre(skill)
            steps = skill.steps[:-1] if skill.final else skill.steps
            for i, step in enumerate(steps):
                await self._step(i, step, values, res)
            res.via = "steps"
            res.verify = await verify(self.driver, self.site, skill.post, values,
                                      timeout_s=self.verify_timeout_s, poll_s=self.poll_s)
            self._handoff_check(res.verify.state)
        assert res.verify is not None
        if not res.verify.ok:
            raise _Stop("failed", "verification failed: " + "; ".join(res.verify.failures))
        if skill.final:
            assert skill.final_target is not None
            target = fill_obj(dump(skill.final_target), values)
            await self._traced(res, len(skill.steps) - 1, "click", lambda t: self._final_click(target, t, res),
                               note="final_target")
            res.reason = "final action approved and done"
        res.status = "ok"

    # ---- steps ---------------------------------------------------------------------

    async def _step(self, i: int, step: Any, values: dict[str, str], res: SkillResult) -> None:
        raw = dump(step)
        missing = placeholders_in(raw) - values.keys()
        if missing:
            res.trace.append(StepTrace(i, step.op, outcome="skipped", note=f"param not given: {sorted(missing)}"))
            return
        s = fill_obj(raw, values)
        op = step.op
        value_kind = None
        if "value" in raw:
            names = placeholders_in(raw["value"])
            value_kind = f"param:{sorted(names)[0]}" if names else "literal"

        async def body(t: StepTrace) -> None:
            t.value_kind = value_kind
            if op == "goto":
                await self._goto(s["url"], t)
            elif op == "click":
                await self._click(s["target"], t)
            elif op == "hover":
                m = await self._actionable(s["target"], t)
                await self.driver.hover(*m.center)
            elif op == "fill":
                await self._fill(s["target"], s["value"], t)
            elif op == "select":
                await self._select(s["target"], s["value"], t)
            elif op == "press":
                await self._press(s["key"], s.get("target"), t)
            elif op == "wait":
                await self._wait(s["for"], s.get("timeout_s"), t)
            elif op == "extract":
                r = await self.driver.helper("read", fields=s["fields"], **({"list": s["list"]} if "list" in s else {}))
                res.data.update({"rows": r["rows"]} if "rows" in r else r["fields"])
            elif op == "agentic":
                t.agentic = True
                raise _Stop("needs_agent", "agentic step: the runner has to do this part (phase 4)",
                            instruction=s["instruction"], max_steps=s["max_steps"], step=i)
            else:  # pragma: no cover - the schema allows nothing else
                raise _Stop("failed", f"unknown op {op}")

        await self._traced(res, i, op, body)

    async def _traced(self, res: SkillResult, index: int | None, op: str, body: Any, note: str = "") -> None:
        t = StepTrace(index, op, note=note, url_before=trace_url(await self.driver.current_url()))
        calls, nbytes, t0 = self.driver.relay_calls, self.driver.bytes, time.monotonic()
        res.trace.append(t)
        try:
            await body(t)
        finally:
            t.ms = int((time.monotonic() - t0) * 1000)
            t.relay_calls = self.driver.relay_calls - calls
            t.bytes = self.driver.bytes - nbytes
            t.url_after = trace_url(await self.driver.current_url())
            t.page_type_after = self._last_state.get("page_type")
        if self.driver.paused:
            raise _Stop(self._paused_status(self.driver.paused), f"run paused: {self.driver.paused}")

    # ---- primitives ------------------------------------------------------------------

    async def _goto(self, url: str, t: StepTrace) -> None:
        absolute = urljoin(self.origin + "/", url)
        if origin_of(absolute) not in self.granted:
            raise _Stop("off_origin", f"{origin_of(absolute)} is not granted for this run")
        t.matched = None
        await self._navigate(lambda: self.driver.navigate(absolute))
        attempt = 0
        while True:
            st = await self._state()
            if st.get("http_status") not in (429, 503):
                break
            if not await self.pacer.backoff(attempt):
                raise _Stop("rate_limited", f"HTTP {st['http_status']} after {attempt} retries")
            attempt += 1
            await self._navigate(lambda: self.driver.reload())
        self._handoff_check(st)
        await self._handle_banners()

    async def _navigate(self, go: Any) -> None:
        await self.pacer.wait_slot()
        try:
            await go()
        except PacingRefused:  # a click's navigation committed late: wait once more
            await self.pacer.wait_slot()
            await go()

    async def _click_located(self, locate: Any, check: Any, *, pace: bool) -> _Match | None:
        """Locate, hit-test, check, click at the centre. If the relay finds the point
        outside the viewport (the page moved: Chrome's debugging banner appears a
        moment after attach), locate again and retry once."""
        for attempt in (0, 1):
            m = await locate()
            if m is None:
                return None
            x, y = m.center
            hit = await self.driver.helper("hitTest", x=x, y=y, hazards=self._hazards)
            await check(m, hit)
            if pace:
                await self.pacer.wait_slot()
            try:
                await self.driver.click(x, y)
                return m
            except OutsideViewport:
                if attempt:
                    raise
                await asyncio.sleep(self.poll_s)
        return None  # pragma: no cover

    async def _click(self, target: dict[str, Any], t: StepTrace) -> None:
        async def check(m: _Match, hit: dict[str, Any]) -> None:
            href = hit.get("href") or ""
            if href.startswith(("http:", "https:")) and origin_of(href) not in self.granted:
                raise _Stop("off_origin", f"the link leads to {origin_of(href)}, which is not granted")
            await self.guard.check(hit, await self._fingerprint(hit))
            await self._mark_action()

        await self._click_located(lambda: self._actionable(target, t), check, pace=True)

    async def _final_click(self, target: dict[str, Any], t: StepTrace, res: SkillResult) -> None:
        before: tuple[int, str] = (0, "")

        async def check(m: _Match, hit: dict[str, Any]) -> None:
            nonlocal before
            fp = await self._fingerprint(hit)
            res.fingerprint = fp
            await self.guard.check(hit, fp, also_final="final_target of a final skill")
            before = (self.driver.navigations, await self.driver.current_url())

        await self._click_located(lambda: self._actionable(target, t), check, pace=True)
        # report the outcome, not the click: wait for the page to react
        deadline = time.monotonic() + self.wait_timeout_s
        while (self.driver.navigations, await self.driver.current_url()) == before and not self.driver.paused:
            if time.monotonic() >= deadline:
                t.note += "; no navigation after the final click"
                break
            await asyncio.sleep(self.poll_s)
        await self._state()

    async def _fill(self, target: dict[str, Any], value: str, t: StepTrace) -> None:
        try:
            await self._fill_once(target, value, t)
        except _Stop as e:
            if not e.reason.startswith("focus moved"):
                raise
            # an overlay took focus: dismiss what the site declares, then try once more
            await self._handle_banners()
            t.note = (t.note + "; " if t.note else "") + "retried after: " + e.reason[:80]
            await self._fill_once(target, value, t)

    async def _fill_once(self, target: dict[str, Any], value: str, t: StepTrace) -> None:
        m = await self._actionable(target, t)
        why = refuses_typing(m.info)
        if why:
            raise _Stop("failed", f"refusing to type into a {why} (hard rule 5)")

        async def check(_m: _Match, hit: dict[str, Any]) -> None:
            await self.guard.check(hit, await self._fingerprint(hit))

        located = iter([m])
        await self._click_located(  # focus the field (re-locate only if the first click was refused)
            lambda: _first_then(located, lambda: self._actionable(target, t)), check, pace=False)
        fi = await self.driver.helper("focusInfo", hazards=self._hazards)
        why = refuses_typing(fi)
        if why:
            raise _Stop("failed", f"refusing to type into a {why} (hard rule 5)")
        if not fi.get("editable"):
            raise _Stop("failed", f"the focused element is not editable ({fi.get('tag')})")
        self._check_focus(fi, _identity(m.info), "before typing")
        want = _expect(_identity(m.info))
        try:  # the relay re-checks focus at the moment it forwards each key (ISSUES #23)
            await self.driver.press("SelectAll", expect_focus=want)
            await self.driver.insert_text(value, expect_focus=want)
        except FocusMoved as e:
            raise _Stop("failed", f"focus moved while typing: {e}") from None
        # a popup can take focus at any moment: make sure the text went where we meant
        self._check_focus(await self.driver.helper("focusInfo", hazards=self._hazards), _identity(m.info),
                          "while typing")
        self._focused = _identity(m.info)

    async def _select(self, target: dict[str, Any], value: str, t: StepTrace) -> None:
        m = await self._resolve(target, t)
        await self._mark_action()
        await self.pacer.wait_slot()  # some sites navigate on change
        try:
            r = await self.driver.helper("setSelect", target=target, value=value)
        except DriverError as e:
            code = e.info.get("helper_code", e.code)
            if code == "guarded_form":
                raise _Stop("failed", "select refused: the form has payment or password fields") from None
            raise _Stop("failed", f"select failed ({code}): {e}") from None
        t.matched = r.get("locator", m.locator)

    async def _press(self, key: str, target: dict[str, Any] | None, t: StepTrace) -> None:
        if target is not None:
            m = await self._actionable(target, t)
            if not m.info.get("editable"):
                raise _Stop("failed", "a press target must be a field (clicking it to focus would activate it)")

            async def check(_m: _Match, hit: dict[str, Any]) -> None:
                await self.guard.check(hit, await self._fingerprint(hit))

            located = iter([m])
            await self._click_located(lambda: _first_then(located, lambda: self._actionable(target, t)), check,
                                      pace=False)
            self._focused = _identity(m.info)
        fi = await self.driver.helper("focusInfo", hazards=self._hazards)
        if self._focused is not None:
            self._check_focus(fi, self._focused, f"before {key}")
        if key in NAV_KEYS:
            el = fi.get("enter_target") if key == "Enter" else fi.get("space_target")
            if el:
                await self.guard.check(el, await self._fingerprint(el))
            await self._mark_action()
            await self.pacer.wait_slot()
        try:
            await self.driver.press(key, expect_focus=_expect(self._focused) if self._focused else None)
        except FocusMoved as e:
            raise _Stop("failed", f"focus moved before {key}: {e}") from None

    async def _wait(self, cond: dict[str, Any], timeout_s: float | None, t: StepTrace) -> None:
        deadline = time.monotonic() + (timeout_s or self.wait_timeout_s)
        half = time.monotonic() + (timeout_s or self.wait_timeout_s) / 2
        before = self._before_action
        while True:
            st = await self._state()
            self._handoff_check(st)
            ok = True
            if "page_type" in cond:
                ok = st["page_type"] == cond["page_type"]
            if ok and "url_pattern" in cond:
                ok = re.search(cond["url_pattern"], relative_url(st["url"])) is not None
            if ok and "target" in cond:
                ok = await self._unique_visible(cond["target"]) is not None
            # The page we act on may still be showing: after a click/Enter on a
            # page of the same type, also wait for a navigation or URL change
            # (until half the timeout, for sites that change nothing visible).
            if ok and before and cond.get("page_type") == before[2] and time.monotonic() < half:
                ok = self.driver.navigations > before[0] or st["url"] != before[1]
            if ok:
                return
            if time.monotonic() >= deadline:
                raise _Stop("failed", f"wait timed out: {cond} (page type {st['page_type']!r}, {st['path']})")
            await asyncio.sleep(self.poll_s)

    # ---- targets ---------------------------------------------------------------------

    async def _unique_visible(self, target: dict[str, Any]) -> _Match | None:
        r = await self.driver.helper("resolve", target=target)
        tried = [loc["locator"] for loc in r["locators"]]
        for loc in r["locators"]:
            vis = [m for m in loc["matches"] if m["visible"]]
            if len(vis) == 1:
                return _Match(vis[0], loc["locator"], tried)
        return None

    async def _resolve(self, target: dict[str, Any], t: StepTrace | None) -> _Match:
        deadline = time.monotonic() + self.target_timeout_s
        while True:
            m = await self._unique_visible(target)
            if m is not None:
                if t is not None:
                    t.locators_tried, t.matched = m.tried[: m.tried.index(m.locator) + 1], m.locator
                return m
            if self.driver.paused:
                raise _Stop(self._paused_status(self.driver.paused), f"run paused: {self.driver.paused}")
            if time.monotonic() >= deadline:
                r = await self.driver.helper("resolve", target=target)
                summary = ", ".join(f"{loc['locator']}: {loc['visible_count']}/{loc['count']} visible"
                                    for loc in r["locators"])
                if t is not None:
                    t.locators_tried = [loc["locator"] for loc in r["locators"]]
                raise _Stop("failed", f"no locator has exactly one visible match ({summary})")
            await asyncio.sleep(self.poll_s)

    async def _actionable(self, target: dict[str, Any], t: StepTrace | None) -> _Match:
        """Resolved, scrolled into view and not covered by anything."""
        m = await self._resolve(target, t)
        for _ in range(3):
            if m.info["in_viewport"] and m.info["hit_ok"] is not False:
                return m
            if not m.info["in_viewport"]:
                vp = (self._last_state or await self._state())["viewport"]
                dy = m.center[1] - vp["height"] / 2
                await self.driver.scroll(vp["width"] / 2, vp["height"] / 2, dy)
            else:  # covered: a banner, most likely
                await self._handle_banners()
            await asyncio.sleep(self.poll_s)
            m = await self._resolve(target, t)
        if not m.info["in_viewport"]:
            raise _Stop("failed", f"could not scroll {m.locator} into view")
        if m.info["hit_ok"] is False:
            raise _Stop("failed", f"{m.locator} is covered by another element")
        return m

    # ---- page state, hazards, handoffs ---------------------------------------------------

    async def _state(self) -> dict[str, Any]:
        self._last_state = await self.driver.helper("pageState", site=self._site_args)
        return self._last_state

    def _handoff_check(self, st: dict[str, Any]) -> None:
        if self.driver.paused:
            raise _Stop(self._paused_status(self.driver.paused), f"run paused: {self.driver.paused}")
        if not st:
            return
        if st.get("http_status") == 403 and st.get("page_type") is None:
            raise _Stop("challenge", "blocked (HTTP 403): hand the tab to the user",
                        markers=["http_status=403", *st.get("challenge_reasons", [])])
        if st.get("challenge"):
            raise _Stop("challenge", "challenge page: hand the tab to the user",
                        markers=st.get("challenge_reasons", []))
        if st.get("payment_page"):
            raise _Stop("payment", "payment page: hand the tab to the user")
        if st.get("login_form") and st.get("page_type") is None:
            raise _Stop("login", "login page: hand the tab to the user")

    async def _check_pre(self, skill: Skill) -> None:
        if skill.steps[0].op == "goto" or not skill.pre.page_types:
            return
        deadline = time.monotonic() + self.target_timeout_s
        while True:
            st = await self._state()
            self._handoff_check(st)
            if st["page_type"] in skill.pre.page_types:
                break
            if time.monotonic() >= deadline:
                raise _Stop("failed", f"precondition: page type {st['page_type']!r} not in {skill.pre.page_types}")
            await asyncio.sleep(self.poll_s)
        if skill.pre.logged_in and st.get("logged_in") is False:
            raise _Stop("login", "the skill needs a signed-in user")

    async def _handle_banners(self) -> None:
        """Dismiss cookie banners the site declares (hazards[kind=cookie_banner])."""
        if (await self.driver.current_url()).startswith("about:"):
            return
        for h in self.site.hazards:
            if h.kind != "cookie_banner":
                continue
            target = dump(h.dismiss.target)  # type: ignore[union-attr]

            async def locate(target: dict[str, Any] = target) -> _Match | None:
                m = await self._unique_visible(target)
                return m if m is not None and m.info["in_viewport"] else None

            async def check(_m: _Match, hit: dict[str, Any]) -> None:
                await self.guard.check(hit, await self._fingerprint(hit))

            m = await self._click_located(locate, check, pace=True)
            if m is None:
                continue
            deadline = time.monotonic() + self.target_timeout_s
            while await self._unique_visible(target) is not None and time.monotonic() < deadline:
                await asyncio.sleep(self.poll_s)
            if self._res is not None:
                url = trace_url(await self.driver.current_url())
                self._res.trace.append(StepTrace(None, "click", matched=m.locator, url_after=url,
                                                 note="dismissed cookie banner"))

    @staticmethod
    def _check_focus(fi: dict[str, Any], want: tuple[str | None, str, str | None], when: str) -> None:
        if _identity(fi) != want:
            raise _Stop("failed", f"focus moved {when}: expected {want[0]} {want[1]!r}, "
                                  f"focus is on {fi.get('role') or fi.get('tag')} {fi.get('name')!r} "
                                  "(a popup or overlay may have taken it)")

    async def _mark_action(self) -> None:
        self._before_action = (self.driver.navigations, await self.driver.current_url(),
                               self._last_state.get("page_type"))

    async def _fingerprint(self, el: dict[str, Any]) -> Fingerprint:
        return Fingerprint.for_element(self.run_id, await self.driver.current_url(), el)

    @staticmethod
    def _paused_status(reason: str | None) -> Status:
        return {"off_origin": "off_origin", "dialog": "dialog"}.get(reason or "", "failed")  # type: ignore[return-value]


__all__ = ["Executor", "ExecDriver", "SiteForbidden", "SkillResult", "StepTrace", "Status", "HANDOFFS", "fill"]
