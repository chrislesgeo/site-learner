# site-learner: build spec

Goal: point the tool at an allowlisted website. It explores the site, discovers
the functions the site offers, and turns them into validated skills that a cheap
runtime agent can call. Success is measured by tokens, steps and success rate per
task on that site, compared with the same agent without skills.

Prior work this follows:
- WALT (arXiv 2510.01524): discover → demonstrate → generate → validate, URL promotion
- SkillWeaver (arXiv 2504.07079): skill curriculum, honing, usage logs
- The Tool Illusion (arXiv 2604.03465): builder must be stronger than runner;
  simple, composable tools; coverage over count

---

## 1. Architecture

```
                 ┌──────────── learn (offline, builder model) ─────────────┐
 allowlisted ──► recon ──► propose ──► demonstrate ──► generate ──► validate ──► sites/<domain>/skills/*.json
 domain                                   (trace)        (skill)    (fresh run,        + profile.json
                                                                     verifier)         + notes.md
                 └──────────────────────────────────────────────────────────┘
                                                              │
 runtime agent (Haiku) ── calls skills ── executor ── verify ─┘── on failure: heal (agentic step) ── new version
```

## 2. Repository layout

```
site-learner/
  CLAUDE.md
  docs/SPEC.md
  pyproject.toml
  .env.example                  ANTHROPIC_API_KEY=...
  config/
    allowlist.yaml              domains + notes on why each is allowed
    models.yaml                 builder / runner / judge model ids + prices
    politeness.yaml             rate limits, page budgets
  src/site_learner/
    config.py
    llm/client.py               Anthropic wrapper with token + $ meter
    llm/prompts/                one file per prompt
    browser/router.py           Lightpanda ↔ Chromium choice per site
    browser/session.py          open/close, storage state, resource blocking
    browser/snapshot.py         refs-style snapshot of interactive elements
    browser/actions.py          goto, click, fill, select, press, wait, extract
    browser/guard.py            final-action guard
    browser/politeness.py       robots.txt, rate limit, block-page detection
    skills/schema.py            pydantic models: Skill, Profile, Trace
    skills/executor.py          runs a skill (fast_path first, then steps)
    skills/verify.py            independent post-condition checks
    skills/static_checks.py     lint for skills (see §6)
    skills/scrub.py             PII / test-account scrubber
    learn/recon.py
    learn/propose.py
    learn/demonstrate.py        lean agent loop that records a Trace
    learn/generate.py           Trace → Skill (+ URL promotion)
    learn/validate.py
    learn/heal.py
    eval/run_tasks.py           with-skills vs without-skills comparison
    cli.py
  sites/<domain>/
    profile.json
    skills/<skill_id>.json
    rejected/<skill_id>.json    failed candidates + reason
    notes.md
  tasks/<domain>.yaml           eval tasks (human-written)
  fixtures/sites/               local fake sites for tests (see §8)
  tests/
  state/                        gitignored: storage states from manual login
  accounts/                     gitignored: test-account values for the scrubber
  runs/                         gitignored: traces, logs, cost reports
```

## 3. Data formats (pydantic models in `skills/schema.py`)

### 3.1 Site profile — `sites/<domain>/profile.json`

```json
{
  "domain": "example-shop.test",
  "engine": "lightpanda",
  "engine_reason": "text recall 0.97 vs chromium",
  "page_types": {
    "home":           {"url_pattern": "^/$", "landmarks": ["role=searchbox"]},
    "search_results": {"url_pattern": "^/search", "landmarks": ["[data-testid=result]"]},
    "item":           {"url_pattern": "^/p/[^/]+$", "landmarks": ["role=button[name=/add to cart/i]"]},
    "cart":           {"url_pattern": "^/cart", "landmarks": ["text=/subtotal/i"]}
  },
  "logged_in_marker": ["role=link[name=/account/i]"],
  "hazards": [
    {"kind": "cookie_banner", "dismiss": {"op": "click", "target": {"role": "button", "name": "Reject all", "alts": ["#reject"]}}},
    {"kind": "final_button", "page_type": "cart", "target": {"role": "button", "name": "Place order", "alts": ["[data-testid=checkout]"]}}
  ],
  "politeness": {"min_interval_s": 2.0, "max_pages_per_run": 60},
  "last_recon": "2026-12-01"
}
```

### 3.2 Skill — `sites/<domain>/skills/<id>.json`

