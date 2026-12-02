// The seven page helpers of SPEC §4.5. They read the page and return JSON.
// Only setSelect changes the page. Password values are never returned.

import {
  HelperError, type Locator, type Target, actionable, allElements, cssPath, deepActiveElement,
  deepElementFromPoint, defaultButton, findAll, formInfo, formOf, guardInfo, inViewport, isEditable,
  isEnabled, isPassword, isPayment, isVisible, labelOf, nameOf, norm, parseLocator, rectOf, roleOf,
  composedContains, targetLocators, testidOf, textOf, viewport,
} from "./core";

type Args = Record<string, unknown>;

const asTarget = (v: unknown, what = "target"): Target => {
  if (!v || typeof v !== "object" || Array.isArray(v)) throw new HelperError("bad_args", `${what} must be an object`);
  return v as Target;
};
const asTargets = (v: unknown): Target[] => (Array.isArray(v) ? v.map((t) => asTarget(t, "hazard")) : []);
const asNumber = (v: unknown, what: string): number => {
  if (typeof v !== "number" || !Number.isFinite(v)) throw new HelperError("bad_args", `${what} must be a number`);
  return v;
};

// ---- snapshot ---------------------------------------------------------------

const INTERACTIVE = "a[href], button, input:not([type=hidden]), select, textarea, summary, [contenteditable=''], "
  + "[contenteditable=true], [role=button], [role=link], [role=checkbox], [role=radio], [role=tab], "
  + "[role=menuitem], [role=option], [role=switch], [role=combobox], [role=searchbox], [role=textbox], [onclick]";

export interface LocatorBundle {
  role: string | null;
  name: string | null;
  testid: string | null;
  label: string | null;
  text: string | null;
  css: string | null;
}

export function bundleOf(el: Element): LocatorBundle {
  const text = textOf(el);
  return {
    role: roleOf(el),
    name: nameOf(el) || null,
    testid: testidOf(el),
    label: labelOf(el),
    text: text && text.length <= 80 ? text : null,
    css: cssPath(el),
  };
}

function valueNote(el: Element): string {
  if (isPassword(el) || isPayment(el)) return ""; // never expose secrets
  if (el instanceof HTMLSelectElement) {
    const o = el.selectedOptions[0];
    return o ? ` = "${norm(o.textContent)}"` : "";
  }
  if (el instanceof HTMLInputElement && (el.type === "checkbox" || el.type === "radio")) {
    return el.checked ? " [checked]" : "";
  }
  if ((el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) && el.value) {
    return ` = "${el.value.slice(0, 60)}"`;
  }
  return "";
}

export function snapshot(args: Args) {
  const max = typeof args.max_items === "number" ? Math.max(1, Math.floor(args.max_items)) : 150;
  const lines: string[] = [];
  const refs: Record<string, LocatorBundle> = {};
  let n = 0;
  let truncated = false;
  for (const el of allElements()) {
    const heading = /^H[1-3]$/.test(el.tagName);
    if (!heading && !el.matches(INTERACTIVE)) continue;
    if (!isVisible(el)) continue;
    if (n >= max) {
      truncated = true;
      break;
    }
    if (heading) {
      lines.push(`# ${textOf(el).slice(0, 120)}`);
      n++;
      continue;
    }
    const ref = `e${++n}`;
    const b = bundleOf(el);
    refs[ref] = b;
    const flags = [isPassword(el) ? "password" : "", !isEnabled(el) ? "disabled" : ""].filter(Boolean);
    lines.push(`[${ref}] ${b.role ?? el.tagName.toLowerCase()} "${(b.name ?? "").slice(0, 80)}"`
      + valueNote(el) + (flags.length ? ` (${flags.join(", ")})` : ""));
  }
  return { url: location.href, title: document.title, text: lines.join("\n"), refs, truncated };
}

// ---- resolve ----------------------------------------------------------------

export interface MatchInfo {
  rect: { x: number; y: number; width: number; height: number };
  visible: boolean;
  enabled: boolean;
  editable: boolean;
  in_viewport: boolean;
  hit_ok: boolean | null; // is the element (or a child) on top at its centre? null when unknown
  role: string | null;
  name: string;
  tag: string;
  testid: string | null;
  is_password: boolean;
  is_payment: boolean;
  href: string | null;
}

function matchInfo(el: Element): MatchInfo {
  const rect = rectOf(el);
  const visible = isVisible(el);
  let hit_ok: boolean | null = null;
  if (visible && typeof document.elementFromPoint === "function" && inViewport(rect)) {
    const hit = deepElementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
    hit_ok = !!hit && composedContains(el, hit);
  }
  return {
    rect, visible, enabled: isEnabled(el), editable: isEditable(el), in_viewport: inViewport(rect), hit_ok,
    role: roleOf(el), name: nameOf(el), tag: el.tagName.toLowerCase(), testid: testidOf(el),
    is_password: isPassword(el), is_payment: isPayment(el),
    href: el instanceof HTMLAnchorElement && el.hasAttribute("href") ? el.href : null,
  };
}

