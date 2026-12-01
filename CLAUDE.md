# site-learner

A utility that explores allowlisted websites and turns what it learns into
**skills**: small, validated, parameterised routines (one per site function,
like `search`, `filter`, `open_item`, `add_to_cart`). A cheap runtime agent later
calls these skills instead of reading raw pages.

Full design, data formats and phase plan: **docs/SPEC.md**. Read it before
starting a new phase. Tick off acceptance criteria there as you finish them.

## Commands

```bash
uv sync                                    # install
uv run playwright install chromium         # fallback browser
uv run pytest -m "not live"                # offline tests (default; must stay green)
uv run pytest -m live -k <site>            # live tests: only when the human asks
uv run site-learner explore <domain> --budget 40
uv run site-learner validate <domain>
uv run site-learner report <domain>
```

Lightpanda runs as a separate process:
`LIGHTPANDA_DISABLE_TELEMETRY=true ./lightpanda serve --host 127.0.0.1 --port 9222`

## Hard rules (enforce in code, not only in prompts)

1. **Never complete an irreversible action while learning.** The executor has a
   `final` guard: in `explore` and `validate` modes it refuses any click/press
   that could submit, pay, book, send, delete, post or confirm, and records
   `stopped_at_final` instead. Skills that end in such an action are validated up
   to the final button, never past it.
2. **Allowlist only.** Exploration runs only on domains listed in
   `config/allowlist.yaml`. Check robots.txt before crawling and skip disallowed paths.
3. **Be polite.** Per-domain rate limit (default 1 navigation per 2 s) and a page
   budget per run. Back off on 429/503. Stop immediately on a block page.
4. **Test accounts only.** Never use a real person's logged-in session for
   exploration. Logins come from `state/<domain>.json` (Playwright storage
   state, gitignored), created by `site-learner login <domain>` with a human
   logging in by hand.
5. **No personal data in skills, traces or notes that get committed.** Every
   user value becomes a parameter. The scrubber checks outputs against
   `accounts/<domain>.json` (gitignored) and generic PII patterns. Fail the
   build if anything leaks.
6. **Never store credentials** in skills, traces, logs or prompts.
7. **No CAPTCHA solving or bot-detection workarounds.** On a CAPTCHA,
   challenge page or block, stop and report. Don't spoof user agents or
   fingerprints.
8. **Respect site terms.** If a domain's terms forbid automated access, it
   doesn't go on the allowlist.

## Design rules for skills (from WALT, SkillWeaver, Tool Illusion)

- **One skill = one function the site already offers.** No end-to-end,
  task-specific skills (no `order_biryani`). Keep loops and conditionals out
  of skills; the runtime agent keeps the reasoning.
- **Skills are declarative JSON** run by our interpreter (`skills/executor.py`),
  not generated Python. They're easier to check, diff and sandbox.
- **Every target has 2 or more locators**, in preference order: role+name, test
  id, label/text, CSS. Record them at demonstration time.
- **Prefer URLs to clicks.** If the site exposes query parameters, add a
  `fast_path` URL template (WALT's "URL promotion").
- **Verification checks the outcome, not "didn't throw".** A run passes only if
  the post-conditions (page type fingerprint + assertions) hold, checked by
  `skills/verify.py` independently of the executor.
- **Builder stronger than runner.** Learning uses the builder model (Sonnet or
  Opus); the runtime and test executor use Haiku. Never synthesise skills with a
  model weaker than the one that will use them.
- **Small menus.** Target 8–20 skills per site. Coverage matters more than count.
- **Track per skill:** FailRate, StepCount, AgenticRatio (share of steps needing
  the model). Track per site: coverage on the eval task set and discovery cost.
- **Keep a usage log** inside each skill (date, outcome, what broke, how it was fixed).
- Also write `sites/<domain>/notes.md`, a plain-language site guide, for
  stronger runtime models.

## Browser layer gotchas

- Lightpanda first, Playwright's Chromium as fallback; the router stores the
  per-site choice in `profile.json`.
- Lightpanda has no layout: no hover menus, no clicks on covered elements, no
  dialogs, no screenshots. Escalate to Chromium for those.
- Lightpanda's user agent can't be changed, so bot-protected sites go to
  Chromium, or get rejected.
- Lightpanda holds one context with one page per CDP connection; open one
  connection per concurrent page. New contexts start empty, so load cookies
  with `context.add_cookies()` from the storage state.
- If `connect_over_cdp("http://127.0.0.1:9222")` fails, try the `ws://` URL.

## Code conventions

- Python 3.12, `asyncio`, type hints everywhere, `pydantic` models for all JSON
  formats (skills, profiles, traces), and small modules.
- Unit tests never touch the internet. They run against the local fixture sites
  in `fixtures/sites/` served by a pytest fixture. Live tests carry
  `@pytest.mark.live` and are skipped by default.
- All model calls go through `llm/client.py`, which records tokens and cost per
  model and per phase. Model ids live in `config/models.yaml`.
- Secrets only in `.env` (gitignored). Don't export `ANTHROPIC_API_KEY` in the
  shell: Claude Code would then bill itself to the API instead of the subscription.

## How to work

1. For each phase in docs/SPEC.md: propose a short plan, wait for a yes, then build.
2. Write the fixture site and tests first, then the code.
3. Keep `pytest -m "not live"` green. Commit at the end of each phase with a
   clear message.
4. Ask before running anything against a real website. Live runs are the
   human's call.
5. When a design choice isn't covered here or in SPEC.md, ask. Don't guess.
