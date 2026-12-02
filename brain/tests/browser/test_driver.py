"""DirectCdpDriver in Chromium: allowlist, isolated world, helpers with real layout."""

import pytest

from brain.drivers.gate import FinalActionBlocked, NotAllowed, PasswordField, RunPaused

from .conftest import minimal_site


async def test_rejects_runtime_evaluate_from_the_executor(open_site):
    h = await open_site("shop")
    await h.goto("/")
    for method in ("Runtime.evaluate", "Runtime.callFunctionOn", "Page.captureScreenshot", "Network.enable",
                   "Emulation.setUserAgentOverride", "Page.createIsolatedWorld", "DOM.setFileInputFiles"):
        with pytest.raises(NotAllowed):
            await h.driver.send(method, {"expression": "document.cookie"})
    assert {b["method"] for b in h.run.blocked} >= {"Runtime.evaluate", "Page.captureScreenshot"}
    with pytest.raises(NotAllowed):
        await h.driver.helper("evaluate", code="1+1")


async def test_helpers_run_in_an_isolated_world(open_site):
    h = await open_site("shop")
    await h.goto("/")
    st = await h.driver.helper("pageState", site={})
    assert st["url"] == h.url + "/" and st["http_status"] == 200
    page = h.driver._page_for_tests  # the page's own (main) world: no helpers there
    assert await page.evaluate("typeof window.SiteLearnerHelpers") == "undefined"
    # the world is rebuilt after a navigation
    await h.goto("/cart")
    assert (await h.driver.helper("pageState", site={}))["path"] == "/cart"


async def test_resolve_has_real_layout(open_site):
    h = await open_site("shop")
    await h.goto("/p/trail-runner-x")
    r = await h.driver.helper("resolve", target={"role": "button", "name": "Add to cart"})
    m = r["locators"][0]["matches"][0]
    assert m["visible"] and m["in_viewport"] and m["hit_ok"] is True
    assert m["rect"]["width"] > 10 and m["rect"]["height"] > 5


async def test_hover_menu_opens_on_mouse_move(open_site):
    h = await open_site("hover_menu")
    await h.goto("/")
    lamps = {"role": "link", "name": "Lamps"}
    assert (await h.driver.helper("resolve", target=lamps))["locators"][0]["visible_count"] == 0
    menu = (await h.driver.helper("resolve", target={"alts": ["[data-testid=menu-products] > span"]}))
    r = menu["locators"][0]["matches"][0]["rect"]
    await h.driver.hover(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2)
    assert (await h.driver.helper("resolve", target=lamps))["locators"][0]["visible_count"] == 1


async def test_shadow_search_box_resolves(open_site):
    h = await open_site("shadow")
    await h.goto("/")
    r = await h.driver.helper("resolve", target={
        "role": "searchbox", "name": "Search lamps", "alts": ["[data-testid=shadow-search]", "#q"]})
    assert [loc["visible_count"] for loc in r["locators"]] == [1, 1, 1]
    st = await h.driver.helper("pageState", site=h.executor._site_args)
    assert st["page_type"] == "home"


async def test_hit_test_classifies_with_real_hit_testing(open_site):
    h = await open_site("shop")
    assert (await h.skill("search_products", {"query": "socks"})).ok
    assert (await h.skill("open_item", {"item_name": "Wool Hiking Socks"})).ok
    assert (await h.skill("add_to_cart")).ok
    r = await h.driver.helper("resolve", target={"alts": ["[data-testid=checkout]"]})
    rect = r["locators"][0]["matches"][0]["rect"]
    x, y = rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2
    hit = await h.driver.helper("hitTest", x=x, y=y, hazards=h.run.hazards)
    assert hit["name"] == "Place order" and hit["final"] and hit["hazard"]
    # the relay guard blocks the press even when the executor is bypassed
    with pytest.raises(FinalActionBlocked):
        await h.driver.click(x, y)
    assert h.state.orders_placed == 0


async def test_http_status_from_navigation_timing(open_site):
    h = await open_site("shop")
    h.state.fail_next.append(503)
    await h.goto("/")
    assert (await h.driver.helper("pageState", site={}))["http_status"] == 503


async def test_insert_text_refused_in_password_field(open_site):
    h = await open_site("shop")
    await h.goto("/login")
    r = await h.driver.helper("resolve", target={"alts": ["#password"]})
    rect = r["locators"][0]["matches"][0]["rect"]
    await h.driver.click(rect["x"] + 5, rect["y"] + rect["height"] / 2)
    assert (await h.driver.helper("focusInfo"))["is_password"]
    with pytest.raises(PasswordField):
        await h.driver.insert_text("hunter2")


async def test_leaving_the_granted_origin_pauses_the_run(open_site):
    h = await open_site("off_origin", library=minimal_site("off-origin.fixture.test", {}))
    await h.goto("/")
    r = await h.driver.helper("resolve", target={"alts": ["[data-testid=leave]"]})
    rect = r["locators"][0]["matches"][0]["rect"]
    await h.pacer.wait_slot()
    await h.driver.click(rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2)
    await h.driver.wait_event("Page.frameNavigated", 5)
    assert h.driver.paused == "off_origin"
    with pytest.raises(RunPaused):
        await h.driver.send("Page.navigate", {"url": h.url + "/"})


async def test_counts_relay_calls_and_bytes(open_site):
    h = await open_site("shop")
    await h.goto("/")
    calls, nbytes = h.driver.relay_calls, h.driver.bytes
    await h.driver.helper("snapshot", max_items=20)
    assert h.driver.relay_calls == calls + 1 and h.driver.bytes > nbytes


async def test_text_locator_matches_text_split_over_blocks(open_site):
    h = await open_site("hover_menu")
    await h.goto("/cards")
    r = await h.driver.helper("resolve", target={"alts": ["text=Brightwell Brass Desk Lamp", "text=Brightwell"]})
    assert [loc["visible_count"] for loc in r["locators"]] == [1, 2]
    assert r["locators"][0]["matches"][0]["tag"] == "a"
    rows = await h.driver.helper("read", list="li", fields={"name": {"selector": "a"}})
    assert rows["rows"][0]["name"] == "Brightwell Brass Desk Lamp"


async def test_tracks_same_document_navigations(open_site):
    h = await open_site("hover_menu")
    await h.goto("/")
    page = h.driver._page_for_tests  # the site itself calls pushState
    await page.evaluate("history.pushState({}, '', '/products/lamps?x=1')")
    await page.wait_for_timeout(100)
    assert await h.driver.current_url() == h.url + "/products/lamps?x=1"
    assert h.driver.navigation_log[-1]["kind"] == "same_document"
