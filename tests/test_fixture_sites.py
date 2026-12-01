"""HTTP-level checks that each fixture site serves what later phases rely on."""

from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from http.cookiejar import CookieJar

from fixtures.server import FixtureSite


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


def test_shop_robots_disallows_admin(shop: FixtureSite) -> None:
    status, body = Browser(shop.url).get("/robots.txt")
    assert status == 200 and "Disallow: /admin" in body


def test_shop_counts_requests(shop: FixtureSite) -> None:
    b = Browser(shop.url)
    b.get("/robots.txt")
    b.get("/")
    b.get("/search?q=bag")
    assert shop.state.requests == 2  # robots.txt is not counted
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
