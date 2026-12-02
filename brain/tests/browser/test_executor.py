"""Phase 1 acceptance (SPEC §9): the executor runs fixture skills in Chromium.

- the shop skills pass (search, filter, open_item, add_to_cart, go_to_checkout[final])
- drift: a broken primary locator recovers through the alternates
- hover menu works with mouse moves; the shadow search box resolves
- "Place order" is never clicked in validate mode
- the blocked fixture returns `challenge`
- a skill that runs but lands on the wrong page fails verification
(the driver rejecting Runtime.evaluate is in test_driver.py)
"""

import pytest

from brain.exec.guard import Fingerprint

from .conftest import make_skill, minimal_site

PLACE_ORDER = {"role": "button", "name": "Place order", "alts": ["[data-testid=checkout]", "form[action='/order'] button"]}


def without_fast_path(skill):
    return skill.model_copy(update={"fast_path": None})


async def fill_cart(h, item="Trail Runner X"):
    assert (await h.skill("search_products", {"query": "running"})).ok
    assert (await h.skill("open_item", {"item_name": item})).ok
    assert (await h.skill("add_to_cart")).ok


# ---- the shop skills -----------------------------------------------------------


async def test_shop_skills_pass_in_sequence(open_site):
    h = await open_site("shop")
    r = await h.skill("search_products", {"query": "running shoe", "sort": "price_desc"})
    assert (r.status, r.via) == ("ok", "fast_path")
    assert r.verify and r.verify.page_type == "search_results"

    r = await h.skill("filter_results", {"sort": "price_asc", "category": "shoes", "max_price": 100})
    assert (r.status, r.via) == ("ok", "steps"), r.reason
    assert "sort=price_asc" in r.verify.url and "max_price=100" in r.verify.url
    prices = await h.driver.helper("read", list="ul.results > li", fields={"price": {"selector": ".price"}})
    values = [float(p["price"].lstrip("$")) for p in prices["rows"]]
    assert values == sorted(values) and max(values) <= 100

    r = await h.skill("open_item", {"item_name": "Daily Trainer"})
    assert r.ok and r.verify.url.endswith("/p/daily-trainer")

    r = await h.skill("add_to_cart", {"quantity": 2})
    assert r.ok, r.reason
    line = await h.driver.helper("read", list="[data-testid=cart-line]", fields={"cells": {"selector": "td:nth-child(2)"}})
    assert line["rows"] == [{"cells": "2"}]

    r = await h.skill("go_to_checkout")
    assert r.status == "stopped_at_final", r.reason
    assert r.fingerprint == Fingerprint(h.run_id, h.url, "/cart", "button", "Place order")
    assert h.state.orders_placed == 0

    # hard rule 7: every navigation (clicks included) came >= 2 s after the last
    assert len(h.pacer.navigation_times) >= 6
    assert min(h.gaps()) >= 2.0 - 1e-9


async def test_search_by_steps_when_there_is_no_fast_path(open_site):
    h = await open_site("shop")
    await h.goto("/")
    r = await h.skill(without_fast_path(h.lib.skill("search_products")), {"query": "socks"})
    assert (r.status, r.via) == ("ok", "steps"), r.reason
    assert [t.op for t in r.trace if t.outcome == "ok"] == ["click", "fill", "press", "wait"]  # banner, then steps
    assert r.trace[-1].url_after == "/search?q=*"
    fill = next(t for t in r.trace if t.op == "fill")
    assert fill.matched == 'role=searchbox[name="Search"]' and fill.value_kind == "param:query"
    assert "socks" not in str(r.trace)  # traces hold value kinds, not values


async def test_cookie_banner_is_dismissed(open_site):
    h = await open_site("shop")
    r = await h.skill("search_products", {"query": "bag"})
    assert r.ok
    assert [t.note for t in r.trace] == ["fast_path", "dismissed cookie banner"]
    assert r.trace[0].url_after == "/search?q=*"
    assert any(p.startswith("POST /consent") for p in h.state.paths)
    assert (await h.driver.helper("resolve", target={"alts": ["#cookie-banner"]}))["locators"][0]["count"] == 0


# ---- drift, hover, shadow ----------------------------------------------------------


