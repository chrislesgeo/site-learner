# site-learner: build spec (v2, user-side browser)

## 0. Goal

A personal agent that does tasks on consumer websites (shopping, food, travel,
tickets) on the user's behalf. It drives the **user's own Chrome**, in their
real, logged-in session, at human pace, using **skills** learned per site.

Why user-side: consumer sites block datacenter browsers. A cloud browser has a
datacenter IP and an automation fingerprint, and there is no honest way around
that. The user's own browser is not a disguise: it is the real user, doing their
own task, slowly, with a visible "debugging" banner while the agent drives.

Success is measured per site: task success rate, steps, tokens, step latency,
how often a challenge page appears, and how often the user has to step in,
compared with the same agent without skills.

### Prior work this follows
- **WALT** (arXiv 2510.01524): demonstrate → generate → validate, URL
  promotion. Human-demonstrated tools beat auto-discovered ones.
- **SkillWeaver** (arXiv 2504.07079): skill curriculum, honing, usage logs.
  Lesson: "verified" must mean the outcome was checked, not "didn't throw".
- **The Tool Illusion** (arXiv 2604.03465): builder stronger than runner;
  simple, composable tools; coverage over count.
- **Playwright MCP Bridge** (Microsoft): a store-listed extension that relays
  CDP over a WebSocket through `chrome.debugger`. Our relay follows the same
  pattern but forwards far fewer methods.
- **Chrome DevTools Recorder**: its JSON export stores several alternative
  selectors per step (aria, css, xpath, pierce, text). We import it.

---

## 1. Architecture

```
 USER'S CHROME                                         BRAIN (Python, Indian region)
┌────────────────────────────────────────┐   wss     ┌──────────────────────────────────────────┐
│ side panel: task box, live run view,   │◄────────►│ ws hub, pairing, device auth              │
│   approvals, login/challenge handoffs, │          │ runtime runner (Haiku) ── skill library    │
│   record, consent, STOP                │ CDP      │ executor ─ verify ─ guard ─ pacing         │
│ service worker: relay + guards         │ subset + │   └─ RelayDriver ──► (extension)           │
│   chrome.debugger ──► agent tab        │ helpers  │   └─ DirectCdpDriver ──► Chromium          │
│ page helpers (bundled, isolated world) │          │        (tests; cloud_ok sites later)       │
│ recorder (content script)              │ record-  │ learn: recording → skill → validation job │
└────────────────────────────────────────┘ ings     │ repair from runs, opt-in mining, metrics  │
                                                      └──────────────────────────────────────────┘
```

| Concern | Extension | Brain |
|---|---|---|
| Skill library, executor, planning, learning | – | ✓ |
| CDP to the agent tab | forwards allowlisted methods | decides what to send |
| Locating elements, snapshots | bundled helpers do the work | asks by name, with data args |
| Final-action guard | ✓ backstop, needs local click | ✓ primary |
| Origin, password, pacing guards | ✓ | ✓ |
| Recording demonstrations | ✓ | builds skills from them |
| UI, consent, kill switch | ✓ side panel | – |

**Store rule that shapes this split.** Under Manifest V3 an extension may not
build an interpreter that runs commands fetched from a server, even when the
commands arrive as data. Remote logic is allowed only through documented APIs,
the Debugger API among them. So the extension contains no skill interpreter:
the brain sequences every step, the extension forwards CDP, and helpers only
answer simple data queries such as "where is the button named Search".

---

## 2. Repository layout

