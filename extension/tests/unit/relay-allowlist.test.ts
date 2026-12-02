// shared/relay-allowlist.json: the extension side of the contract test
// (the brain has the same checks in brain/tests/test_relay_allowlist.py).

import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const ROOT = join(__dirname, "..", "..", "..");

interface Allowlist {
  commands: Record<string, { checks: string[] }>;
  events: string[];
  never: { domains: string[]; methods: string[] };
  check_descriptions: Record<string, string>;
}

const allow: Allowlist = JSON.parse(readFileSync(join(ROOT, "shared", "relay-allowlist.json"), "utf8"));

// CLAUDE.md hard rule 3
const HARD_RULE_DOMAINS = ["Runtime", "Network", "Storage", "Fetch", "Emulation", "Debugger", "Browser"];
const HARD_RULE_METHODS = ["Page.captureScreenshot", "DOM.setFileInputFiles"];

const domainOf = (method: string) => method.split(".")[0];

describe("relay allowlist", () => {
  it("never forwards the hard-rule domains and methods", () => {
    for (const d of HARD_RULE_DOMAINS) expect(allow.never.domains).toContain(d);
    for (const m of HARD_RULE_METHODS) expect(allow.never.methods).toContain(m);
  });

  it("allows no command or event from a forbidden domain", () => {
    for (const m of [...Object.keys(allow.commands), ...allow.events]) {
      expect(allow.never.domains, m).not.toContain(domainOf(m));
      expect(allow.never.methods, m).not.toContain(m);
    }
  });

  it("has exactly the SPEC §4.4 commands", () => {
    expect(Object.keys(allow.commands).sort()).toEqual(
      [
        "Page.enable", "Page.getFrameTree", "Page.getNavigationHistory", "Page.stopLoading",
        "Page.navigate", "Page.reload", "Page.navigateToHistoryEntry",
        "Input.dispatchMouseEvent", "Input.dispatchKeyEvent", "Input.insertText",
        "DOM.getDocument", "DOM.scrollIntoViewIfNeeded", "DOM.getContentQuads", "DOM.focus",
        "Accessibility.queryAXTree", "Accessibility.getPartialAXTree",
      ].sort(),
    );
  });

  it("puts the guards on the right commands", () => {
    expect(allow.commands["Input.dispatchMouseEvent"]?.checks).toContain("final_guard_on_mouse_pressed");
    expect(allow.commands["Input.dispatchKeyEvent"]?.checks).toContain("final_guard_on_enter_space");
    expect(allow.commands["Input.insertText"]?.checks).toContain("not_secret_field");
    for (const m of ["Page.navigate", "Page.reload", "Page.navigateToHistoryEntry"]) {
      expect(allow.commands[m]?.checks).toEqual(["origin_granted", "pacing"]);
    }
    expect(allow.commands["DOM.getDocument"]?.checks).toEqual(["depth_at_most_1"]);
  });

  it("describes every check it uses", () => {
    const used = new Set(Object.values(allow.commands).flatMap((c) => c.checks));
    expect([...used].sort()).toEqual(Object.keys(allow.check_descriptions).sort());
  });
});

import { HELPER_NAMES } from "../../src/agent";

describe("helper names", () => {
  it("match the protocol's Helper.name enum", () => {
    const protocol = JSON.parse(readFileSync(join(ROOT, "shared", "protocol.schema.json"), "utf8"));
    expect([...HELPER_NAMES].sort()).toEqual([...protocol.$defs.Helper.properties.name.enum].sort());
  });
});