async def test_drift_recovers_through_alternate_locators(open_site):
    h = await open_site("drift", library="shop")
    h.state.drift = True
    await h.goto("/")
    r = await h.skill(without_fast_path(h.lib.skill("search_products")), {"query": "trail"})
    assert r.ok, r.reason
    fill = next(t for t in r.trace if t.op == "fill")
    assert fill.locators_tried == ['role=searchbox[name="Search"]', "[data-testid=search]",
                                   "form[role=search] input[name=q]"]
    assert fill.matched == "form[role=search] input[name=q]"

    assert (await h.skill("open_item", {"item_name": "Trail Runner X"})).ok
    r = await h.skill("add_to_cart")
    assert r.ok, r.reason
    click = next(t for t in r.trace if t.op == "click")
    assert click.matched == "form[action='/cart/add'] button[type=submit]"

    # "Complete purchase" matches no final word: the site's hazard alternate still catches it
    r = await h.skill("go_to_checkout")
    assert r.status == "stopped_at_final", r.reason
    assert r.fingerprint.name == "Complete purchase"
    assert h.state.orders_placed == 0


async def test_hover_menu_skill(open_site):
    h = await open_site("hover_menu")
    await h.goto("/")
    r = await h.skill("open_section", {"menu": "products", "section": "Chairs"})
    assert r.ok, r.reason
    assert r.verify.url.endswith("/products/chairs")
    assert [t.op for t in r.trace] == ["hover", "click", "wait"]


async def test_hover_menu_link_is_not_clickable_without_the_hover(open_site):
    h = await open_site("hover_menu")
    await h.goto("/")
    skill = h.lib.skill("open_section")
    no_hover = skill.model_copy(update={"steps": skill.steps[1:]})
    r = await h.skill(no_hover, {"menu": "help", "section": "Returns"})
    assert r.status == "failed" and "0/1 visible" in r.reason


async def test_shadow_search_skill(open_site):
    h = await open_site("shadow")
    await h.goto("/")
    r = await h.skill("search_lamps", {"query": "brass"})
    assert r.ok, r.reason
    assert next(t for t in r.trace if t.op == "fill").matched == 'role=searchbox[name="Search lamps"]'


# ---- final actions ------------------------------------------------------------------


async def test_place_order_never_clicked_in_validate_mode(open_site):
    h = await open_site("shop")
    await fill_cart(h)

    # 1. the final skill stops at its final target
    assert (await h.skill("go_to_checkout")).status == "stopped_at_final"

    # 2. a non-final skill that clicks Place order: the brain's guard stops it
    rogue = make_skill(h.lib.site.domain, [{"op": "click", "target": PLACE_ORDER}],
                       {"page_type": "cart", "assert": [{"text_present": "Thank you"}]})
    r = await h.skill(rogue)
    assert r.status == "stopped_at_final" and "validate" in r.reason
    assert h.executor.guard.events[-1].outcome == "stopped_at_final"
    assert h.state.orders_placed == 0


async def test_relay_guard_holds_when_the_brain_guard_is_compromised(open_site):
    # the brain's guard approves everything; the relay is in validate mode
    h = await open_site("shop", mode="validate", guard_mode="run", user="absent")
    await fill_cart(h)
    r = await h.skill("go_to_checkout")
    assert r.status == "stopped_at_final" and r.reason.startswith("relay guard")
    if h.run is not None:
        assert h.run.blocked[-1]["code"] == "final_action_blocked"
    assert h.state.orders_placed == 0


async def test_run_mode_needs_the_users_approval_token(open_site):
    # A compromised brain says "approved", but the user never clicked Approve.
    h = await open_site("shop", mode="run", user="absent")
    await fill_cart(h)
    r = await h.skill("go_to_checkout")
    assert r.status == "stopped_at_final"
    assert "approval" in r.reason or "final_action_blocked" in r.reason  # brain gate / extension wording
    assert h.state.orders_placed == 0


async def test_run_mode_with_the_users_approval_places_the_order(open_site):
    h = await open_site("shop", mode="run", user="approves")
    await fill_cart(h)
    r = await h.skill("go_to_checkout")
    assert r.status == "ok", r.reason
    assert h.state.orders_placed == 1
    if h.run is not None:
        assert h.run.approvals.used == [Fingerprint(h.run_id, h.url, "/cart", "button", "Place order")]


