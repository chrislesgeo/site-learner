"""SPEC §10 static checks: each check fails a broken copy of a good skill."""

import copy
import json
from pathlib import Path

import pytest

from brain.skills.schema import Site, Skill
from brain.skills.scrub import Scrubber
from brain.skills.static_checks import check_skill, errors, registrable_domain

ROOT = Path(__file__).resolve().parents[2]
SHOP = ROOT / "fixtures" / "sites" / "shop"


def load(name: str) -> dict:
    return json.loads((SHOP / "skills" / f"{name}.json").read_text(encoding="utf-8"))


@pytest.fixture
def site() -> Site:
    return Site.model_validate_json((SHOP / "site.json").read_text(encoding="utf-8"))


def checks(doc: dict, site: Site | None = None, scrubber: Scrubber | None = None) -> set[str]:
    return {p.check for p in errors(check_skill(Skill.model_validate(doc), site, scrubber))}


def test_good_skill_passes(site):
    assert checks(load("search_products"), site) == set()


def test_param_names_and_use(site):
    d = load("search_products")
    d["params"]["product_id"] = {"type": "string", "required": False}
    assert "param_names" in checks(d, site)
    assert "params_used" in checks(d, site)  # product_id is never used
    d = load("search_products")
    d["steps"][0]["value"] = "{query} {colour}"
    assert "params_used" in checks(d, site)  # {colour} has no param


def test_no_personal_data(site):
    d = load("search_products")
    d["params"]["query"]["examples"] = ["shoes for priya@example.com"]
    assert "no_personal_data" in checks(d, site)
    d = load("search_products")
    d["description"] = "Search, as Asha Verma does"
    assert "no_personal_data" in checks(d, site, Scrubber(["Asha Verma"]))


def test_two_locators(site):
    d = load("add_to_cart")
    d["steps"][1]["target"] = {"role": "button", "name": "Add to cart"}
    assert "two_locators" in checks(d, site)


def test_no_password_fill(site):
    d = load("search_products")
    d["steps"][0]["target"] = {"role": "textbox", "name": "Password", "alts": ["input[type=password]"]}
    assert "no_password_fill" in checks(d, site)


def test_long_digit_runs_are_warnings(site):
    d = load("add_to_cart")
    d["steps"][1]["target"]["alts"].append("#btn-8812736")
    problems = check_skill(Skill.model_validate(d), site)
    assert [p.severity for p in problems if p.check == "unstable_selector"] == ["warning"]
    assert not errors(problems)


@pytest.mark.parametrize("url,ok", [
    ("/cart", True), ("https://shop.fixture.test/cart", True), ("https://www.shop.fixture.test/x", True), ("https://shop.fixture-shop.test/x", False),
    ("https://evil.test/cart", False), ("cart", False), ("javascript:alert(1)", False),
])
def test_urls(site, url, ok):
    d = load("go_to_checkout")
    d["steps"][0]["url"] = url
    assert ("urls" not in checks(d, site)) is ok


def test_registrable_domain():
    assert registrable_domain("www.example.co.in") == "example.co.in"
    assert registrable_domain("m.shop.example.com") == "example.com"


def test_size_and_agentic(site):
    d = load("search_products")
    d["steps"] = d["steps"] * 5
    assert "size" in checks(d, site)
    d = load("search_products")
    d["steps"] += [{"op": "agentic", "instruction": "pick one", "max_steps": 3}] * 3
    assert "agentic" in checks(d, site)


def test_final_skills(site):
    d = load("go_to_checkout")
    d["steps"][-1] = {"op": "click", "target": {"role": "button", "name": "Other", "alts": ["#x"]}}
    assert "final" in checks(d, site)


def test_post_needs_an_assertion(site):
    d = load("search_products")
    d["post"]["assert"] = []
    assert "post" in checks(d, site)


def test_cloud_host_only_on_cloud_ok_sites(site):
    d = load("search_products")
    d["hosts"] = ["extension", "cloud"]
    assert "hosts" in checks(d, site)
    ok_site = site.model_copy(update={"cloud_ok": True})
    assert "hosts" not in checks(d, ok_site)


def test_against_the_site(site):
    d = load("search_products")
    d["post"]["page_type"] = "nowhere"
    assert "page_types" in checks(d, site)
    forbidden = copy.deepcopy(site)
    forbidden.automation.status = "forbidden"
    assert "site" in checks(load("search_products"), forbidden)