```
site-learner/
  CLAUDE.md
  docs/SPEC.md
  .env.example                    ANTHROPIC_API_KEY=..., BRAIN_SECRET=...
  pnpm-workspace.yaml             shared/page-helpers, extension
  shared/
    relay-allowlist.json          CDP commands + events the relay forwards (§4.4)
    protocol.schema.json          brain <-> extension messages (§5)
    skill.schema.json             skill, site, recording formats (§7)
    page-helpers/                 TypeScript; one bundle used by the extension
                                  and by the brain's DirectCdpDriver
      src/{snapshot,resolve,hit_test,focus_info,read,select,page_state}.ts
      tests/
  extension/
    manifest.json
    src/background/{main,ws,auth,tabs,relay,guard,pacing,jobs}.ts
    src/content/recorder.ts
    src/sidepanel/                pairing, task box, run view, approvals,
                                  record, consent, kill switch
    tests/{unit,e2e}/
  brain/
    pyproject.toml
    src/brain/
      api/{ws_hub,pairing,devices,jobs}.py
      drivers/{base,relay,direct}.py
      exec/{executor,verify,guard,pacing}.py
      skills/{schema,store,static_checks,scrub}.py
      learn/{from_recording,devtools_import,generate,validate,repair,mine}.py
      runtime/{runner,tools,handoffs,approvals}.py
      llm/client.py, llm/prompts/
      eval/run_tasks.py
      cli.py
    tests/
  config/
    models.yaml                   model ids + prices
    politeness.yaml               intervals, page budgets, backoff
    retention.yaml                how long raw run data is kept
  sites/<domain>/
    site.json
    skills/<skill_id>.json
    rejected/<skill_id>.json      failed candidates + reason
    notes.md
  tasks/<domain>.yaml             eval tasks (human-written)
  fixtures/sites/                 local fake sites (§12)
  .gitignore                      .env, runs/, recordings/, accounts/, extension/dist/
```

---

## 3. Users and roles

- **User**: installs the extension, pairs it with their account, grants
  site access, types tasks, approves final actions, handles logins, payments
  and challenges in the agent tab.
- **Builder** (team member, flag on the account): can also record
  demonstrations and accept **validation jobs** that run in their own browser
  with **test accounts**. Builders accept each batch of jobs in the side panel
  (or switch on auto-accept for one hour), so they always know their browser is
  in use.

Real users only ever run `active` skills. Candidate skills run only in
builders' browsers or on fixtures.

---

## 4. Extension

### 4.1 Manifest
- `manifest_version: 3`, `minimum_chrome_version: "116"`
- `permissions`: `debugger`, `tabs`, `tabGroups`, `storage`, `sidePanel`, `scripting`
- `optional_host_permissions`: `https://*/*`, requested per site at runtime
  with `chrome.permissions.request` from a side-panel click
- Content script (recorder) registered dynamically, only while recording
- No remote scripts, no `eval`, CSP default

### 4.2 Connection and pairing
- The user signs in on the brain's web page and gets a 6-digit code (5-minute TTL).
  They enter it in the side panel; the brain returns a device token, stored in
  `chrome.storage.local`. The exchange is `POST /pair {code, device_id}` →
  `{token}` (403 on a wrong or expired code); the brain stores only the token's
  hash. Until deployment, `brain serve --dev` prints the codes instead of the
  sign-in page.
- The service worker opens `wss://<brain>/ws` and sends `auth {token}` as the
  first message (a browser WebSocket can't set headers).
- It pings every 20 s. Since Chrome 116 that keeps the service worker alive.
- Reconnect with exponential backoff (1 s → 30 s). A run survives a reconnect
  shorter than 15 s; after that the brain aborts it and the extension detaches.

### 4.3 Agent tab and debugger lifecycle
1. `run_start` arrives → extension checks the origin is granted and the site
   isn't `forbidden` (brain sends the site status; the extension keeps its own
   blocklist too) → opens a new tab in an "Agent" tab group → attaches
   `chrome.debugger` → shows the run in the side panel.
2. Only that tab is controllable. Commands for any other tab id are rejected.
3. `run_end`, STOP in the side panel, Cancel on Chrome's debugging banner
   (`canceled_by_user`), the tab closing, or DevTools opening on it → detach
   within 1 s and report `run_paused`/`run_ended` to the brain.
4. The tab stays open after the run so the user can see the result.

### 4.4 Relay and allowlist (`shared/relay-allowlist.json`)

The relay forwards a command only if its method is listed **and** its
parameters pass the method's check. Everything else returns
`{error: "not_allowed"}` and is logged.

