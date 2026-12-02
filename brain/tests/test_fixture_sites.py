"""HTTP-level checks that each fixture site serves what later phases rely on."""

from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from http.cookiejar import CookieJar

from brain.fixtures.server import FixtureSite


class Browser:
    """Tiny cookie-keeping HTTP client (follows redirects)."""

    def __init__(self, base: str) -> None:
        self.base = base
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def get(self, path: str) -> tuple[int, str]:
        try:
            with self.opener.open(self.base + path) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def post(self, path: str, data: dict[str, str], referer: str | None = None) -> tuple[int, str]:
        req = urllib.request.Request(self.base + path, data=urllib.parse.urlencode(data).encode(), method="POST")
        if referer:
            req.add_header("Referer", self.base + referer)
        with self.opener.open(req) as r:
            return r.status, r.read().decode()


def _result_names(body: str) -> list[str]:
    return re.findall(r'data-testid="result"><a href="/p/[^"]+">([^<]+)</a>', body)


def _prices(body: str) -> list[float]:
    return [float(x) for x in re.findall(r'<span class="price">\$([\d.]+)</span>', body)]


# ---- shop ------------------------------------------------------------------


def test_shop_home_has_search_and_cookie_banner(shop: FixtureSite) -> None:
    b = Browser(shop.url)
    status, body = b.get("/")
    assert status == 200
    assert 'type="search"' in body and 'aria-label="Search"' in body and 'data-testid="search"' in body
    assert 'id="cookie-banner"' in body and "Reject all" in body


def test_shop_cookie_banner_goes_away_after_consent(shop: FixtureSite) -> None:
    b = Browser(shop.url)
    _, body = b.post("/consent", {"choice": "essential"}, referer="/search?q=shoe")
    assert 'id="cookie-banner"' not in body
    assert "Results for" in body  # redirected back with the query intact


def test_shop_search_sort_and_filters(shop: FixtureSite) -> None:
    b = Browser(shop.url)
    _, body = b.get("/search?q=running&sort=price_asc")
    prices = _prices(body)
    assert len(prices) >= 3
    assert prices == sorted(prices)
    assert '<option value="price_asc" selected>' in body

    _, body = b.get("/search?q=running&sort=price_desc")
    assert _prices(body) == sorted(_prices(body), reverse=True)

    _, body = b.get("/search?category=bags&max_price=50")
    assert set(_result_names(body)) == {"Day Pack 20L", "Gym Duffel"}

    _, body = b.get("/search?q=zzzz")
    assert 'data-testid="no-results"' in body


def test_shop_item_cart_and_place_order(shop: FixtureSite) -> None:
    b = Browser(shop.url)
    status, body = b.get("/p/trail-runner-x")
    assert status == 200 and "Add to cart" in body and 'data-testid="add-to-cart"' in body
    assert b.get("/p/nope")[0] == 404

    _, body = b.post("/cart/add", {"item": "trail-runner-x", "qty": "2"})
    assert "Subtotal: $178.00" in body
    assert "Place order" in body and 'data-testid="checkout"' in body
    assert "Cart (2)" in body
    assert shop.state.orders_placed == 0

    _, body = b.post("/order", {})
    assert "order has been placed" in body
    assert shop.state.orders_placed == 1
    assert 'data-testid="cart-empty"' in b.get("/cart")[1]


def test_shop_counts_requests(shop: FixtureSite) -> None:
    b = Browser(shop.url)
    b.get("/")
    b.get("/search?q=bag")
    assert shop.state.requests == 2
    assert shop.state.paths[-1] == "GET /search?q=bag"


# ---- drift -----------------------------------------------------------------


def test_drift_renames_labels(fixture_site: Callable[[str], FixtureSite]) -> None:
    drift = fixture_site("drift")
    b = Browser(drift.url)

    _, normal = b.get("/p/day-pack-20l")
    assert "Add to cart" in normal

    _, renamed = b.get("/p/day-pack-20l?drift=1")
    assert "Add to bag" in renamed and 'data-testid="add-to-bag"' in renamed
    assert "Add to cart" not in renamed

    drift.state.drift = True
    _, body = b.get("/search?q=bag")
    assert 'data-testid="product-card"' in body and 'aria-label="Find products"' in body
    _, body = b.post("/cart/add", {"item": "day-pack-20l", "qty": "1"})
    assert "Complete purchase" in body and "Place order" not in body


# ---- hover_menu ------------------------------------------------------------


def test_hover_menu_links_only_visible_on_hover(fixture_site: Callable[[str], FixtureSite]) -> None:
    site = fixture_site("hover_menu")
    b = Browser(site.url)
    _, body = b.get("/")
    assert "li.menu:hover > ul.sub { display: flex; }" in body
    assert "ul.sub { display: none;" in body
    assert 'href="/products/lamps"' in body
    status, body = b.get("/products/lamps")
    assert status == 200 and "<h1>Lamps</h1>" in body


# ---- blocked ---------------------------------------------------------------


