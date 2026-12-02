import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { FINAL_RE, parseLocator, parsePattern, nameMatches, textContains } from "../src/core";
import { ROOT } from "./dom";

describe("locator syntax", () => {
  it("parses each kind", () => {
    expect(parseLocator("role=button[name=/add to cart/i]")).toMatchObject({ kind: "role", role: "button" });
    expect(parseLocator('role=button[name="Place order"]')).toMatchObject({
      kind: "role", name: { kind: "exact", value: "place order" },
    });
    expect(parseLocator("role=searchbox")).toMatchObject({ kind: "role", role: "searchbox", name: null });
    expect(parseLocator("testid=add-to-cart")).toMatchObject({ kind: "testid", value: "add-to-cart" });
    expect(parseLocator("label=Search")).toMatchObject({ kind: "label" });
    expect(parseLocator("text=/subtotal/i")).toMatchObject({ kind: "text" });
    expect(parseLocator("css=form.filters button")).toMatchObject({ kind: "css", selector: "form.filters button" });
    expect(parseLocator("[data-testid=result]")).toMatchObject({ kind: "css", selector: "[data-testid=result]" });
    expect(parseLocator("iframe[src*=captcha]")).toMatchObject({ kind: "css" });
  });

  it("matches names exactly, text by substring, regexes as written", () => {
    expect(nameMatches(parsePattern("Add to cart"), "  add  to CART ")).toBe(true);
    expect(nameMatches(parsePattern("Add to cart"), "Add to cart now")).toBe(false);
    expect(textContains(parsePattern("Subtotal"), "Subtotal: $1")).toBe(true);
    expect(nameMatches(parsePattern(String.raw`/^cart \(\d+\)$/i`), "Cart (3)")).toBe(true);
  });
});

describe("final-action regex", () => {
  it("is exactly the SPEC §4.6 list", () => {
    const spec = readFileSync(join(ROOT, "docs", "SPEC.md"), "utf8");
    const words = /`(pay\|buy\|[^`]+)`/.exec(spec)?.[1];
    expect(words).toBeTruthy();
    expect(FINAL_RE.source).toBe(String.raw`\b(` + words + String.raw`)\b`);
    expect(FINAL_RE.flags).toBe("i");
  });

  it("matches final labels and not ordinary ones", () => {
    for (const s of ["Place order", "Pay now", "Buy now", "Confirm booking", "Delete", "Send", "Submit", "Checkout"]) {
      expect(FINAL_RE.test(s), s).toBe(true);
    }
    for (const s of ["Add to cart", "Search", "Apply", "Proceed to payment", "Reject all", "Cart (1)", "Postcode"]) {
      expect(FINAL_RE.test(s), s).toBe(false);
    }
  });
});
