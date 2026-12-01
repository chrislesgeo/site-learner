"""The primitive ops: goto, click, fill, select, press, wait, extract.

Every op goes through the politeness checks, and click/press go through the
final-action guard first. Clicks and key presses that cause a navigation are
followed until the new page has loaded, then checked for throttling and
block pages like a goto.
"""

from __future__ import annotations

import asyncio
import re
import time
from urllib.parse import urljoin

from playwright.async_api import ElementHandle, Page, Request, Response

from site_learner.browser.dom_js import SUBMITTER_JS
from site_learner.browser.errors import NavigationBlockedError
from site_learner.browser.guard import Guard
from site_learner.browser.politeness import Politeness
from site_learner.browser.snapshot import Snapshot, take_snapshot
from site_learner.browser.target import Resolved, Target, resolve

ENTER_KEYS = {"Enter", "NumpadEnter"}
NAV_GRACE_S = 0.3  # how long to wait for a navigation to begin after click/press


class Actions:
    def __init__(
        self,
        page: Page,
        *,
        guard: Guard,
        politeness: Politeness,
        timeout_ms: float = 10_000,
        base_url: str | None = None,
    ) -> None:
        self.page = page
        self.guard = guard
        self.politeness = politeness
        self.timeout_ms = timeout_ms
        self.base_url = base_url
        self.last_resolved: Resolved | None = None  # which locator the last op used
        self._nav_started = 0
        self._nav_done = 0
        self._last_status: int | None = None
        self._last_retry_after: str | None = None
        page.on("request", self._on_request)
        page.on("requestfailed", self._on_request_failed)
        page.on("response", self._on_response)
        page.on("framenavigated", self._on_framenavigated)

    # ---- navigation tracking -------------------------------------------

    def _is_main_nav(self, req: Request) -> bool:
        try:
            return req.is_navigation_request() and req.frame == self.page.main_frame
        except Exception:
            return False

    def _on_request(self, req: Request) -> None:
        if self._is_main_nav(req) and req.redirected_from is None:
            self._nav_started += 1

    def _on_request_failed(self, req: Request) -> None:
        if self._is_main_nav(req):
            self._nav_done += 1

    def _on_response(self, resp: Response) -> None:
        if self._is_main_nav(resp.request):
            self._last_status = resp.status
            self._last_retry_after = resp.headers.get("retry-after")

    def _on_framenavigated(self, frame: object) -> None:
        if frame == self.page.main_frame:
            self._nav_done += 1

    def _mark(self) -> tuple[int, int]:
        return self._nav_started, self._nav_done

    async def _settle(self, mark: tuple[int, int]) -> None:
        """If the last action started a navigation, wait for it and check the result."""
        started_before, done_before = mark
        # A navigation can start a little after the click/key event returns.
        grace = time.monotonic() + NAV_GRACE_S
        while self._nav_started == started_before and time.monotonic() < grace:
            await asyncio.sleep(0.02)
        started = self._nav_started - started_before
        if started == 0:
            return
        deadline = time.monotonic() + self.timeout_ms / 1000
        while self._nav_done - done_before < started and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        if self.politeness.blocked_navigations:
            url, reason = self.politeness.blocked_navigations[-1]
            if self.page.url != url:
                # The navigation we started was aborted by the route guard.
                self.politeness.blocked_navigations.clear()
                raise NavigationBlockedError(f"{url}: {reason}")
        try:
            await self.page.wait_for_load_state("domcontentloaded", timeout=self.timeout_ms)
        except Exception:
            pass
        self.politeness.note_navigation(self.page.url)
        await self._after_load(self._last_status, reload_url=self.page.url)

    async def _after_load(self, status: int | None, reload_url: str) -> None:
        """Back off and retry on 429/503, then check for a block page."""
        attempt = 0
        while status in (429, 503):
            delay = self.politeness.backoff_delay(attempt, self._last_retry_after)
            await self.politeness.sleep(delay)
            attempt += 1
            await self.politeness.wait_turn(reload_url)
            resp = await self.page.goto(reload_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            self.politeness.note_navigation(reload_url)
            status = resp.status if resp else None
            self._last_retry_after = resp.headers.get("retry-after") if resp else None
        await self.politeness.check_page(self.page, status)

    # ---- ops -------------------------------------------------------------

    def absolute(self, url: str) -> str:
        base = self.base_url or (self.page.url if self.page.url.startswith("http") else None)
        return urljoin(base, url) if base else url

    async def goto(self, url: str) -> str:
        url = self.absolute(url)
        await self.politeness.before_navigation(url)
        resp = await self.page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
        self.politeness.note_navigation(url)
        self._last_retry_after = resp.headers.get("retry-after") if resp else None
        await self._after_load(resp.status if resp else None, reload_url=url)
        return self.page.url

    async def _resolve(self, target: Target) -> Resolved:
        self.last_resolved = await resolve(self.page, target, timeout_ms=min(self.timeout_ms, 5000))
        return self.last_resolved

    async def click(self, target: Target) -> None:
        r = await self._resolve(target)
        handle = await r.locator.element_handle(timeout=self.timeout_ms)
        assert handle is not None
        await self.guard.check(self.page, handle, f"click {target.describe()}")
        await self.politeness.wait_turn(self.page.url)
        mark = self._mark()
        await r.locator.click(timeout=self.timeout_ms)
        await self._settle(mark)

    async def fill(self, target: Target, value: str) -> None:
        r = await self._resolve(target)
        await r.locator.fill(value, timeout=self.timeout_ms)

    async def select(self, target: Target, value: str) -> None:
        r = await self._resolve(target)
        try:
            await r.locator.select_option(value=value, timeout=self.timeout_ms)
        except Exception:
            await r.locator.select_option(label=value, timeout=self.timeout_ms)

    async def press(self, key: str, target: Target | None = None) -> None:
        if target is not None:
            r = await self._resolve(target)
            await r.locator.focus(timeout=self.timeout_ms)
        if key in ENTER_KEYS:
            focused = await self.page.evaluate_handle("() => document.activeElement")
            submitter = await focused.evaluate_handle(SUBMITTER_JS)
            if isinstance(submitter, ElementHandle):
                await self.guard.check(self.page, submitter, f"press {key}")
            await self.politeness.wait_turn(self.page.url)
        mark = self._mark()
        await self.page.keyboard.press(key)
        await self._settle(mark)

    async def wait(
        self,
        *,
        url: str | None = None,
        selector: str | None = None,
        text: str | None = None,
        load: str | None = None,
        timeout_ms: float | None = None,
    ) -> None:
        """Wait for a URL regex, a selector, some text, or a load state."""
        t = timeout_ms or self.timeout_ms
        if url:
            pattern = re.compile(url)
            await self.page.wait_for_url(lambda u: bool(pattern.search(u)), timeout=t)
        if selector:
            await self.page.locator(selector).first.wait_for(timeout=t)
        if text:
            await self.page.get_by_text(text).first.wait_for(timeout=t)
        if load:
            await self.page.wait_for_load_state(load, timeout=t)  # type: ignore[arg-type]

    async def extract(
        self,
        selector: str | None = None,
        *,
        target: Target | None = None,
        attr: str | None = None,
        limit: int = 50,
    ) -> list[str]:
        """Text (or an attribute) of every match, capped at `limit`."""
        if target is not None:
            loc = (await self._resolve(target)).locator
        elif selector:
            loc = self.page.locator(selector)
        else:
            raise ValueError("extract needs a selector or a target")
        if attr:
            vals = await loc.evaluate_all(
                "(els, a) => els.map((e) => e.getAttribute(a) || '')", attr
            )
        else:
            vals = await loc.evaluate_all(
                "(els) => els.map((e) => (e.innerText || e.textContent || '').replace(/\\s+/g, ' ').trim())"
            )
        return list(vals)[:limit]

    async def snapshot(self, **kw: object) -> Snapshot:
        return await take_snapshot(self.page, **kw)  # type: ignore[arg-type]
