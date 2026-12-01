"""Politeness: allowlist, robots.txt, rate limit, page budget, backoff, block pages.

One `Politeness` object per run. It is checked before every navigation and
after every page load. After a block page is seen the run is stopped for good.
"""

from __future__ import annotations

import asyncio
import re
import time
import urllib.error
import urllib.request
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from playwright.async_api import Page

from site_learner.browser.dom_js import BLOCK_PROBE_JS
from site_learner.browser.errors import (
    BlockedError,
    BudgetExceededError,
    NotAllowedError,
    RobotsDisallowedError,
    RunStoppedError,
    TooManyRetriesError,
)
from site_learner.config import Allowlist, PolitenessRules

USER_AGENT_TOKEN = "site-learner"  # used only for robots.txt matching; UA itself is never spoofed

BLOCK_TEXT_RE = re.compile(
    r"verify (that )?you are (a )?human|are you a robot|unusual traffic|complete the captcha|"
    r"\bcaptcha\b|checking your browser|attention required|access denied|request blocked|"
    r"just a moment\.\.\.",
    re.IGNORECASE,
)


@dataclass
class BlockReport:
    url: str
    reason: str


def detect_block(title: str, text: str, captcha_widget: bool, status: int | None) -> str | None:
    """Pure check: returns a reason if this looks like a CAPTCHA / block page."""
    if captcha_widget:
        return "captcha widget on page"
    m = BLOCK_TEXT_RE.search(title) or BLOCK_TEXT_RE.search(text[:3000])
    if m:
        return f"block text: {m.group(0)!r}"
    if status in (401, 403) and len(text) < 2000:
        return f"HTTP {status} with a short page"
    return None


class Politeness:
    def __init__(
        self,
        rules: PolitenessRules,
        allowlist: Allowlist,
        *,
        budget: int | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.rules = rules
        self.allowlist = allowlist
        self.budget = budget if budget is not None else rules.max_pages_per_run
        self.clock = clock
        self.sleep = sleep
        self.pages_used = 0
        self.stopped: BlockReport | None = None
        self.blocked_navigations: list[tuple[str, str]] = []
        self._last_nav: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser | None] = {}
        self._robots_lock = asyncio.Lock()

    # ---- checks ----------------------------------------------------------

    def check_allowed(self, url: str) -> None:
        if not self.allowlist.is_allowed(url):
            raise NotAllowedError(f"{urlsplit(url).hostname} is not on the allowlist")

    async def _robots_for(self, url: str) -> RobotFileParser | None:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        async with self._robots_lock:
            if origin not in self._robots:
                self._robots[origin] = await asyncio.to_thread(_fetch_robots, origin)
            return self._robots[origin]

    async def check_robots(self, url: str) -> None:
        if not self.rules.respect_robots:
            return
        rp = await self._robots_for(url)
        if rp is not None and not rp.can_fetch(USER_AGENT_TOKEN, url):
            raise RobotsDisallowedError(f"robots.txt disallows {urlsplit(url).path}")

    async def url_permitted(self, url: str) -> str | None:
        """None if the URL may be loaded, else the reason it may not."""
        try:
            self.check_allowed(url)
            await self.check_robots(url)
        except (NotAllowedError, RobotsDisallowedError) as e:
            return str(e)
        return None

    def _ensure_running(self) -> None:
        if self.stopped:
            raise RunStoppedError(f"run stopped after block page at {self.stopped.url}: {self.stopped.reason}")

    async def before_navigation(self, url: str) -> None:
        """Everything that must hold before loading `url`. Waits for the rate limit."""
        self._ensure_running()
        self.check_allowed(url)
        await self.check_robots(url)
        if self.pages_used >= self.budget:
            raise BudgetExceededError(f"page budget of {self.budget} used up")
        await self.wait_turn(url)

    async def wait_turn(self, url: str) -> None:
        """Rate limit: at most one navigation per min_interval_s per host."""
        self._ensure_running()
        host = urlsplit(url).hostname or ""
        last = self._last_nav.get(host)
        if last is not None:
            wait = self.rules.min_interval_s - (self.clock() - last)
            if wait > 0:
                await self.sleep(wait)
        self._last_nav[host] = self.clock()

    def note_navigation(self, url: str) -> None:
        self.pages_used += 1
        self._last_nav[urlsplit(url).hostname or ""] = self.clock()

    def backoff_delay(self, attempt: int, retry_after: str | None) -> float:
        """Delay before retry number `attempt` (0-based) after a 429/503."""
        if attempt >= self.rules.max_retries:
            raise TooManyRetriesError(f"still throttled after {attempt} retries")
        if retry_after and retry_after.strip().isdigit():
            delay = float(retry_after.strip())
        else:
            delay = self.rules.backoff_initial_s * (2**attempt)
        return min(delay, self.rules.backoff_max_s)

    async def check_page(self, page: Page, status: int | None) -> None:
        """Stop the run if the loaded page is a CAPTCHA / block page."""
        try:
            probe = await page.evaluate(BLOCK_PROBE_JS)
        except Exception:
            return
        reason = detect_block(probe["title"], probe["text"], probe["captcha_widget"], status)
        if reason:
            self.stopped = BlockReport(page.url, reason)
            raise BlockedError(f"block page at {page.url}: {reason}")


def _fetch_robots(origin: str) -> RobotFileParser | None:
    """None means 'no rules' (allow all). Server errors mean 'disallow all'."""
    rp = RobotFileParser()
    req = urllib.request.Request(origin + "/robots.txt", headers={"User-Agent": USER_AGENT_TOKEN})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            rp.parse(r.read().decode("utf-8", errors="replace").splitlines())
            return rp
    except urllib.error.HTTPError as e:
        if 400 <= e.code < 500:
            return None
        rp.parse(["User-agent: *", "Disallow: /"])
        return rp
    except (urllib.error.URLError, TimeoutError, OSError):
        rp.parse(["User-agent: *", "Disallow: /"])
        return rp
