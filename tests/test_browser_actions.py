from __future__ import annotations

import pytest

from fixtures.server import FixtureSite
from site_learner.browser.errors import LocatorNotFoundError
from site_learner.browser.target import Target
from site_learner.config import Settings
from tests.browser_helpers import rig

SEARCH = Target(role="searchbox", name="Search", alts=["[data-testid=search]", "input[name=q]"])


async def test_search_flow_fill_press_select_click_extract(settings: Settings, shop: FixtureSite) -> None:
    async with rig(settings, shop.url) as r:
        a = r.actions
        await a.goto("/")
        await a.click(Target(role="button", name="Reject all", alts=["#reject"]))
        assert not await a.page.locator("#cookie-banner").count()

        await a.fill(SEARCH, "running")
        await a.press("Enter")
        assert "/search?q=running" in a.page.url

        await a.select(Target(role="combobox", name="Sort by", alts=["[data-testid=sort]"]), "price_asc")
        await a.click(Target(role="button", name="Apply"))
        assert "sort=price_asc" in a.page.url

        names = await a.extract("[data-testid=result] a")
        prices = [float(p.lstrip("$")) for p in await a.extract("[data-testid=result] .price")]
        hrefs = await a.extract("[data-testid=result] a", attr="href")
    assert "Trail Runner X" in names
    assert prices == sorted(prices) and len(prices) >= 3
    assert all(h.startswith("/p/") for h in hrefs)


async def test_select_by_label(settings: Settings, shop: FixtureSite) -> None:
    async with rig(settings, shop.url) as r:
        await r.actions.goto("/search")
        await r.actions.select(Target(alts=["[data-testid=sort]"]), "Price: high to low")
        assert await r.actions.page.locator("[data-testid=sort]").input_value() == "price_desc"


async def test_locator_falls_back_to_alternates(settings: Settings, shop: FixtureSite) -> None:
    broken = Target(role="searchbox", name="Look for stuff", alts=["#nope", "[data-testid=search]"])
    async with rig(settings, shop.url) as r:
        await r.actions.goto("/")
        await r.actions.fill(broken, "socks")
        assert r.actions.last_resolved is not None
        assert r.actions.last_resolved.used == "[data-testid=search]"
        assert r.actions.last_resolved.index == 2


async def test_regex_name(settings: Settings, shop: FixtureSite) -> None:
    async with rig(settings, shop.url) as r:
        await r.actions.goto("/p/day-pack-20l")
        await r.actions.click(Target(role="button", name="/add to cart/i"))
        assert r.actions.page.url.endswith("/cart")
        assert "Day Pack 20L" in (await r.actions.extract("[data-testid=cart-line]"))[0]


async def test_missing_target_raises(settings: Settings, shop: FixtureSite) -> None:
    async with rig(settings, shop.url) as r:
        r.actions.timeout_ms = 500
        await r.actions.goto("/")
        with pytest.raises(LocatorNotFoundError):
            await r.actions.click(Target(role="button", name="Does not exist", alts=["#nope"]))


async def test_wait_ops(settings: Settings, shop: FixtureSite) -> None:
    async with rig(settings, shop.url) as r:
        await r.actions.goto("/search?q=bag")
        await r.actions.wait(url=r"/search\?q=bag", selector="[data-testid=result]", text="results", load="load")