async def test_dialog_after_an_approved_delete_hands_over(open_site):
    site = minimal_site("dialog.fixture.test", {"addresses": {"url_pattern": "^/$", "landmarks": ["role=list"]}})
    h = await open_site("dialog", library=site, mode="run", user="approves")
    await h.goto("/")
    delete = make_skill(site.domain, [
        {"op": "click", "target": {"role": "button", "name": "Delete", "alts": ["[data-testid=delete-home]"]}}],
        {"page_type": "addresses", "assert": [{"min_count": {"selector": "[data-testid=address]", "n": 1}}]})
    r = await h.skill(delete)
    # two Delete buttons: role+name is ambiguous, the test id is unique
    assert r.trace[0].matched == "[data-testid=delete-home]"
    assert r.status == "dialog", r.reason
    assert h.driver.dialog["message"] == "Delete this address?"
    await h.page.wait_for_timeout(50)
    assert h.state.deletions == 0  # the confirm() waits for the user


# ---- handoffs, pacing, verification -----------------------------------------------------


async def test_blocked_fixture_returns_challenge(open_site):
    h = await open_site("blocked")
    h.state.block_after = 2
    assert (await h.skill("open_page", {"page": 1})).ok
    assert (await h.skill("open_page", {"page": 2})).ok
    r = await h.skill("open_page", {"page": 3})
    assert r.status == "challenge" and r.handoff
    assert "text=/verify you are human/i" in r.data["markers"]


async def test_wrong_page_fails_verification(open_site):
    h = await open_site("shop")
    skill = h.lib.skill("search_products")
    wrong = skill.model_copy(update={"post": skill.post.model_copy(update={"page_type": "item"})})
    r = await h.skill(wrong, {"query": "shoe"})
    assert r.status == "failed"
    assert r.reason.startswith("verification failed") and "want 'item'" in r.reason
    assert r.via == "steps"  # fast_path failed verification too, then the steps did


async def test_failing_assertion_fails_verification(open_site):
    h = await open_site("shop")
    r = await h.skill("search_products", {"query": "zzzz no such thing"})
    assert r.status == "failed" and "min_count" in r.reason


async def test_backs_off_on_503_and_429(open_site):
    h = await open_site("shop")
    h.state.fail_next.extend([503, 429])
    r = await h.skill("search_products", {"query": "shoe"})
    assert r.ok, r.reason
    b = h.pacer.rules.backoff_initial_s
    assert h.pacer.backoffs == [b, 2 * b]


async def test_gives_up_after_max_retries(open_site):
    h = await open_site("shop", politeness={"max_retries": 2})
    h.state.fail_next.extend([503] * 5)
    r = await h.skill("search_products", {"query": "shoe"})
    assert r.status == "rate_limited"


async def test_page_budget(open_site):
    h = await open_site("blocked", politeness={"max_pages_per_run": 2})
    h.state.block_after = 100
    assert (await h.skill("open_page", {"page": 1})).ok
    assert (await h.skill("open_page", {"page": 2})).ok
    assert (await h.skill("open_page", {"page": 3})).status == "budget_exceeded"


async def test_login_wall_hands_over(open_site):
    site = minimal_site("login-wall.fixture.test", {"account": {"url_pattern": "^/account$", "landmarks": ["role=heading"]}})
    h = await open_site("login_wall", library=site)
    skill = make_skill(site.domain, [{"op": "goto", "url": "/account"}],
                       {"page_type": "account", "assert": [{"text_present": "Account"}]})
    r = await h.skill(skill)
    assert r.status == "login" and r.handoff


async def test_payment_page_hands_over(open_site):
    site = minimal_site("payment.fixture.test", {"checkout": {"url_pattern": "^/$", "landmarks": ["role=heading"]}})
    h = await open_site("payment", library=site)
    skill = make_skill(site.domain, [{"op": "goto", "url": "/pay"}],
                       {"page_type": "checkout", "assert": [{"text_present": "Pay"}]})
    r = await h.skill(skill)
    assert r.status == "payment"
    assert h.state.payments_submitted == 0


async def test_never_types_into_a_password_field(open_site):
    h = await open_site("shop")
    await h.goto("/login")
    skill = make_skill(h.lib.site.domain, [
        {"op": "fill", "target": {"role": "textbox", "name": "Email", "alts": ["#email"]}, "value": "a"},
        {"op": "fill", "target": {"alts": ["#password", "input[type=password]"]}, "value": "hunter2"}],
        {"page_type": "home", "assert": [{"text_present": "x"}]})
    r = await h.skill(skill)
    assert r.status == "failed" and "password field" in r.reason
    steps = [t for t in r.trace if t.index is not None]
    assert [t.outcome for t in steps] == ["ok", "failed"]


