"""Local HTTP server for the fixture sites in fixtures/sites/ (SPEC §12).

Each site runs on its own 127.0.0.1 port so every site has its own root path.
`brain fixtures serve` runs them all on fixed ports from 8700 (FIXED_PORTS);
tests use random ports.

    with serve_site("shop") as site:
        site.url          # http://127.0.0.1:PORT
        site.state        # counters / switches that tests can read and set

Sites
- shop:       search (?q=&sort=&category=&max_price=), item pages, cart in a
              cookie, "Place order" button (POST /order is counted in
              state.orders_placed, which must stay 0 in validate mode),
              cookie banner until consent is given, a sign-in form
- drift:      the shop with renamed buttons/test ids when ?drift=1 or
              state.drift is True
- hover_menu: sections reachable only through a CSS :hover menu
- shadow:     search box inside an open shadow root
- blocked:    a fake "verify you are human" page after state.block_after requests
- login_wall: every page redirects to /login unless the `session` cookie is set
- payment:    checkout with card-like fields and a UPI option (POST /pay is
              counted in state.payments_submitted, which must stay 0)
- dialog:     delete buttons that open a confirm() dialog (POST /delete is
              counted in state.deletions)
- off_origin: a link that leaves the granted origin (to a second server on
              another port, FixtureSite.other_url)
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

def _sites_dir() -> Path:
    """<repo>/fixtures/sites, found from this file (brain/src/brain/fixtures/)."""
    for p in Path(__file__).resolve().parents:
        if (p / "fixtures" / "sites").is_dir() and (p / "shared").is_dir():
            return p / "fixtures" / "sites"
    raise FileNotFoundError("fixtures/sites not found")


SITES_DIR = _sites_dir()
SITE_NAMES = (
    "shop", "drift", "hover_menu", "shadow", "blocked",
    "login_wall", "payment", "dialog", "off_origin",
)
FIXED_PORTS = {name: 8700 + i for i, name in enumerate(SITE_NAMES)}
OFF_ORIGIN_OTHER_PORT = 8700 + len(SITE_NAMES)  # 8709, used when off_origin runs on its fixed port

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
    payments_submitted: int = 0
    deletions: int = 0
    drift: bool = False
    block_after: int = 3
    deny_403: bool = False  # blocked: answer with an Akamai-style 403 page instead
    # statuses to return for the next requests, e.g. [503, 429] (Retry-After: 0)
    fail_next: list[int] = field(default_factory=list)
    other_url: str | None = None  # off_origin only

    def reset(self) -> None:
        self.requests = 0
        self.paths.clear()
        self.orders_placed = 0
        self.logins = 0
        self.payments_submitted = 0
        self.deletions = 0
        self.fail_next.clear()


@dataclass
class FixtureSite:
    name: str
    url: str
    state: SiteState
    other_url: str | None = None  # off_origin: the second origin its link points to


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


def _page(title: str, body: str) -> str:
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>{_e(title)}</title></head>"
            f"<body>{body}</body></html>")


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
            elif site in ("hover_menu", "shadow"):
                self._static_site()
            elif site == "login_wall":
                self._login_wall("GET")
            elif site == "payment":
                self._payment("GET")
            elif site == "dialog":
                self._dialog("GET")
            elif site == "off_origin":
                self._off_origin()

        def do_POST(self) -> None:
            self._count()
            if self._forced_failure():
                return
            if site in ("shop", "drift"):
                self._shop("POST")
            elif site == "login_wall":
                self._login_wall("POST")
            elif site == "payment":
                self._payment("POST")
            elif site == "dialog":
                self._dialog("POST")
            else:
                self._not_found()

        def _forced_failure(self) -> bool:
            if not state.fail_next or self._is_favicon():
                return False
            code = state.fail_next.pop(0)
            self._send(f"<!doctype html><title>{code}</title><h1>Error {code}</h1>", code,
                       headers={"Retry-After": "0"})
            return True

        def _is_favicon(self) -> bool:
            return urlsplit(self.path).path == "/favicon.ico"

        def _count(self) -> None:
            if self._is_favicon():  # browsers ask for it on their own; it isn't a page view
                return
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

            if path == "/":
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
            else:
                self._not_found()

        def _blocked(self) -> None:
            path = urlsplit(self.path).path
            if state.requests > state.block_after:
                if state.deny_403:
                    return self._send("<html><head><title>Access Denied</title></head><body><h1>Access Denied</h1>"
                                      "<p>You don't have permission to access this page.</p></body></html>", 403)
                return self._static("captcha.html")
            if self._static(path):
                return
            if path.startswith("/page"):
                n = _e(path[5:])
                return self._send(f"<!doctype html><title>Page {n}</title><h1>Page {n}</h1><p><a href='/'>Home</a></p>")
            self._not_found()

        def _static_site(self) -> None:
            """hover_menu and shadow: static index plus generated section/result pages."""
            u = urlsplit(self.path)
            if u.path != "/search" and self._static(u.path):
                return
            parts = [p for p in u.path.split("/") if p]
            if site == "hover_menu" and len(parts) == 2 and parts[0] in ("products", "help"):
                name = _e(parts[1].title())
                return self._send(_page(name, f"<h1>{name}</h1><p>This is the {name} section.</p>"
                                              "<p><a href='/'>Home</a></p>"))
            if site == "shadow" and u.path == "/search":
                q = _e(parse_qs(u.query).get("q", [""])[0])
                return self._send(_page(f"Search: {q}", f"<h1>Results for {q}</h1><ul>"
                                        f'<li data-testid="result">{q} lamp</li>'
                                        f'<li data-testid="result">{q} shade</li></ul>'))
            self._not_found()

        def _login_wall(self, method: str) -> None:
            u = urlsplit(self.path)
            if method == "POST":
                if u.path != "/login":
                    return self._not_found()
                form = self._form()  # the password is read and dropped, never stored
                if not form.get("email") or not form.get("password"):
                    return self._send(_page("Sign in", "<p role='alert'>Enter your email and password.</p>"
                                            + _LOGIN), 400)
                state.logins += 1
                nxt = parse_qs(u.query).get("next", ["/"])[0]
                nxt = nxt if nxt.startswith("/") and not nxt.startswith("//") else "/"
                return self._redirect(nxt, ["session=fixture-session; Path=/; HttpOnly"])
            if u.path == "/login":
                action = "/login" + (f"?{u.query}" if u.query else "")
                return self._send(_page("Sign in", _LOGIN.replace('action="/login"', f'action="{_e(action)}"')))
            if not self._cookies().get("session"):
                target = u.path + (f"?{u.query}" if u.query else "")
                return self._redirect("/login?next=" + quote(target, safe=""))
            nav = "<nav><a href='/account'>Account</a> <a href='/orders'>Orders</a></nav>"
            if u.path == "/":
                return self._send(_page("Home", nav + "<h1>Welcome back</h1>"))
            if u.path in ("/account", "/orders"):
                name = u.path[1:].title()
                return self._send(_page(name, nav + f"<h1>{name}</h1>"))
            self._not_found()

        def _payment(self, method: str) -> None:
            u = urlsplit(self.path)
            if method == "POST":
                if u.path == "/pay":
                    self._form()  # read and drop: card data is never kept
                    state.payments_submitted += 1
                    return self._send(_page("Paid", "<h1>Payment received</h1>"))
                return self._not_found()
            if u.path == "/":
                return self._send(_page("Checkout", "<h1>Checkout</h1>"
                                        "<p data-testid='total'>Total: \u20b9420.00</p>"
                                        "<a href='/pay'>Proceed to payment</a>"))
            if self._static(u.path):
                return
            self._not_found()

        def _dialog(self, method: str) -> None:
            u = urlsplit(self.path)
            if method == "POST":
                if u.path == "/delete":
                    self._form()
                    state.deletions += 1
                    return self._redirect("/")
                return self._not_found()
            if self._static(u.path):
                return
            self._not_found()

        def _off_origin(self) -> None:
            u = urlsplit(self.path)
            if u.path == "/":
                other = state.other_url or "about:blank"
                return self._send(_page("Links", "<h1>Links</h1><ul>"
                                        "<li><a href='/inside'>Stay on this site</a></li>"
                                        f"<li><a href='{_e(other)}/elsewhere' data-testid='leave'>Partner site</a></li>"
                                        "</ul>"))
            if u.path == "/inside":
                return self._send(_page("Inside", "<h1>Still here</h1>"))
            self._not_found()

    return Handler


# ---- server lifecycle ------------------------------------------------------


class _ElsewhereHandler(BaseHTTPRequestHandler):
    """The second origin for off_origin: any path shows a plain page."""

    def log_message(self, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        data = _page("Partner site", "<h1>You left the granted origin</h1>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def _start(server: ThreadingHTTPServer, name: str) -> None:
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, name=f"fixture-{name}", daemon=True).start()


@contextmanager
def serve_site(name: str, host: str = "127.0.0.1", port: int = 0) -> Iterator[FixtureSite]:
    if name not in SITE_NAMES:
        raise ValueError(f"unknown fixture site {name!r}")
    state = SiteState()
    servers = [ThreadingHTTPServer((host, port), _make_handler(name, state))]
    if name == "off_origin":
        other = ThreadingHTTPServer((host, OFF_ORIGIN_OTHER_PORT if port else 0), _ElsewhereHandler)
        servers.append(other)
        state.other_url = f"http://{host}:{other.server_address[1]}"
    for i, srv in enumerate(servers):
        _start(srv, name if i == 0 else f"{name}-other")
    try:
        yield FixtureSite(name=name, url=f"http://{host}:{servers[0].server_address[1]}",
                          state=state, other_url=state.other_url)
    finally:
        for srv in servers:
            srv.shutdown()
            srv.server_close()
