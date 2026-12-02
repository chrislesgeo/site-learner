"""Phase 3 acceptance through the real extension (SPEC §9 Phase 3).

A builder records demos on the fixture shop with the extension's recorder
(real side panel clicks, real page events), uploads them; the brain builds and
validates skills. Then: a login demo never leaks the password, and the job
flow (offer -> Accept -> validation in the builder's browser) works.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from brain.config import Settings
from brain.learn.jobs import JobBoard

from .conftest import ROOT

SITE = "shop.fixture.test"
PASSWORD = "hunter2-secret-xyz"


class TmpSettings(Settings):
    """The repo's config, with recordings and build output in a temp dir."""

    def __init__(self, tmp: Path) -> None:
        super().__init__(ROOT)
        self._tmp = tmp

    @property
    def recordings_dir(self) -> Path:
        return self._tmp / "recordings"

    @property
    def runs_dir(self) -> Path:
        return self._tmp / "runs"

    @property
    def sites_dir(self) -> Path:
        return self._tmp / "sites"


@pytest.fixture
async def board(hub, tmp_path):
    b = JobBoard(hub, TmpSettings(tmp_path))
    try:
        yield b
    finally:
        await b.close()


@pytest.fixture
async def shop_tab(browser, fixture_site):
    """The builder's tab on the fixture shop, cookie banner already dismissed."""
    shop = fixture_site("shop")
    page = await browser.context.new_page()
    await page.goto(shop.url + "/")
    await page.click("#reject")
    await page.wait_for_load_state()
    return shop, page


async def become_builder(panel) -> None:
    if not await panel.is_checked("[data-testid=builder-toggle]"):
        await panel.check("[data-testid=builder-toggle]")
    await panel.wait_for_selector("#rec-form", state="visible")


async def record(panel, page, url: str, name: str, goal: str, actions, params: dict[str, str] | None = None,
                 auto_stops: bool = False) -> None:
    await page.goto(url)
    await page.bring_to_front()
    await panel.fill("#rec-name", name)
    await panel.fill("#rec-goal", goal)
    await panel.fill("#rec-site", SITE)
    await panel.click("[data-testid=rec-start]")
    await panel.wait_for_selector("[data-testid=rec-live]", state="visible")
    await page.wait_for_timeout(300)  # the recorder's first snapshot
    await actions(page)
    await page.wait_for_timeout(400)
    if not auto_stops:
        await panel.click("[data-testid=rec-stop]")
    await panel.wait_for_selector("[data-testid=rec-review]", state="visible")
    for value, pname in (params or {}).items():
        await panel.locator("#rec-values li", has_text=f'"{value}"').locator("input").fill(pname)
    await panel.click("[data-testid=rec-upload]")
    await panel.wait_for_selector("[data-testid=rec-review]", state="hidden")


async def search(page):
    await page.click("input[name=q]")
    await page.fill("input[name=q]", "running shoes")
    await page.press("input[name=q]", "Enter")
    await page.wait_for_url("**/search?q=running*")
    await page.select_option("[data-testid=sort]", "price_desc")
    await page.click("form.filters button[type=submit]")
    await page.wait_for_url("**sort=price_desc*")


async def filter_results(page):
    await page.select_option("[data-testid=category]", "socks")
    await page.fill("[data-testid=max-price]", "60")
    await page.click("form.filters button[type=submit]")
    await page.wait_for_url("**category=socks*")


async def open_item(page):
    await page.click("text=Daily Trainer")
    await page.wait_for_url("**/p/daily-trainer")


async def add_to_cart(page):
    await page.fill("input[name=qty]", "2")
    await page.click("[data-testid=add-to-cart]")
    await page.wait_for_url("**/cart")


async def go_to_checkout(page):
    await page.click("[data-testid=cart-link]")
    await page.wait_for_url("**/cart")
    await page.click("[data-testid=checkout]")  # blocked by the recorder: ends the recording


async def browse_bags(page):
    await page.click("nav >> text=Bags")
    await page.wait_for_url("**category=bags*")