| Method | Extra check |
|---|---|
| `Page.enable`, `Page.getFrameTree`, `Page.getNavigationHistory`, `Page.stopLoading` | – |
| `Page.navigate`, `Page.reload`, `Page.navigateToHistoryEntry` | target URL's origin is granted for this run; pacing |
| `Input.dispatchMouseEvent` | point inside viewport; `mousePressed` goes through the final-action guard |
| `Input.dispatchKeyEvent` | Enter/Space go through the final-action guard; focus matches `expect_focus` if given |
| `Input.insertText` | focused element is not a password or payment field; focus matches `expect_focus` if given |
| `DOM.getDocument` (depth ≤ 1), `DOM.scrollIntoViewIfNeeded`, `DOM.getContentQuads`, `DOM.focus` | – |
| `Accessibility.queryAXTree`, `Accessibility.getPartialAXTree` | – |

Events forwarded: `Page.frameNavigated`, `Page.loadEventFired`,
`Page.domContentEventFired`, `Page.lifecycleEvent`,
`Page.javascriptDialogOpening` (the brain pauses and hands the dialog to the user).

Explicitly never forwarded: `Runtime.*` (no arbitrary JS), `Network.*` and
`Storage.*` (cookies, headers), `Fetch.*`, `Emulation.*` (no fingerprint or
user-agent changes), `Debugger.*`, `Browser.*`, `Target.*`,
`Page.captureScreenshot`, `Page.printToPDF`, `DOM.setFileInputFiles`,
`Page.handleJavaScriptDialog`.

Adding a method means changing this table, the JSON file, and the tests on
both sides, with the human's explicit yes.

### 4.5 Page helpers (`shared/page-helpers`)
Bundled TypeScript run in an **isolated world** of the agent tab (via
`chrome.scripting.executeScript`). The brain calls them by name with JSON
arguments. They read the page and return data; the only one that changes the
page is `setSelect`.

| Helper | Returns |
|---|---|
| `snapshot({max_items})` | compact refs text (interactive elements, headings, short key text) + `ref → locator bundle` map. Password values never included. |
| `resolve(target)` | match count, and per match: rect, visible, enabled, editable, role, name, tag, which locator matched. Role+name, test id, label, text, CSS; pierces open shadow roots. |
| `hitTest(x, y)` | role, name, text, tag, is-password, enclosing form + its submit button's name |
| `focusInfo()` | type, is-password, autocomplete |
| `read(spec)` | extracted fields (selector + attribute, or role/name), lists capped at 50 rows |
| `setSelect(target, value_or_label)` | native `<select>` only; fires input/change |
| `pageState(site)` | page type, logged-in flag, challenge detected, payment page detected, visible final buttons |

Role and accessible name come from a bundled implementation of the
accessible-name rules (e.g. `dom-accessibility-api`), so results match what
`Accessibility.queryAXTree` would give closely enough for locating.

### 4.6 Guards (local, enforced even if the brain disagrees)
- **Origin**: navigation and actions only on origins granted for this run.
  Navigating elsewhere pauses the run (`off_origin`).
- **Final action**: before forwarding a left `mousePressed`, or Enter/Space,
  run `hitTest`. If the element's name/text matches
  `pay|buy|place order|checkout|book|reserve|confirm|send|submit|delete|post|transfer`
  (plus the site's `final_button` hazards, plus any submit inside a form
  with payment or password fields), it needs an **approval token**. Tokens come
  only from the user clicking Approve in the side panel. Each is bound to a
  fingerprint `{run_id, origin, path, role, name}` and is good for one press.
  The approval card shows these fields as the extension reads them from the
  page (e.g. "Button 'Place order' on example-shop.test/cart") next to the
  brain's summary, so a wrong summary from the brain can't hide what is being
  approved. In `validate` mode, final actions are always blocked.
- **Password and payment fields**: `Input.insertText` into a password or payment
  field (card, CVV, expiry, bank account, IFSC, UPI) is rejected.
- **Pacing**: ≥2 s between navigations (per `politeness`), one active run per
  browser, page budget per run.
- **Kill switch**: STOP button and the debugging banner's Cancel both end the run.

