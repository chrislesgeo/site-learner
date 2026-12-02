// DOM basics shared by the helpers: text matching, deep traversal through open
// shadow roots, visibility, role/name, sensitive-field detection, locators and
// the final-action classification (SPEC §4.6).
//
// Locator strings (used in skill `alts`, site landmarks and markers):
//   role=button[name="Place order"]   role + accessible name (exact, case-insensitive)
//   role=button[name=/add to cart/i]  role + name regex
//   role=searchbox                    role only
//   testid=add-to-cart                data-testid
//   label=Search                      label / aria-label / placeholder of a form control
//   text=/subtotal/i                  deepest elements whose text contains / matches
//   css=form.filters button           CSS (also the default for anything else)
// A target's plain `name` matches exactly (whitespace-normalised, case-insensitive);
// a name written as /re/flags is a regex.

import { computeAccessibleName, getRole } from "dom-accessibility-api";

export class HelperError extends Error {
  constructor(public readonly code: string, message?: string) {
    super(message ?? code);
    this.name = "HelperError";
  }
}

// ---- text -----------------------------------------------------------------

export const norm = (s: string | null | undefined): string => (s ?? "").replace(/\s+/g, " ").trim();

export type TextPattern = { kind: "exact"; value: string } | { kind: "regex"; re: RegExp };

export function parsePattern(raw: string): TextPattern {
  const s = raw.trim();
  const m = /^\/(.+)\/([imsu]*)$/s.exec(s);
  if (m) {
    try {
      return { kind: "regex", re: new RegExp(m[1]!, m[2]) };
    } catch {
      throw new HelperError("bad_locator", `bad regex ${s}`);
    }
  }
  const unquoted = /^(["'])(.*)\1$/s.exec(s);
  return { kind: "exact", value: norm(unquoted ? unquoted[2] : s).toLowerCase() };
}

/** Whole-string match (names). */
export function nameMatches(p: TextPattern, text: string): boolean {
  return p.kind === "regex" ? p.re.test(norm(text)) : norm(text).toLowerCase() === p.value;
}

/** Substring match (page text). */
export function textContains(p: TextPattern, text: string): boolean {
  return p.kind === "regex" ? p.re.test(norm(text)) : norm(text).toLowerCase().includes(p.value);
}

// ---- traversal ------------------------------------------------------------

const SKIP_TAGS = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "HEAD", "META", "LINK", "TITLE"]);

/** Every element in tree order, descending into open shadow roots. */
export function allElements(root: ParentNode = document): Element[] {
  const out: Element[] = [];
  const visit = (node: ParentNode) => {
    for (const el of Array.from(node.children)) {
      if (SKIP_TAGS.has(el.tagName)) continue;
      out.push(el);
      if (el.shadowRoot) visit(el.shadowRoot);
      visit(el);
    }
  };
  visit(root);
  return out;
}

/** document plus every open shadow root under it. */
export function allRoots(): ParentNode[] {
  const roots: ParentNode[] = [document];
  for (const el of allElements()) if (el.shadowRoot) roots.push(el.shadowRoot);
  return roots;
}

export function deepQueryAll(selector: string, roots: ParentNode[] = allRoots()): Element[] {
  const out: Element[] = [];
  for (const r of roots) {
    try {
      out.push(...Array.from(r.querySelectorAll(selector)));
    } catch {
      throw new HelperError("bad_locator", `bad CSS selector ${selector}`);
    }
  }
  return out;
}

/** Parent across shadow boundaries. */
export function composedParent(el: Element): Element | null {
  if (el.parentElement) return el.parentElement;
  const root = el.getRootNode();
  return root instanceof ShadowRoot ? root.host : null;
}

export function composedContains(outer: Element, inner: Element): boolean {
  for (let n: Element | null = inner; n; n = composedParent(n)) if (n === outer) return true;
  return false;
}

/** The innermost element at a viewport point, through open shadow roots. */
export function deepElementFromPoint(x: number, y: number): Element | null {
  if (typeof document.elementFromPoint !== "function") return null;
  let el = document.elementFromPoint(x, y);
  while (el?.shadowRoot) {
    const inner = el.shadowRoot.elementFromPoint(x, y);
    if (!inner || inner === el) break;
    el = inner;
  }
  return el;
}

/** The focused element, through open shadow roots. */
export function deepActiveElement(): Element | null {
  let el: Element | null = document.activeElement;
  while (el?.shadowRoot?.activeElement) el = el.shadowRoot.activeElement;
  return el && el !== document.body ? el : null;
}

// ---- layout ---------------------------------------------------------------

export interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export function rectOf(el: Element): Rect {
  const r = el.getBoundingClientRect();
  return { x: r.x, y: r.y, width: r.width, height: r.height };
}

