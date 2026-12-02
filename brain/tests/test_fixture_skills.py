"""The hand-written fixture skills: valid against the JSON Schema, and clean under §10."""

import json
from pathlib import Path

import jsonschema
import pytest

from brain.fixtures.server import SITE_NAMES
from brain.skills.library import load_library
from brain.skills.static_checks import check_skill

ROOT = Path(__file__).resolve().parents[2]
SITES = ROOT / "fixtures" / "sites"
WITH_SKILLS = sorted(p.parent.name for p in SITES.glob("*/site.json"))


@pytest.fixture(scope="module")
def schema():
    return json.loads((ROOT / "shared" / "skill.schema.json").read_text(encoding="utf-8"))


def validator(schema, defname):
    return jsonschema.Draft202012Validator({"$ref": f"#/$defs/{defname}", "$defs": schema["$defs"]})


def test_the_acceptance_skills_exist():
    assert {"shop", "hover_menu", "shadow"} <= set(WITH_SKILLS)
    shop = load_library(SITES / "shop")
    assert set(shop.skills) == {"search_products", "filter_results", "open_item", "add_to_cart", "go_to_checkout"}
    assert shop.skill("go_to_checkout").final
    assert [s.final for s in shop.skills.values()].count(True) == 1


@pytest.mark.parametrize("name", WITH_SKILLS)
def test_site_and_skills_validate_and_pass_static_checks(schema, name):
    assert name in SITE_NAMES
    lib = load_library(SITES / name)
    assert lib.site.domain == f"{name.replace('_', '-')}.fixture.test"
    validator(schema, "Site").validate(json.loads((SITES / name / "site.json").read_text(encoding="utf-8")))
    for f in sorted((SITES / name / "skills").glob("*.json")):
        validator(schema, "Skill").validate(json.loads(f.read_text(encoding="utf-8")))
    for skill in lib.skills.values():
        assert check_skill(skill, lib.site) == [], skill.id
        assert skill.source.kind == "hand_written"
        assert skill.site == lib.site.domain


def test_fixture_sites_keep_human_pace():
    for name in WITH_SKILLS:
        assert load_library(SITES / name).site.politeness.min_interval_s >= 2.0
