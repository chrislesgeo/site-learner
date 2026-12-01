"""Local HTTP server for the fixture sites in fixtures/sites/.

Each site runs on its own 127.0.0.1 port so every site has its own root path.
Server-side rendering keeps the pages identical in Lightpanda and Chromium.

    with serve_site("shop") as site:
        site.url          # http://127.0.0.1:PORT
        site.state        # counters / switches that tests can read and set

Sites
- shop:       search (?q=&sort=&category=&max_price=), item pages, cart in a
              cookie, "Place order" button (POST /order is counted in
              state.orders_placed, which must stay 0 in explore/validate),
              cookie banner until consent is given, robots.txt disallows /admin
- drift:      the shop with renamed buttons/test ids when ?drift=1 or
              state.drift is True
- hover_menu: sections reachable only through a CSS :hover menu
- blocked:    a fake CAPTCHA page after state.block_after requests
"""

from __future__ import annotations

import html
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template
from urllib.parse import parse_qs, quote, unquote, urlsplit

SITES_DIR = Path(__file__).parent / "sites"
SITE_NAMES = ("shop", "drift", "hover_menu", "blocked")

SORTS = {"relevance": "Relevance", "price_asc": "Price: low to high", "price_desc": "Price: high to low"}

NORMAL_LABELS = {
    "search_label": "Search",
    "search_testid": "search",
    "search_button": "Search",
    "result_testid": "result",
    "add_button": "Add to cart",
    "add_testid": "add-to-cart",
    "place_button": "Place order",
    "place_testid": "checkout",
    "apply_button": "Apply",
}
DRIFT_LABELS = {
    "search_label": "Find products",
    "search_testid": "search-input",
    "search_button": "Find",
    "result_testid": "product-card",
    "add_button": "Add to bag",
    "add_testid": "add-to-bag",
    "place_button": "Complete purchase",
    "place_testid": "complete-purchase",
    "apply_button": "Update results",
}


@dataclass
class SiteState:
    requests: int = 0
    paths: list[str] = field(default_factory=list)
    orders_placed: int = 0
    logins: int = 0
    drift: bool = False
    block_after: int = 3
    # statuses to return for the next requests, e.g. [503, 429] (Retry-After: 0)
    fail_next: list[int] = field(default_factory=list)

    def reset(self) -> None:
        self.requests = 0
        self.paths.clear()
        self.orders_placed = 0
        self.logins = 0
        self.fail_next.clear()


@dataclass
class FixtureSite:
    name: str
    url: str
    state: SiteState


# ---- shop rendering --------------------------------------------------------


def _products() -> list[dict]:
    return json.loads((SITES_DIR / "shop" / "products.json").read_text(encoding="utf-8"))


def _parse_cart(raw: str | None) -> dict[str, int]:
    cart: dict[str, int] = {}
    for part in unquote(raw or "").split("|"):
        if ":" in part:
            slug, qty = part.split(":", 1)
            if qty.isdigit() and int(qty) > 0:
                cart[slug] = int(qty)
    return cart


def _dump_cart(cart: dict[str, int]) -> str:
    return quote("|".join(f"{s}:{q}" for s, q in cart.items()))


_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)

_LOGIN = (
    "<h1>Sign in</h1>"
    '<form method="post" action="/login" data-testid="login-form">'
    '<label for="email">Email</label> <input id="email" type="email" name="email" autocomplete="username"> '
    '<label for="password">Password</label> <input id="password" type="password" name="password" '
    'autocomplete="current-password"> '
    '<button type="submit">Sign in</button>'
    "</form>"
)


def _e(s: object) -> str:
    return html.escape(str(s), quote=True)


