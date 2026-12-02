// shared/relay-cases.json against the extension relay (the brain runs the same file:
// brain/tests/test_relay_cases.py).

import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import {
  ALLOWLIST, CHECKS, MAX_PAGES_CEILING, MIN_INTERVAL_FLOOR_S, Relay, RelayError, type RelayPage, type RunGuard,
  newRunGuard,
} from "../../src/relay";

const ROOT = join(import.meta.dirname, "..", "..", "..");
const DOC = JSON.parse(readFileSync(join(ROOT, "shared", "relay-cases.json"), "utf8"));

type Any = any; // eslint-disable-line @typescript-eslint/no-explicit-any

const resolveRefs = (v: Any): Any => {
  if (typeof v === "string" && v.startsWith("$")) return resolveRefs(DOC[v.slice(1)]);
  if (Array.isArray(v)) return v.map(resolveRefs);
  if (v && typeof v === "object") return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, resolveRefs(x)]));
  return v;
};

function pageOf(c: Any): RelayPage {
  return {
    currentUrl: async () => c.url,
    historyUrl: async (id) => c.history[String(id)] ?? null,
    viewport: async () => c.viewport,
    hitTest: async () => c.hit,
    focusInfo: async () => c.focus,
  };
}

describe("shared relay cases", () => {
  for (const raw of DOC.cases as Any[]) {
    it(raw.name, async () => {
      const c = resolveRefs({ ...DOC.defaults, ...raw });
      const now = 1_000_000;
      const run: RunGuard = {
        runId: c.run_id, mode: c.mode, granted: new Set(c.granted), minIntervalS: c.min_interval_s,
        maxPages: c.max_pages, lastNavigation: c.last_navigation_s_ago === null ? null : now - c.last_navigation_s_ago * 1000,
        pages: c.pages, tokens: [...c.tokens], used: [],
      };
      const relay = new Relay(ALLOWLIST, run, () => now);
      let got = "ok";
      try {
        await relay.check(c.method, c.params, pageOf(c), c.expect_focus ?? null);
      } catch (e) {
        if (!(e instanceof RelayError)) throw e;
        got = e.code;
      }
      expect(got).toBe(c.expect);
      expect(run.used.length > 0).toBe(Boolean(c.token_used));
    });
  }
});

describe("relay", () => {
  it("implements every check the allowlist uses", () => {
    for (const cmd of Object.values(ALLOWLIST.commands)) for (const chk of cmd.checks) expect(CHECKS).toHaveProperty(chk);
  });

  it("refuses an allowlist with an unknown check", () => {
    const bad = structuredClone(ALLOWLIST);
    bad.commands["Page.enable"] = { checks: ["something_new"] };
    expect(() => new Relay(bad, newRunGuard({ runId: "r", mode: "validate", origin: "http://a.test" }))).toThrow(/something_new/);
  });

  it("does not treat inherited object keys as commands", async () => {
    const relay = new Relay(ALLOWLIST, newRunGuard({ runId: "r", mode: "validate", origin: "http://a.test" }));
    const page = pageOf(resolveRefs(DOC.defaults));
    for (const m of ["constructor", "__proto__", "toString"]) {
      await expect(relay.check(m, {}, page)).rejects.toMatchObject({ code: "not_allowed" });
    }
  });

  it("the brain cannot lower the pacing floor or raise the page ceiling", () => {
    const g = newRunGuard({ runId: "r", mode: "run", origin: "http://a.test",
      politeness: { min_interval_s: 0, max_pages_per_run: 500 } });
    expect(g.minIntervalS).toBe(MIN_INTERVAL_FLOOR_S);
    expect(g.maxPages).toBe(MAX_PAGES_CEILING);
    const stricter = newRunGuard({ runId: "r", mode: "run", origin: "http://a.test",
      politeness: { min_interval_s: 5, max_pages_per_run: 6 } });
    expect([stricter.minIntervalS, stricter.maxPages]).toEqual([5, 6]);
  });

  it("forwards only allowlisted events", () => {
    const relay = new Relay(ALLOWLIST, newRunGuard({ runId: "r", mode: "validate", origin: "http://a.test" }));
    expect(relay.forwardsEvent("Page.javascriptDialogOpening")).toBe(true);
    expect(relay.forwardsEvent("Network.requestWillBeSent")).toBe(false);
    expect(relay.forwardsEvent("Page.navigatedWithinDocument")).toBe(false);
  });
});