```json
{
  "id": "search_products",
  "site": "example-shop.test",
  "version": 3,
  "kind": "discover",
  "description": "Search the catalogue and land on the results page.",
  "params": {
    "query": {"type": "string", "required": true, "examples": ["running shoes"]},
    "sort":  {"type": "enum", "values": ["relevance", "price_asc", "price_desc"], "required": false}
  },
  "pre":  {"page_types": ["home", "search_results", "item"], "logged_in": false},
  "fast_path": {"goto": "/search?q={query}&sort={sort}"},
  "steps": [
    {"op": "fill", "target": {"role": "searchbox", "name": "Search", "alts": ["[data-testid=search]", "input[name=q]"]}, "value": "{query}"},
    {"op": "press", "key": "Enter"},
    {"op": "wait", "for": {"page_type": "search_results"}}
  ],
  "post": {"page_type": "search_results", "assert": [{"min_count": {"selector": "[data-testid=result]", "n": 1}}]},
  "final": false,
  "engine": "lightpanda",
  "stats": {"runs": 0, "fails": 0, "steps_total": 0, "agentic_steps": 0, "last_ok": null},
  "usage_log": []
}
```

- `kind`: `discover` (search/filter/sort), `navigate`, `extract` (returns data),
  `act` (changes state, e.g. add to cart).
- `op` values: `goto`, `click`, `fill`, `select`, `press`, `wait`, `extract`,
  `agentic` (`{"op":"agentic","instruction":"...","max_steps":5}`; use sparingly).
- `final: true` marks a skill whose last step is irreversible. It also needs
  `final_target`. In `explore`/`validate` modes it is checked up to that
  button, never past it.
- `fast_path` is tried first. If its post-conditions fail, fall back to `steps`.

### 3.3 Trace (recorded during demonstration) — `runs/<id>/trace.json`

Each entry: `op`, target with **all locators captured at action time**
(role+name, test id, text, CSS, ref), value (raw, scrubbed before saving),
`url_before`, `url_after`, `page_type_before`, `page_type_after`, timing, and
whether the model was needed.

## 4. Models (`config/models.yaml`)

| Role | Default | Used for |
|---|---|---|
| builder | `claude-sonnet-5-5` (flag: `claude-opus-5-5`) | propose, generate, refine, notes |
| runner | `claude-haiku-5-5` | demonstration loop, agentic steps, healing |
| judge | `claude-haiku-5-5` | optional semantic check in verify (after code checks pass) |

The builder must be stronger than the runner (Tool Illusion: learned tools only
help models weaker than the one that built them). Keep prices in the YAML so
the cost meter can report dollars.

## 5. Phases and acceptance criteria

Build in order. Each phase ends with green offline tests and a commit.

### Phase 0: scaffold and fixtures
- [x] Package, CLI skeleton, config loading, `.env.example`, `.gitignore`
      (state/, accounts/, runs/, .env)
- [x] Fixture sites in `fixtures/sites/` (see §8) served by a pytest fixture
- [x] `llm/client.py` with token/cost meter and a fake client for tests

### Phase 1: browser layer
- [x] `session.py`: connect to Lightpanda (CDP) or launch Chromium; load storage
      state (`add_cookies` on Lightpanda); block images/fonts/media on Chromium
- [x] `snapshot.py`: interactive elements only, stable short refs, visible text
      capped; never expose password field values
- [x] `actions.py` with the op set above
- [x] `guard.py`: final-action guard (label regex such as
      pay|buy|place order|checkout|book|reserve|confirm|send|submit|delete|post|transfer,
      plus form submits on pages with payment or password fields, plus
      profile `hazards.final_button`). Modes: `explore`, `validate` (blocking);
      `run` (needs approval callback)
- [x] `politeness.py`: robots.txt, per-domain rate limit, page budget, 429/503
      backoff, CAPTCHA/block-page detection that stops the run
- [x] `router.py`: render the home page plus 2–3 sample pages in both engines,
      compare visible-text recall; pick Lightpanda if recall ≥ 0.9 and no
      layout-only features are needed; record the reason in `profile.json`
- **Accept:** fixture tests pass on both engines (Lightpanda tests skip if the
  binary is missing). The guard blocks the fixture "Place order" button in
  explore mode. The hover-menu fixture routes to Chromium.
- **Deferred (2026-12-01): Lightpanda.** Phase 1 ships Chromium-only in
  practice. The Lightpanda code path (CDP connect, `add_cookies`, router
  comparison) is written but untested, and its tests skip because the binary
  isn't installed. Lightpanda has no native Windows build, so come back to it
  by running it under WSL or Docker, then run the Lightpanda tests and the
  router's recall comparison against the fixtures.

### Phase 2: skill format, executor, verifier, checks
- [ ] pydantic models for Profile, Skill, Trace
- [ ] `executor.py`: param substitution, fast_path first, locator fallback in
      order, page-type wait, per-step timing, stats update
- [ ] `verify.py`: page-type fingerprint + assertions, independent of the executor
- [ ] `static_checks.py` (§6) and `scrub.py`
- **Accept:** hand-written skills for the fixture shop (search, filter,
  open_item, add_to_cart, go_to_checkout[final]) pass. A broken primary
  locator recovers via the alternates. A skill that "runs" but lands on the
  wrong page fails verification.

### Phase 3: passive learning (trace → skill)
- [ ] `demonstrate.py`: lean loop (runner model, refs snapshots, latest page
      only, batched actions allowed, max 20 steps) that records a Trace
