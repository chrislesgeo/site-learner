"""Recordings of fixture-shop demos, as the recorder produces them (for builder tests).

The e2e tests record the same demos through the real extension.
"""

from __future__ import annotations

from typing import Any

from brain.skills.schema import Recording

O = "http://127.0.0.1:8700"
SITE = "shop.fixture.test"


def tgt(role=None, name=None, testid=None, label=None, text=None, css=None) -> dict[str, Any]:
    return {"role": role, "name": name, "testid": testid, "label": label, "text": text, "css": css,
            "rect": {"x": 10, "y": 10, "width": 80, "height": 20}}


SEARCHBOX = tgt("searchbox", "Search", "search", "Search", None, '[data-testid="search"]')
SORT = tgt("combobox", "Sort by", "sort", "Sort by", None, '[data-testid="sort"]')
APPLY = tgt("button", "Apply", None, None, "Apply", "form.filters > button")
QTY = tgt("spinbutton", "Quantity", None, "Quantity", None, 'input[name="qty"]')
ADD = tgt("button", "Add to cart", "add-to-cart", None, "Add to cart", '[data-testid="add-to-cart"]')
CART_LINK = tgt("link", "Cart (1)", "cart-link", None, "Cart (1)", '[data-testid="cart-link"]')
PLACE = tgt("button", "Place order", "checkout", None, "Place order", '[data-testid="checkout"]')
SORT_OPTIONS = [{"value": "relevance", "label": "Relevance"}, {"value": "price_asc", "label": "Price: low to high"},
                {"value": "price_desc", "label": "Price: high to low"}]


def rec(name: str, events: list[dict[str, Any]], final_target: dict[str, Any] | None = None,
        goal: str = "", rid: str | None = None) -> Recording:
    return Recording.model_validate({
        "recording_id": rid or f"rec_{name.replace('_', '')}01", "site": SITE, "name": name,
        "goal": goal or name.replace("_", " "), "events": events,
        "snapshots": [{"t": 0, "url": events[0]["url"], "refs": '[e1] searchbox "Search"'}],
        "final_target": final_target,
    })


def search_demo() -> Recording:
    return rec("search_products", [
        {"t": 0, "type": "navigate", "url": O + "/"},
        {"t": 900, "type": "click", "target": SEARCHBOX},
        {"t": 1400, "type": "input", "target": SEARCHBOX, "value": "running", "value_kind": "literal"},
        {"t": 2100, "type": "input", "target": SEARCHBOX, "value": "running shoes", "value_kind": "param:query"},
        {"t": 2600, "type": "key", "key": "Enter", "target": SEARCHBOX},
        {"t": 3500, "type": "navigate", "url": O + "/search?q=running+shoes"},
        {"t": 5000, "type": "select", "target": SORT, "value": "price_desc", "value_kind": "param:sort",
         "options": SORT_OPTIONS},
        {"t": 5600, "type": "click", "target": APPLY},
        {"t": 5650, "type": "click", "target": APPLY},  # double click: noise
        {"t": 6400, "type": "navigate", "url": O + "/search?q=running+shoes&sort=price_desc&category=&max_price="},
    ], goal="search the catalogue and sort the results")


def add_to_cart_demo() -> Recording:
    return rec("add_to_cart", [
        {"t": 0, "type": "navigate", "url": O + "/p/trail-runner-x"},
        {"t": 800, "type": "click", "target": QTY},
        {"t": 1500, "type": "input", "target": QTY, "value": "2", "value_kind": "param:quantity"},
        {"t": 1700, "type": "key", "key": "Tab"},
        {"t": 2300, "type": "click", "target": ADD},
        {"t": 3100, "type": "navigate", "url": O + "/cart"},
    ], goal="add the open item to the cart")


def checkout_demo() -> Recording:
    return rec("go_to_checkout", [
        {"t": 0, "type": "navigate", "url": O + "/search?q=bag"},
        {"t": 900, "type": "click", "target": CART_LINK},
        {"t": 1800, "type": "navigate", "url": O + "/cart"},
    ], final_target=PLACE, goal="open the cart and stop at Place order")


def login_demo() -> Recording:
    return rec("sign_in", [
        {"t": 0, "type": "navigate", "url": O + "/login"},
        {"t": 700, "type": "input", "target": tgt("textbox", "Email", None, "Email", None, "#email"),
         "value": "builder@example.test", "value_kind": "literal"},
        {"t": 1500, "type": "input", "target": tgt(None, "Password", None, "Password", None, "#password"),
         "value_kind": "secret"},
        {"t": 1900, "type": "key", "key": "Enter"},
        {"t": 2600, "type": "navigate", "url": O + "/login"},
    ])