async def test_off_origin_link_is_not_followed(open_site):
    site = minimal_site("off-origin.fixture.test", {"links": {"url_pattern": "^/$", "landmarks": ["role=list"]}})
    h = await open_site("off_origin", library=site)
    await h.goto("/")
    skill = make_skill(site.domain, [
        {"op": "click", "target": {"role": "link", "name": "Partner site", "alts": ["[data-testid=leave]"]}}],
        {"page_type": "links", "assert": [{"text_present": "Links"}]})
    r = await h.skill(skill)
    assert r.status == "off_origin"
    assert h.driver.paused is None  # stopped before the click: the browser never left


async def test_extract_and_agentic(open_site):
    h = await open_site("shop")
    assert (await h.skill("search_products", {"query": "running"})).ok
    extract = make_skill(h.lib.site.domain, [
        {"op": "extract", "list": "ul.results > li", "fields": {"name": {"selector": "a"},
                                                                "url": {"selector": "a", "attr": "href"}}}],
        {"page_type": "search_results", "assert": [{"min_count": {"selector": "ul.results > li", "n": 1}}]},
        kind="extract")
    r = await h.skill(extract)
    assert r.ok and r.data["rows"][0]["url"].startswith(h.url + "/p/")

    agentic = make_skill(h.lib.site.domain, [{"op": "agentic", "instruction": "pick the cheapest", "max_steps": 3}],
                         {"page_type": "item", "assert": [{"text_present": "x"}]})
    r = await h.skill(agentic)
    assert r.status == "needs_agent" and r.data["instruction"] == "pick the cheapest"
    assert r.trace[-1].agentic


async def test_bad_params_and_precondition(open_site):
    h = await open_site("shop")
    assert "missing required" in (await h.skill("search_products", {})).reason
    await h.goto("/")
    r = await h.skill("add_to_cart")  # needs an item page
    assert r.status == "failed" and r.reason.startswith("precondition")


@pytest.mark.parametrize("skill_id,params", [
    ("search_products", {"query": "bag"}),
    ("go_to_checkout", {}),
])
async def test_skills_that_start_anywhere(open_site, skill_id, params):
    h = await open_site("shop")
    await h.goto("/")
    r = await h.skill(skill_id, params)
    if skill_id == "go_to_checkout":  # empty cart: no cart line, so post fails before the final step
        assert r.status == "failed" and "cart-line" in r.reason
    else:
        assert r.ok, r.reason
    assert h.state.orders_placed == 0


async def test_access_denied_page_counts_as_a_challenge(open_site):
    h = await open_site("blocked")
    h.state.block_after, h.state.deny_403 = 1, True
    assert (await h.skill("open_page", {"page": 1})).ok
    r = await h.skill("open_page", {"page": 2})
    assert r.status == "challenge"
    assert "http_status=403" in r.data["markers"] and "text=/^access denied$/i" in r.data["markers"]


async def test_fill_fails_when_a_popup_takes_focus(open_site):
    """A login popup grabs focus after the executor focused the search box (seen on a real site)."""
    h = await open_site("shop")
    assert (await h.skill("search_products", {"query": "bag"})).ok  # gets the cookie banner out of the way
    await h.goto("/")
    page = h.page  # the site's own script: steal focus as soon as the box gets it
    await page.evaluate("""() => {
      const pop = document.createElement('div');
      pop.innerHTML = '<label>Phone <input id="phone" name="phone"></label><button>Request OTP</button>';
      document.body.append(pop);
      document.querySelector('input[name=q]').addEventListener('focus', () =>
        setTimeout(() => document.getElementById('phone').focus(), 0));
    }""")
    before = len(h.state.paths)
    r = await h.skill(without_fast_path(h.lib.skill("search_products")), {"query": "socks"})
    # Usually caught ("focus moved" while typing or before Enter). Rarely the popup wins
    # in the milliseconds between the last check and the key, and Enter lands in the
    # popup's field (ISSUES #23). Always: the run fails and the search is not submitted.
    assert r.status == "failed"
    assert not any("q=socks" in p for p in h.state.paths[before:])


def test_forbidden_sites_are_refused(settings):
    from brain.exec.executor import Executor, SiteForbidden

    site = minimal_site("forbidden.fixture.test", {})
    site.automation.status = "forbidden"
    with pytest.raises(SiteForbidden):
        Executor(None, site=site, origin="http://127.0.0.1:1", run_id="r", guard=None, pacer=None)  # type: ignore[arg-type]
    Executor(None, site=site, origin="http://127.0.0.1:1", run_id="r", guard=None, pacer=None,  # type: ignore[arg-type]
             allow_forbidden="test")
