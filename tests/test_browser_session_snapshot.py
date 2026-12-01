from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from fixtures.server import FixtureSite
from site_learner.browser.session import lightpanda_available
from site_learner.browser.target import Target
from site_learner.config import Settings
from tests.browser_helpers import rig

ENGINES = [
    "chromium",
    pytest.param(
        "lightpanda",
        marks=pytest.mark.skipif(not lightpanda_available(), reason="Lightpanda not running (deferred)"),
    ),
]


@pytest.mark.parametrize("engine", ENGINES)
async def test_snapshot_lists_interactive_elements(settings: Settings, shop: FixtureSite, engine: str) -> None:
    async with rig(settings, shop.url, engine=engine) as r:  # type: ignore[arg-type]
        await r.actions.goto("/search?q=running")
        snap = await r.actions.snapshot()

    assert snap.title.startswith("Search: running")
    search = snap.find(role="searchbox", name="Search")
    assert len(search) == 1 and search[0].testid == "search" and search[0].value == "running"
    sort = snap.find(testid="sort")[0]
    assert sort.role == "combobox" and sort.name == "Sort by"
    assert [o.value for o in sort.options or []] == ["relevance", "price_asc", "price_desc"]
    assert snap.find(role="button", name="Reject all")
    assert any(e.role == "link" and e.href.startswith("/p/") for e in snap.elements)
    # refs are short and unique
    refs = [e.ref for e in snap.elements]
    assert len(refs) == len(set(refs)) and all(r.startswith("e") for r in refs)
    rendered = snap.render()
    assert '[%s] searchbox "Search"' % search[0].ref in rendered


async def test_refs_are_stable_across_snapshots(settings: Settings, shop: FixtureSite) -> None:
    async with rig(settings, shop.url) as r:
        await r.actions.goto("/")
        a = await r.actions.snapshot()
        b = await r.actions.snapshot()
        assert [(e.ref, e.name) for e in a.elements] == [(e.ref, e.name) for e in b.elements]
        # a ref can be used as a target
        ref = a.find(role="searchbox")[0].ref
        await r.actions.fill(Target(ref=ref), "socks")
        assert (await r.actions.snapshot()).by_ref(ref).value == "socks"  # type: ignore[union-attr]


async def test_snapshot_never_exposes_password(settings: Settings, shop: FixtureSite) -> None:
    secret = "hunter2-super-secret"
    async with rig(settings, shop.url) as r:
        await r.actions.goto("/login")
        await r.actions.fill(Target(alts=["#email"]), "someone@example.test")
        await r.actions.fill(Target(alts=["#password"]), secret)
        snap = await r.actions.snapshot()
    pw = next(e for e in snap.elements if e.type == "password")
    assert pw.sensitive and pw.value is None and pw.name == "Password"
    assert snap.has_password_field
    dumped = snap.model_dump_json() + snap.render()
    assert secret not in dumped
    assert "value=<hidden>" in snap.render()


async def test_snapshot_caps_text(settings: Settings, shop: FixtureSite) -> None:
    async with rig(settings, shop.url) as r:
        await r.actions.goto("/search")
        snap = await r.actions.snapshot(max_text=100)
    assert len(snap.text) == 100 and snap.truncated


async def test_hidden_elements_excluded_by_default(
    settings: Settings, fixture_site: Callable[[str], FixtureSite]
) -> None:
    site = fixture_site("hover_menu")
    async with rig(settings, site.url) as r:
        await r.actions.goto("/")
        visible = await r.actions.snapshot()
        everything = await r.actions.snapshot(include_hidden=True)
    assert not visible.find(name="Lamps")
    lamps = everything.find(name="Lamps")
    assert lamps and not lamps[0].visible


async def test_chromium_blocks_images(settings: Settings, shop: FixtureSite) -> None:
    async with rig(settings, shop.url) as r:
        await r.actions.goto("/")
        assert any(u.endswith("/logo.png") for u in r.session.blocked_requests)
    assert not any("/logo.png" in p for p in shop.state.paths)

    async with rig(settings, shop.url, block_resources=False) as r:
        await r.actions.goto("/")
        await r.session.page.wait_for_load_state("load")
    assert any("/logo.png" in p for p in shop.state.paths)


async def test_storage_state_is_loaded(settings: Settings, shop: FixtureSite, tmp_path: Path) -> None:
    host = urlsplit(shop.url).hostname
    state = {
        "cookies": [{"name": "consent", "value": "essential", "domain": host, "path": "/",
                     "expires": -1, "httpOnly": False, "secure": False, "sameSite": "Lax"}],
        "origins": [],
    }
    path = tmp_path / "state.json"
    path.write_text(json.dumps(state), encoding="utf-8")
    async with rig(settings, shop.url, storage_state=path) as r:
        await r.actions.goto("/")
        snap = await r.actions.snapshot()
    assert not snap.find(name="Reject all")
