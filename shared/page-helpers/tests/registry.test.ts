import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { HELPER_NAMES, HelperError, callHelper, isHelperName } from "../src/index";

const ROOT = join(__dirname, "..", "..", "..");
const protocol = JSON.parse(readFileSync(join(ROOT, "shared", "protocol.schema.json"), "utf8"));

describe("helper registry", () => {
  it("has exactly the helpers the protocol allows the brain to call", () => {
    const allowed: string[] = protocol.$defs.Helper.properties.name.enum;
    expect([...HELPER_NAMES].sort()).toEqual([...allowed].sort());
  });

  it("rejects unknown helper names (no arbitrary code by name)", () => {
    expect(isHelperName("evaluate")).toBe(false);
    expect(() => callHelper("evaluate")).toThrowError(HelperError);
    try {
      callHelper("constructor");
    } catch (e) {
      expect((e as HelperError).code).toBe("unknown_helper");
    }
  });

  it("helpers are stubs until phase 1", () => {
    for (const name of HELPER_NAMES) {
      expect(() => callHelper(name, {})).toThrowError(/phase 1/);
    }
  });
});