export function isVisible(el: Element): boolean {
  const ce = el as Element & { checkVisibility?: (o: object) => boolean };
  if (typeof ce.checkVisibility === "function") {
    if (!ce.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) return false;
  } else {
    for (let n: Element | null = el; n; n = composedParent(n)) {
      const cs = getComputedStyle(n);
      if (cs.display === "none" || cs.visibility === "hidden" || (n as HTMLElement).hidden) return false;
    }
  }
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0;
}

export function viewport() {
  return {
    width: window.innerWidth,
    height: window.innerHeight,
    scroll_x: window.scrollX,
    scroll_y: window.scrollY,
    doc_height: document.documentElement?.scrollHeight ?? 0,
  };
}

export function inViewport(r: Rect): boolean {
  const cx = r.x + r.width / 2;
  const cy = r.y + r.height / 2;
  return cx >= 0 && cy >= 0 && cx < window.innerWidth && cy < window.innerHeight;
}

// ---- role, name, labels ---------------------------------------------------

export function roleOf(el: Element): string | null {
  try {
    return getRole(el);
  } catch {
    return null;
  }
}

export function nameOf(el: Element): string {
  try {
    return norm(computeAccessibleName(el)).slice(0, 200);
  } catch {
    return "";
  }
}

export function textOf(el: Element): string {
  const he = el as HTMLElement;
  const t = typeof he.innerText === "string" && he.innerText !== "" ? he.innerText : el.textContent;
  return norm(t);
}

const isControl = (el: Element) => el instanceof HTMLInputElement || el instanceof HTMLSelectElement
  || el instanceof HTMLTextAreaElement;

/** Label text of a form control (aria-label, <label>, placeholder), without the control's own text. */
export function labelOf(el: Element): string | null {
  const aria = norm(el.getAttribute("aria-label"));
  if (aria) return aria;
  if (isControl(el)) {
    const labels = (el as HTMLInputElement).labels;
    if (labels && labels.length) {
      const parts = Array.from(labels).map((l) => {
        const clone = l.cloneNode(true) as Element;
        for (const c of Array.from(clone.querySelectorAll("input, select, textarea"))) c.remove();
        return norm(clone.textContent);
      });
      const s = norm(parts.join(" "));
      if (s) return s;
    }
    const ph = norm(el.getAttribute("placeholder"));
    if (ph) return ph;
  }
  return null;
}

// ---- sensitive fields and forms --------------------------------------------

const PAYMENT_RE = /(card|cc-?num|cvc|cvv|csc|iban|ifsc|account.?num|routing|expiry|exp-?date|security.?code|upi)/i;

export function isPassword(el: Element | null): boolean {
  return el instanceof HTMLInputElement && el.type.toLowerCase() === "password";
}

export function isPayment(el: Element | null): boolean {
  if (!el || !isControl(el)) return false;
  const ac = (el.getAttribute("autocomplete") ?? "").toLowerCase();
  if (ac.split(/\s+/).some((t) => t.startsWith("cc-"))) return true;
  return PAYMENT_RE.test(`${el.getAttribute("name") ?? ""} ${el.id}`);
}

export function isEditable(el: Element): boolean {
  if (el instanceof HTMLInputElement) {
    const nonText = ["button", "submit", "reset", "image", "checkbox", "radio", "file", "hidden", "range", "color"];
    return !el.disabled && !el.readOnly && !nonText.includes(el.type.toLowerCase());
  }
  if (el instanceof HTMLTextAreaElement) return !el.disabled && !el.readOnly;
  return (el as HTMLElement).isContentEditable === true;
}

export function isEnabled(el: Element): boolean {
  if ((el as HTMLButtonElement).disabled === true) return false;
  return el.getAttribute("aria-disabled") !== "true";
}

export function formOf(el: Element): HTMLFormElement | null {
  const f = (el as HTMLInputElement).form;
  if (f) return f;
  return el.closest("form");
}

export function isSubmit(el: Element): boolean {
  if (el instanceof HTMLButtonElement) return el.type === "submit" && !!el.form;
  if (el instanceof HTMLInputElement) return (el.type === "submit" || el.type === "image") && !!el.form;
  return false;
}

export function defaultButton(form: HTMLFormElement): Element | null {
  return Array.from(form.elements).find((e) => isSubmit(e)) ?? null;
}

export interface FormInfo {
  has_password: boolean;
  has_payment: boolean;
  submit_name: string | null;
}

export function formInfo(form: HTMLFormElement | null): FormInfo | null {
  if (!form) return null;
  const controls = Array.from(form.elements);
  const submit = defaultButton(form);
  return {
    has_password: controls.some(isPassword),
    has_payment: controls.some(isPayment),
    submit_name: submit ? nameOf(submit) : null,
  };
}

export function testidOf(el: Element): string | null {
  return el.getAttribute("data-testid");
}

