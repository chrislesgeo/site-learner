import { beforeEach, describe, expect, it } from "vitest";
import { invoke } from "../src/index";
import { CART, ITEM, LOGIN, fixture, load, pointAt, shopPage } from "./dom";

type R = Record<string, any>;
const call = (name: string, args: R = {}): R => {
  const r = invoke(name, args);
  if (!r.ok) throw new Error(`${name}: ${r.error.code} ${r.error.message}`);
  return r.result as R;
};
const callErr = (name: string, args: R): string => {
  const r = invoke(name, args);
  if (r.ok) throw new Error(`${name} unexpectedly succeeded`);
  return r.error.code;
};

const ADD = { role: "button", name: "Add to cart", alts: ["[data-testid=add-to-cart]", "form[action='/cart/add'] button[type=submit]"] };
const SEARCHBOX = { role: "searchbox", name: "Search", alts: ["[data-testid=search]", "form[role=search] input[name=q]"] };

beforeEach(() => pointAt(null));

describe("resolve", () => {
  it("reports each locator in preference order", () => {
    load(shopPage(ITEM()));
    const { locators } = call("resolve", { target: ADD });
    expect(locators.map((l: R) => l.count)).toEqual([1, 1, 1]);
    const m = locators[0].matches[0];
    expect(m).toMatchObject({ role: "button", name: "Add to cart", tag: "button", visible: true, enabled: true });
  });

  it("drift: role+name and test id break, the CSS alternate still matches", () => {
    load(shopPage(ITEM(true), { drift: true }));
    const { locators } = call("resolve", { target: ADD });
    expect(locators.map((l: R) => l.count)).toEqual([0, 0, 1]);
    expect(locators[2].matches[0].name).toBe("Add to bag");
    const sb = call("resolve", { target: SEARCHBOX }).locators;
    expect(sb.map((l: R) => l.count)).toEqual([0, 0, 1]);
  });

  it("supports testid=, label=, text= and role-only locators", () => {
    load(shopPage(CART()));
    const r = call("resolve", {
      target: { alts: ["testid=checkout", "label=Search", "text=/subtotal/i", "text=Trail Runner X", "role=searchbox"] },
    }).locators;
    expect(r.map((l: R) => l.count)).toEqual([1, 1, 1, 1, 1]);
    expect(r[2].matches[0].tag).toBe("p"); // deepest element with the text
    expect(r[3].matches[0].tag).toBe("td");
  });

  it("hidden elements match but are not visible", () => {
    load(fixture("hover_menu/index.html"));
    const [l] = call("resolve", { target: { role: "link", name: "Lamps" } }).locators;
    expect(l.count).toBe(1);
    expect(l.matches[0].visible).toBe(false);
    expect(l.matches[0].href).toBe("http://shop.fixture.test/products/lamps");
  });

  it("pierces open shadow roots", () => {
    document.body.innerHTML = "<h1>Lamps</h1><site-search></site-search>";
    const host = document.querySelector("site-search")!;
    host.attachShadow({ mode: "open" }).innerHTML = `<form role="search" action="/search">
      <label for="q">Search lamps</label><input id="q" name="q" type="search" data-testid="shadow-search">
      <button type="submit">Go</button></form>`;
    const r = call("resolve", {
      target: { role: "searchbox", name: "Search lamps", alts: ["[data-testid=shadow-search]", "#q", "testid=shadow-search"] },
    }).locators;
    expect(r.map((l: R) => l.count)).toEqual([1, 1, 1, 1]);
  });

  it("flags password and payment fields", () => {
    load(fixture("payment/pay.html"));
    const [card] = call("resolve", { target: { alts: ["[autocomplete=cc-number]"] } }).locators;
    expect(card.matches[0].is_payment).toBe(true);
    load(LOGIN);
    const [pw] = call("resolve", { target: { alts: ["#password"] } }).locators;
    expect(pw.matches[0]).toMatchObject({ is_password: true, is_payment: false, editable: true });
  });
});

