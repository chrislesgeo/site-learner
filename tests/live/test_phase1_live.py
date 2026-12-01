"""Phase 1 live checks against the toscrape.com sandboxes.

Run only on request:  uv run pytest -m live -k phase1
About 12 page loads in total, 2 s apart (default politeness). No model calls.
"""

from __future__ import annotations

import time

import pytest

from site_learner.browser.errors import FinalActionBlocked
from site_learner.browser.politeness import Politeness
from site_learner.browser.router import choose_engine
from site_learner.browser.target import Target
from site_learner.config import Settings
from tests.browser_helpers import rig

pytestmark = pytest.mark.live

BOOKS = "https://books.toscrape.com"
QUOTES = "https://quotes.toscrape.com"


def _pol(settings: Settings, host: str, budget: int = 8) -> Politeness:
    return Politeness(settings.politeness.for_domain(host), settings.allowlist, budget=budget)


async def test_books_snapshot_and_navigation(settings: Settings) -> None:
    pol = _pol(settings, "books.toscrape.com")
    async with rig(settings, BOOKS, politeness=pol) as r:
        await r.actions.goto("/")
        snap = await r.actions.snapshot()
        assert "All products" in snap.title
        assert len(await r.actions.extract("article.product_pod h3 a")) == 20
        assert snap.find(role="link", name="Travel")

        # category link, then an item page, via clicks
        await r.actions.click(Target(role="link", name="Travel", alts=["a[href*='travel_2']"]))
        assert "travel_2" in r.actions.page.url
        await r.actions.click(Target(alts=["article.product_pod h3 a"]))
        assert (await r.actions.extract(".product_main h1"))[0]
        assert await r.actions.extract(".product_main .price_color")
    assert pol.pages_used == 3
    assert pol.stopped is None


async def test_rate_limit_and_robots_on_live_site(settings: Settings) -> None:
    pol = _pol(settings, "quotes.toscrape.com", budget=3)
    assert pol.rules.min_interval_s >= 2.0
    async with rig(settings, QUOTES, politeness=pol) as r:
        t0 = time.monotonic()
        await r.actions.goto("/")
        await r.actions.click(Target(role="link", name="Next →", alts=["li.next a"]))
        assert "/page/2/" in r.actions.page.url
        assert time.monotonic() - t0 >= 2.0  # second load waited its turn
        assert await pol.url_permitted(QUOTES + "/page/3/") is None  # no robots.txt: allowed


async def test_guard_refuses_live_login_submit(settings: Settings) -> None:
    pol = _pol(settings, "quotes.toscrape.com", budget=2)
    async with rig(settings, QUOTES, politeness=pol, mode="explore") as r:
        await r.actions.goto("/login")
        await r.actions.fill(Target(alts=["#username"]), "learner")
        await r.actions.fill(Target(alts=["#password"]), "not-a-real-password")
        with pytest.raises(FinalActionBlocked, match="password"):
            await r.actions.click(Target(role="button", name="Login", alts=["input[type=submit]"]))
        with pytest.raises(FinalActionBlocked):
            await r.actions.press("Enter", Target(alts=["#password"]))
        assert r.actions.page.url.endswith("/login")
        snap = await r.actions.snapshot()
        assert "not-a-real-password" not in snap.model_dump_json()
    assert [e.outcome for e in r.guard.events] == ["stopped_at_final", "stopped_at_final"]


async def test_router_on_live_site(settings: Settings) -> None:
    choice = await choose_engine(
        BOOKS + "/",
        [BOOKS + "/catalogue/a-light-in-the-attic_1000/index.html"],
        politeness=_pol(settings, "books.toscrape.com", budget=4),
    )
    # Lightpanda is deferred, so Chromium is expected either way; the reason says why.
    assert choice.engine == "chromium"
    print(f"\nrouter: {choice.engine} ({choice.reason}); layout features: {choice.layout_features}")
