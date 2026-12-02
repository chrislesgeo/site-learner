# Open issues

Status as of 2026-12-02, after Phase 1 (page helpers, DirectCdpDriver,
executor) and a first live test on six Indian sites. Old-design issues that no longer apply (robots.txt wildcard
parsing, Lightpanda routing, the Chromium route guard, the 0.3 s click grace,
storage-state logins) were dropped with the code they were about; they are in
git history at `7a0e0f8`.

Severity: **High** = breaks a hard rule or blocks real use · **Medium** = will
bite in a later phase · **Low** = cleanup.
Items marked **needs a yes** touch the guards, the relay allowlist or a design
choice SPEC doesn't settle: CLAUDE.md says the human decides.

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
  the server (except the shadow box), so tests barely exercise this.
- **Done in Phase 1:** targets, waits and `verify` poll `resolve` / `pageState`
  with timeouts; page types need every landmark visible. No fixed sleeps.
- **Left:** add a JavaScript-rendered fixture page (content after a delay,
  `pushState` navigation) and test against it.

### 4. Links that open a new tab
- **What:** the relay controls only the agent tab (§4.3), and multi-tab tasks
  are out of scope (§15). A `target=_blank` link (common on Indian shopping
  sites' result pages) opens a tab we can't see; the executor would then time
  out waiting for the page.
- **Fix (Phase 2):** for same-origin `target=_blank` links, navigate the agent
  tab to the `href` instead of clicking. **Needs a yes** (changes how clicks work).

### 5. `Page.lifecycleEvent` can't be switched on through the relay
- **What:** SPEC §6.2 says navigation waits use `Page.lifecycleEvent`, but
  Chrome only sends it after `Page.setLifecycleEventsEnabled`, which is not on
  the allowlist.
- **Now:** waits use `Page.frameNavigated` + `Page.loadEventFired` + polling
  `pageState`, which covers the fixtures.
- **Fix:** either add `Page.setLifecycleEventsEnabled` to the allowlist, or
  change §6.2 to say what we do now. **Needs a yes** (allowlist / SPEC).

### 6. Payment fields: the extension refuses only passwords
- **What:** hard rule 5 says never type card or bank numbers. The relay check
  `not_password_field` (§4.4) only covers passwords. The brain's executor also
  refuses payment fields, but a compromised brain could skip that.
- **Fix:** widen the relay check to payment fields as well, using the helpers'
  payment-field test (next item). **Needs a yes** (allowlist check).

### 7. What counts as a payment field
- **What:** the guard treats "a submit in a form with payment fields" as final
  (§4.6), and `setSelect` refuses in such forms. SPEC doesn't define a payment
  field. Phase 1 uses: `autocomplete` starting `cc-`, or a `name`/`id`
  matching card, cvc/cvv/csc, iban, ifsc, account number, routing, expiry,
  security code, or upi.
- **Why it matters:** it only makes the guard stricter, but the guard changes
  only with the human's yes, and the list will need Indian bank/UPI forms.
- **Fix:** confirm the list. **Needs a yes.**

### 8. Final skills: what `post` describes
- **What:** SPEC says a final skill is "validated up to `final_target`, never
  past". Phase 1 reads `post` as the page *before* the final action (the cart
  with its line items) and checks it before stopping at the target. After an
  approved click in run mode, the executor waits for the page to change and
  reports `ok`; nothing checks the page after the order.
- **Fix:** confirm this reading, or add an optional `after_final` check for
  run mode. **Needs a yes** (design choice not in SPEC).

### 9. A JS dialog blocks `Input.*` commands
- **What:** while `confirm()` is open, Chrome doesn't answer the
  `Input.dispatchMouseEvent` that opened it. DirectCdpDriver races each input
  command against `Page.javascriptDialogOpening` and pauses the run.
- **Fix (Phase 2):** the extension relay needs the same race, or a delete
  button would hang the run instead of handing the dialog to the user.

### 10. `AnthropicClient` has never run against the real API
- **What:** tests use `FakeClient` only. The builder role sends
  `fallbacks: "default"` with a beta header that hasn't been tested.
- **Fix:** one live smoke call when Phase 3 first needs the model.

### 11. robots.txt is not checked in the new design
- **What:** SPEC v2 doesn't mention robots.txt for runs in the user's browser
  (the user is browsing their own account at human pace, not crawling). The
  old checker was dropped.
- **Fix:** the later cloud runner for `cloud_ok` sites (§14) does crawl, so it
  needs an RFC 9309 matcher (`*`, `$`, longest match). Add it with that runner.

---

## Low

