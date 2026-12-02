import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { HELPER_NAMES, HelperError, callHelper, invoke, isHelperName } from "../src/index";
import { ROOT } from "./dom";

const protocol = JSON.parse(readFileSync(join(ROOT, "shared", "protocol.schema.json"), "utf8"));

describe("helper registry", () => {
  it("has exactly the helpers the protocol allows the brain to call", () => {
    const allowed: string[] = protocol.$defs.Helper.properties.name.enum;
    expect([...HELPER_NAMES].sort()).toEqual([...allowed].sort());
  });

  it("rejects unknown helper names (no arbitrary code by name)", () => {
    expect(isHelperName("evaluate")).toBe(false);
    expect(() => callHelper("evaluate")).toThrowError(HelperError);
    for (const bad of ["constructor", "__proto__", "toString", "viewport"]) {
      const r = invoke(bad, {});
      expect(r.ok).toBe(false);
      if (!r.ok) expect(r.error.code).toBe("unknown_helper");
    }
  });

  it("every helper is implemented", () => {
    document.body.innerHTML = "<p>hi</p>";
    for (const name of HELPER_NAMES) {
      const r = invoke(name, {});
      if (!r.ok) expect(r.error.code, name).not.toBe("not_implemented");
    }
  });

  it("returns errors as data", () => {
    expect(invoke("resolve", { target: "nope" })).toEqual({
      ok: false, error: { code: "bad_args", message: "target must be an object" },
    });
    expect(invoke("resolve", { target: { alts: ["[[["] } })).toMatchObject({ ok: false, error: { code: "bad_locator" } });
  });

  it("source has no eval or Function constructor (MV3, hard rule 11)", () => {
    const dir = join(ROOT, "shared", "page-helpers", "src");
    for (const f of readdirSync(dir).filter((f) => f.endsWith(".ts"))) {
      const src = readFileSync(join(dir, f), "utf8");
      expect(src, f).not.toMatch(/\beval\s*\(|new\s+Function\s*\(|setTimeout\s*\(\s*["'`]/);
    }
  });
});
