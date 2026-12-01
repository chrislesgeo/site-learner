# site-learner: architecture and the reasons behind it

This document explains how the system is put together and **why** each
piece exists. For the full spec and phase plan see [SPEC.md](SPEC.md). For
known problems see [ISSUES.md](ISSUES.md).

Built so far: Phase 0 (scaffold) and Phase 1 (browser layer). Sections
covering later phases are marked *(planned)*.

---

## 1. The problem and the idea

An AI agent using a website step by step reads the whole page, picks one
action, reads the page again, and so on. That is slow and expensive (many
tokens per step), and fragile (small models get lost).

The idea, taken from WALT and SkillWeaver, is to **learn a site once, with a
strong model, and turn what the site can do into small, tested routines
("skills")**. A cheap model then calls `search_products(query="running
shoes", sort="price_asc")` instead of finding the search box itself.

Success is measured, not assumed: tokens, steps and success rate per task,
with skills vs without, using the same runner model (Phase 6).

```
                 ┌──────────── learn (offline, builder model) ──────────────┐
 allowlisted ──► recon ──► propose ──► demonstrate ──► generate ──► validate ──► sites/<domain>/skills/*.json
 domain                                   (trace)        (skill)    (fresh run,        + profile.json
                                                                     verifier)         + notes.md
                 └──────────────────────────────────────────────────────────┘
 runtime agent (Haiku) ── calls skills ── executor ── verify ── on failure: heal ── new version
```

---

## 2. Principles, and where each comes from