- [ ] `generate.py` pass 1: builder turns the trace into a skill. Replace user
      values with params, drop wasted steps, keep all recorded locators, infer
      param types and enums from observed options
- [ ] `generate.py` pass 2 (URL promotion): if the result URL encodes the
      inputs (`?q=`, `?sort=`), add `fast_path` and test it
- **Accept:** from one demonstration of "search for X sorted by price", the
  fixture shop yields a `search_products` skill with a working `fast_path` and
  an enum for sort.

### Phase 4: active explorer
- [ ] `recon.py`: bounded crawl of same-site links (respect budget), detect
      page types (URL pattern + landmarks), forms, search boxes, sort/filter
      controls, query parameters, hazards (cookie banners, final buttons)
- [ ] `propose.py`: builder proposes candidates limited to **site functions**
      (search, filter, sort, open item, add to list/cart, view history,
      navigate to sections). Each candidate has a start URL, goal, expected
      outcome and kind. Order simple → complex and dedupe against existing
      skills. Cap at 20. Never propose account changes or interactions with
      other users.
- [ ] Loop per candidate: demonstrate → generate → static checks → validate
- [ ] `validate.py`: fresh session, run the skill with ≥3 inputs (recorded +
      builder-generated), verify each. On failure, return structured feedback
      (`selector_drift`, `enum_gap`, `timeout`, `wrong_page`, `blocked_by_guard`)
      to the builder for a fix. Attempt budget 4. Then promote to `skills/` or
      move to `rejected/` with the reason.
- [ ] Write `notes.md`: a plain-language guide to the site, built from the
      profile and skills
- **Accept:** on the fixture shop, `explore` with budget 40 produces ≥5
  validated skills with no final action executed (check the guard log), and a
  cost report.

### Phase 5: healing and health
- [ ] `run` mode: when a step fails, `heal.py` runs an agentic step (runner,
      max 5 steps) to reach the step's expected state. On success, record the
      new locators, bump `version`, append to `usage_log`
- [ ] `site-learner validate <domain>`: re-run all skills (validate mode) to
      catch drift. Can be scheduled.
- [ ] Auto-retire a skill if FailRate > 30% over its last 20 runs
      (configurable); it moves to `rejected/` with history
- **Accept:** rename a button in the fixture site → the next run heals it,
  version goes 1 → 2, and validation passes again.

### Phase 6: evaluation and reporting
- [ ] `tasks/<domain>.yaml`: 10–20 realistic, checkable tasks per site, each
      read-only or stopping before the final action
- [ ] `eval/run_tasks.py`: run every task with and without skills (same runner
      model) and record success, steps, tokens, $ and wall time
- [ ] `site-learner report`: per-skill FailRate / StepCount / AgenticRatio;
      per-site coverage (share of tasks that used ≥1 skill), success
      with vs without skills, and discovery cost (tokens, $, minutes)
- **Accept:** a report on the fixture shop shows fewer steps and tokens with
  skills, and coverage above 50%.

## 6. Static checks for skills

Fail the skill (with a reason) if any check fails:
- Param names are human-readable (no `*_id` / `*_url` unless the site's field
  is literally a URL), every param is used, every placeholder has a param
- No hard-coded user values: the scrubber finds nothing from
  `accounts/<domain>.json` or PII patterns (emails, phone numbers, PIN codes,
  card-like numbers)
- Every `click`/`fill`/`select` target has ≥2 locators
- Selectors containing long digit runs are flagged (likely unstable IDs)
- URLs are relative to the site or on the same registrable domain
- ≤12 steps; `agentic` steps ≤2 per skill, each with `max_steps` ≤5
- `final: true` skills declare `final_target`, and their last step targets it
- `post` has a page type and at least one assertion

## 7. Metrics (definitions)

- **FailRate** = failed runs / total runs (per skill, rolling last 20)
- **StepCount** = average primitive ops per successful run
- **AgenticRatio** = agentic steps / total steps
- **Coverage** = eval tasks that used ≥1 skill / all eval tasks
- **Lift** = success with skills − success without (same model)
- **Discovery cost** = builder + runner tokens and $ for `explore`, plus wall time

## 8. Fixture sites (`fixtures/sites/`)

Small static HTML/JS sites served locally:
- **shop**: home with search box, results page with `?q=&sort=` parameters,
  filters, item pages, add to cart, cart with a "Place order" button
  (must never be clicked in explore/validate), cookie banner on first visit
- **hover_menu**: navigation that only opens on hover (forces Chromium)
- **drift**: same as shop, but a query flag renames buttons and test ids
  (for healing tests)
- **blocked**: returns a fake CAPTCHA page after N requests (tests that the
  run stops)

## 9. Out of scope for now

Official or reverse-engineered APIs, payments, CAPTCHA handling, multi-site
tasks, vision/screenshot models (keep the Chromium path ready for later).
