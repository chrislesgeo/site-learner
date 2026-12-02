"""Human pace (CLAUDE.md hard rule 7, SPEC §4.6 / §6.2).

One Pacer per run. The executor awaits `wait_slot()` before anything that may
navigate (goto, click, Enter, select); the driver's relay gate calls
`check_navigation()` as a backstop and refuses a navigation that comes too
soon; the driver calls `note_navigation()` for every main-frame commit, so
navigations started by clicks count too.

The clock and sleep are injectable so tests can check the gaps without
waiting for them.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable

from brain.config import PolitenessRules


class PacingError(Exception):
    code = "pacing"


class TooFast(PacingError):
    code = "too_fast"


class PageBudgetExceeded(PacingError):
    code = "page_budget_exceeded"


class Pacer:
    def __init__(
        self,
        rules: PolitenessRules,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        margin_s: float = 0.1,
    ) -> None:
        self.rules = rules
        # Wait a little longer than the minimum: the extension checks the interval on
        # its own clock, and timers can wake a few ms early.
        self.margin_s = margin_s
        self.clock = clock
        self.sleep = sleep
        self.last_navigation: float | None = None
        self.pages = 0
        self.waited_s = 0.0
        self.backoffs: list[float] = []
        self.navigation_times: list[float] = []  # commit times, for tests and traces

    def _remaining(self) -> float:
        if self.last_navigation is None:
            return 0.0
        return max(0.0, self.last_navigation + self.rules.min_interval_s - self.clock())

    def _check_budget(self) -> None:
        if self.pages >= self.rules.max_pages_per_run:
            raise PageBudgetExceeded(f"page budget of {self.rules.max_pages_per_run} pages used up")

    async def wait_slot(self) -> None:
        """Wait until the next navigation is allowed. Raises PageBudgetExceeded."""
        self._check_budget()
        wait = self._remaining()
        if wait > 0:
            wait += self.margin_s
            self.waited_s += wait
            await self.sleep(wait)

    def check_navigation(self) -> None:
        """Relay-side check: refuse (don't wait) when a navigation comes too soon."""
        self._check_budget()
        wait = self._remaining()
        if wait > 1e-6:
            raise TooFast(f"navigation {wait:.2f}s too soon (min interval {self.rules.min_interval_s}s)")

    def note_navigation_command(self) -> None:
        """A navigation command was sent (the commit, counted later, may lag)."""
        self.last_navigation = self.clock()

    def note_navigation(self) -> None:
        """A main-frame navigation committed."""
        self.last_navigation = self.clock()
        self.navigation_times.append(self.last_navigation)
        self.pages += 1

    async def backoff(self, attempt: int) -> bool:
        """After a 429/503: sleep before retry number `attempt` (0-based). False when out of retries."""
        if attempt >= self.rules.max_retries:
            return False
        delay = min(self.rules.backoff_initial_s * 2**attempt, self.rules.backoff_max_s)
        self.backoffs.append(delay)
        await self.sleep(delay)
        return True


class FakeClock:
    """Test clock: `sleep` advances time instantly and records each gap."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.now += s
        await asyncio.sleep(0)