### 4.7 Side panel
Pairing; site access list (grant/revoke); task box; live run view (each step
in plain words, e.g. "Searching Swiggy for biryani"); approval cards ("Place
order for ₹420 on example-shop?" with Approve/Deny); handoff cards ("Log in
to example-shop in the Agent tab, then press Continue"); consent toggle with a
"what gets shared" view; builder tools (Record, job queue).

### 4.8 Recorder (builders only)
- Starts from the side panel on the current tab, only for a granted origin.
  The builder enters a skill name and a one-line goal.
- Captures `click`, `input`/`change` (value at blur), `keydown` Enter/Escape/Tab,
  navigations, and `select` changes. For each target it captures **every**
  locator: role+name, test id, label, visible text, a unique CSS selector, plus
  the rect, and a helper `snapshot` before each navigation.
- Password fields: recorded as `value_kind: "secret"` with **no value**.
- Recording auto-stops when the builder clicks a final-looking element: the
  click is blocked, and the element is saved as `final_target`. Nobody has to
  place a real order to teach checkout.
- On stop, the side panel lists every typed value and asks: parameter (name
  it) or fixed literal. Then it uploads.

---

## 5. Protocol (`shared/protocol.schema.json`)

JSON messages over one WebSocket. Every brain request has an `id`; replies
echo it.

Extension → brain:

| Message | Fields |
|---|---|
| `auth` | `token` |
| `hello` | `device_id`, `ext_version`, `chrome_version`, `granted_origins[]`, `consent{share_traces}`, `role` |
| `ping` | – |
| `cdp_result` | `id`, `result` or `error` |
| `cdp_event` | `run_id`, `method`, `params` (allowlisted events only) |
| `helper_result` | `id`, `result` or `error` |
| `user_task` | `text`, `active_origin?` |
| `approval` | `run_id`, `fingerprint`, `decision` (approve / deny) |
| `handoff_done` | `run_id`, `kind` |
| `run_paused` | `run_id`, `reason` (`user_stop`, `banner_cancel`, `tab_closed`, `devtools_opened`, `off_origin`, `final_blocked`) |
| `run_started` | `run_id` (reply to `run_start`: agent tab open, debugger attached) |
| `run_refused` | `run_id`, `reason` (`origin_not_granted`, `forbidden_site`, `busy`, `attach_failed`, `bad_request`), `message?` |
| `recording` | recording object (§7.3) |
| `job_accept` | `job_ids[]` |

Brain → extension:

| Message | Fields |
|---|---|
| `run_start` | `run_id`, `origin`, `mode` (`run` / `validate`), `site_status`, `title`, `hazards?` (final_button targets; only make the extension's guard stricter), `politeness?` (never below the extension's floor: 2 s, 30 pages) |
| `cdp` | `id`, `run_id`, `method`, `params`, `expect_focus?` (`role`, `name`, `tag` of the element the brain typed into; the relay refuses `focus_moved` if focus is elsewhere) |
| `helper` | `id`, `run_id`, `name`, `args` |
| `step` | `run_id`, `text` (plain-language step for the run view) |
| `request_approval` | `run_id`, `fingerprint` (`origin`, `path`, `role`, `name`), `summary` |
| `handoff` | `run_id`, `kind` (`login`, `challenge`, `payment`, `dialog`, `unexpected`), `text` |
| `run_end` | `run_id`, `status`, `summary` |
| `job_offer` | `jobs[]` (site, skill, inputs count, estimated pages) |

---

## 6. Brain

### 6.1 Drivers (`drivers/`)
One interface, two implementations, so the executor never knows where it runs:

```python
class PageDriver(Protocol):
    async def navigate(self, url: str) -> None: ...
    async def helper(self, name: str, **args) -> dict: ...
    async def click(self, x: float, y: float) -> None: ...        # Input mouse events
    async def hover(self, x: float, y: float) -> None: ...
    async def insert_text(self, text: str) -> None: ...
    async def press(self, key: str) -> None: ...
    async def wait_event(self, method: str, timeout_s: float) -> dict: ...
    async def current_url(self) -> str: ...
```

- **RelayDriver**: talks to the extension over the ws hub.
- **DirectCdpDriver**: Playwright launches bundled Chromium; the driver talks
  to the page **only through a CDP session**, enforces the same allowlist, and
  loads the same helper bundle into an isolated world. Fixture tests therefore
  exercise the same surface as real runs.

### 6.2 Executor, verify, guard (`exec/`)
- Param substitution → `fast_path` first (navigate, then verify post) → on
  failure, `steps` in order.
- Each target: `resolve` with locators in preference order; exactly one
  visible match required (else try the next locator); scroll into view; click
  at the rect centre.
- `wait` polls `pageState` / `resolve` with a timeout; navigation waits use
  `Page.frameNavigated` and `Page.loadEventFired` (lifecycle events need
  `Page.setLifecycleEventsEnabled`, which the relay does not forward).
- `verify.py` checks post-conditions independently: page type + assertions.
- Server-side guard mirrors §4.6; in `run` mode it asks for approval through
  the side panel; in `validate` mode it blocks.
- Pacing mirrors `politeness.yaml`. Records per step: ms, relay calls, bytes.

### 6.3 Runtime (`runtime/`)
User types a task → runner (Haiku) with these tools:

| Tool | Does |
|---|---|
| `list_skills(site)` | names, descriptions, params (prompt-cached) |
| `run_skill(id, params)` | executor result: ok, page type, extracted data, `stopped_at_final` |
| `snapshot()` | compact refs of the agent tab |
| `act(op, ref, value?)` | one primitive (`click`, `fill`, `select`, `press`, same-site `goto`) |
| `ask_user(question)` | question in the side panel |
| `request_approval(summary)` | approval card; required before any final action |
| `finish(result)` | ends the run with a summary |

Limits: 25 tool calls per run (configurable); escalate to the builder model
after 2 failed attempts at the same step. Handoffs (`runtime/handoffs.py`):
login needed (`pre.logged_in` but no logged-in marker), challenge, payment
page, JS dialog, unexpected page. The run waits for `handoff_done`, then
re-checks `pageState` before continuing. The agent never fills payment or
login forms.

### 6.4 Learning flows (`learn/`)

**A. Demonstrations (main source).**
1. A builder records the task (§4.8), or imports a DevTools Recorder JSON
   export (`devtools_import.py` maps `aria/…`, CSS, XPath, `pierce/…`, `text/…`
   selectors into our locator list; no snapshots, so validation fills gaps).
2. `generate.py` pass 1 (builder model): recording → skill JSON. Drop noise
   (scrolls, misclicks, repeated focus), keep all locators, turn marked values
   into params, infer types and enums from options seen in snapshots.
3. Pass 2, URL promotion: if the result URL encodes the inputs, add
   `fast_path` and test it.
4. Static checks (§10), then a **validation job** with ≥3 inputs (recorded +
   builder-generated), in a builder's browser for real sites, or the direct
   driver for fixtures. Structured feedback on failure (`selector_drift`,
   `enum_gap`, `timeout`, `wrong_page`, `blocked_by_guard`, `challenge`,
   `login_needed`), attempt budget 4, then `active` or `rejected/`.

**B. Repair from real use.** When a step fails in a user's run, the executor
runs a bounded agentic step (runner, max 5 actions) to reach the step's
expected state, so the user's run still finishes. If that works, `repair.py`
writes the new locators as a `candidate` version (v+1) and queues a validation
job. Promotion happens only after validation passes. Retire a skill when
FailRate > 30% over its last 20 runs (configurable).

**C. Mining (opt-in only).** With the user's consent, successful runs that
needed agentic steps are scrubbed on the brain and given to the builder model,
which proposes candidate skills. Candidates always go through a validation job
before they reach the library. With consent off, nothing from the run leaves
the raw run store, and the store is deleted on schedule.

**D. Automatic exploration.** The old recon → propose loop runs only on
fixture sites and `cloud_ok` sites (see §14). Never on protected sites.

---

## 7. Data formats (JSON Schemas in `shared/skill.schema.json`)

### 7.1 Site — `sites/<domain>/site.json`

```json
{
  "domain": "example-shop.test",
  "automation": {"status": "allowed", "checked": "2026-12-02", "note": "terms reviewed; no clause against automated use"},
  "cloud_ok": false,
  "page_types": {
    "home":           {"url_pattern": "^/$",          "landmarks": ["role=searchbox"]},
    "search_results": {"url_pattern": "^/search",     "landmarks": ["[data-testid=result]"]},
    "item":           {"url_pattern": "^/p/[^/]+$",   "landmarks": ["role=button[name=/add to cart/i]"]},
    "cart":           {"url_pattern": "^/cart",       "landmarks": ["text=/subtotal/i"]}
  },
  "logged_in_marker": ["role=link[name=/account/i]"],
  "hazards": [
    {"kind": "cookie_banner", "dismiss": {"op": "click", "target": {"role": "button", "name": "Reject all", "alts": ["#reject"]}}},
    {"kind": "final_button", "page_type": "cart", "target": {"role": "button", "name": "Place order", "alts": ["[data-testid=checkout]"]}},
    {"kind": "payment_page", "url_pattern": "^/pay"}
  ],
  "challenge_markers": ["text=/verify you are human/i", "iframe[src*=captcha]"],
  "politeness": {"min_interval_s": 2.0, "max_pages_per_run": 30},
  "stats": {"runs": 0, "challenges": 0, "handoffs": 0}
}
```

### 7.2 Skill — `sites/<domain>/skills/<id>.json`

```json
{
  "id": "search_products",
  "site": "example-shop.test",
  "version": 3,
  "status": "active",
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
  "hosts": ["extension"],
  "source": {"kind": "demonstration", "recording_id": "rec_01JD8Z4QX2"},
  "stats": {"runs": 0, "fails": 0, "steps_total": 0, "agentic_steps": 0, "last_ok": null},
  "usage_log": []
}
```

- `kind`: `discover`, `navigate`, `extract` (returns data), `act` (changes state).
- `op`: `goto`, `click`, `hover`, `fill`, `select`, `press`, `wait`, `extract`,
  `agentic` (`{"op":"agentic","instruction":"…","max_steps":5}`, sparingly).
- `status`: `active`, `candidate`, `retired`.
- `final: true` needs `final_target`; validated up to it, never past.
- `hosts`: `extension`, plus `cloud` only on `cloud_ok` sites.

### 7.3 Recording — `recordings/<id>.json` (gitignored; scrubbed copy kept with the skill)

```json
{
  "recording_id": "rec_01JD8Z4QX2",
  "site": "example-shop.test",
  "name": "search_products",
  "goal": "search the catalogue",
  "events": [
    {"t": 0,    "type": "navigate", "url": "/", "page_type": "home"},
    {"t": 2100, "type": "input", "target": {"role": "searchbox", "name": "Search", "testid": "search", "label": null, "text": null, "css": "input[name=q]"},
     "value": "running shoes", "value_kind": "param:query"},
    {"t": 2600, "type": "key", "key": "Enter"},
    {"t": 3900, "type": "navigate", "url": "/search?q=running+shoes", "page_type": "search_results"}
  ],
  "snapshots": [{"t": 0, "url": "/", "refs": "…"}],
  "final_target": null
}
```

`value_kind`: `param:<name>`, `literal`, or `secret` (never has a value).

### 7.4 Run trace — `runs/<run_id>.json` (gitignored, retention-limited)
Run id, site, mode, task text, per step: op, skill id, locators tried and the
one that matched, `value_kind` (values only with consent), URL and page type
before/after, agentic flag, ms, relay calls, bytes. Plus handoffs, approvals,
outcome, tokens and $.

---

## 8. Models (`config/models.yaml`)

| Role | Default | Used for |
|---|---|---|
| builder | `claude-sonnet-5-5` (flag: `claude-opus-5-5`) | recording → skill, URL promotion, repair proposals, notes |
| runner | `claude-haiku-5-5` | runtime planning, agentic steps, repair attempts |
| judge | `claude-haiku-5-5` | optional semantic check after code checks pass |

The builder must be stronger than the runner. Prices live in the YAML so the
cost meter can report dollars.

---

## 9. Phases and acceptance criteria

Build in order. Each phase ends with green offline tests and a commit.

### Phase 0: scaffold
- [x] uv project (brain) + pnpm workspace (page-helpers, extension); `.gitignore`; `.env.example`
- [x] JSON Schemas in `shared/`; pydantic models validated against them; TS types generated
- [x] Fixture sites (§12) served by `brain fixtures serve` and a pytest fixture
- [x] `llm/client.py` with token/$ meter and a fake client for tests
- **Accept:** `uv run pytest -m "not live"` and `pnpm -r test` are green; the
  example skill and site files validate against the schemas.

### Phase 1: page helpers, direct driver, executor
- [x] Helpers from §4.5 with vitest tests on fixture HTML (jsdom or Playwright)
- [x] `DirectCdpDriver` with allowlist enforcement and the helper bundle in an isolated world
- [x] `executor.py`, `verify.py`, server-side `guard.py`, `pacing.py`
- [x] `static_checks.py` (§10) and `scrub.py`
- **Accept:** hand-written skills for the fixture shop (search, filter,
  open_item, add_to_cart, go_to_checkout[final]) pass. Drift fixture: a broken
  primary locator recovers through the alternates. Hover menu works with mouse
  moves. Shadow fixture's search box resolves. "Place order" is never clicked
  in validate mode. Blocked fixture returns `challenge`. A skill that runs but
  lands on the wrong page fails verification. The driver rejects
  `Runtime.evaluate` from the executor.

### Phase 2: extension relay
- [x] Manifest (§4.1), pairing + ws + 20 s ping + reconnect (§4.2)
- [x] Agent tab group and debugger lifecycle (§4.3)
- [x] Relay with allowlist and parameter checks (§4.4); helper calls (§4.5)
- [x] Local guards and kill switch (§4.6); basic side panel (§4.7)
- [x] `RelayDriver` and ws hub in the brain
- **Accept:** the Phase 1 executor suite passes **through the real extension**
  in Playwright e2e (headless, bundled Chromium). A test sends
  `Network.getAllCookies`, `Runtime.evaluate` and
  `Emulation.setUserAgentOverride`, and all are rejected. A click on "Place
  order" is blocked when the brain claims approval but no side-panel click
  happened, and allowed once with one. Navigation to a non-granted origin is
  rejected. `insertText` into a password field is rejected. A connected,
  idle service worker survives 5 minutes. STOP detaches the debugger within 1 s.

### Phase 3: recorder and skill builder
- [x] Recorder (§4.8) with param/literal marking and final auto-stop
- [x] DevTools Recorder JSON import
- [x] `generate.py` (pass 1 + URL promotion), validation jobs (`job_offer` →
      `job_accept` → `validate` runs), feedback loop, `notes.md`
- **Accept:** on the fixture shop, 6 recorded demos produce ≥5 `active`
  skills, each validated with ≥3 inputs. `search_products` gets a working
  `fast_path` and a sort enum. A DevTools Recorder export imports and builds.
  No secret value appears anywhere in `recordings/`, `sites/` or logs (test
  with a fixture login form).

### Phase 4: runtime
- [ ] Runner loop and tools (§6.3); approvals; handoffs (login, challenge,
      payment, dialog, unexpected)
- [ ] Side-panel task box, live step view, approval and handoff cards
- [ ] Per-run log: tokens, $, step latency, relay calls, bytes
- **Accept:** fixture task suite ≥80% success; zero final actions without a
  local approval; login_wall → login handoff, then success after the "user"
  logs in; payment fixture → payment handoff, agent never types in it;
  blocked → challenge handoff. Then, **after asking the human**, 1–2 real
  sites with builder test accounts.

### Phase 5: repair and library health
- [ ] Bounded agentic repair in runs; candidate versions; validation before promotion
- [ ] Auto-retire on FailRate > 30% over last 20 runs; `usage_log`; `brain report`
- **Accept:** in the drift fixture, v1 breaks → a run still succeeds through
  repair → candidate v2 is validated and promoted → the next run uses v2 with
  no agentic steps.

### Phase 6: opt-in learning and evaluation
- [ ] Consent toggle (default off) and "what gets shared" view; scrub with
      fail-on-leak; retention job
- [ ] `mine.py`: consented agentic runs → candidate skills → validation jobs
- [ ] `tasks/<domain>.yaml` (10–20 checkable tasks, read-only or stopping
      before the final action); `eval/run_tasks.py` with vs without skills
- **Accept:** with consent off, no run data leaves the raw store and it is
  deleted on schedule; with it on, the scrub test passes. Eval report for the
  fixture shop shows fewer steps and tokens with skills and coverage above 50%.

---

## 10. Static checks for skills

Fail the skill (with a reason) if any check fails:
- Param names are human-readable (no `*_id` / `*_url` unless the site's field
  is literally a URL); every param is used; every placeholder has a param
- No hard-coded user values: the scrubber finds nothing from builder test
  accounts (`accounts/`, gitignored) or PII patterns (emails, phone numbers,
  PIN codes, card-like numbers)
- Every `click`/`fill`/`select` target has ≥2 locators
- No `fill` target can resolve to a password field
- Selectors with long digit runs are flagged (likely unstable IDs)
- URLs are relative or on the same registrable domain
- ≤12 steps; ≤2 `agentic` steps, each `max_steps` ≤5
- `final: true` skills declare `final_target`, and their last step targets it
- `post` has a page type and at least one assertion
- `hosts` contains `cloud` only if the site is `cloud_ok`

## 11. Metrics

- **FailRate**: failed runs / total runs per skill, rolling last 20
- **StepCount**: average primitive ops per successful run
- **AgenticRatio**: agentic steps / total steps
- **Coverage**: eval tasks that used ≥1 skill / all eval tasks
- **Lift**: success with skills − success without (same model)
- **ChallengeRate**: runs that hit a challenge page / runs, per site
- **Handoffs per run**, split by kind
- **Step latency**: p50/p95 per primitive (dominated by relay round trips)
- **Bytes per run** over the relay
- **Discovery cost**: builder minutes + tokens + $ per accepted skill

## 12. Fixture sites (`fixtures/sites/`)

- **shop**: search box, results with `?q=&sort=`, filters, item pages, add to
  cart, cart with "Place order" (never clicked in validate), cookie banner
- **hover_menu**: navigation that opens only on hover
- **drift**: shop clone where a query flag renames buttons and test ids
- **shadow**: search box inside an open shadow root
- **blocked**: shows a fake "verify you are human" page after N requests
- **login_wall**: redirects to a login form unless a cookie is set
- **payment**: checkout page with card-like fields and a UPI option
- **dialog**: delete button that opens a `confirm()` dialog
- **off_origin**: a link that leaves the granted origin

## 13. Privacy, store and account notes

- **What leaves the browser during a run**: helper outputs from the agent tab
  (snapshots, extracted text, element names) and its URLs. Never cookies,
  storage, other tabs, or screenshots (v1). Say this plainly in the side panel
  and the privacy policy.
- **Retention**: raw run data deleted after `retention.yaml` days (default 7).
  Learning uses only consented, scrubbed traces and builder recordings.
- **Chrome Web Store**: no remotely hosted code, no `eval`, no interpreter for
  server commands; remote logic only through the Debugger API in line with its
  purpose; full functionality must be clear from the submitted code; the user
  data policy (including Limited Use) and a privacy policy apply. That is our
  reading of the policy. Get it reviewed before submitting, and start with an
  unlisted listing for testers.
- **Account risk**: actions happen in the user's own accounts, so a site's
  enforcement lands on them. Tell users, keep the pace human, drop sites with
  high ChallengeRate, never support `forbidden` sites.

## 14. Later (not now)

- **Cloud runner** for `cloud_ok` sites: `DirectCdpDriver` on Chromium;
  Lightpanda only after a conformance test passes for every CDP method and
  helper we use. Automatic exploration (old recon/propose loop) can run here.
- **Verified agent identity** for cloud runs: Web Bot Auth / Cloudflare signed
  agents, following their policy.
- **Remote approvals** from a phone or messaging app: needs an approval the
  extension can verify as the user's (e.g. a WebAuthn signature), not a
  brain-only message.
- **Android app** with a WebView driver for mobile-first users.
- **Vision** (screenshots), opt-in, for canvas-heavy sites.

## 15. Out of scope

Official or reverse-engineered APIs, payments and OTP entry, CAPTCHA handling,
stealth of any kind, cross-origin iframes, file uploads, multi-tab tasks,
Firefox/Safari.
