from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from fixtures.server import FixtureSite
from site_learner.browser.politeness import Politeness
from site_learner.browser.router import (
    EngineChoice,
    choose_engine,
    decide,
    record_engine_choice,
    text_recall,
)
from site_learner.config import Settings


def _pol(settings: Settings) -> Politeness:
    return Politeness(settings.politeness.for_domain("127.0.0.1"), settings.allowlist)


def test_text_recall() -> None:
    assert text_recall("Trail Runner X costs 89", "trail runner x costs 89 dollars") == 1.0
    assert text_recall("a b c d", "a b") == 0.5
    assert text_recall("", "anything") == 1.0


def test_decide() -> None:
    assert decide(layout_features=["hover menu: x"], lightpanda_up=True, recall=1.0).engine == "chromium"
    assert decide(layout_features=[], lightpanda_up=False, recall=None).engine == "chromium"
    lp = decide(layout_features=[], lightpanda_up=True, recall=0.97)
    assert lp.engine == "lightpanda" and lp.reason == "text recall 0.97 vs chromium"
    assert decide(layout_features=[], lightpanda_up=True, recall=0.85).engine == "chromium"


async def test_hover_menu_routes_to_chromium(
    settings: Settings, fixture_site: Callable[[str], FixtureSite]
) -> None:
    site = fixture_site("hover_menu")
    choice = await choose_engine(site.url, [site.url + "/products/lamps"], politeness=_pol(settings),
                                 lightpanda_up=True)
    assert choice.engine == "chromium"
    assert "hover" in choice.reason
    assert choice.layout_features


async def test_shop_has_no_layout_features(settings: Settings, shop: FixtureSite) -> None:
    choice = await choose_engine(shop.url, [shop.url + "/search?q=bag"], politeness=_pol(settings),
                                 lightpanda_up=False)
    assert choice.layout_features == []
    assert choice.engine == "chromium" and choice.reason == "lightpanda not available"


def test_record_engine_choice(tmp_path: Path) -> None:
    p = tmp_path / "sites" / "x" / "profile.json"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"domain": "x", "engine": "lightpanda"}), encoding="utf-8")
    record_engine_choice(p, EngineChoice("chromium", "needs layout (hover menu)"))
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data == {"domain": "x", "engine": "chromium", "engine_reason": "needs layout (hover menu)"}