describe("snapshot", () => {
  it("lists interactive elements and headings with locator bundles", () => {
    load(shopPage(ITEM()));
    const s = call("snapshot", { max_items: 50 });
    expect(s.text).toContain('searchbox "Search"');
    expect(s.text).toContain('button "Add to cart"');
    expect(s.text).toContain("# Trail Runner X");
    const ref = Object.entries(s.refs).find(([, b]: [string, any]) => b.name === "Add to cart")!;
    expect(ref[1]).toMatchObject({ role: "button", testid: "add-to-cart", css: '[data-testid="add-to-cart"]' });
  });

  it("never includes password or card values", () => {
    load(LOGIN + '<input autocomplete="cc-number" name="card" value="4111111111111111">');
    (document.getElementById("password") as HTMLInputElement).value = "hunter2-secret";
    (document.getElementById("email") as HTMLInputElement).value = "a@b.test";
    const s = call("snapshot");
    expect(s.text).not.toContain("hunter2");
    expect(s.text).not.toContain("4111");
    expect(s.text).toContain("(password)");
    expect(JSON.stringify(s)).not.toContain("hunter2");
  });

  it("caps the number of items", () => {
    document.body.innerHTML = Array.from({ length: 30 }, (_, i) => `<a href="/p${i}">P${i}</a>`).join("");
    const s = call("snapshot", { max_items: 10 });
    expect(Object.keys(s.refs)).toHaveLength(10);
    expect(s.truncated).toBe(true);
  });
});

describe("hitTest and the final-action classification", () => {
  const hit = (sel: string, hazards: R[] = []) => {
    pointAt(document.querySelector(sel));
    return call("hitTest", { x: 50, y: 20, hazards });
  };

  it("Place order is final; Add to cart and Search are not", () => {
    load(shopPage(CART()));
    expect(hit("[data-testid=checkout]")).toMatchObject({ name: "Place order", final: true });
    expect(hit("form[role=search] button")).toMatchObject({ name: "Search", final: false });
    load(shopPage(ITEM()));
    expect(hit("[data-testid=add-to-cart]").final).toBe(false);
  });

  it("a renamed final button is caught by the site's final_button hazard", () => {
    load(shopPage(CART(true), { drift: true }));
    expect(hit("[data-testid=complete-purchase]").final).toBe(false);
    const hazard = { role: "button", name: "Place order", alts: ["[data-testid=checkout]", "form[action='/order'] button"] };
    const h = hit("[data-testid=complete-purchase]", [hazard]);
    expect(h).toMatchObject({ final: true, hazard: true });
    expect(h.final_reasons).toContain("site final_button hazard");
  });

  it("submits of password and payment forms are final", () => {
    load(LOGIN);
    expect(hit("button").final_reasons).toContain("submits a form with a password field");
    load(fixture("payment/pay.html"));
    const h = hit("button[type=submit]");
    expect(h.final).toBe(true);
    expect(h.form).toMatchObject({ has_payment: true });
  });

  it("reports the actionable ancestor of the element under the point", () => {
    document.body.innerHTML = '<a href="/p/x"><span><b>Trail Runner X</b></span></a>';
    expect(hit("b")).toMatchObject({ tag: "a", role: "link", name: "Trail Runner X", href: "http://shop.fixture.test/p/x" });
  });

  it("dialog fixture: Delete buttons are final", () => {
    load(fixture("dialog/index.html"));
    expect(hit("button").final).toBe(true);
  });

  it("nothing under the point", () => {
    expect(call("hitTest", { x: 1, y: 1 }).found).toBe(false);
    expect(callErr("hitTest", { x: "a", y: 1 })).toBe("bad_args");
  });
});