12. **The guard regex is English-only and label-based** (was #6). Keep it strict;
    per-site `final_button` hazards already catch renamed buttons (the drift
    test's "Complete purchase" is caught only by the hazard's CSS alternate).
    Flagging unlabelled submit buttons in payment/address forms is a guard
    change and **needs a yes**.
13. **Scrolling uses the mouse wheel** at the viewport centre.
    `DOM.scrollIntoViewIfNeeded` needs a node id, which helpers in an isolated
    world can't hand out. Fine for page scroll; elements inside their own scroll
    containers may not come into view. Revisit with real sites.
14. **Waits after a same-page action:** after a click/Enter on a page whose
    type doesn't change (filters on a results page), a `wait` also waits for a
    navigation or URL change, until half its timeout. A heuristic. Skills
    should assert on the URL or content (as `filter_results` does).
15. **Off-origin links:** the executor refuses to click a link whose `href`
    leaves the granted origins (status `off_origin`, the browser never leaves).
    This is stricter than §4.6, which pauses after navigating elsewhere. The
    driver does that pause too.
16. **Haiku 5.5 cache prices are assumed** in `config/models.yaml` (writes at
    1.25×, reads at 0.1× the input price). Confirm against the pricing page.
17. **Line endings:** git warns about CRLF→LF on Windows. Add a
    `.gitattributes` with `* text=auto eol=lf`.
18. **Recordings retention** isn't set: `config/retention.yaml` covers raw runs
    (SPEC says 7 days); recordings are builders' data and their retention isn't
    specified.
19. **toscrape.com sandboxes** were the old live-test sites. Under the new
    design they'd be `automation: allowed`, `cloud_ok: true` candidates for
    Phase 4 live checks. Not set up yet.
20. **Playwright dialogs:** DirectCdpDriver registers a no-op `dialog` listener
    so Playwright doesn't auto-dismiss dialogs (tests answer them as the user).
    Only matters for the test driver.

---

## From the live test (2026-12-02, six Indian sites)

Hard rule 8 was waived by the owner for this one read-only test; the sites'
terms were not checked (Myntra's forbid automation). `sites/*/site.json` say so.

21. **High: hard rule 8 is enforced only by static checks.** The executor and
    the driver run skills on `forbidden` sites without complaint. Before any
    further live use: refuse to run on `forbidden` sites in code (with an
    explicit, logged override for tests like this one), and do the terms checks.
22. **High: new-tab links block open_item on 2–3 of 6 sites** (Myntra,
    BigBasket, likely Nykaa). This is #4 for real; it needs the decision there.
23. **Medium: popups take focus.** Flipkart's login popup can grab focus between
    focusing the search box and typing. The executor now checks focus before
    typing, after typing and before Enter, and retries a fill once after
    dismissing declared overlays. A race remains: text can land in the wrong
    field between a check and the keystroke; Enter is never pressed then.
24. **Medium: the guard classifies non-interactive containers by their whole
    text.** Clicking where an overlay `div` sits was blocked because the popup's
    small print contains "confirm". Safe direction, but it will block ordinary
    clicks on real sites. Limiting text matching to actionable elements is a
    guard change. **Needs a yes.**
25. **Medium: phone + OTP login forms are not detected as login pages**
    (`login_form` needs a password field). Indian sites mostly log in by phone/OTP.
    Detect OTP/phone login forms too (hard rule 5 hand-off).
26. **Medium: overlays need their own hazard kind.** Flipkart's popup is declared
    as `cookie_banner` because that is the only kind with a `dismiss` target.
    Add a `dismissible_overlay` kind (schema change on both sides).
27. **Medium: Flipkart's search doesn't submit on Enter** (insertText or per-key
    typing). Unknown cause; try the search button.
28. **Low: site-initiated navigations use the page budget** (Amazon reloads its
    home page by itself ~0.8 s after load). Our own navigations kept >= 3 s.
29. **Low: list fields must read what the locator later matches.** Nykaa titles
    from image `alt` don't match the visible text; Amazon's first title link was
    the "Sponsored" label. Builders should read visible titles.
30. **Blocked sites:** Meesho and Ajio answered the home page with an Akamai
    "Access Denied" (403); Swiggy refused at the network level (403). Counted as
    challenges, no skills written. `pageState` now flags "Access Denied" pages
    and the executor treats a 403 with no known page type as a challenge.

---

## Resolved in Phase 1

- **`setSelect` could submit forms past the guard** (was #5): `setSelect` now
  refuses in forms with payment or password fields (approved 2026-12-02).
- **Fixture `site.json` domains** (was #11): `<name>.fixture.test` (underscores
  become dashes); tests map the domain to the local server's URL. Fixture
  skills live in `fixtures/sites/<name>/skills/`; `sites/<domain>/` is for real
  sites only.
- **Trace privacy:** trace URLs keep the path and query keys and mask the
  values (`/search?q=*`), so a trace holds no parameter values (§7.4).
