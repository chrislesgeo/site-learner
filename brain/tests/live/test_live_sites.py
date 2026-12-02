"""Live read-only check of the hand-written skills in sites/ (run only when the human asks).

    uv run pytest -m live -k <domain> tests/live/test_live_sites.py

Per site: home page -> search_products by its steps (not the fast path) ->
list_results -> open_item on the first result. Validate mode, visible window,
fresh profile, not signed in, real-clock pacing from site.json, no retries on
a challenge. A report per site goes to runs/live-<domain>-<time>.json
(gitignored, retention-limited).

Hard rule 8: these sites' terms were not checked; the owner waived the rule for
a one-off test on 2026-12-02 (docs/ISSUES.md). Don't run this again without
permission or a terms check.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict
from pathlib import Path

import pytest

from brain.config import Settings
from brain.drivers.direct import DirectCdpDriver
from brain.drivers.gate import RunGuardState
from brain.exec.executor import Executor, trace_url
from brain.exec.guard import ServerGuard
from brain.exec.pacing import Pacer
from brain.exec.verify import final_hazards
from brain.skills.library import load_library

ROOT = Path(__file__).resolve().parents[3]
SITES = sorted(p.name for p in (ROOT / "sites").iterdir() if (p / "site.json").is_file()) \
    if (ROOT / "sites").is_dir() else []
QUERIES = {"bigbasket.com": {"query": "milk"}, "nykaa.com": {"query": "lipstick"},
           "zomato.com": {"query": "biryani", "city": "bangalore"}}


def _summary(r) -> dict:
    return {"skill": r.skill_id, "status": r.status, "via": r.via, "reason": r.reason[:300],
            "steps": [{k: v for k, v in asdict(t).items() if k in ("index", "op", "outcome", "locators_tried",
                                                                    "matched", "url_after", "ms", "relay_calls",
                                                                    "bytes", "note")} for t in r.trace]}


@pytest.mark.live
@pytest.mark.parametrize("domain", SITES)
async def test_live_site(domain: str) -> None:
    settings = Settings(ROOT)
    lib = load_library(ROOT / "sites" / domain)
    origin = f"https://www.{domain}"
    pacer = Pacer(settings.politeness.for_site(lib.site.politeness.overrides()))
    run = RunGuardState(f"live-{domain}", "validate", {origin, f"https://{domain}"}, pacer,
                        hazards=final_hazards(lib.site))
    report: dict = {"domain": domain, "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "results": []}
    async with DirectCdpDriver.launch(run=run, allowlist=settings.relay_allowlist, bundle=settings.helpers_bundle,
                                      shared_dir=settings.shared_dir, headless=False) as d:
        ex = Executor(d, site=lib.site, origin=origin, run_id=run.run_id, guard=ServerGuard("validate"), pacer=pacer,
                      target_timeout_s=8.0, wait_timeout_s=15.0, verify_timeout_s=10.0,
                      fast_path_verify_timeout_s=8.0, poll_s=0.3,
                      allow_forbidden="owner waived hard rule 8 for the 2026-12-02 read-only live test")
        try:
            search = lib.skill("search_products")
            params = QUERIES.get(domain, {"query": "running shoes"})
            if any(s.op != "goto" for s in search.steps):  # exercise the search box, not the URL shortcut
                await pacer.wait_slot()
                await d.navigate(origin + "/", timeout_s=30)
                search = search.model_copy(update={"fast_path": None})
            r = await ex.run(search, params)
            report["results"].append(_summary(r))
            if r.ok:
                listed = await ex.run(lib.skill("list_results"))
                rows = listed.data.get("rows", [])
                report["results"].append(_summary(listed) | {"rows": len(rows)})
                name = next((row["name"] for row in rows if row.get("name") and not set("'\"") & set(row["name"])), None)
                if name:
                    opened = await ex.run(lib.skill("open_item"), {"item_name": name.strip()})
                    report["results"].append(_summary(opened))
        finally:
            t0 = d.navigation_log[0]["t"] if d.navigation_log else 0
            report["navigations"] = [[round(e["t"] - t0, 1), e["kind"], trace_url(e["url"])] for e in d.navigation_log]
            report |= {"pages": pacer.pages, "relay_calls": d.relay_calls, "bytes": d.bytes,
                       "blocked_commands": run.blocked, "paused": d.paused,
                       "min_gap_s": min((b - a for a, b in zip(pacer.navigation_times, pacer.navigation_times[1:])),
                                        default=None)}
            out = settings.runs_dir / f"live-{domain}-{time.strftime('%Y%m%d-%H%M%S')}.json"
            out.parent.mkdir(exist_ok=True)
            out.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    assert report["results"][0]["status"] in ("ok", "challenge", "login"), report["results"][0]["reason"]
