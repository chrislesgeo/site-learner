import pytest

from brain.exec.params import ParamError, Unbound, bind, fill, fill_obj, fill_regex, fill_url, placeholders_in
from brain.skills.schema import Param

SPEC = {
    "query": Param(type="string", required=True),
    "sort": Param(type="enum", values=["relevance", "price_asc"], required=False),
    "max_price": Param(type="number", required=False),
    "quantity": Param(type="integer", required=False),
    "gift": Param(type="boolean", required=False),
}


def test_bind_types_and_errors():
    assert bind(SPEC, {"query": "shoes", "max_price": 60.0, "quantity": "2", "gift": True}) == {
        "query": "shoes", "max_price": "60", "quantity": "2", "gift": "true"}
    assert bind(SPEC, {"query": "x", "max_price": 12.5}) == {"query": "x", "max_price": "12.5"}
    for bad in [{}, {"query": "x", "sort": "cheapest"}, {"query": "x", "nope": 1}, {"query": 3},
                {"query": "x", "quantity": 1.5}, {"query": "x", "gift": "yes"}, {"query": "x", "max_price": "a"}]:
        with pytest.raises(ParamError):
            bind(SPEC, bad)


def test_fill_url_encodes_and_drops_unset_optional_pairs():
    assert fill_url("/search?q={query}&sort={sort}", {"query": "running shoes & socks"}) == \
        "/search?q=running+shoes+%26+socks"
    assert fill_url("/search?q={query}&sort={sort}", {"query": "a", "sort": "price_asc"}) == "/search?q=a&sort=price_asc"
    assert fill_url("/p/{query}", {"query": "a b/c"}) == "/p/a%20b%2Fc"
    with pytest.raises(Unbound):
        fill_url("/p/{query}", {})


def test_fill_and_regex():
    assert fill("text={item_name}", {"item_name": "Trail Runner X"}) == "text=Trail Runner X"
    with pytest.raises(Unbound):
        fill("{sort}", {})
    assert fill_regex("[?&]q={query}(&|$)", {"query": "a+b c"}) == r"[?&]q=a%2Bb(?:\+|%20)c(&|$)"
    pat = fill_regex("[?&]q={query}(&|$)", {"query": "running shoes"})
    import re
    assert re.search(pat, "/search?q=running+shoes") and re.search(pat, "/search?q=running%20shoes&x=1")
    assert not re.search(pat, "/search?q=running%2Bshoes")
    assert fill_obj({"role": "link", "name": "{n}", "alts": ["text={n}"]}, {"n": "X"}) == {
        "role": "link", "name": "X", "alts": ["text=X"]}
    assert placeholders_in({"a": ["{x}", {"b": "{y} {x}"}], "n": 3}) == {"x", "y"}