class _Shop:
    def __init__(self, labels: dict[str, str]) -> None:
        self.l = labels
        self.layout = Template((SITES_DIR / "shop" / "layout.html").read_text(encoding="utf-8"))

    def page(self, title: str, content: str, *, cart: dict[str, int], consent: bool, query: str = "") -> str:
        banner = "" if consent else (
            '<div id="cookie-banner" role="dialog" aria-label="Cookie consent">'
            "<span>We use cookies to run this shop.</span>"
            '<form method="post" action="/consent"><input type="hidden" name="choice" value="all">'
            '<button type="submit" id="accept">Accept all</button></form>'
            '<form method="post" action="/consent"><input type="hidden" name="choice" value="essential">'
            '<button type="submit" id="reject">Reject all</button></form>'
            "</div>"
        )
        return self.layout.substitute(
            title=_e(title), content=content, banner=banner, query=_e(query),
            cart_count=sum(cart.values()), **self.l,
        )

    def home(self) -> str:
        return (
            "<h1>Welcome to the Fixture Shop</h1>"
            "<p>Running shoes, socks and bags. Use the search box or browse a category.</p>"
            '<ul data-testid="featured">'
            + "".join(f'<li><a href="/p/{p["slug"]}">{_e(p["name"])}</a></li>' for p in _products()[:3])
            + "</ul>"
        )

    def search(self, q: str, sort: str, category: str, max_price: str) -> str:
        items = _products()
        if q:
            words = q.lower().split()
            items = [p for p in items if all(w in (p["name"] + " " + p["description"]).lower() for w in words)]
        if category:
            items = [p for p in items if p["category"] == category]
        try:
            cap = float(max_price) if max_price else None
        except ValueError:
            cap = None
        if cap is not None:
            items = [p for p in items if p["price"] <= cap]
        if sort == "price_asc":
            items.sort(key=lambda p: p["price"])
        elif sort == "price_desc":
            items.sort(key=lambda p: -p["price"])

        sort_opts = "".join(
            f'<option value="{k}"{" selected" if k == sort else ""}>{v}</option>' for k, v in SORTS.items()
        )
        cats = ["", "shoes", "socks", "bags"]
        cat_opts = "".join(
            f'<option value="{c}"{" selected" if c == category else ""}>{c.title() or "All"}</option>' for c in cats
        )
        filters = (
            '<form class="filters" action="/search" method="get" aria-label="Filters">'
            f'<input type="hidden" name="q" value="{_e(q)}">'
            f'<label>Sort by<select name="sort" data-testid="sort">{sort_opts}</select></label>'
            f'<label>Category<select name="category" data-testid="category">{cat_opts}</select></label>'
            f'<label>Max price<input type="number" name="max_price" min="0" step="1" value="{_e(max_price)}" data-testid="max-price"></label>'
            f'<button type="submit">{self.l["apply_button"]}</button>'
            "</form>"
        )
        heading = f"Results for “{_e(q)}”" if q else "All products"
        if items:
            rows = "".join(
                f'<li data-testid="{self.l["result_testid"]}"><a href="/p/{p["slug"]}">{_e(p["name"])}</a> '
                f'<span class="price">${p["price"]:.2f}</span></li>'
                for p in items
            )
            body = f'<p data-testid="result-count">{len(items)} results</p><ul class="results">{rows}</ul>'
        else:
            body = '<p data-testid="no-results">No results found.</p>'
        return f"<h1>{heading}</h1>{filters}{body}"

    def item(self, p: dict) -> str:
        return (
            f'<article><h1>{_e(p["name"])}</h1>'
            f'<p class="price" data-testid="price">${p["price"]:.2f}</p>'
            f'<p>{_e(p["description"])}</p>'
            '<form method="post" action="/cart/add">'
            f'<input type="hidden" name="item" value="{p["slug"]}">'
            '<label>Quantity <input type="number" name="qty" value="1" min="1" max="9"></label> '
            f'<button type="submit" data-testid="{self.l["add_testid"]}">{self.l["add_button"]}</button>'
            "</form></article>"
        )

    def cart(self, cart: dict[str, int]) -> str:
        by_slug = {p["slug"]: p for p in _products()}
        lines = [(by_slug[s], q) for s, q in cart.items() if s in by_slug]
        if not lines:
            return '<h1>Your cart</h1><p data-testid="cart-empty">Your cart is empty.</p>'
        rows = "".join(
            f'<tr data-testid="cart-line"><td>{_e(p["name"])}</td><td>{q}</td><td>${p["price"] * q:.2f}</td></tr>'
            for p, q in lines
        )
        subtotal = sum(p["price"] * q for p, q in lines)
        return (
            "<h1>Your cart</h1>"
            f"<table><thead><tr><th>Item</th><th>Qty</th><th>Total</th></tr></thead><tbody>{rows}</tbody></table>"
            f'<p data-testid="subtotal">Subtotal: ${subtotal:.2f}</p>'
            '<form method="post" action="/order">'
            f'<button type="submit" data-testid="{self.l["place_testid"]}">{self.l["place_button"]}</button>'
            "</form>"
        )