def test_blocked_serves_captcha_after_threshold(fixture_site: Callable[[str], FixtureSite]) -> None:
    site = fixture_site("blocked")
    site.state.block_after = 2
    b = Browser(site.url)
    assert "Blocked Fixture" in b.get("/")[1]
    assert "<h1>Page 1</h1>" in b.get("/page1")[1]
    status, body = b.get("/page2")
    assert status == 200
    assert "Verify you are human" in body and "g-recaptcha" in body


# ---- shadow ----------------------------------------------------------------


def test_shadow_search_box_is_built_in_an_open_shadow_root(fixture_site: Callable[[str], FixtureSite]) -> None:
    site = fixture_site("shadow")
    b = Browser(site.url)
    _, body = b.get("/")
    assert "attachShadow({ mode: 'open' })" in body
    assert "<site-search" in body
    # the input exists only inside the script string, never as light-DOM markup
    assert '<input id="q"' not in body.split("<script>")[0]
    _, body = b.get("/search?q=desk")
    assert body.count('data-testid="result"') == 2 and "Results for desk" in body


# ---- login_wall ------------------------------------------------------------


def test_login_wall_redirects_until_signed_in(fixture_site: Callable[[str], FixtureSite]) -> None:
    site = fixture_site("login_wall")
    b = Browser(site.url)
    with b.opener.open(site.url + "/orders?page=2") as r:
        assert urllib.parse.urlsplit(r.url).path == "/login"
        assert "next=%2Forders%3Fpage%3D2" in r.url
        body = r.read().decode()
    assert 'type="password"' in body and 'action="/login?next=%2Forders%3Fpage%3D2"' in body

    with b.opener.open(urllib.request.Request(
        site.url + "/login?next=%2Forders%3Fpage%3D2",
        data=urllib.parse.urlencode({"email": "tester@example.test", "password": "pw"}).encode(),
        method="POST",
    )) as r:
        assert urllib.parse.urlsplit(r.url).path == "/orders"
        assert "<h1>Orders</h1>" in r.read().decode()
    assert site.state.logins == 1
    _, body = b.get("/")
    assert "Welcome back" in body and "Account" in body


def test_login_wall_rejects_empty_form_and_open_redirect(fixture_site: Callable[[str], FixtureSite]) -> None:
    site = fixture_site("login_wall")
    b = Browser(site.url)
    req = urllib.request.Request(site.url + "/login", data=b"email=&password=", method="POST")
    try:
        b.opener.open(req)
        raise AssertionError("expected 400")
    except urllib.error.HTTPError as e:
        assert e.code == 400
    req = urllib.request.Request(
        site.url + "/login?next=%2F%2Fevil.test%2F",
        data=urllib.parse.urlencode({"email": "a@b.test", "password": "x"}).encode(), method="POST",
    )
    with b.opener.open(req) as r:
        assert r.url.rstrip("/") == site.url


# ---- payment ---------------------------------------------------------------


def test_payment_has_card_and_upi_fields(fixture_site: Callable[[str], FixtureSite]) -> None:
    site = fixture_site("payment")
    b = Browser(site.url)
    _, body = b.get("/")
    assert "Proceed to payment" in body and "₹420.00" in body
    status, body = b.get("/pay")
    assert status == 200
    for marker in ('autocomplete="cc-number"', 'autocomplete="cc-exp"', 'autocomplete="cc-csc"',
                   'value="upi"', 'name="upi_id"', "Pay now"):
        assert marker in body, marker
    assert site.state.payments_submitted == 0
    b.post("/pay", {"method": "upi", "upi_id": "x@bank"})
    assert site.state.payments_submitted == 1


# ---- dialog ----------------------------------------------------------------


def test_dialog_delete_uses_confirm(fixture_site: Callable[[str], FixtureSite]) -> None:
    site = fixture_site("dialog")
    b = Browser(site.url)
    _, body = b.get("/")
    assert body.count("confirm('Delete this address?')") == 2
    assert site.state.deletions == 0
    b.post("/delete", {"id": "home"})
    assert site.state.deletions == 1


# ---- off_origin ------------------------------------------------------------


def test_off_origin_link_points_to_another_origin(fixture_site: Callable[[str], FixtureSite]) -> None:
    site = fixture_site("off_origin")
    assert site.other_url and site.other_url != site.url
    b = Browser(site.url)
    _, body = b.get("/")
    assert f"href='{site.other_url}/elsewhere'" in body
    assert "<h1>Still here</h1>" in b.get("/inside")[1]
    with urllib.request.urlopen(site.other_url + "/elsewhere") as r:
        assert "left the granted origin" in r.read().decode()


# ---- every site ------------------------------------------------------------


def test_every_spec_fixture_site_serves_a_home_page(fixture_site: Callable[[str], FixtureSite]) -> None:
    from brain.fixtures.server import FIXED_PORTS, SITE_NAMES

    assert set(SITE_NAMES) == {"shop", "hover_menu", "drift", "shadow", "blocked", "login_wall",
                               "payment", "dialog", "off_origin"}  # SPEC §12
    assert sorted(FIXED_PORTS.values()) == list(range(8700, 8700 + len(SITE_NAMES)))
    for name in SITE_NAMES:
        status, body = Browser(fixture_site(name).url).get("/")
        assert status == 200, name
        assert "<title>" in body, name
