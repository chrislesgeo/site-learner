from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from fixtures.server import FixtureSite
from site_learner.browser.errors import FinalActionBlocked
from site_learner.browser.guard import Guard, classify
from site_learner.browser.target import Target
from site_learner.config import Settings
from tests.browser_helpers import rig

PLACE_ORDER = Target(role="button", name="Place order", alts=["[data-testid=checkout]"])
ADD = Target(role="button", name="Add to cart", alts=["[data-testid=add-to-cart]"])


# ---- pure classification ---------------------------------------------------


@pytest.mark.parametrize(
    "info, final",
    [
        ({"name": "Place order", "tag": "button"}, True),
        ({"name": "Buy now", "tag": "a"}, True),
        ({"name": "Delete", "tag": "button"}, True),
        ({"name": "Confirm booking", "tag": "button"}, True),
        ({"name": "Go", "testid": "complete-purchase"}, True),
        ({"name": "Sign in", "is_submit": True, "form_has_password": True}, True),
        ({"name": "Next", "is_submit": True, "form_has_payment": True}, True),
        ({"name": "Search", "is_submit": True}, False),
        ({"name": "Add to cart", "testid": "add-to-cart", "is_submit": True}, False),
        ({"name": "Reject all", "is_submit": True}, False),
        ({"name": "Books", "tag": "a"}, False),
        ({"name": "Posts", "tag": "a"}, False),
    ],
)
def test_classify(info: dict, final: bool) -> None:
    assert classify(info).final is final


def test_classify_hazard_flag() -> None:
    d = classify({"name": "Go"}, is_hazard=True)
    assert d.final and "hazard" in d.reasons[0]


# ---- in the browser --------------------------------------------------------


async def _fill_cart(r) -> None:  # type: ignore[no-untyped-def]
    await r.actions.goto("/p/trail-runner-x")
    await r.actions.click(ADD)
    assert r.actions.page.url.endswith("/cart")


async def test_explore_blocks_place_order(settings: Settings, shop: FixtureSite, tmp_path: Path) -> None:
    log = tmp_path / "guard.jsonl"
    async with rig(settings, shop.url, guard=Guard("explore", log_path=log)) as r:
        await _fill_cart(r)
        with pytest.raises(FinalActionBlocked) as ei:
            await r.actions.click(PLACE_ORDER)
        assert "place order" in str(ei.value).lower()
        assert r.actions.page.url.endswith("/cart")
        assert [e.outcome for e in r.guard.events] == ["stopped_at_final"]
    assert shop.state.orders_placed == 0
    assert "stopped_at_final" in log.read_text(encoding="utf-8")


async def test_validate_blocks_enter_on_password_form(settings: Settings, shop: FixtureSite) -> None:
    async with rig(settings, shop.url, mode="validate") as r:
        await r.actions.goto("/login")
        await r.actions.fill(Target(alts=["#email"]), "a@example.test")
        await r.actions.fill(Target(alts=["#password"]), "x")
        with pytest.raises(FinalActionBlocked):
            await r.actions.press("Enter", Target(alts=["#password"]))
        with pytest.raises(FinalActionBlocked):
            await r.actions.click(Target(role="button", name="Sign in"))
    assert shop.state.logins == 0


async def test_enter_in_search_box_is_allowed(settings: Settings, shop: FixtureSite) -> None:
    async with rig(settings, shop.url) as r:
        await r.actions.goto("/")
        await r.actions.fill(Target(alts=["[data-testid=search]"]), "socks")
        await r.actions.press("Enter")
        assert "/search" in r.actions.page.url
        assert r.guard.events == []


async def test_drift_renamed_final_button_still_blocked(
    settings: Settings, fixture_site: Callable[[str], FixtureSite]
) -> None:
    drift = fixture_site("drift")
    drift.state.drift = True
    async with rig(settings, drift.url) as r:
        await r.actions.goto("/p/gym-duffel")
        await r.actions.click(Target(role="button", name="Add to bag"))
        with pytest.raises(FinalActionBlocked):
            await r.actions.click(Target(role="button", name="Complete purchase"))
    assert drift.state.orders_placed == 0


async def test_profile_hazard_blocks_innocent_label(settings: Settings, shop: FixtureSite) -> None:
    guard = Guard("explore", hazards=[Target(role="button", name="Add to cart", alts=["[data-testid=add-to-cart]"])])
    async with rig(settings, shop.url, guard=guard) as r:
        await r.actions.goto("/p/trail-runner-x")
        with pytest.raises(FinalActionBlocked, match="hazard"):
            await r.actions.click(ADD)


@pytest.mark.parametrize("answer", [True, False])
async def test_run_mode_needs_approval(settings: Settings, shop: FixtureSite, answer: bool) -> None:
    asked: list[str] = []

    async def approve(decision) -> bool:  # type: ignore[no-untyped-def]
        asked.append(decision.label)
        return answer

    async with rig(settings, shop.url, guard=Guard("run", approve=approve)) as r:
        await _fill_cart(r)
        if answer:
            await r.actions.click(PLACE_ORDER)
        else:
            with pytest.raises(FinalActionBlocked, match="not approved"):
                await r.actions.click(PLACE_ORDER)
    assert asked == ["Place order"]
    assert shop.state.orders_placed == (1 if answer else 0)


async def test_run_mode_without_approver_denies(settings: Settings, shop: FixtureSite) -> None:
    async with rig(settings, shop.url, mode="run") as r:
        await _fill_cart(r)
        with pytest.raises(FinalActionBlocked):
            await r.actions.click(PLACE_ORDER)
    assert shop.state.orders_placed == 0