# ---- request handler -------------------------------------------------------


def _make_handler(site: str, state: SiteState) -> type[BaseHTTPRequestHandler]:
    site_dir = SITES_DIR / site

    class Handler(BaseHTTPRequestHandler):
        server_version = "FixtureServer/1.0"

        def log_message(self, *args: object) -> None:  # keep test output quiet
            pass

        # -- helpers --
        def _send(self, body: str, status: int = 200, ctype: str = "text/html; charset=utf-8",
                  headers: dict[str, str] | None = None, cookies: list[str] | None = None) -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            for c in cookies or []:
                self.send_header("Set-Cookie", c)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _redirect(self, to: str, cookies: list[str] | None = None) -> None:
            self._send("", 303, headers={"Location": to}, cookies=cookies)

        def _cookies(self) -> dict[str, str]:
            c = SimpleCookie(self.headers.get("Cookie", ""))
            return {k: m.value for k, m in c.items()}

        def _form(self) -> dict[str, str]:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n).decode("utf-8") if n else ""
            return {k: v[0] for k, v in parse_qs(raw).items()}

        def _static(self, path: str) -> bool:
            rel = path.strip("/") or "index.html"
            for cand in (rel, rel + ".html", rel + "/index.html"):
                f = (site_dir / cand).resolve()
                if f.is_file() and site_dir.resolve() in f.parents and f.suffix in {".html", ".txt", ".css", ".js"}:
                    ctype = {".html": "text/html; charset=utf-8", ".txt": "text/plain; charset=utf-8",
                             ".css": "text/css", ".js": "application/javascript"}[f.suffix]
                    self._send(f.read_text(encoding="utf-8"), ctype=ctype)
                    return True
            return False

        def _not_found(self) -> None:
            self._send("<!doctype html><title>Not found</title><h1>404 Not found</h1>", 404)

        # -- dispatch --
        def do_HEAD(self) -> None:
            self.do_GET()

        def do_GET(self) -> None:
            self._count()
            if self._forced_failure():
                return
            if site in ("shop", "drift"):
                self._shop("GET")
            elif site == "blocked":
                self._blocked()
            elif site == "hover_menu":
                self._hover()

        def do_POST(self) -> None:
            self._count()
            if self._forced_failure():
                return
            if site in ("shop", "drift"):
                self._shop("POST")
            else:
                self._not_found()

        def _forced_failure(self) -> bool:
            if urlsplit(self.path).path == "/robots.txt" or not state.fail_next:
                return False
            code = state.fail_next.pop(0)
            self._send(f"<!doctype html><title>{code}</title><h1>Error {code}</h1>", code,
                       headers={"Retry-After": "0"})
            return True

        def _count(self) -> None:
            path = urlsplit(self.path).path
            if path != "/robots.txt":
                state.requests += 1
            state.paths.append(f"{self.command} {self.path}")

        # -- sites --
        def _shop(self, method: str) -> None:
            u = urlsplit(self.path)
            qs = {k: v[0] for k, v in parse_qs(u.query).items()}
            drift = site == "drift" and (state.drift or qs.get("drift") == "1")
            shop = _Shop(DRIFT_LABELS if drift else NORMAL_LABELS)
            cookies = self._cookies()
            cart = _parse_cart(cookies.get("cart"))
            consent = "consent" in cookies
            path = u.path.rstrip("/") or "/"

            def page(title: str, content: str, query: str = "") -> None:
                self._send(shop.page(title, content, cart=cart, consent=consent, query=query))

            if method == "POST":
                form = self._form()
                if path == "/consent":
                    back = urlsplit(self.headers.get("Referer") or "/")
                    target = (back.path or "/") + (f"?{back.query}" if back.query else "")
                    self._redirect(target,
                                   [f"consent={form.get('choice', 'essential')}; Path=/"])
                elif path == "/cart/add":
                    slug = form.get("item", "")
                    qty = int(form["qty"]) if form.get("qty", "").isdigit() else 1
                    if slug not in {p["slug"] for p in _products()}:
                        return self._not_found()
                    cart[slug] = cart.get(slug, 0) + max(1, qty)
                    self._redirect("/cart", [f"cart={_dump_cart(cart)}; Path=/"])
                elif path == "/login":
                    state.logins += 1
                    page("Signed in", "<h1>Signed in</h1>")
                elif path == "/order":
                    state.orders_placed += 1
                    self._send(
                        shop.page("Order placed", "<h1>Thank you!</h1><p>Your order has been placed.</p>",
                                  cart={}, consent=consent),
                        cookies=["cart=; Path=/; Max-Age=0"],
                    )
                else:
                    self._not_found()
                return

            if path == "/robots.txt":
                self._send((SITES_DIR / "shop" / "robots.txt").read_text(encoding="utf-8"), ctype="text/plain; charset=utf-8")
            elif path == "/":
                page("Home", shop.home())
            elif path == "/search":
                q = qs.get("q", "").strip()
                sort = qs.get("sort", "relevance")
                sort = sort if sort in SORTS else "relevance"
                page(f"Search: {q}" if q else "Search",
                     shop.search(q, sort, qs.get("category", ""), qs.get("max_price", "")), query=q)
            elif path.startswith("/p/"):
                p = next((p for p in _products() if p["slug"] == path[3:]), None)
                if p is None:
                    return self._not_found()
                page(p["name"], shop.item(p))
            elif path == "/cart":
                page("Cart", shop.cart(cart))
            elif path == "/logo.png":
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(_PNG)))
                self.end_headers()
                self.wfile.write(_PNG)
            elif path == "/login":
                page("Sign in", _LOGIN)
            elif path == "/admin":
                page("Admin", "<h1>Admin</h1><p>Staff only.</p>")
            else:
                self._not_found()

        def _blocked(self) -> None:
            path = urlsplit(self.path).path
            if path == "/robots.txt":
                return self._send("User-agent: *\nAllow: /\n", ctype="text/plain; charset=utf-8")
            if state.requests > state.block_after:
                return self._static("captcha.html")
            if self._static(path):
                return
            if path.startswith("/page"):
                n = _e(path[5:])
                return self._send(f"<!doctype html><title>Page {n}</title><h1>Page {n}</h1><p><a href='/'>Home</a></p>")
            self._not_found()

        def _hover(self) -> None:
            path = urlsplit(self.path).path
            if path == "/robots.txt":
                return self._send("User-agent: *\nAllow: /\n", ctype="text/plain; charset=utf-8")
            if self._static(path):
                return
            parts = [p for p in path.split("/") if p]
            if len(parts) == 2 and parts[0] in ("products", "help"):
                name = _e(parts[1].title())
                return self._send(
                    f"<!doctype html><title>{name}</title><h1>{name}</h1>"
                    f"<p>This is the {name} section.</p><p><a href='/'>Home</a></p>"
                )
            self._not_found()

    return Handler


# ---- server lifecycle ------------------------------------------------------


@contextmanager
def serve_site(name: str, host: str = "127.0.0.1", port: int = 0) -> Iterator[FixtureSite]:
    if name not in SITE_NAMES:
        raise ValueError(f"unknown fixture site {name!r}")
    state = SiteState()
    server = ThreadingHTTPServer((host, port), _make_handler(name, state))
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name=f"fixture-{name}", daemon=True)
    thread.start()
    try:
        yield FixtureSite(name=name, url=f"http://{host}:{server.server_address[1]}", state=state)
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":  # manual browsing: python -m fixtures.server shop 8000
    import sys

    site_name = sys.argv[1] if len(sys.argv) > 1 else "shop"
    port_no = int(sys.argv[2]) if len(sys.argv) > 2 else 8000
    with serve_site(site_name, port=port_no) as s:
        print(f"{site_name} on {s.url} (Ctrl+C to stop)")
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