const MAX_MATCHES = 20;

/** Per locator, in preference order: how many elements match, and details of each (capped). */
export function resolve(args: Args) {
  const target = asTarget(args.target);
  const locators = targetLocators(target).map((loc) => {
    const els = findAll(loc);
    const matches = els.slice(0, MAX_MATCHES).map(matchInfo);
    return { locator: loc.source, count: els.length, visible_count: matches.filter((m) => m.visible).length, matches };
  });
  return { locators };
}

/** First locator (in order) with exactly one visible match, or null. Used by setSelect. */
function uniqueVisible(target: Target): { el: Element; locator: string } | null {
  for (const loc of targetLocators(target)) {
    const vis = findAll(loc).filter(isVisible);
    if (vis.length === 1) return { el: vis[0]!, locator: loc.source };
  }
  return null;
}

// ---- hitTest / focusInfo ------------------------------------------------------

export function hitTest(args: Args) {
  const x = asNumber(args.x, "x");
  const y = asNumber(args.y, "y");
  const at = deepElementFromPoint(x, y);
  return guardInfo(at ? actionable(at) : null, asTargets(args.hazards));
}

/** What the focused element is, and what Enter / Space on it would activate. */
export function focusInfo(args: Args) {
  const hazards = asTargets(args.hazards);
  const el = deepActiveElement();
  if (!el) {
    return { found: false, tag: null, type: null, role: null, name: "", is_password: false, is_payment: false,
      autocomplete: null, editable: false, form: null, enter_target: null, space_target: null };
  }
  const form = formOf(el);
  let enter: Element | null = null;
  let space: Element | null = null;
  const tag = el.tagName;
  const clickable = el.matches("a[href], button, summary, [role=button], [role=link], input[type=submit], "
    + "input[type=button], input[type=image], input[type=reset], input[type=checkbox], input[type=radio]");
  if (clickable) {
    enter = el;
    space = el;
  } else if (tag === "INPUT" && form) {
    // implicit submission: Enter in a field submits the form through its default button
    enter = defaultButton(form) ?? form;
  }
  return {
    found: true,
    tag: tag.toLowerCase(),
    type: el instanceof HTMLInputElement ? el.type : null,
    role: roleOf(el),
    name: nameOf(el),
    is_password: isPassword(el),
    is_payment: isPayment(el),
    autocomplete: el.getAttribute("autocomplete"),
    editable: isEditable(el),
    form: formInfo(form),
    enter_target: enter ? guardForSubmitter(enter, hazards) : null,
    space_target: space ? guardInfo(space, hazards) : null,
  };
}

/** guardInfo, treating a bare <form> (no submit button) as a submit of that form. */
function guardForSubmitter(el: Element, hazards: Target[]) {
  if (el instanceof HTMLFormElement) {
    const info = guardInfo(el, hazards);
    const fi = formInfo(el);
    const reasons = [...info.final_reasons];
    if (fi?.has_payment) reasons.push("submits a form with payment fields");
    if (fi?.has_password) reasons.push("submits a form with a password field");
    return { ...info, is_submit: true, form: fi, final: reasons.length > 0, final_reasons: [...new Set(reasons)] };
  }
  return guardInfo(el, hazards);
}

// ---- read -------------------------------------------------------------------

interface FieldSpec {
  selector?: string | null;
  attr?: string | null;
  role?: string | null;
  name?: string | null;
}

const MAX_ROWS = 50;

function readField(scope: Element | null, spec: FieldSpec): string | null {
  let el: Element | undefined;
  if (spec.selector) {
    el = scope ? findAll(parseLocator(`css=${spec.selector}`), scope)[0] : findAll(parseLocator(spec.selector))[0];
  } else if (spec.role) {
    const loc: Locator = targetLocators({ role: spec.role, name: spec.name ?? null })[0]!;
    el = findAll(loc, scope ?? undefined)[0];
  } else {
    el = scope ?? undefined;
  }
  if (!el) return null;
  if (isPassword(el) || isPayment(el)) return null;
  if (spec.attr) {
    if (spec.attr === "href" && el instanceof HTMLAnchorElement) return el.href;
    if (spec.attr === "value" && "value" in el) return String((el as HTMLInputElement).value);
    return el.getAttribute(spec.attr);
  }
  return textOf(el);
}

export function read(args: Args) {
  const fields = args.fields as Record<string, FieldSpec> | undefined;
  if (!fields || typeof fields !== "object" || !Object.keys(fields).length) {
    throw new HelperError("bad_args", "read needs fields");
  }
  const get = (scope: Element | null) =>
    Object.fromEntries(Object.entries(fields).map(([k, spec]) => [k, readField(scope, spec ?? {})]));
  if (typeof args.list === "string") {
    const rows = findAll(parseLocator(args.list));
    return { rows: rows.slice(0, MAX_ROWS).map(get), count: rows.length, truncated: rows.length > MAX_ROWS };
  }
  return { fields: get(null) };
}

// ---- setSelect (the only helper that changes the page) ------------------------

