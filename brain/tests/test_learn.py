"""Builder pieces without a browser: compile, URL promotion, inputs, model answers, store, DevTools import."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from brain.learn.compile import CompileError, compile_recording, promote_url, target_from
from brain.learn.devtools_import import ImportError_, from_devtools
from brain.learn.generate import SkillBuilder
from brain.learn.recordings import RecordingRejected, RecordingStore
from brain.learn.validate import classify
from brain.exec.executor import SkillResult
from brain.llm.client import FakeClient
from brain.skills.library import load_library
from brain.skills.schema import RecordedTarget, dump
from brain.skills.scrub import Scrubber
from brain.skills.static_checks import check_skill, errors

from .learn_data import add_to_cart_demo, checkout_demo, login_demo, search_demo

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def site():
    return load_library(ROOT / "fixtures" / "sites" / "shop").site


def test_compile_search_demo(site):
    s = compile_recording(search_demo(), site)
    ops = [st.op for st in s.steps]
    assert ops == ["fill", "press", "wait", "select", "click", "wait"]  # focus click, double click dropped
    assert dump(s.steps[0])["value"] == "{query}"
    assert s.params["query"].type == "string" and s.params["query"].examples == ["running shoes"]
    assert s.params["sort"].type == "enum" and s.params["sort"].values == ["relevance", "price_asc", "price_desc"]
    assert s.pre.page_types == ["home"] and s.post.page_type == "search_results"
    asserts = [dump(a) for a in s.post.assert_]
    assert {"min_count": {"selector": "role=form[name=Filters]", "n": 1}} in asserts
    assert {"url_matches": "[?&]q={query}(&|$)"} in asserts and {"url_matches": "[?&]sort={sort}(&|$)"} in asserts
    assert s.source.kind == "demonstration" and s.source.recording_id == "rec_searchproducts01"
    assert errors(check_skill(s, site)) == []


def test_url_promotion(site):
    r = search_demo()
    s = promote_url(compile_recording(r, site), r)
    assert s.fast_path is not None
    assert s.fast_path.goto == "/search?q={query}&sort={sort}&category=&max_price="
    # not every param in the URL: no fast path
    a = add_to_cart_demo()
    assert promote_url(compile_recording(a, site), a).fast_path is None


def test_compile_integer_param_and_tab_noise(site):
    s = compile_recording(add_to_cart_demo(), site)
    assert [st.op for st in s.steps] == ["fill", "click", "wait"]
    assert s.params["quantity"].type == "integer"
    assert s.pre.page_types == ["item"] and s.post.page_type == "cart"


def test_compile_final_demo(site):
    s = compile_recording(checkout_demo(), site)
    assert s.final and s.kind == "act"
    assert dump(s.final_target)["role"] == "button" and dump(s.final_target)["name"] == "Place order"
    assert dump(s.steps[-1])["target"] == dump(s.final_target)
    assert errors(check_skill(s, site)) == []


def test_cookie_banner_clicks_are_not_part_of_the_skill(site):
    from .learn_data import O, tgt
    r = add_to_cart_demo()
    events = [e.model_dump() for e in r.events]
    events[1:1] = [
        {"t": 300, "type": "click", "target": tgt("button", "Reject all", None, None, "Reject all", "#reject")},
        {"t": 600, "type": "navigate", "url": O + "/p/trail-runner-x"},
    ]
    r2 = r.model_copy(update={"events": type(r).model_validate({**r.model_dump(), "events": events}).events})
    s = compile_recording(r2, site)
    assert [st.op for st in s.steps] == ["fill", "click", "wait"]


def test_secret_demos_are_refused(site):
    with pytest.raises(CompileError, match="hard rule 5"):
        compile_recording(login_demo(), site)


def test_target_locator_order():
    t = target_from(RecordedTarget(role="button", name="Add to cart", testid="add-to-cart", label=None,
                                   text="Add to cart", css='[data-testid="add-to-cart"]'))
    assert t == {"role": "button", "name": "Add to cart",
                 "alts": ['[data-testid="add-to-cart"]', "text=Add to cart"]}
    t = target_from(RecordedTarget(role=None, name=None, testid=None, label=None, text=None, css="form > input"))
    assert t == {"alts": ["form > input"]}


def test_classify():
    s = compile_recording(search_demo(), load_library(ROOT / "fixtures" / "sites" / "shop").site)
    def res(status, reason=""):
        return SkillResult("x", status, reason)
    assert classify(s, res("ok")) == (True, None)
    assert classify(s, res("stopped_at_final")) == (False, "blocked_by_guard")
    assert classify(s, res("failed", "no locator has exactly one visible match (...)"))[1] == "selector_drift"
    assert classify(s, res("failed", "select failed (no_such_option): x"))[1] == "enum_gap"
    assert classify(s, res("failed", "verification failed: page type"))[1] == "wrong_page"
    assert classify(s, res("failed", "wait timed out: x"))[1] == "timeout"
    assert classify(s, res("challenge"))[1] == "challenge"
    assert classify(s, res("login"))[1] == "login_needed"


async def test_model_refinement_inputs_and_meter(site, settings):
    r = search_demo()
    draft = promote_url(compile_recording(r, site), r)
    better = dump(draft) | {"description": "Search the shop for a product and sort the results."}

    def responder(role, phase, messages):
        text = messages[0]["content"]
        if "Improve this draft" in text:
            return json.dumps({"skill": better})
        if "more input sets" in text:
            return json.dumps({"inputs": [{"query": "trail shoes", "sort": "price_asc"},
                                          {"query": "socks", "sort": "relevance"}]})
        raise AssertionError(text[:80])

    llm = FakeClient(settings.models, responder)
    b = SkillBuilder(site, run=None, llm=llm)  # type: ignore[arg-type]
    refined = await b.refine(draft, r)
    assert refined.description == better["description"]
    assert refined.fast_path == draft.fast_path
    inputs = await b.inputs(refined)
    assert inputs == [{"query": "running shoes", "sort": "price_desc"}, {"query": "trail shoes", "sort": "price_asc"},
                      {"query": "socks", "sort": "relevance"}]
    assert {c["role"] for c in llm.calls} == {"builder"}
    assert llm.meter.phase_cost("build") > 0


async def test_bad_model_answers_keep_the_draft(site, settings):
    r = search_demo()
    draft = compile_recording(r, site)
    for answer in ["not json", json.dumps({"skill": {"id": "x"}}),
                   json.dumps({"skill": dump(draft) | {"id": "something_else"}}),
                   json.dumps({"skill": dump(draft) | {"description": "call priya@example.com"}})]:
        b = SkillBuilder(site, run=None, llm=FakeClient(settings.models, [answer]))  # type: ignore[arg-type]
        assert await b.refine(draft, r) == draft


async def test_no_model_inputs_cycle_enums(site):
    r = search_demo()
    b = SkillBuilder(site, run=None)  # type: ignore[arg-type]
    inputs = await b.inputs(compile_recording(r, site))
    assert [i["sort"] for i in inputs] == ["price_desc", "relevance", "price_asc"]
    assert all(i["query"] == "running shoes" for i in inputs)


async def test_prompts_are_scrubbed(site, settings):
    r = search_demo()
    seen = []
    llm = FakeClient(settings.models, lambda role, phase, msgs: seen.append(msgs[0]["content"]) or "{}")
    b = SkillBuilder(site, run=None, llm=llm, scrubber=Scrubber(["running shoes"]))  # type: ignore[arg-type]
    await b.refine(compile_recording(r, site), r)
    assert "running shoes" not in seen[0] and "[redacted:account]" in seen[0]


def test_recording_store(tmp_path):
    store = RecordingStore(tmp_path / "recordings", Scrubber())
    r = dump(search_demo())
    r["goal"] = "search, as a test by priya@example.com"
    saved = store.save(r)
    on_disk = (tmp_path / "recordings" / f"{saved.recording_id}.json").read_text(encoding="utf-8")
    assert "priya@example.com" not in on_disk and "[redacted:email]" in on_disk
    assert store.load(saved.recording_id).name == "search_products"
    bad = dump(login_demo())
    bad["events"][2]["value"] = "hunter2"  # a secret with a value
    with pytest.raises(RecordingRejected):
        store.save(bad)
    assert not (tmp_path / "recordings" / "rec_signin01.json").exists()
    old = tmp_path / "recordings" / f"{saved.recording_id}.json"
    os.utime(old, (time.time() - 40 * 86400,) * 2)
    assert store.purge(30) == [saved.recording_id]


DEVTOOLS = {
    "title": "Search the fixture shop",
    "steps": [
        {"type": "setViewport", "width": 1280, "height": 800},
        {"type": "navigate", "url": "http://127.0.0.1:8700/",
         "assertedEvents": [{"type": "navigation", "url": "http://127.0.0.1:8700/", "title": "Home"}]},
        {"type": "click", "target": "main", "selectors": [["aria/Search[role=\"searchbox\"]"],
                                                          ["[data-testid='search']"], ["xpath///*[@name='q']"],
                                                          ["pierce/[data-testid='search']"]], "offsetX": 5, "offsetY": 5},
        {"type": "change", "value": "trail", "selectors": [["aria/Search[role=\"searchbox\"]"],
                                                             ["[data-testid='search']"]], "target": "main"},
        {"type": "keyDown", "key": "Enter", "target": "main",
         "assertedEvents": [{"type": "navigation", "url": "http://127.0.0.1:8700/search?q=trail", "title": ""}]},
        {"type": "keyUp", "key": "Enter", "target": "main"},
    ],
}


def test_devtools_import(site):
    r = from_devtools(DEVTOOLS, site=site.domain, name="search_products", params={"trail": "query"})
    assert [e.type for e in r.events] == ["navigate", "click", "input", "key", "navigate"]
    ev = r.events[2]
    assert ev.value_kind == "param:query" and ev.target.role == "searchbox" and ev.target.testid == "search"
    s = promote_url(compile_recording(r, site), r)
    assert [st.op for st in s.steps] == ["fill", "press", "wait"]
    assert s.fast_path is not None and s.fast_path.goto == "/search?q={query}"
    assert errors(check_skill(s, site)) == []


def test_devtools_import_refuses_passwords(site):
    bad = json.loads(json.dumps(DEVTOOLS))
    bad["steps"][3]["selectors"] = [["aria/Password"], ["#password"]]
    with pytest.raises(ImportError_, match="plain text"):
        from_devtools(bad, site=site.domain, name="sign_in")