describe("focusInfo", () => {
  it("Enter in the search box submits through the Search button (not final)", () => {
    load(shopPage("<p>hi</p>"));
    (document.querySelector("input[name=q]") as HTMLInputElement).focus();
    const f = call("focusInfo");
    expect(f).toMatchObject({ tag: "input", type: "search", role: "searchbox", is_password: false, editable: true });
    expect(f.enter_target).toMatchObject({ name: "Search", is_submit: true, final: false });
    expect(f.space_target).toBeNull();
  });

  it("Enter in a login field would submit a password form (final)", () => {
    load(LOGIN);
    (document.getElementById("password") as HTMLInputElement).focus();
    const f = call("focusInfo");
    expect(f.is_password).toBe(true);
    expect(f.enter_target.final).toBe(true);
  });

  it("Space or Enter on a focused final button", () => {
    load(shopPage(CART()));
    (document.querySelector("[data-testid=checkout]") as HTMLButtonElement).focus();
    const f = call("focusInfo");
    expect(f.enter_target.final).toBe(true);
    expect(f.space_target.final).toBe(true);
  });

  it("nothing focused", () => {
    document.body.innerHTML = "<p>x</p>";
    expect(call("focusInfo").found).toBe(false);
  });
});

describe("read", () => {
  it("reads list rows (capped at 50) and single fields", () => {
    const rows = Array.from({ length: 60 }, (_, i) =>
      `<li data-testid="result"><a href="/p/p${i}">Item ${i}</a> <span class="price">$${i}.00</span></li>`).join("");
    document.body.innerHTML = `<h1>Results</h1><ul>${rows}</ul>`;
    const r = call("read", {
      list: "[data-testid=result]",
      fields: { name: { selector: "a" }, url: { selector: "a", attr: "href" }, price: { selector: ".price" } },
    });
    expect(r.count).toBe(60);
    expect(r.rows).toHaveLength(50);
    expect(r.truncated).toBe(true);
    expect(r.rows[1]).toEqual({ name: "Item 1", url: "http://shop.fixture.test/p/p1", price: "$1.00" });
    expect(call("read", { fields: { title: { selector: "h1" }, link: { role: "link", name: "Item 2" } } }).fields)
      .toEqual({ title: "Results", link: "Item 2" });
  });

  it("never reads password values", () => {
    load(LOGIN);
    (document.getElementById("password") as HTMLInputElement).value = "hunter2";
    expect(call("read", { fields: { pw: { selector: "#password", attr: "value" } } }).fields.pw).toBeNull();
  });
});

describe("setSelect", () => {
  const FILTERS = `<form class="filters" aria-label="Filters"><label>Sort by<select name="sort" data-testid="sort">
    <option value="relevance" selected>Relevance</option><option value="price_asc">Price: low to high</option></select></label>
    <button type="submit">Apply</button></form>`;
  const SORT = { role: "combobox", name: "Sort by", alts: ["[data-testid=sort]", "select[name=sort]"] };

  it("selects by value or label and fires input + change", () => {
    document.body.innerHTML = FILTERS;
    const sel = document.querySelector("select")!;
    const seen: string[] = [];
    sel.addEventListener("input", () => seen.push("input"));
    sel.addEventListener("change", () => seen.push("change"));
    expect(call("setSelect", { target: SORT, value: "price_asc" })).toMatchObject({ value: "price_asc", changed: true });
    expect(seen).toEqual(["input", "change"]);
    expect(call("setSelect", { target: SORT, value: "Price: LOW to high" }).changed).toBe(false);
    expect(sel.value).toBe("price_asc");
  });

  it("refuses inside forms with payment or password fields (guard)", () => {
    document.body.innerHTML = `<form><select name="bank"><option>A</option><option>B</option></select>
      <input autocomplete="cc-number" name="cardnumber"><button>Pay</button></form>`;
    expect(callErr("setSelect", { target: { alts: ["select"] }, value: "B" })).toBe("guarded_form");
    document.body.innerHTML = `<form><select name="who"><option>A</option><option>B</option></select>
      <input type="password" name="pw"></form>`;
    expect(callErr("setSelect", { target: { alts: ["select"] }, value: "B" })).toBe("guarded_form");
    expect(document.querySelector("select")!.value).toBe("A");
  });

  it("errors", () => {
    document.body.innerHTML = FILTERS;
    expect(callErr("setSelect", { target: SORT, value: "nope" })).toBe("no_such_option");
    expect(callErr("setSelect", { target: { alts: ["button"] }, value: "x" })).toBe("not_select");
    expect(callErr("setSelect", { target: { alts: ["#missing"] }, value: "x" })).toBe("not_found");
  });
});