export function setSelect(args: Args) {
  const target = asTarget(args.target);
  const want = args.value;
  if (typeof want !== "string") throw new HelperError("bad_args", "value must be a string");
  const hit = uniqueVisible(target);
  if (!hit) throw new HelperError("not_found", "no locator has exactly one visible match");
  const el = hit.el;
  if (!(el instanceof HTMLSelectElement)) throw new HelperError("not_select", "setSelect works on native <select> only");
  if (el.disabled) throw new HelperError("disabled", "the select is disabled");
  // Guard (ISSUES #5, approved 2026-12-02): a change event can submit a form, and
  // this path never goes through the Input.* final-action guard. Refuse in
  // forms that hold payment or password fields.
  const fi = formInfo(formOf(el));
  if (fi?.has_payment || fi?.has_password || isPayment(el)) {
    throw new HelperError("guarded_form", "refusing to change a select in a form with payment or password fields");
  }
  const options = Array.from(el.options);
  const opt = options.find((o) => o.value === want)
    ?? options.find((o) => norm(o.textContent).toLowerCase() === norm(want).toLowerCase());
  if (!opt) throw new HelperError("no_such_option", `no option ${JSON.stringify(want)}`);
  const changed = !opt.selected;
  if (changed) {
    el.value = opt.value;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }
  return { value: opt.value, label: norm(opt.textContent), changed, locator: hit.locator };
}

// ---- pageState ------------------------------------------------------------------

interface SiteArgs {
  page_types?: Record<string, { url_pattern: string; landmarks: string[] }>;
  logged_in_marker?: string[];
  challenge_markers?: string[];
  hazards?: Array<{ kind: string; url_pattern?: string; target?: Target }>;
}

const GENERIC_CHALLENGE = [
  ".g-recaptcha", ".h-captcha", "[data-sitekey]", "#challenge-form", "#cf-challenge-running",
  "iframe[src*=recaptcha]", "iframe[src*=hcaptcha]", "iframe[src*='challenges.cloudflare.com']",
  "text=/verify (that )?you are (a )?human|are you a robot/i",
  "text=/^access denied$/i", // Akamai and similar block pages
];

const anyVisible = (locator: string) => findAll(parseLocator(locator)).some(isVisible);
const safeRe = (p: string) => {
  try {
    return new RegExp(p);
  } catch {
    throw new HelperError("bad_args", `bad url_pattern ${p}`);
  }
};

function httpStatus(): number | null {
  try {
    const nav = performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming & { responseStatus?: number };
    return typeof nav?.responseStatus === "number" && nav.responseStatus > 0 ? nav.responseStatus : null;
  } catch {
    return null;
  }
}

const FINAL_CANDIDATES = "button, a[href], input[type=submit], input[type=image], input[type=button], [role=button]";

export function pageState(args: Args) {
  const site = (args.site ?? {}) as SiteArgs;
  const path = location.pathname;
  const hazards = site.hazards ?? [];
  const finalTargets = hazards.filter((h) => h.kind === "final_button" && h.target).map((h) => h.target!);

  const url_page_types: string[] = [];
  let page_type: string | null = null;
  const missing_landmarks: Record<string, string[]> = {};
  for (const [name, pt] of Object.entries(site.page_types ?? {})) {
    if (!safeRe(pt.url_pattern).test(path)) continue;
    url_page_types.push(name);
    const missing = (pt.landmarks ?? []).filter((l) => !anyVisible(l));
    if (missing.length) missing_landmarks[name] = missing;
    else if (page_type === null) page_type = name;
  }

  const challenge_reasons = [...GENERIC_CHALLENGE, ...(site.challenge_markers ?? [])].filter((m) => {
    try {
      return findAll(parseLocator(m)).length > 0;
    } catch {
      return false;
    }
  });

  const controls = allElements().filter((e) => e instanceof HTMLInputElement && isVisible(e));
  const payment_fields = controls.some(isPayment);
  const payment_page = payment_fields
    || hazards.some((h) => h.kind === "payment_page" && h.url_pattern && safeRe(h.url_pattern).test(path));
  const login_form = controls.some((e) => isPassword(e) && !isPayment(e));

  const markers = site.logged_in_marker ?? [];
  const logged_in = markers.length ? markers.some(anyVisible) : null;

  const final_buttons = allElements()
    .filter((e) => e.matches(FINAL_CANDIDATES) && isVisible(e))
    .map((e) => ({ el: e, info: guardInfo(e, finalTargets) }))
    .filter((x) => x.info.final)
    .slice(0, 20)
    .map(({ el, info }) => ({ role: info.role, name: info.name, rect: rectOf(el), reasons: info.final_reasons }));

  return {
    url: location.href,
    path,
    title: document.title,
    ready_state: document.readyState,
    http_status: httpStatus(),
    viewport: viewport(),
    page_type,
    url_page_types,
    missing_landmarks,
    logged_in,
    challenge: challenge_reasons.length > 0,
    challenge_reasons,
    payment_page,
    login_form,
    final_buttons,
  };
}
