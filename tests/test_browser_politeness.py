from __future__ import annotations

from collections.abc import Callable

import pytest

from fixtures.server import FixtureSite
from site_learner.browser.errors import (
    BlockedError,
    BudgetExceededError,
    NavigationBlockedError,
    NotAllowedError,
    RobotsDisallowedError,
    RunStoppedError,
    TooManyRetriesError,
)
from site_learner.browser.politeness import Politeness, detect_block
from site_learner.browser.target import Target
from site_learner.config import Allowlist, PolitenessRules, Settings
from tests.browser_helpers import rig


def _pol(settings: Settings, **rules: object) -> Politeness:
    base = settings.politeness.for_domain("127.0.0.1").model_copy(update=rules)
    return Politeness(base, settings.allowlist)


# ---- pure ------------------------------------------------------------------


def test_detect_block() -> None:
    assert detect_block("Just a moment...", "", False, 200)
    assert detect_block("Shop", "Please verify you are human to continue", False, 200)
    assert detect_block("Shop", "", True, 200)
    assert detect_block("Forbidden", "nope", False, 403)
    assert detect_block("Running shoes", "Trail Runner X $89.00", False, 200) is None


async def test_rate_limit_waits_between_navigations() -> None:
    now = [100.0]
    slept: list[float] = []

    async def fake_sleep(s: float) -> None:
        slept.append(s)
        now[0] += s

    pol = Politeness(PolitenessRules(min_interval_s=2.0, respect_robots=False),
                     Allowlist.model_validate({"domains": [{"domain": "example.test", "reason": "t"}]}),
                     clock=lambda: now[0], sleep=fake_sleep)
    await pol.wait_turn("https://example.test/a")
    now[0] += 0.5
    await pol.wait_turn("https://example.test/b")
    await pol.wait_turn("https://other.example.test/b")  # other host: separate clock
    assert slept == [pytest.approx(1.5)]


def test_backoff_delay() -> None:
    pol = Politeness(PolitenessRules(backoff_initial_s=5, backoff_max_s=30, max_retries=3),
                     Allowlist())
    assert pol.backoff_delay(0, None) == 5
    assert pol.backoff_delay(1, None) == 10
    assert pol.backoff_delay(2, None) == 20
    assert pol.backoff_delay(0, "7") == 7
    assert pol.backoff_delay(0, "999") == 30
    with pytest.raises(TooManyRetriesError):
        pol.backoff_delay(3, None)


# ---- in the browser --------------------------------------------------------


async def test_not_allowlisted_is_refused_before_loading(settings: Settings, shop: FixtureSite) -> None:
    async with rig(settings, shop.url) as r:
        with pytest.raises(NotAllowedError):
            await r.actions.goto("https://example.com/")


async def test_robots_disallowed_goto_and_click(settings: Settings, shop: FixtureSite) -> None:
    async with rig(settings, shop.url) as r:
        with pytest.raises(RobotsDisallowedError):
            await r.actions.goto("/admin")
        # a link to /admin is aborted by the route guard too
        await r.actions.goto("/")
        await r.session.page.evaluate(
            "() => { const a = document.createElement('a'); a.href = '/admin'; a.id = 'adm';"
            " a.textContent = 'Admin'; document.body.prepend(a); }"
        )
        with pytest.raises(NavigationBlockedError):
            await r.actions.click(Target(alts=["#adm"]))
    assert not any("/admin" in p for p in shop.state.paths)


async def test_page_budget(settings: Settings, shop: FixtureSite) -> None:
    async with rig(settings, shop.url, budget=3) as r:
        await r.actions.goto("/")
        await r.actions.goto("/search?q=a")
        await r.actions.click(Target(role="link", name="Cart (0)"))  # click navigation counts too
        assert r.politeness.pages_used == 3
        with pytest.raises(BudgetExceededError):
            await r.actions.goto("/search?q=b")


async def test_backoff_on_503_then_429(settings: Settings, shop: FixtureSite) -> None:
    slept: list[float] = []

    async def fake_sleep(s: float) -> None:
        slept.append(s)

    pol = _pol(settings, backoff_initial_s=1.0, max_retries=3)
    pol.sleep = fake_sleep
    shop.state.fail_next = [503, 429]
    async with rig(settings, shop.url, politeness=pol) as r:
        await r.actions.goto("/search?q=bag")
        assert "Results for" in await r.session.page.title() or await r.actions.extract("[data-testid=result]")
    assert len(slept) >= 2  # one backoff per throttled response (plus any rate-limit waits)


async def test_backoff_gives_up(settings: Settings, shop: FixtureSite) -> None:
    pol = _pol(settings, backoff_initial_s=0.0, max_retries=2)
    shop.state.fail_next = [429, 429, 429, 429]
    async with rig(settings, shop.url, politeness=pol) as r:
        with pytest.raises(TooManyRetriesError):
            await r.actions.goto("/")


async def test_block_page_stops_the_run(
    settings: Settings, fixture_site: Callable[[str], FixtureSite]
) -> None:
    site = fixture_site("blocked")
    site.state.block_after = 2
    async with rig(settings, site.url) as r:
        await r.actions.goto("/")
        await r.actions.goto("/page1")
        with pytest.raises(BlockedError):
            await r.actions.click(Target(role="link", name="Home"))  # 3rd request: CAPTCHA
        assert r.politeness.stopped is not None
        requests_at_stop = site.state.requests
        with pytest.raises(RunStoppedError):
            await r.actions.goto("/page2")
    assert site.state.requests == requests_at_stop