async def test_six_demos_become_active_skills(browser, board, shop_tab, tmp_path):
    shop, page = shop_tab
    panel = browser.panel
    await become_builder(panel)
    demos = [
        ("/", "search_products", "Search the catalogue and sort the results", search,
         {"running shoes": "query", "price_desc": "sort"}, False),
        ("/search?q=shoes", "filter_results", "Filter results by category and price", filter_results,
         {"socks": "category", "60": "max_price"}, False),
        ("/search?q=running", "open_item", "Open an item from the results", open_item, {}, False),
        ("/p/trail-runner-x", "add_to_cart", "Add the open item to the cart", add_to_cart, {"2": "quantity"}, False),
        ("/search?q=bag", "go_to_checkout", "Open the cart and stop at Place order", go_to_checkout, {}, True),
        ("/", "browse_bags", "Open the bags category", browse_bags, {}, False),
    ]
    for path, name, goal, actions, params, auto in demos:
        await record(panel, page, shop.url + path, name, goal, actions, params, auto)
    results = {r.skill_id: r for r in await board.wait_results(6, timeout_s=300)}

    active = [n for n, r in results.items() if r.active]
    assert len(active) >= 5, {n: r.reasons for n, r in results.items() if not r.active}
    for n in active:
        assert len(results[n].report.results) >= 3, n  # validated with >= 3 inputs
    s = results["search_products"]
    assert s.active and s.skill.fast_path is not None and s.report.fast_path_ok
    assert s.skill.params["sort"].type == "enum" and "price_asc" in s.skill.params["sort"].values
    assert results["go_to_checkout"].active and results["go_to_checkout"].skill.final
    assert shop.state.orders_placed == 0  # the recorder blocked Place order; validation stopped at it

    built = tmp_path / "runs" / "built" / SITE
    assert {p.stem for p in (built / "skills").glob("*.json")} >= set(active)
    assert len(list((tmp_path / "recordings").glob("rec_*.json"))) == 6


async def test_a_login_demo_never_records_the_password(browser, board, shop_tab, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    shop, page = shop_tab
    panel = browser.panel
    await become_builder(panel)

    async def sign_in(p):
        await p.fill("#email", "builder@example.test")
        await p.fill("#password", PASSWORD)
        await p.press("#password", "Enter")  # submits a password form: final, blocked

    await record(panel, page, shop.url + "/login", "sign_in", "Sign in", sign_in, auto_stops=True)
    [res] = await board.wait_results(1, timeout_s=60)
    assert not res.active and "hard rule 5" in res.reasons[0]
    assert shop.state.logins == 0  # the recorder blocked the submit

    saved = list((tmp_path / "recordings").glob("rec_*.json"))
    assert len(saved) == 1
    rec = json.loads(saved[0].read_text(encoding="utf-8"))
    secret = [e for e in rec["events"] if e.get("value_kind") == "secret"]
    assert secret and all("value" not in e for e in secret)
    for d in ("recordings", "runs", "sites"):  # everything the brain wrote (not the browser profile)
        for f in (tmp_path / d).rglob("*"):
            if f.is_file():
                assert PASSWORD not in f.read_text(encoding="utf-8", errors="replace"), f
    assert PASSWORD not in caplog.text
    sw = browser.context.service_workers[0]
    storage = await sw.evaluate("async () => JSON.stringify(await chrome.storage.session.get(null))")
    assert PASSWORD not in storage


async def test_only_builders_can_upload(browser, board, shop_tab):
    shop, page = shop_tab
    panel = browser.panel
    await become_builder(panel)

    async def nothing(p):
        await p.click("nav >> text=Bags")
        await p.wait_for_url("**category=bags*")

    await record(panel, page, shop.url + "/", "browse_bags", "Open bags", nothing)
    await board.wait_results(1, timeout_s=60)
    # now a plain user: the toggle is off, recording isn't offered, and uploads are refused
    await panel.uncheck("[data-testid=builder-toggle]")
    await panel.wait_for_selector("#rec-form", state="hidden")
    conn = next(iter(board.hub.connections.values()))
    for _ in range(50):
        if conn.hello and conn.hello.get("role") == "user":
            break
        await page.wait_for_timeout(50)
    before = len(board.results)
    await board.on_recording(conn.device_id, {"recording_id": "rec_x1"})
    assert len(board.results) == before


async def test_job_offer_accept_and_validation_in_the_builders_browser(browser, hub, shop_tab, tmp_path):
    board = JobBoard(hub, TmpSettings(tmp_path), fixtures_in_browser=True)
    shop, page = shop_tab
    panel = browser.panel
    await become_builder(panel)
    await record(panel, page, shop.url + "/", "browse_bags", "Open the bags category", browse_bags)
    accept = panel.locator("[data-testid^=job-accept-]")
    await accept.wait_for(state="visible", timeout=30000)
    assert "browse_bags" in await panel.inner_text("[data-testid=jobs]")
    await accept.click()
    [res] = await board.wait_results(1, timeout_s=180)
    assert res.active, res.reasons
    assert len(res.report.results) >= 3
    await board.close()
