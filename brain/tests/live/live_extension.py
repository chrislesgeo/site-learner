"""Live read-only test through the real extension in the human's Chrome (run only when they ask).

    uv run python tests/live/live_extension.py

1. Starts the brain hub on 127.0.0.1:8787 and prints a pairing code.
2. The human loads extension/dist unpacked in a separate Chrome profile, pairs
   it, and grants the sites they want tested in the side panel.
3. When runs/live-go exists, it tests every granted site, one at a time:
   home page, search (by URL where the skill has one), read the results.
   Sites that blocked Playwright (Meesho, Ajio, Swiggy): home page only.
   Validate mode, signed out, >= 3 s between navigations, ~4 pages per site,
   a challenge stops that site with no retry.

Hard rule 8 was waived by the owner for this test (docs/ISSUES.md #21); Myntra
runs with an explicit logged override. Reports: runs/live-ext-<domain>-<time>.json.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from dataclasses import asdict
from pathlib import Path

import uvicorn

from brain.api.devices import DeviceStore
from brain.api.hub import Hub, RunRefused
from brain.config import Settings
from brain.drivers.direct import helper_names
from brain.drivers.relay import RelayDriver
from brain.exec.executor import Executor, trace_url
from brain.exec.guard import ServerGuard
from brain.exec.pacing import Pacer
from brain.exec.verify import final_hazards
from brain.skills.library import load_library
from brain.skills.schema import Site

ROOT = Path(__file__).resolve().parents[3]
S = Settings(ROOT)
GO = S.runs_dir / "live-go"
WAIVER = "owner waived hard rule 8 for the 2026-12-02 read-only live test"
QUERIES = {"bigbasket.com": {"query": "milk"}, "nykaa.com": {"query": "lipstick"},
           "zomato.com": {"query": "biryani", "city": "bangalore"}}
HOME_ONLY = ["meesho.com", "ajio.com", "swiggy.com"]  # blocked Playwright on 2026-12-02
TYPED = "--typed" in sys.argv  # search through the search box (fill + Enter) instead of the URL


def home_only_site(domain: str) -> Site:
    return Site.model_validate({
        "domain": domain,
        "automation": {"status": "unclear", "checked": "2026-12-02", "note": "terms NOT checked; " + WAIVER},
        "cloud_ok": False, "page_types": {"home": {"url_pattern": "^/$", "landmarks": []}},
        "logged_in_marker": [], "hazards": [],
        "challenge_markers": ["text=/verify you are human/i", "text=/^access denied$/i"],
        "politeness": {"min_interval_s": 3.0, "max_pages_per_run": 4},
        "stats": {"runs": 0, "challenges": 0, "handoffs": 0},
    })


def summary(r) -> dict:
    return {"skill": r.skill_id, "status": r.status, "via": r.via, "reason": r.reason[:300],
            "steps": [{k: v for k, v in asdict(t).items() if k in ("index", "op", "outcome", "matched", "url_after",
                                                                    "ms", "relay_calls", "bytes", "note")}
                      for t in r.trace]}


async def test_site(hub: Hub, device_id: str, domain: str, site: Site, skills: dict) -> dict:
    origin = f"https://www.{domain}"
    pacer = Pacer(S.politeness.for_site(site.politeness.overrides()))
    run_id = f"live-{domain}-{int(time.time())}"
    d = RelayDriver(hub, device_id=device_id, run_id=run_id, origin=origin, pacer=pacer,
                    helpers=helper_names(S.shared_dir), request_timeout_s=45)
    report: dict = {"domain": domain, "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "results": []}
    try:
        await d.start(mode="validate", site_status=site.automation.status,
                      title=f"Live test: {domain} (read-only)", hazards=final_hazards(site),
                      politeness={"min_interval_s": pacer.rules.min_interval_s,
                                  "max_pages_per_run": pacer.rules.max_pages_per_run})
    except RunRefused as e:
        report["refused"] = e.reason
        return report
    status = "ok"
    try:
        ex = Executor(d, site=site, origin=origin, run_id=run_id, guard=ServerGuard("validate"), pacer=pacer,
                      target_timeout_s=8.0, wait_timeout_s=15.0, verify_timeout_s=10.0,
                      fast_path_verify_timeout_s=10.0, poll_s=0.3,
                      allow_forbidden=WAIVER if site.automation.status == "forbidden" else None)
        await d.step(f"Opening the {domain} home page")
        await pacer.wait_slot()
        await d.navigate(origin + "/", timeout_s=30)
        await asyncio.sleep(2)  # let it render before the first look (test only)
        st = await d.helper("pageState", site={"challenge_markers": site.challenge_markers})
        report["home"] = {k: st.get(k) for k in ("http_status", "title", "challenge", "challenge_reasons",
                                                 "login_form", "path")}
        blocked = st.get("challenge") or st.get("http_status") in (403, 429, 503)
        if blocked or not skills:
            status = "stopped_at_final" if blocked else "ok"
            return report
        await d.step(f"Searching {domain}")
        search = skills["search_products"]
        if TYPED and any(st.op == "fill" for st in search.steps):
            search = search.model_copy(update={"fast_path": None})  # use the search box: typing + Enter
        r = await ex.run(search, QUERIES.get(domain, {"query": "running shoes"}))
        report["results"].append(summary(r))
        if r.ok:
            await d.step("Reading the results")
            listed = await ex.run(skills["list_results"])
            rows = listed.data.get("rows", [])
            report["results"].append(summary(listed) | {"rows": len(rows),
                                                         "sample_names": [str(x.get("name"))[:60] for x in rows[:3]]})
        else:
            status = "failed"
    except Exception as e:  # noqa: BLE001 - record and move on to the next site
        report["error"] = f"{type(e).__name__}: {e}"
        status = "failed"
    finally:
        t = d.navigation_log
        report["navigations"] = [[round(e["t"] - t[0]["t"], 1), e["kind"], trace_url(e["url"])] for e in t] if t else []
        report |= {"pages": pacer.pages, "relay_calls": d.relay_calls, "bytes": d.bytes, "paused": d.paused,
                   "min_gap_s": min((b - a for a, b in zip(pacer.navigation_times, pacer.navigation_times[1:])),
                                    default=None)}
        await d.end("ok" if status == "ok" else "failed", f"live test of {domain} done")
    return report


async def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    hub = Hub(DeviceStore(ROOT / "state" / "devices.json"))
    server = uvicorn.Server(uvicorn.Config(hub.app, host="127.0.0.1", port=8787, log_level="warning",
                                           timeout_graceful_shutdown=2))
    task = asyncio.create_task(server.serve())
    GO.unlink(missing_ok=True)
    print(f"PAIRING CODE: {hub.devices.new_code()}  (valid 5 minutes)", flush=True)
    code_at = time.monotonic()
    while not GO.exists():
        await asyncio.sleep(1)
        if not hub.connections and time.monotonic() - code_at > 240:
            print(f"PAIRING CODE: {hub.devices.new_code()}  (valid 5 minutes)", flush=True)
            code_at = time.monotonic()
        if hub.connections and not getattr(main, "_said", False):
            print("extension connected", flush=True)
            main._said = True  # type: ignore[attr-defined]
    conn = await hub.connection(timeout_s=30)
    granted = set(conn.hello["granted_origins"]) if conn.hello else set()
    print("granted:", sorted(granted), flush=True)
    plan: list[tuple[str, Site, dict]] = []
    for p in sorted((ROOT / "sites").iterdir()):
        if (p / "site.json").is_file():
            lib = load_library(p)
            plan.append((p.name, lib.site, lib.skills))
    if not TYPED:
        plan += [(d, home_only_site(d), {}) for d in HOME_ONLY]
    for domain, site, skills in plan:
        if f"https://www.{domain}" not in granted:
            print(f"{domain}: not granted, skipped", flush=True)
            continue
        report = await test_site(hub, conn.device_id, domain, site, skills)
        out = S.runs_dir / f"live-ext-{domain}-{time.strftime('%Y%m%d-%H%M%S')}.json"
        out.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
        res = report.get("results", [])
        print(domain, "home:", report.get("home", {}).get("http_status"), "challenge:",
              report.get("home", {}).get("challenge"), "|", [(x["skill"], x["status"], x.get("rows")) for x in res],
              report.get("refused") or report.get("error") or "", flush=True)
        await asyncio.sleep(3)
    print("DONE", flush=True)
    GO.unlink(missing_ok=True)
    server.should_exit = True
    await task


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
