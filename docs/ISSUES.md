# Open issues

Status as of 2026-12-02, after the pivot to the user-side extension + brain
design (SPEC v2) and Phase 0. Old-design issues that no longer apply
(robots.txt wildcard parsing, Lightpanda routing, the Chromium route guard,
the 0.3 s click grace, storage-state logins) were dropped with the code they
were about; they are in git history at `7a0e0f8`.

Severity: **High** = breaks a hard rule or blocks real use · **Medium** = will
bite in a later phase · **Low** = cleanup.

---

## High

### 1. Chrome Web Store reading of the relay design is unreviewed
- **What:** SPEC §13 states our reading of the MV3 rules (no interpreter for
  server commands; remote logic only through the Debugger API). Nobody outside
  the team has checked it.
- **Why it matters:** if the store disagrees, the whole extension design has to
  change, and that's cheaper to find out before Phase 2 than after.
- **Fix:** get the policy reading reviewed before submitting; start with an
  unlisted listing for testers (SPEC §13).

### 2. Myntra: terms forbid automated access
- **What:** Myntra's terms forbid any "robot, spider or other automatic device".
  A one-off cloud test (2026-12-01) was also refused at the connection level
  (`net::ERR_HTTP2_PROTOCOL_ERROR`).
- **Why it matters:** under hard rule 8 a `forbidden` site is never supported,
  even from the user's own browser. Running in the user's browser fixes the
  datacenter-IP problem, not the terms problem.
- **Fix:** written permission from Myntra, recorded in its `site.json`
  `automation.note`. Until then: `automation: forbidden`. A Myntra-like fixture
  (filters, sizes, wishlist, bag) can cover the same page patterns offline.

---

## Medium

### 3. Single-page apps: "loaded" doesn't mean "rendered"
- **What:** consumer sites render after `load`. All our fixtures are rendered on
  the server, so tests won't catch this.
- **Fix (Phase 1):** executor waits poll `pageState` / `resolve` until the page
  type's landmarks show up (SPEC §6.2), never fixed sleeps. Add a
  JavaScript-rendered fixture page.

### 4. Links that open a new tab
- **What:** the relay controls only the agent tab (§4.3), and multi-tab tasks
  are out of scope (§15). A `target=_blank` link (common on Indian shopping
  sites' result pages) would open a tab we can't see.
- **Fix (Phase 1/2):** record such links with `href` and navigate the agent tab
  to it (same origin only) instead of clicking. Needs a decision when the
  executor is built.

### 5. `select`/`change` can submit forms
- **What:** some sites submit when a dropdown changes. `setSelect` is the only
  helper that changes the page and it doesn't go through `Input.*`, so the
  extension's final-action guard never sees it.
- **Fix (Phase 1):** `setSelect` refuses when the `<select>` sits in a form
  with payment or password fields, or with an `onchange` that submits.
  Needs a guard decision from the human.

### 6. The final-action guard is English-only and label-based
- **What:** the §4.6 regex misses Hindi/regional labels and icon-only buttons.
- **Fix:** keep it strict; add per-site `final_button` hazards (already in
  `site.json`) and flag unlabelled submit buttons in forms with payment or
  address fields. Changes to the guard need the human's yes.

### 7. `AnthropicClient` has never run against the real API
- **What:** tests use `FakeClient` only. The builder role sends
  `fallbacks: "default"` with a beta header that hasn't been tested.
- **Fix:** one live smoke call when Phase 3 first needs the model.

### 8. robots.txt is not checked in the new design
- **What:** SPEC v2 doesn't mention robots.txt for runs in the user's browser
  (the user is browsing their own account at human pace, not crawling). The
  old checker was dropped.
- **Fix:** the later cloud runner for `cloud_ok` sites (§14) does crawl, so it
  needs an RFC 9309 matcher (`*`, `$`, longest match). Add it with that runner.

---

## Low

9. **Haiku 5.5 cache prices are assumed** in `config/models.yaml` (writes at
   1.25×, reads at 0.1× the input price). Confirm against the pricing page.
10. **Line endings:** git warns about CRLF→LF on Windows. Add a
    `.gitattributes` with `* text=auto eol=lf`.
11. **Fixture `site.json` files** don't exist yet. Fixture servers use random
    ports in tests, so the `domain` for a fixture site needs a convention
    (Phase 1, when the executor first reads `site.json`).
12. **Recordings retention** isn't set: `config/retention.yaml` covers raw runs
    (SPEC says 7 days); recordings are builders' data and their retention isn't
    specified.
13. **toscrape.com sandboxes** were the old live-test sites. Under the new
    design they'd be `automation: allowed`, `cloud_ok: true` candidates for
    Phase 4 live checks. Not set up yet.
