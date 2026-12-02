"""Recording -> validated skill, end to end on the fixture shop (DirectCdpDriver session)."""

from __future__ import annotations

import json
from pathlib import Path

from brain.learn.devtools_import import from_devtools
from brain.learn.generate import SkillBuilder, write_result
from brain.learn.session import FixtureSession, start_url_of
from brain.skills.library import load_library

from ..learn_data import add_to_cart_demo, checkout_demo, login_demo, search_demo
from ..test_learn import DEVTOOLS

ROOT = Path(__file__).resolve().parents[3]


async def test_demos_build_into_active_skills(settings, helpers_bundle, tmp_path):
    site = load_library(ROOT / "fixtures" / "sites" / "shop").site
    out = tmp_path / "shop.fixture.test"
    async with FixtureSession(settings, site) as session:
        results = {}
        for rec in (search_demo(), add_to_cart_demo(), checkout_demo(), login_demo()):
            b = SkillBuilder(site, session.runner(start_url_of(rec)))
            res = await b.build(rec)
            write_result(res, out, rec)
            results[rec.name] = res
        assert session.fixture.state.orders_placed == 0

    s = results["search_products"]
    assert s.active, s.reasons
    assert len(s.inputs) >= 3 and s.report is not None and len(s.report.results) >= 3
    assert s.report.fast_path_ok is True and s.skill.fast_path is not None  # URL promotion validated
    assert s.skill.params["sort"].type == "enum"
    assert results["add_to_cart"].active, results["add_to_cart"].reasons
    c = results["go_to_checkout"]
    assert c.active, c.reasons  # stopped at Place order on every input
    assert all(r.status == "stopped_at_final" for r in c.report.results)
    assert not results["sign_in"].active and "hard rule 5" in results["sign_in"].reasons[0]

    written = json.loads((out / "skills" / "search_products.json").read_text(encoding="utf-8"))
    assert written["status"] == "active" and written["source"]["kind"] == "demonstration"
    assert written["usage_log"][-1]["outcome"] == "promoted"
    assert (out / "rejected" / "sign_in.json").is_file()
    notes = (out / "notes.md").read_text(encoding="utf-8")
    assert "`search_products` built from" in notes and "with a URL shortcut" in notes
    assert "running shoes" not in notes  # no parameter values in notes


async def test_devtools_export_builds(settings, helpers_bundle):
    site = load_library(ROOT / "fixtures" / "sites" / "shop").site
    rec = from_devtools(DEVTOOLS, site=site.domain, name="search_products", params={"trail": "query"})
    async with FixtureSession(settings, site) as session:
        res = await SkillBuilder(site, session.runner(start_url_of(rec))).build(rec)
    assert res.active, res.reasons
    assert res.skill.fast_path is not None and res.skill.source.recording_id.startswith("rec_dt")
