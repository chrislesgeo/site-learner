# Open issues

Status as of 2026-12-01, after Phase 1 (browser layer). Ordered by how much
they matter. Each entry says what is wrong, why it matters, and the proposed fix.

Severity: **High** = breaks a hard rule or blocks real use · **Medium** = wrong
or fragile behaviour that will bite in a later phase · **Low** = cleanup.

---

## High

### 1. robots.txt wildcards are ignored (rule 2 can be broken)
- **What:** `politeness.py` uses Python's `urllib.robotparser`. It only does
  prefix matching and treats `*` literally. Tested: with `Disallow: */filters*`
  and `Disallow: /user/*`, both `/shoes/filters?x=1` and `/user/x` come back
  **allowed**.
- **Why it matters:** most large sites (Myntra included) write rules with `*`
  and `$`. We would crawl paths the site asked us not to.
- **Fix:** replace the stdlib parser with our own matcher that follows RFC 9309
  (`*` wildcard, `$` end anchor, longest match wins, `Allow` beats `Disallow`
  on a tie), plus tests using Myntra-style rules. Do this before any new live
  domain goes on the allowlist.

### 2. Myntra: terms forbid automated access, and bot protection rejects us
- **What:** Myntra's terms of use say: *"You shall not use any 'deep-link',
  'page-scrape', 'robot', 'spider' or other automatic device … to access,
  acquire, copy or monitor any portion of the Platform"*. A one-off test (your
  decision) was refused at the connection level: the first page load failed
  with `net::ERR_HTTP2_PROTOCOL_ERROR`, though a plain `curl` request to the
  same site had succeeded.
- **Why it matters:** hard rules 7 (no bot-detection workarounds) and 8 (terms
  must allow it) both block Myntra. The usual workarounds (a visible browser
  window, a changed browser identity, forcing an older protocol) exist only to
  hide automation, so we don't use them.
- **Fix:** written permission from Myntra, *and* either their bot protection
  letting our traffic through or a test environment. Until then Myntra stays
  off the allowlist. A local Myntra-like fixture (filters, sizes, wishlist,
  bag) can cover the same page patterns offline.

### 3. Connection-level blocks are not recognised as blocks
- **What:** `Politeness.check_page` only spots block pages it can read
  (CAPTCHA widgets, "verify you are human", short 401/403 pages). A refused
  connection (`ERR_HTTP2_PROTOCOL_ERROR`, `ERR_CONNECTION_RESET`, an empty
  reply) comes back as a generic Playwright error and doesn't stop the run.
- **Why it matters:** rule 7 says stop immediately on a block. A loop might
  retry instead.
- **Fix:** in `Actions.goto` and `_settle`, map protocol and reset errors on a
  page load to `BlockedError` and set `politeness.stopped`. Add a fixture site
  that drops the connection. Planned for Phase 2.

---

## Medium

### 4. Lightpanda is deferred (decided 2026-12-01)
- **What:** there's no native Windows build. The CDP connect, `add_cookies`
  loading and the router's text-recall comparison are written but have never
  run. The Lightpanda test variants skip.
- **Why it matters:** the spec counts on Lightpanda for cheap, fast runs. Every
  site currently routes to Chromium.
- **Fix:** run Lightpanda under WSL or Docker, set `LIGHTPANDA_CDP_URL`, then
  run the skipped tests and the router comparison on the fixtures.

### 5. Only Chromium has the navigation route guard
- **What:** the route handler that aborts page loads to non-allowlisted or
  robots-disallowed URLs is installed only on Chromium. On Lightpanda, only
  `goto` is checked, so a click that navigates somewhere forbidden would go
  through.
- **Fix:** after every click or press on Lightpanda, check the new URL and
  raise if it isn't permitted (after the fact, but still before any further
  action). Test once Lightpanda runs (issue 4).

### 6. Single-page apps: "loaded" doesn't mean "rendered"
- **What:** `goto` waits for `domcontentloaded`. SPAs such as Myntra render
  their content afterwards, so a snapshot taken straight away can be almost
  empty. The one-off Myntra script had to add hand-written 2.5 s sleeps.