// ---- locators -------------------------------------------------------------

export interface Target {
  role?: string | null;
  name?: string | null;
  alts?: string[];
}

export type Locator =
  | { kind: "role"; role: string; name: TextPattern | null; source: string }
  | { kind: "testid"; value: string; source: string }
  | { kind: "label"; pattern: TextPattern; source: string }
  | { kind: "text"; pattern: TextPattern; source: string }
  | { kind: "css"; selector: string; source: string };

export function parseLocator(source: string): Locator {
  const s = source.trim();
  const role = /^role=([a-z]+)(?:\[name=(.+)\])?$/is.exec(s);
  if (role) return { kind: "role", role: role[1]!.toLowerCase(), name: role[2] ? parsePattern(role[2]) : null, source };
  const prefixed = /^(testid|label|text|css)=(.+)$/s.exec(s);
  if (prefixed) {
    const [, kind, rest] = prefixed as unknown as [string, string, string];
    if (kind === "testid") return { kind, value: rest.replace(/^(["'])(.*)\1$/, "$2"), source };
    if (kind === "css") return { kind, selector: rest, source };
    return { kind: kind as "label" | "text", pattern: parsePattern(rest), source };
  }
  if (!s) throw new HelperError("bad_locator", "empty locator");
  return { kind: "css", selector: s, source };
}

/** Locators of a target in preference order: role+name first, then alts. */
export function targetLocators(t: Target): Locator[] {
  if (!t || typeof t !== "object") throw new HelperError("bad_args", "target must be an object");
  const out: Locator[] = [];
  if (t.role) {
    const name = t.name ? parsePattern(t.name) : null;
    const src = t.name ? `role=${t.role}[name=${JSON.stringify(t.name)}]` : `role=${t.role}`;
    out.push({ kind: "role", role: t.role.toLowerCase(), name, source: src });
  }
  for (const a of t.alts ?? []) out.push(parseLocator(a));
  if (!out.length) throw new HelperError("bad_args", "target has no locators");
  return out;
}

export function findAll(loc: Locator, scope?: Element): Element[] {
  const elements = () => (scope ? allElements(scope) : allElements());
  switch (loc.kind) {
    case "css":
      return scope ? deepQueryAll(loc.selector, [scope, ...allShadowRootsUnder(scope)]) : deepQueryAll(loc.selector);
    case "testid":
      return elements().filter((el) => testidOf(el) === loc.value);
    case "role":
      return elements().filter((el) => roleOf(el) === loc.role && (!loc.name || nameMatches(loc.name, nameOf(el))));
    case "label":
      return elements().filter((el) => {
        const l = labelOf(el);
        return l !== null && nameMatches(loc.pattern, l);
      });
    case "text": {
      // textContent glues block elements together ("NandiniPasteurised"), innerText
      // doesn't but needs layout: filter cheaply, then confirm on the rendered text.
      const squash = (s: string) => s.replace(/\s+/g, "").toLowerCase();
      const want = loc.pattern.kind === "exact" ? squash(loc.pattern.value) : null;
      const hits = elements().filter((el) => {
        const raw = el.textContent ?? "";
        if (want !== null) return squash(raw).includes(want) && textContains(loc.pattern, textOf(el));
        return textContains(loc.pattern, raw) || textContains(loc.pattern, textOf(el));
      });
      // keep the deepest: drop elements that contain another hit
      const ancestorsOfHits = new Set<Element>();
      for (const h of hits) {
        for (let p = composedParent(h); p && !ancestorsOfHits.has(p); p = composedParent(p)) ancestorsOfHits.add(p);
      }
      return hits.filter((el) => !ancestorsOfHits.has(el));
    }
  }
}

function allShadowRootsUnder(scope: Element): ParentNode[] {
  return allElements(scope).filter((e) => e.shadowRoot).map((e) => e.shadowRoot!);
}

/** True if `el` is (inside) an element matched by any locator of `target`. */
export function matchesTarget(el: Element, target: Target): boolean {
  for (const loc of targetLocators(target)) {
    for (const m of findAll(loc)) if (composedContains(m, el)) return true;
  }
  return false;
}

// ---- final-action classification (SPEC §4.6) ------------------------------

// Exactly the list in SPEC §4.6. Changing it needs the human's yes.
export const FINAL_RE = /\b(pay|buy|place order|checkout|book|reserve|confirm|send|submit|delete|post|transfer)\b/i;

export interface GuardInfo {
  found: boolean;
  tag: string | null;
  role: string | null;
  name: string;
  text: string;
  testid: string | null;
  type: string | null;
  href: string | null;
  is_password: boolean;
  is_payment: boolean;
  is_submit: boolean;
  editable: boolean;
  form: FormInfo | null;
  hazard: boolean;
  actionable: boolean; // a control, a click handler, or a pointer cursor
  text_length: number; // full length (text is cut at 200)
  final: boolean;
  final_reasons: string[];
}

const ACTIONABLE = "a[href], button, input, select, textarea, summary, label, [role=button], [role=link], "
  + "[role=menuitem], [role=tab], [role=checkbox], [role=radio], [role=switch], [role=option], [onclick]";

/** The element a click on `el` activates: its nearest actionable ancestor (or itself). */
export function actionable(el: Element): Element {
  for (let n: Element | null = el; n; n = composedParent(n)) if (n.matches(ACTIONABLE)) return n;
  return el;
}

// Plain elements (no control, no handler, no pointer cursor) with more text than
// this are containers: their small print ("you confirm that ...") is not a label.
// Approved 2026-12-02 (ISSUES #24).
export const CONTAINER_TEXT_LENGTH = 60;

export function finalReasons(info: Omit<GuardInfo, "final" | "final_reasons">): string[] {
  const reasons: string[] = [];
  const judgeText = info.actionable || info.text_length <= CONTAINER_TEXT_LENGTH;
  for (const [what, s] of [["name", info.name], ["text", info.text]] as const) {
    const m = judgeText ? FINAL_RE.exec(s) : null;
    if (m) reasons.push(`${what} matches "${m[0]}"`);
  }
  if (info.is_submit && info.form?.has_payment) reasons.push("submits a form with payment fields");
  if (info.is_submit && info.form?.has_password) reasons.push("submits a form with a password field");
  if (info.hazard) reasons.push("site final_button hazard");
  return [...new Set(reasons)];
}

export function guardInfo(el: Element | null, hazards: Target[] = []): GuardInfo {
  if (!el) {
    return {
      found: false, tag: null, role: null, name: "", text: "", testid: null, type: null, href: null,
      is_password: false, is_payment: false, is_submit: false, editable: false, form: null,
      hazard: false, actionable: false, text_length: 0, final: false, final_reasons: [],
    };
  }
  const fullText = textOf(el);
  let pointer = false;
  try {
    pointer = getComputedStyle(el).cursor === "pointer";
  } catch {
    pointer = false;
  }
  const base = {
    found: true,
    tag: el.tagName.toLowerCase(),
    role: roleOf(el),
    name: nameOf(el),
    text: fullText.slice(0, 200),
    testid: testidOf(el),
    type: el instanceof HTMLInputElement || el instanceof HTMLButtonElement ? el.type : null,
    href: el instanceof HTMLAnchorElement && el.hasAttribute("href") ? el.href : null,
    is_password: isPassword(el),
    is_payment: isPayment(el),
    is_submit: isSubmit(el),
    editable: isEditable(el),
    form: formInfo(formOf(el)),
    hazard: hazards.some((h) => matchesTarget(el, h)),
    actionable: el.matches(ACTIONABLE) || pointer,
    text_length: fullText.length,
  };
  const final_reasons = finalReasons(base);
  return { ...base, final: final_reasons.length > 0, final_reasons };
}

// ---- css path (for snapshot refs and the recorder) -------------------------

const cssEscape = (s: string) => (typeof globalThis.CSS?.escape === "function" ? CSS.escape(s) : s.replace(/[^\w-]/g, "\\$&"));
const attrValue = (s: string) => `"${s.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"`;

export function cssPath(el: Element): string {
  const root = el.getRootNode() as ParentNode;
  const unique = (sel: string) => {
    try {
      return root.querySelectorAll(sel).length === 1;
    } catch {
      return false;
    }
  };
  if (el.id && !/\d{4,}/.test(el.id) && unique(`#${cssEscape(el.id)}`)) return `#${cssEscape(el.id)}`;
  const tid = testidOf(el);
  if (tid && unique(`[data-testid=${attrValue(tid)}]`)) return `[data-testid=${attrValue(tid)}]`;
  const tag = el.tagName.toLowerCase();
  const nameAttr = el.getAttribute("name");
  if (nameAttr && unique(`${tag}[name=${attrValue(nameAttr)}]`)) return `${tag}[name=${attrValue(nameAttr)}]`;
  const parts: string[] = [];
  for (let n: Element | null = el; n && n.tagName !== "BODY" && parts.length < 5; n = n.parentElement) {
    if (n.id && !/\d{4,}/.test(n.id)) {
      parts.unshift(`#${cssEscape(n.id)}`);
      break;
    }
    let p = n.tagName.toLowerCase();
    const parent = n.parentElement;
    if (parent) {
      const same = Array.from(parent.children).filter((c) => c.tagName === n!.tagName);
      if (same.length > 1) p += `:nth-of-type(${same.indexOf(n) + 1})`;
    }
    parts.unshift(p);
  }
  return parts.join(" > ");
}
