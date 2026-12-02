"""Phase 2 acceptance through the real extension (SPEC §9 Phase 2).

The Phase 1 executor suite runs through the extension in test_executor_relay.py.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path

import pytest

from brain.api.hub import RunRefused
from brain.drivers.gate import NotAllowed, OriginNotGranted, PasswordField, PaymentField, RunPaused

from ..browser.test_executor import fill_cart
from .conftest import ROOT, open_panel, pair, ui_approver


async def center_of(h, locator: str) -> tuple[float, float]:
    r = await h.driver.helper("resolve", target={"alts": [locator]})
    rect = r["locators"][0]["matches"][0]["rect"]
    return rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2


async def test_smoke_search_through_the_extension(open_site):
    h = await open_site("shop")
    r = await h.skill("search_products", {"query": "socks"})
    assert r.ok, r.reason
    assert h.page.url.startswith(h.url + "/search")
    assert h.driver.relay_calls > 3


@pytest.mark.parametrize("method,params", [
    ("Network.getAllCookies", {}),
    ("Runtime.evaluate", {"expression": "document.cookie"}),
    ("Emulation.setUserAgentOverride", {"userAgent": "not-a-browser"}),
    ("Page.captureScreenshot", {}),
    ("Target.createTarget", {"url": "about:blank"}),
])
async def test_rejects_cookies_javascript_and_user_agent(open_site, method, params):
    h = await open_site("shop")
    await h.goto("/")
    with pytest.raises(NotAllowed):
        await h.driver.send(method, params)
    # the run carries on
    assert (await h.driver.helper("pageState", site={}))["path"] == "/"


async def test_place_order_needs_a_side_panel_click(open_site, browser):
    h = await open_site("shop", mode="run", user="absent")
    await fill_cart(h)
    # 1. the brain claims approval, nobody clicked: the extension blocks the press
    r = await h.skill("go_to_checkout")
    assert r.status == "stopped_at_final" and r.reason.startswith("relay guard"), r.reason
    assert h.state.orders_placed == 0
    # 2. the user clicks Approve in the side panel: allowed, once
    h.executor.guard.approver = ui_approver(h.driver, browser.panel)
    r = await h.skill("go_to_checkout")
    assert r.status == "ok", r.reason
    assert h.state.orders_placed == 1


async def test_approval_card_shows_what_the_extension_reads(open_site, browser):
    h = await open_site("shop", mode="run", user="absent")
    await fill_cart(h)
    task = asyncio.create_task(h.driver.request_approval(
        __import__("brain.exec.guard", fromlist=["Fingerprint"]).Fingerprint(
            h.run_id, h.url, "/cart", "button", "Place order"), "Place order for $89.00"))
    card = browser.panel.locator("[data-testid=approval-card]")
    await card.wait_for(state="visible")
    text = await card.inner_text()
    assert 'button "Place order"' in text and "/cart" in text and "Place order for $89.00" in text
    await browser.panel.click("[data-testid=deny]")
    assert await task is False


async def test_navigation_to_a_non_granted_origin_is_rejected(open_site):
    h = await open_site("shop")
    await h.goto("/")
    await asyncio.sleep(2.1)  # past the pacing interval, so only the origin check can refuse
    for url in ("https://example.com/", "http://127.0.0.1:1/"):  # elsewhere / same host, other origin
        with pytest.raises(OriginNotGranted):
            await h.driver.send("Page.navigate", {"url": url})
    assert h.page.url.startswith(h.url)


async def test_off_origin_navigation_pauses_the_run(open_site):
    from ..browser.conftest import minimal_site

    h = await open_site("off_origin", library=minimal_site("off-origin.fixture.test", {}))
    await h.goto("/")
    x, y = await center_of(h, "[data-testid=leave]")
    await h.pacer.wait_slot()
    await h.driver.click(x, y)  # bypass the executor's own off-origin check
    await h.driver.wait_event("Page.frameNavigated", 5)
    for _ in range(40):
        if h.driver.paused == "off_origin":
            break
        await asyncio.sleep(0.05)
    assert h.driver.paused == "off_origin"
    with pytest.raises(RunPaused):
        await h.driver.send("Page.reload", {})


async def test_insert_text_into_password_and_card_fields_is_rejected(open_site):
    h = await open_site("shop")
    await h.goto("/login")
    await h.driver.click(*await center_of(h, "#password"))
    with pytest.raises(PasswordField):
        await h.driver.insert_text("hunter2")
    await h.driver.click(*await center_of(h, "#email"))
    await h.driver.insert_text("x")  # an ordinary field is fine


async def test_insert_text_into_a_card_field_is_rejected(open_site):
    from ..browser.conftest import minimal_site

    h = await open_site("payment", library=minimal_site("payment.fixture.test", {}))
    await h.goto("/pay")
    await h.driver.click(*await center_of(h, "[autocomplete=cc-number]"))
    with pytest.raises(PaymentField):
        await h.driver.insert_text("4111111111111111")


async def test_stop_detaches_the_debugger_within_one_second(open_site, browser):
    h = await open_site("shop")
    await h.goto("/")
    t0 = time.monotonic()
    await browser.panel.click("[data-testid=stop]")
    while h.driver.paused != "user_stop" and time.monotonic() - t0 < 5:
        await asyncio.sleep(0.01)
    elapsed = time.monotonic() - t0
    assert h.driver.paused == "user_stop"
    assert elapsed < 1.0, f"took {elapsed:.2f}s"
    sw = browser.context.service_workers[0]
    # the extension's debugger session is gone: it can no longer send to the tab
    err = await sw.evaluate("""async () => {
      const [tab] = (await chrome.tabs.query({})).filter(t => (t.url || '').startsWith('http://127.0.0.1'));
      try { await chrome.debugger.sendCommand({tabId: tab.id}, 'Page.enable', {}); return null; }
      catch (e) { return String(e.message || e); }
    }""")
    assert err and "not attached" in err.lower()
    with pytest.raises(RunPaused):
        await h.driver.send("Page.reload", {})
    assert not h.page.is_closed()  # the tab stays open for the user


async def test_closing_the_agent_tab_ends_the_run(open_site):
    h = await open_site("shop")
    await h.goto("/")
    await h.page.close()
    for _ in range(100):
        if h.driver.paused == "tab_closed":
            break
        await asyncio.sleep(0.02)
    assert h.driver.paused == "tab_closed"


async def test_helpers_run_in_an_isolated_world(open_site):
    h = await open_site("shop")
    await h.goto("/")
    assert (await h.driver.helper("pageState", site={}))["http_status"] == 200
    assert await h.page.evaluate("typeof window.SiteLearnerHelpers") == "undefined"


async def test_extension_rejects_what_the_protocol_doesnt_allow(open_site, hub, browser):
    h = await open_site("shop")
    await h.goto("/")
    conn = await hub.connection(browser.device_id)
    # a helper that doesn't exist (the brain-side check bypassed)
    r = await conn.request({"type": "helper", "run_id": h.run_id, "name": "evaluate", "args": {"code": "1"}})
    assert r["error"] == "unknown_helper"
    # commands for another run
    r = await conn.request({"type": "cdp", "run_id": "someone-else", "method": "Page.reload", "params": {}})
    assert r["error"] == "no_active_run"


async def test_extension_refuses_runs_it_should_not_start(open_site, hub, browser, fixture_site):
    from brain.drivers.direct import helper_names
    from brain.drivers.relay import RelayDriver
    from brain.exec.pacing import Pacer
    from brain.config import PolitenessRules

    shop = fixture_site("shop")

    async def start(origin, site_status="allowed", run_id="r-x"):
        d = RelayDriver(hub, device_id=browser.device_id, run_id=run_id, origin=origin,
                        pacer=Pacer(PolitenessRules()), helpers=helper_names(ROOT / "shared"))
        await d.start(mode="validate", site_status=site_status, title="t", hazards=[], politeness={})
        return d

    with pytest.raises(RunRefused) as e:
        await start(shop.url, site_status="forbidden")
    assert e.value.reason == "forbidden_site"
    with pytest.raises(RunRefused) as e:
        await start("https://example.com")  # not granted
    assert e.value.reason == "origin_not_granted"
    with pytest.raises(RunRefused) as e:
        await start("https://www.myntra.com")  # the extension's own blocklist
    assert e.value.reason == "forbidden_site"
    h = await open_site("shop")
    with pytest.raises(RunRefused) as e:
        await start(shop.url, run_id="r-second")
    assert e.value.reason == "busy"
    assert h.driver.paused is None


async def test_reconnect_keeps_the_run(open_site, hub, browser):
    h = await open_site("shop")
    await h.goto("/")
    old = await hub.connection(browser.device_id)
    await hub.drop(browser.device_id)
    t0 = time.monotonic()
    new = await hub.connection(browser.device_id, timeout_s=10)
    assert new is not old
    assert time.monotonic() - t0 < 5
    assert (await h.driver.helper("pageState", site={}))["path"] == "/"


async def test_a_wrong_pairing_code_is_refused(hub, browser):
    panel = await open_panel(browser.context, browser.extension_id)
    await panel.click("#unpair")
    await panel.fill("#code", "000000" if hub.devices.new_code() != "000000" else "111111")
    await panel.click("#pair-form button")
    await panel.locator("#error").wait_for(state="visible")
    assert "wrong or expired" in await panel.inner_text("#error")
    assert await pair(panel, hub)  # a fresh code works


@pytest.mark.slow
async def test_idle_service_worker_survives_five_minutes(hub, browser):
    conn = await hub.connection(browser.device_id)
    await asyncio.sleep(5 * 60 + 10)
    now = await hub.connection(browser.device_id, timeout_s=1)
    assert now is conn, "the connection dropped (service worker died or reconnected)"
    assert conn.pings >= 14  # one every 20 s
    assert time.monotonic() - conn.last_ping < 25
    sw = browser.context.service_workers[0]
    assert await sw.evaluate("1 + 1") == 2


def test_builds_match_the_approved_manifest(extension_dist):
    source = json.loads((ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
    shipped = json.loads((ROOT / "extension" / "dist" / "manifest.json").read_text(encoding="utf-8"))
    assert shipped == source
    assert source["permissions"] == ["debugger", "tabs", "tabGroups", "storage", "sidePanel", "scripting"]
    assert source["optional_host_permissions"] == ["https://*/*"]
    assert "host_permissions" not in source and "content_scripts" not in source
    test = json.loads((extension_dist / "manifest.json").read_text(encoding="utf-8"))
    assert {k: v for k, v in test.items() if k not in ("name", "host_permissions")} == \
        {k: v for k, v in source.items() if k != "name"}
    assert test["host_permissions"] == ["http://127.0.0.1/*"]
    for d in (ROOT / "extension" / "dist", extension_dist):
        for f in d.rglob("*.js"):
            src = f.read_text(encoding="utf-8")
            assert not re.search(r"\beval\s*\(|new Function\s*\(", src), f
            # no remote addresses in code or strings: only the brain on 127.0.0.1 and the side
            # panel's placeholder. Comment lines are skipped (the bundled accessibility library
            # links to the specs it implements).
            code = "\n".join(ln for ln in src.splitlines() if not re.match(r"\s*(//|/\*|\*)", ln))
            hosts = set(re.findall(r"https?://([a-z0-9.-]+\.[a-z]{2,})", code)) - {"www.example.com"}
            assert not hosts, f"{f}: remote addresses in the bundle: {hosts}"