- **Why it matters:** recon and demonstrations would see empty pages on modern
  sites. Our fixtures are rendered on the server, so tests don't catch this.
- **Fix:** add a "settle" step: wait for the network to go quiet (with a
  cap), or for the page type's landmarks once profiles exist (Phase 2). Add a
  JavaScript-rendered fixture page so tests cover it.

### 7. Links that open a new tab aren't followed
- **What:** `Actions` watches a single page. A click on a `target=_blank` link
  (Myntra's search results work this way) opens a new tab that we never see,
  so the old page looks unchanged.
- **Fix:** listen for `context.on("page")` and either switch `Actions` to the
  new tab or remove `target` before clicking. Record the choice in the trace.

### 8. `select` doesn't track the page loads it can trigger
- **What:** some sites submit the form when a dropdown changes (for example
  ASP.NET postbacks on quotes.toscrape.com/search.aspx). `Actions.select`
  neither waits for that page load nor runs the guard on it.
- **Fix:** handle `select` (and `fill` + `change`) like `click`: take the
  navigation mark, settle afterwards, and guard when the change event submits
  a form.

### 9. Fixed 0.3 s wait after every click and Enter press
- **What:** a navigation can start a little after Playwright's click returns.
  To catch it, `_settle` waits up to `NAV_GRACE_S = 0.3` s for one to begin.
- **Why it matters:** clicks that don't load a page pay 0.3 s for nothing. A
  slow site could start its load after 0.3 s and be missed.
- **Fix:** for elements that will obviously navigate (links with an `href`,
  submit buttons), wait for the navigation event with a real timeout. Skip the
  wait for elements that don't navigate.

### 10. The guard is strict, and it still has blind spots
- **Too strict (false positives):** plain "Checkout" links, any "Submit"
  button, and every login form (because of the password field) are refused.
  Acceptable while learning, but it limits what explore can discover.
- **Blind spots (false negatives):**
  - The label regex is English-only.
  - Icon-only buttons have no label to match.
  - Actions triggered by `select` or change events aren't checked (issue 8).
  - Keyboard shortcuts other than Enter aren't checked.
- **Fix:** keep it strict (safety first). Lean on profile `hazards` per site,
  guard `select`/`change`, and flag unlabelled submit buttons inside forms
  that contain payment or address fields.

### 11. `AnthropicClient` has never run against the real API
- **What:**
  - Tests use `FakeClient` only.
  - The builder role sends `fallbacks: "default"` with beta
    `server-side-fallback-2026-07-01`, which hasn't been tested.
  - `FakeClient` estimates tokens at about 4 characters per token.
- **Fix:** one live smoke call (costs fractions of a cent) once Phase 3 needs
  the model. Check the `usage` fields and the fallback parameter.

---

## Low

12. **Haiku 5.5 cache prices are assumed** in `config/models.yaml` (writes at
    1.25×, reads at 0.1× the input price). Confirm against the pricing page.
13. **`site-learner login` is a placeholder.** It's needed before any site
    with a test account. Easy to add now that `BrowserSession.save_storage_state`
    exists.
14. **Robots fetch failures:** a 4xx reply means "allow all" (that includes
    401/403, which arguably should mean "disallow all"). 5xx replies and
    network errors mean "disallow all".
15. **Page budget counts retries:** each 429/503 retry uses a page from the
    budget. That's arguably right (it is load on the site), but it isn't
    documented anywhere else.
16. **Snapshots skip shadow DOM and iframes.** Sites built on web components
    or embedded widgets will show up partly empty.
17. **The Phase 1 live tests haven't been run yet** (`uv run pytest -m live
    -k phase1`, about 12 page loads on the toscrape.com sandboxes). Waiting on
    your OK.
18. **Line endings:** git warns about CRLF→LF. Add a `.gitattributes` with
    `* text=auto eol=lf`.
19. **Commit identity:** commits use the git identity already set on this
    machine (your plaksha.edu.in email). Change it with `git config user.email`
    if you want another.
