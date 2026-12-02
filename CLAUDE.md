# site-learner

An agent that does tasks on consumer websites **inside the user's own Chrome**,
using **skills**: small, validated, parameterised routines (one per site
function, like `search`, `filter`, `open_item`, `add_to_cart`). Skills are
learned mainly from demonstrations recorded in a real browser, then repaired
from real use.

Two parts:
- **extension/**: a small Manifest V3 Chrome extension. It is a *locked-down
  relay*: it opens an agent tab, forwards an allowlisted set of Chrome DevTools
  Protocol (CDP) commands through `chrome.debugger`, runs bundled page helpers,
  enforces safety guards locally, records demonstrations, and shows a side panel.
- **brain/**: a Python server. It holds the skill library, runs skills (the
  executor lives here, not in the extension), plans tasks with the model, and
  learns and repairs skills.

Why this split: sites block datacenter browsers, so the browser has to be the
user's. Chrome Web Store rules forbid an extension that interprets commands
fetched from a server; remote logic is allowed only through the Debugger API.
So all sequencing lives on the brain and the extension exposes fixed primitives.

Full design, protocol, data formats and phase plan: **docs/SPEC.md**. Read it
before starting a phase. Tick off acceptance criteria there as you finish them.

## Commands

```bash
# brain (Python): run from brain/
uv sync
uv run playwright install chromium            # bundled Chromium for tests
uv run pytest -m "not live"                   # offline tests: must stay green
uv run pytest -m live -k <site>               # live tests: only when the human asks
uv run brain serve --dev                      # ws hub on :8787
uv run brain fixtures serve                   # fixture sites on :8700
uv run brain build-skill <recording_id>       # recording -> candidate skill
uv run brain validate <domain>                # validation jobs for a site
uv run brain report <domain>

# extension + page helpers (TypeScript, pnpm workspace): run from repo root
pnpm install
pnpm -r build                                 # helpers -> extension/dist
pnpm -r test                                  # vitest unit tests
pnpm -C extension e2e                         # Playwright: real extension + fixtures + brain
```

Dev install: chrome://extensions → Developer mode → Load unpacked → `extension/dist`.

## Hard rules (enforce in code, not only in prompts)

1. **Never complete an irreversible action while learning or validating.** Two
   guards: the brain's executor guard, and the extension's own guard. Record
   `stopped_at_final` instead.
2. **Irreversible actions in real runs need a local approval click** in the side
   panel. The extension guard blocks the click otherwise, *even if the brain says
   it is approved*. A compromised server must not be able to buy, send, book,
   post or delete.
3. **The relay forwards only methods in `shared/relay-allowlist.json`.** Never add
   `Runtime.*`, `Network.*`, `Storage.*`, `Fetch.*`, `Emulation.*`, `Debugger.*`,
   `Browser.*`, screenshots or file uploads without a human-approved change to
   SPEC.md. The brain never sends JavaScript; page helpers are bundled and
   called by name.
4. **The extension acts only in tabs it opened** (the "Agent" tab group), only on
   origins the user granted, one run at a time. It attaches the debugger at run
   start and detaches at run end. Never use `--silent-debugger-extension-api`;
   the "started debugging this browser" banner stays visible.
5. **Never type passwords, OTPs, card or bank numbers.** Login, payment pages and
   challenges pause the run and hand the tab to the user. The extension refuses
   `Input.insertText` into password fields.
6. **No CAPTCHA solving, no stealth.** No fingerprint or user-agent changes (the
   `Emulation` domain is blocked), no fake mouse paths or typing jitter meant to
   look human, no proxies. On a challenge page: pause, hand to user, count it.
7. **Human pace.** One agent tab per browser, ≥2 s between navigations, back off
   on 429/503, small page budgets. No background crawling of protected sites.
8. **Respect site terms.** `sites/<domain>/site.json` records `automation:
   allowed | unclear | forbidden` from a terms check. Forbidden sites are never
   supported. `cloud_ok: true` only if terms allow it and there is no bot protection.
9. **Privacy.** No personal data in skills, recordings, notes or anything shared.
   Scrub on the brain and fail the build on a leak. User traces feed learning
   only with opt-in (default off). Raw run data has a retention limit
   (`config/retention.yaml`). Recordings never contain secret values.
10. **No secrets** in skills, recordings, logs or prompts. Secrets only in `.env`.
11. **MV3 code rules.** No remotely hosted code, no `eval`/`new Function`, no
    interpreter for server-sent commands inside the extension. All extension
    logic is bundled and readable.

## Design rules for skills (from WALT, SkillWeaver, Tool Illusion)

- **One skill = one function the site already offers.** No end-to-end,
  task-specific skills (no `order_biryani`). The runtime agent keeps the reasoning.
- **Skills are declarative JSON** run by the brain's executor
  (`brain/src/brain/exec/executor.py`), never code sent to the extension.
- **Every target has ≥2 locators**, in preference order: role+name, test id,
  label/text, CSS. The recorder captures all of them at action time.
- **Prefer URLs to clicks.** Add a `fast_path` URL template when the site
  encodes inputs in the URL (WALT's URL promotion).
- **Verification checks the outcome**, not "didn't throw": page type + assertions,
  checked by `exec/verify.py` independently of the executor.
- **Demonstrations first.** Human-demonstrated skills beat auto-discovered ones;
  automatic exploration only on fixtures and `cloud_ok` sites.
- **Builder stronger than runner.** Sonnet/Opus build skills; Haiku runs them.
- **Small menus**: 8–20 skills per site. Coverage over count.
- **Track** FailRate, StepCount, AgenticRatio per skill; coverage, ChallengeRate
  and handoffs per run per site. Keep a `usage_log` in each skill and a
  plain-language `sites/<domain>/notes.md`.

## Extension gotchas

- The MV3 service worker dies after 30 s of inactivity. Since Chrome 116, WebSocket
  traffic keeps it alive: ping every 20 s, set `"minimum_chrome_version": "116"`.
  Keep run state in `chrome.storage.session`, not module globals. Reconnect with
  backoff; the brain must survive a reconnect mid-run (resume or abort cleanly).
- Browsers can't set headers on a WebSocket: authenticate with the first message.
- Clicking Cancel on the debugger banner detaches with `canceled_by_user`; opening
  DevTools on the tab detaches too. Treat both as the kill switch. Enterprise
  policies can block `chrome.debugger.attach`; surface that error to the user.
- Page helpers run in an isolated world. They pierce open shadow roots. Cross-origin
  iframes are out of scope for v1.
- Host access is per site: `optional_host_permissions`, requested with
  `chrome.permissions.request` from a click in the side panel.
- `Input.insertText` sends no per-key events. If a field needs them
  (autocomplete), fall back to `Input.dispatchKeyEvent` per character at a fixed
  rate. That's for compatibility, not to look human.
- Every relay call is a round trip to the brain. Batch reads, prefer the compact
  helper snapshot over the full accessibility tree, and host the brain near the
  users (an Indian region).
- Playwright e2e: branded Chrome no longer accepts `--load-extension`. Use the
  bundled Chromium (`channel: "chromium"`) with `launchPersistentContext`,
  `--disable-extensions-except` and `--load-extension`; that channel also allows
  headless. Read the extension id from the service worker URL.

## Code conventions

- **brain**: Python 3.12, `asyncio`, FastAPI + websockets, type hints,
  `pydantic` models validated against the JSON Schemas in `shared/`. Small modules.
- **extension + page helpers**: TypeScript (strict), Vite build, vitest. No
  runtime dependencies beyond what is bundled. Protocol types are generated from
  `shared/protocol.schema.json`; don't hand-edit them.
- `shared/` is the contract between both sides: relay allowlist, protocol
  schema, skill schema, page helpers. Change it only with a matching test on both sides.
- Offline tests never touch the internet: fixture sites in `fixtures/sites/`.
  Live tests carry `@pytest.mark.live` and are skipped by default.
- All model calls go through `brain/src/brain/llm/client.py` (token + $ meter).
  Model ids and prices live in `config/models.yaml`.
- Don't export `ANTHROPIC_API_KEY` in the shell: Claude Code would then bill
  itself to the API instead of the subscription. Put it in `.env`.

## How to work

1. For each phase in docs/SPEC.md: propose a short plan, wait for a yes, then build.
2. Write fixtures and tests first, then code.
3. Keep `uv run pytest -m "not live"` and `pnpm -r test` green. Commit at the
   end of each phase with a clear message.
4. Ask before running anything against a real website, and before loading the
   extension into a real profile. Live runs are the human's call.
5. Any change to the relay allowlist, guards or permissions needs the human's
   explicit yes.
6. When a design choice isn't covered here or in SPEC.md, ask. Don't guess.