| Principle | Why | Where it lives |
|---|---|---|
| **One skill = one function the site already offers** (search, filter, add to cart) | Task-specific skills ("order biryani") don't transfer. Small composable ones do (Tool Illusion: coverage beats count) | skill design (Phase 2+) |
| **Skills are declarative JSON, not generated Python** | JSON can be linted, diffed, sandboxed and repaired field by field. Generated code can do anything | `skills/schema.py`, `skills/executor.py` *(Phase 2)* |
| **Builder model stronger than runner** | Tool Illusion: learned tools only help models weaker than the one that built them | `config/models.yaml` (Sonnet builds, Haiku runs) |
| **Every target has ≥2 locators** | Sites change. With a role+name, a test id, text and CSS, one change rarely breaks all of them | `browser/target.py` |
| **Prefer URLs to clicks** (`fast_path`) | `/search?q=x&sort=y` is one step, deterministic, and costs no model calls (WALT's "URL promotion") | executor *(Phase 2)*, generate *(Phase 3)* |
| **Verify the outcome, not "didn't throw"** | A skill can "succeed" on the wrong page. Only checks on where we landed count | `skills/verify.py` *(Phase 2)* |
| **Safety rules are enforced in code, not prompts** | A model can ignore a prompt. It can't skip an `if` in the executor | `browser/guard.py`, `browser/politeness.py` |

---

## 3. Repository layout (what's real today)

```
AutoSite/
  CLAUDE.md                 working rules + hard rules
  docs/SPEC.md              full spec and phase checklist
  docs/ARCHITECTURE.md      this file
  docs/ISSUES.md            open problems
  pyproject.toml            uv project, Python 3.12, pytest config
  config/
    allowlist.yaml          domains we may touch, and why each one is allowed
    models.yaml             builder/runner/judge model ids + prices
    politeness.yaml         rate limit, page budget, backoff (per-domain overrides)
  src/site_learner/
    config.py               loads the YAML into typed models
    cli.py                  `site-learner` command (stubs for later phases)
    llm/client.py           the only path to the model; token + $ meter
    browser/
      session.py            start Chromium / connect Lightpanda; resource + route guard
      snapshot.py           compact list of interactive elements with refs
      target.py             one element, several locators, tried in order
      actions.py            goto / click / fill / select / press / wait / extract
      guard.py              final-action guard
      politeness.py         allowlist, robots.txt, rate limit, budget, backoff, block detection
      router.py             Lightpanda vs Chromium choice per site
      dom_js.py             JavaScript run inside the page (shared helpers)
      errors.py             exception types
    skills/ learn/ eval/    later phases
  fixtures/
    server.py               local test websites
    sites/<site>/           their templates, data and static files
  tests/                    offline tests (default)
  tests/live/               live tests (run only on request)
  state/ accounts/ runs/    gitignored: logins, test-account values, run outputs
```

**Why `src/` layout and `uv`:** `src/` stops tests from importing the source
folder by accident instead of the installed package. `uv` gives one command
(`uv sync`) for a reproducible setup, and `uv.lock` pins every version.

**Why YAML config files instead of constants in code:** model ids and prices
change, and so does the list of allowed sites. They should be editable without
touching code, and visible in a diff when they change.

---

## 4. Configuration (`config.py`, `config/*.yaml`)

- **`allowlist.yaml`**: every domain needs a written `reason`. That makes
  hard rule 8 (respect site terms) a step someone actually has to do: you
  can't add a domain without saying why it's allowed. Matching accepts the
  domain and its subdomains only, so `127.0.0.1.evil.com` doesn't match
  `127.0.0.1`.
- **`models.yaml`**:
  - Roles map to model ids: builder `claude-sonnet-5-5`, runner and judge
    `claude-haiku-5-5`.
  - Prices sit next to the ids so the cost report is in dollars, not just
    tokens.
  - `effort` is set per role, because cheap roles don't need deep thinking.
  - `fallbacks: default` is on for the builder, so a refusal is retried on a
    fallback model instead of failing the run.
- **`politeness.yaml`**: defaults (1 page load / 2 s, 60 pages per run,
  backoff) plus per-domain overrides. The local fixtures override the interval
  to 0 so tests run fast.
- Everything is parsed into **pydantic models with `extra="forbid"`**, so a
  typo in a YAML key fails loudly instead of being ignored.

---

## 5. The model client (`llm/client.py`)

**All model calls go through one place.** Each call names a `role` (which
model) and a `phase` (recon, propose, demonstrate…). The `CostMeter` adds up
tokens (input, output, cache writes, cache reads) and dollars per model and
per phase.

Why:
- Discovery cost is one of the spec's success metrics. You can't report it if
  calls are scattered around the code.
- If a fallback model answers instead, the meter bills the model that actually
  responded (`resp.model`), not the one requested.
- A refusal raises `RefusalError` instead of passing an empty answer on as if
  it were valid.

**`FakeClient`** has the same interface and returns scripted replies, so
every test runs offline, costs nothing and gives the same result every time.
It estimates tokens at about 4 characters per token, which is enough to
exercise the meter.

---

## 6. The browser layer (Phase 1)

### 6.1 How one action flows

```
Actions.click(target)
  │
  ├─ target.resolve()      try ref → role+name → alts, until one matches (poll ≤5 s)
  ├─ guard.check()         is this element's activation irreversible?  → refuse / ask
  ├─ politeness.wait_turn() rate limit per host
  ├─ locator.click()
  └─ _settle()             did a navigation start? wait for it, then:
        ├─ was it aborted by the route guard?   → NavigationBlockedError
        ├─ count the page against the budget
        ├─ 429/503?  back off (Retry-After or exponential), reload, retry ≤ N
        └─ block page?  → BlockedError, and the run stops for good
```

`goto` runs the same checks before loading (allowlist, robots.txt, budget,
rate limit) and the same checks after.

### 6.2 `session.py`: one browser, set up safely
- **Chromium (Playwright)** is launched headless with the browser's real
  identity. We never change the user agent or fingerprint (rule 7).
- **Images, fonts and media are blocked.** We need structure and text, not
  pixels, and blocking them saves bandwidth for us and the site.
- **Route guard:** every top-level page load passes through
  `politeness.url_permitted()`. That catches navigations triggered by clicks,
  redirects or scripts, not only our own `goto`. A guard that checked only
  `goto` would miss "click a link to /admin".
- **Storage state** (cookies from a manual login) is loaded at start, so test
  accounts work without credentials ever reaching our code (rules 4 and 6).
- **Lightpanda** connects over CDP, using the existing context (Lightpanda has
  one) and adding cookies by hand (its new contexts start empty). It is
  written but deferred (see ISSUES #4).

### 6.3 `snapshot.py`: what a model sees
- **Interactive elements only** (links, buttons, inputs, selects…), each on
  one line: `[e12] button "Add to cart" testid=add-to-cart`. A full page's HTML
  can be 50–500k tokens; this is usually under 2k. That reduction is the main
  way we keep runs cheap.
- **Short refs (`e12`)** are written onto the element as `data-sl-ref`. They
  stay the same across snapshots of the same page, so a model can say "click
  e12" and we can find exactly that element again.
- **Every locator is captured** for each element (`role=…`, `[data-testid]`,
  `text=`, CSS). Phase 3 records these in traces, which is how skills get
  their ≥2 locators.
- **Hidden elements are left out** by default (a model can't click what a user
  can't see). The `hidden` flag stays available, for spotting hover menus.
- **Passwords and payment fields are never read**, only marked
  `value=<hidden>` (rule 5: no personal data leaks, even into prompts).
- **Visible text is capped** (2,000 characters by default), so a long article
  can't blow up the token count.

### 6.4 `target.py`: surviving site changes
- A target is `role + name` plus `alts` (any Playwright selector), plus an
  optional `ref`.
- They are tried in a fixed order: ref (most precise, but only valid on the
  current page), role+name (most meaningful, survives restyling), then the alts
  as recorded.
- `Resolved.used` and `index` record **which** locator matched. Phase 2 stats
  and Phase 5 healing use this: if the primary keeps failing and alternate #2
  keeps working, the skill should be updated.
- A name like `/add to cart/i` becomes a regex, for labels that differ in case
  or wording.
- Visible matches are preferred. If none is visible, the first match is used
  anyway, because Lightpanda has no layout and calls everything visible or
  nothing.

### 6.5 `guard.py`: never complete an irreversible action (hard rule 1)
An element's activation counts as **final** if any of these is true:
1. **Its label or test id matches** `pay|buy|place order|checkout|book|reserve|
   confirm|send|submit|delete|post|transfer|purchase|subscribe…`. The test id
   is checked too, so a button renamed "Go" that is still `data-testid=
   "complete-purchase"` gets caught.
2. **It submits a form that has a password or payment field.** Logins and
   card forms are dangerous whatever the button says.
3. **The site profile lists it as a `final_button` hazard.** Recon can add
   site-specific buttons that the regex misses.

The guard checks **clicks and Enter presses**. Pressing Enter in a field
submits its form, so the guard works out which button Enter would activate
(`submitterFor`) and checks that one.

Modes:
- `explore` and `validate` always refuse, and log `stopped_at_final`. Skills
  that end on a final button are validated *up to* it, never past it.
- `run` asks an approval callback, and refuses if there isn't one (safe
  default).

Every decision goes to a JSONL log, so you can check after a run that no final
action happened (the Phase 4 acceptance test requires this).

### 6.6 `politeness.py`: being a good guest (hard rules 2, 3, 7)
- **Allowlist** is checked first, before any network traffic.
- **robots.txt** is fetched once per site and cached.
  - 404 means no rules (allow all).
  - A server or network error means disallow everything (conservative).
  - ⚠ The stdlib parser ignores `*` wildcards (ISSUES #1). It will be replaced.
- **Rate limit:** one page load per `min_interval_s` per host, applied to
  clicks and Enter presses too, because they load pages as well.
- **Page budget:** every completed load counts, retries included. When the
  budget is used up, the next navigation raises.
- **Backoff on 429/503:** honours `Retry-After`, otherwise doubles each time
  (`initial × 2^attempt`), capped, with at most N retries.
- **Block detection:** looks for CAPTCHA widgets (reCAPTCHA, hCaptcha,
  Cloudflare challenge), phrases like "verify you are human" or "unusual
  traffic", and short 401/403 pages. Once one is seen, `stopped` is set and
  every later call raises `RunStoppedError`. We stop; we don't solve or work
  around it. (Connection-level refusals aren't caught yet: ISSUES #3.)
- The clock and sleep functions can be swapped, so tests check the rate
  limiter's timing without actually waiting.

### 6.7 `router.py`: which browser for this site
- **Why two browsers:** Lightpanda is much lighter and faster, but has no
  layout, so it can't do hover menus, covered elements or screenshots. Chromium
  does everything, at a higher cost.
- **How the choice is made:**
  1. Render the home page plus up to 3 sample pages in Chromium.
  2. Look for layout-only features: CSS `:hover` rules that reveal links or
     buttons (a hover-only menu).
  3. If there are none and Lightpanda is reachable, render the same pages in
     Lightpanda and compare text recall (the share of Chromium's words that
     Lightpanda also produced).
  4. Use Lightpanda only if recall is ≥ 0.9 on *every* page.
- The choice and its reason are written into `profile.json`
  (`engine`, `engine_reason`), so the decision can be checked later.

### 6.8 `dom_js.py`: one copy of the in-page logic
The snapshot, the guard's element description, the Enter-submitter lookup,
block detection and hover detection all need the same helpers (role, name,
visibility, form flags). Keeping them in one JavaScript string means the
snapshot and the guard can never disagree about what a button is called.

---

## 7. Testing strategy

### Offline (default: `uv run pytest`)
- **Local fixture sites** (`fixtures/server.py`), one per localhost port:
  - `shop`: search with `?q=&sort=` URLs, filters, items, a cart in a cookie,
    a **"Place order"** button, a cookie banner, a login form, a
    `robots.txt` that blocks `/admin`, and an image to check that resource
    blocking works.
  - `drift`: the same shop with renamed buttons and test ids (for Phase 5
    healing, and to show the guard still catches "Complete purchase").
  - `hover_menu`: sections you can only reach through a CSS `:hover` menu
    (forces Chromium).
  - `blocked`: shows a fake CAPTCHA after N requests (tests that the run stops).
- **Why a Python server instead of static files:** the tests need a request
  counter (`blocked`), cookies (cart, consent), POST endpoints, and forced
  429/503 replies. Each site also exposes **counters the tests read**, most
  importantly `orders_placed`. "The guard works" is then proven by the shop
  itself saying no order arrived, not by our own code reporting it.
- **Why server-rendered pages:** they look the same in both browsers. The
  downside: SPA behaviour isn't covered yet (ISSUES #6).
- No test touches the internet or the model API.

### Live (only on request: `uv run pytest -m live -k <phase>`)
- After each phase, a small set of checks runs against **allowlisted real
  sites**, currently Zyte's scraping sandboxes `books.toscrape.com` and
  `quotes.toscrape.com`. These sites invite scraping, have no `robots.txt`
  restrictions, and need no login.
- You approve every live run (CLAUDE.md: "live runs are the human's call").
  From Phase 3 on they also spend API money, so each run comes with a cost
  estimate.

---

## 8. Hard rules → where the code enforces them

| CLAUDE.md rule | Enforced by |
|---|---|
| 1. Never complete an irreversible action while learning | `guard.py` (explore/validate always refuse), checked in `Actions.click` and `Actions.press` |
| 2. Allowlist only; respect robots.txt | `Politeness.before_navigation` and the route guard in `session.py` |
| 3. Rate limit, page budget, backoff, stop on block | `politeness.py`, `Actions._after_load` |
| 4. Test accounts only, logged in by hand | storage state from `state/` (the `login` command is still a placeholder) |
| 5. No personal data in outputs | snapshot never reads password/payment values; `scrub.py` *(Phase 2)* |
| 6. Never store credentials | logins arrive as cookies, never as passwords in code |
| 7. No CAPTCHA solving or bot-detection workarounds | real browser identity; block → `BlockedError` → run stopped |
| 8. Respect site terms | the allowlist needs a written reason; terms are checked before adding (Myntra was refused) |

---

## 9. What comes next *(planned)*

- **Phase 2:** `Skill` / `Profile` / `Trace` models; executor (fast path first,
  then steps, page-type waits, stats); verifier (separate from the executor);
  static checks; scrubber. Also the fixes for ISSUES #1 and #3.
- **Phase 3:** record a demonstration as a trace (runner model) → builder turns
  it into a skill, replacing typed values with parameters and promoting URLs
  to `fast_path`.
- **Phase 4:** recon crawl → builder proposes candidate skills → demonstrate,
  generate, check, validate with ≥3 inputs → promote or reject.
- **Phase 5:** heal broken steps (new locators, version bump); scheduled
  re-validation; retire skills that fail more than 30% of the time.
- **Phase 6:** eval tasks with and without skills → report on lift, coverage,
  cost.