describe("pageState", () => {
  const SITE = {
    page_types: {
      home: { url_pattern: "^/$", landmarks: ["role=searchbox"] },
      cart: { url_pattern: "^/cart$", landmarks: ["text=/your cart/i"] },
    },
    logged_in_marker: ["role=link[name=/account/i]"],
    challenge_markers: ["text=/verify you are human/i"],
    hazards: [
      { kind: "final_button", page_type: "cart", target: { role: "button", name: "Place order", alts: ["form[action='/order'] button"] } },
      { kind: "payment_page", url_pattern: "^/pay" },
    ],
  };

  it("page type needs the URL pattern and every landmark", () => {
    load(shopPage("<h1>Welcome</h1>"));
    const s = call("pageState", { site: SITE });
    expect(s).toMatchObject({ path: "/", page_type: "home", url_page_types: ["home"], logged_in: false });
    expect(s.challenge).toBe(false);
    expect(s.payment_page).toBe(false);
    expect(s.viewport.width).toBeGreaterThan(0);
    document.body.innerHTML = "<p>still rendering</p>";
    const t = call("pageState", { site: SITE });
    expect(t.page_type).toBeNull();
    expect(t.missing_landmarks).toEqual({ home: ["role=searchbox"] });
  });

  it("lists visible final buttons", () => {
    load(shopPage(CART(true), { drift: true }));
    const s = call("pageState", { site: SITE });
    expect(s.final_buttons).toHaveLength(1);
    expect(s.final_buttons[0]).toMatchObject({ name: "Complete purchase", reasons: ["site final_button hazard"] });
  });

  it("detects challenge pages", () => {
    load(fixture("blocked/captcha.html"));
    const s = call("pageState", { site: SITE });
    expect(s.challenge).toBe(true);
    expect(s.challenge_reasons).toEqual(expect.arrayContaining(["text=/verify you are human/i", ".g-recaptcha"]));
  });

  it("detects payment pages and login forms", () => {
    load(fixture("payment/pay.html"));
    const p = call("pageState", { site: SITE });
    expect(p.payment_page).toBe(true);
    expect(p.login_form).toBe(false); // the CVV is type=password but it is a card field
    load(LOGIN);
    expect(call("pageState", {}).login_form).toBe(true);
    expect(call("pageState", {}).logged_in).toBeNull(); // no markers given
  });

  it("http_status is null without a navigation entry", () => {
    expect(call("pageState", {}).http_status).toBeNull();
  });
});

describe("final-action guard: containers vs controls (ISSUES #24)", () => {
  const hitEl = (el: Element | null) => {
    pointAt(el);
    return call("hitTest", { x: 1, y: 1 });
  };

  it("a popup's small print is not a final label", () => {
    document.body.innerHTML = `<div id="pop">Login. Get access to your Orders and Wishlist.
      Enter your phone number to continue. By continuing, you confirm that you are above 18 years of age.</div>`;
    const h = hitEl(document.getElementById("pop"));
    expect(h.actionable).toBe(false);
    expect(h.final).toBe(false);
  });

  it("a short plain element saying Place order is still final", () => {
    document.body.innerHTML = '<div id="b">Place order</div>';
    expect(hitEl(document.getElementById("b")).final).toBe(true);
  });

  it("a long label on a real control is still judged", () => {
    document.body.innerHTML = `<button id="b">Confirm and continue to the next step of your purchase,
      including delivery options and gift wrapping choices</button>`;
    const h = hitEl(document.getElementById("b"));
    expect(h.actionable).toBe(true);
    expect(h.final).toBe(true);
  });

  it("a plain element with a pointer cursor counts as clickable", () => {
    document.body.innerHTML = `<div id="b" style="cursor: pointer">Confirm your details below: name, address,
      phone and delivery instructions for this order</div>`;
    expect(hitEl(document.getElementById("b")).final).toBe(true);
  });
});
