# Open issues

Status as of 2026-12-02, after Phase 3 (recorder, skill builder, validation jobs). Old-design issues that no longer apply (robots.txt wildcard
parsing, Lightpanda routing, the Chromium route guard, the 0.3 s click grace,
storage-state logins) were dropped with the code they were about; they are in
git history at `538ffcc`.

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

### 8. Final skills: what `post` describes
- **What:** SPEC says a final skill is "validated up to `final_target`, never
  past". Phase 1 reads `post` as the page *before* the final action (the cart
  with its line items) and checks it before stopping at the target. After an
  approved click in run mode, the executor waits for the page to change and
  reports `ok`; nothing checks the page after the order.
- **Fix:** confirm this reading, or add an optional `after_final` check for
  run mode. **Needs a yes** (design choice not in SPEC).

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

### 31. The shipping build still points at a local brain
- **What:** `extension/dist` talks to `http://127.0.0.1:8787` (dev). The real
  brain URL (wss, Indian region) and the sign-in pairing page come with
  deployment.
- **Fix:** set `__BRAIN_URL__` for a release build when the brain is hosted.

### 32. Banner Cancel and DevTools are not covered by e2e
- **What:** the kill switch maps `canceled_by_user` → `banner_cancel` and
  `replaced_with_devtools` → `devtools_opened`, but headless Chromium has no
  infobar to click and the tests can't open DevTools. STOP and closing the tab
  are tested.
- **Fix:** a manual check in a headed test profile (not a real one) before release.

### 33. The builder model hasn't run for real yet
- **What:** Phase 3 works without the model: a deterministic compiler turns a
  recording into a complete skill, URL promotion and validation are code. The
  model's refine / extra inputs / repair steps are tested with FakeClient only.
  Without it, validation inputs for text params repeat the recorded value.
- **Fix:** with `ANTHROPIC_API_KEY` in `.env`, run `brain build-skill <id> --llm`
  on a fixture recording, check the cost line, then compare skills with and
  without the model. Covers #10 too.

### 34. A clicked item can't become a parameter
- **What:** the review step offers typed and selected values as parameters, not
  the text of a clicked link. `open_item` built from a demo always opens the item
  that was clicked. The model can generalise it (`{item_name}` in the link's
  name); the deterministic compiler can't.
- **Fix:** list clicked link texts in the review too, and record the choice as
  `value_kind` on click events (schema change, both sides).

### 35. Real-site validation jobs are untested on real sites
- **What:** the job flow (offer, Accept, validation in the builder's browser)
  is tested end to end on fixture sites only. Each job opens one agent run for
  all its inputs (about 4 pages per input, within the 30-page budget).
- **Fix:** first real job when you next record on a granted site (live, your call).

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

21. **High: terms checks for the live-test sites.** `sites/*/site.json` record
    `unclear` (terms not checked) except Myntra (`forbidden`). Do the checks
    before any further live use. (Refusing `forbidden` sites in code: done.)
22. **High: new-tab links block open_item on 2–3 of 6 sites** (Myntra,
    BigBasket, likely Nykaa). This is #4 for real; it needs the decision there.
25. **Medium: phone + OTP login forms are not detected as login pages**
    (`login_form` needs a password field). Indian sites mostly log in by phone/OTP.
    Detect OTP/phone login forms too (hard rule 5 hand-off).
26. **Medium: overlays need their own hazard kind.** Flipkart's popup is declared
    as `cookie_banner` because that is the only kind with a `dismiss` target.
    Add a `dismissible_overlay` kind (schema change on both sides).
28. **Low: site-initiated navigations use the page budget** (Amazon reloads its
    home page by itself ~0.8 s after load). Our own navigations kept >= 3 s.
29. **Low: list fields must read what the locator later matches.** Nykaa titles
    from image `alt` don't match the visible text; Amazon's first title link was
    the "Sponsored" label. Builders should read visible titles.
30. **Blocked sites:** under Playwright's bundled Chromium, Meesho and Ajio
    answered the home page with an Akamai "Access Denied" (403); Swiggy refused
    at the network level (403). `pageState` now flags "Access Denied" pages and
    the executor treats a 403 with no known page type as a challenge.
    **Second live test (2026-12-02, real Chrome + the extension, same home
    connection):** all three served their real home page (200, no challenge).
    So the block was about the automated browser, not the network: the pivot's
    premise holds for these sites. One visit each, home page only: a small sample.
    Amazon, Flipkart, BigBasket and Zomato: search (by URL) and reading results
    passed (50/40/40/9 rows), no challenges, no refused commands. Myntra was
    refused by the extension's blocklist, as designed. Nykaa: not granted, not run.
    Search by URL avoided typing, so the focus race (#23) could not occur.

## Resolved in Phase 3

- **Recordings retention** (was #18): `config/retention.yaml` `recordings_days: 30`;
  `brain purge-recordings` deletes older ones.
- **Recorder pitfalls found in e2e:** Enter followed by `change` sent a typed
  value twice; Chrome's synthetic click on the submit button after Enter was
  recorded as a real click (the skill then re-submitted the search). Both are
  filtered in the recorder. Clicks on the site's cookie-banner button are
  dropped by the compiler (the executor handles banners on every run).

---

## Resolved in Phase 2

- **`Page.lifecycleEvent`** (was #5): SPEC §6.2 now says waits use
  `Page.frameNavigated` / `Page.loadEventFired` (approved 2026-12-02).
- **Payment fields at the relay** (was #6): the relay check is now
  `not_secret_field`: password *or* payment field (approved 2026-12-02).
- **What counts as a payment field** (was #7): the list in
  `shared/page-helpers/src/core.ts` (`cc-*` autocomplete; card, CVV/CSC, IBAN,
  IFSC, account number, routing, expiry, security code, UPI) was accepted with 6.
- **Dialogs block `Input.*`** (was #9): the extension races input commands
  against `Page.javascriptDialogOpening`, like DirectCdpDriver.
- **Hard rule 8 in code** (was #21): the executor refuses `forbidden` sites
  (`allow_forbidden=<reason>` overrides, logged); the extension refuses
  `site_status: forbidden` and keeps its own blocklist (Myntra).
- **Container small print** (was #24): name/text matching applies only to
  clickable elements (a control, a click handler, a pointer cursor) or plain
  elements with at most 60 characters of text (approved 2026-12-02).
- **The debugging banner moves the page:** Chrome's "started debugging" bar
  appears a moment after attach and shrinks the viewport; a click located just
  before it is refused as outside the viewport. The executor re-locates and
  retries such a click once.
- **Popups taking focus** (was #23): the brain checks focus before typing,
  after typing and before Enter, and now also sends `expect_focus` with each
  typing / key command; the relay (extension and DirectCdpDriver's gate)
  refuses `focus_moved` if another element has focus as the key goes out
  (approved 2026-12-02). The fixture popup test went from ~1 failure in 15 to
  15/15 (direct) and 8/8 (extension). The check and the key are still two calls
  into Chrome, so a window of a few ms remains.
- **Flipkart's search didn't submit on Enter** (was #27): the login popup had
  taken focus. Live test 3 (2026-12-02, real Chrome + extension, typed search):
  the popup was dismissed by its ✕ hazard, typing and Enter reached the search
  box, and Flipkart showed results. Amazon and BigBasket typed searches passed
  too. The skill's URL check then failed only because Flipkart writes spaces as
  `%20`; `url_matches` now accepts `+` or `%20`.
- **Pacing on two clocks:** the brain waits 0.1 s past the minimum interval, so
  the extension's own check never sees 1.99 s.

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
