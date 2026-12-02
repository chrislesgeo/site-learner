// The relay's checks (SPEC §4.4, §4.6): which CDP commands go through, and on
// what conditions. Pure logic, no chrome.* calls: the service worker gives it a
// RelayPage to look at the agent tab. The brain's DirectCdpDriver enforces the
// same rules (brain/src/brain/drivers/gate.py); shared/relay-cases.json holds
// the cases both must pass.
//
// Unknown checks fail closed: an allowlist naming a check this file doesn't
// implement is refused at load.

import allowlistJson from "../../shared/relay-allowlist.json";

export interface Allowlist {
  commands: Record<string, { checks: string[] }>;
  events: string[];
  never: { domains: string[]; methods: string[] };
}

export interface Fingerprint {
  run_id: string;
  origin: string;
  path: string;
  role: string;
  name: string;
}

export interface GuardElement {
  found?: boolean;
  role?: string | null;
  tag?: string | null;
  name?: string | null;
  final?: boolean;
  final_reasons?: string[];
}

export interface FocusInfo {
  found?: boolean;
  role?: string | null;
  name?: string | null;
  tag?: string | null;
  is_password?: boolean;
  is_payment?: boolean;
  enter_target?: GuardElement | null;
  space_target?: GuardElement | null;
}

/** What the relay needs to see of the agent tab. */
export interface RelayPage {
  currentUrl(): Promise<string>;
  historyUrl(entryId: number): Promise<string | null>;
  viewport(): Promise<{ width: number; height: number }>;
  hitTest(x: number, y: number): Promise<GuardElement>;
  focusInfo(): Promise<FocusInfo>;
}

// Floors the brain cannot lower (CLAUDE.md hard rule 7).
export const MIN_INTERVAL_FLOOR_S = 2.0;
export const MAX_PAGES_CEILING = 30;

export interface RunGuard {
  runId: string;
  mode: "run" | "validate";
  granted: Set<string>; // exact origins for this run
  minIntervalS: number;
  maxPages: number;
  lastNavigation: number | null; // ms, from now()
  pages: number;
  tokens: Fingerprint[]; // approvals the user clicked in the side panel
  used: Fingerprint[];
}

export class RelayError extends Error {
  constructor(public readonly code: string, message?: string) {
    super(message ?? code);
    this.name = "RelayError";
  }
}

export const originOf = (url: string): string => {
  try {
    const u = new URL(url);
    return `${u.protocol}//${u.host}`;
  } catch {
    return "";
  }
};

export function fingerprintFor(runId: string, url: string, el: GuardElement): Fingerprint {
  let path = "/";
  try {
    path = new URL(url).pathname || "/";
  } catch {
    path = "/";
  }
  return { run_id: runId, origin: originOf(url), path, role: el.role || el.tag || "", name: el.name || "" };
}

const sameFp = (a: Fingerprint, b: Fingerprint) =>
  a.run_id === b.run_id && a.origin === b.origin && a.path === b.path && a.role === b.role && a.name === b.name;

/** Use up a matching token. True if there was one. */
export function consumeToken(run: RunGuard, fp: Fingerprint): boolean {
  const i = run.tokens.findIndex((t) => sameFp(t, fp));
  if (i < 0) return false;
  run.used.push(...run.tokens.splice(i, 1));
  return true;
}

type Params = Record<string, unknown>;

/** The element the brain expects to have focus when it types (protocol `expect_focus`). */
export interface ExpectFocus {
  role: string | null;
  name: string;
  tag: string | null;
}

const KEY_DOWN_TYPES = ["keyDown", "rawKeyDown", "char"];
type Check = (relay: Relay, method: string, params: Params, page: RelayPage) => Promise<void>;

const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

async function finalGuard(relay: Relay, el: GuardElement | null | undefined, page: RelayPage, what: string) {
  if (!el || !el.final) return;
  const fp = fingerprintFor(relay.run.runId, await page.currentUrl(), el);
  if (relay.run.mode === "validate") {
    throw new RelayError("final_action_blocked", `${what} on a final element in validate mode: ${el.name ?? ""}`);
  }
  if (!consumeToken(relay.run, fp)) {
    throw new RelayError("final_action_blocked", `${what} on "${el.name ?? ""}" needs the user's approval`);
  }
}

export const CHECKS: Record<string, Check> = {
  // Approved 2026-12-02 (ISSUES #23): a popup can take focus between the brain's
  // check and the key; checking here, as the key goes out, narrows that to ms.
  async focus_matches_expectation(relay, method, params, page) {
    const want = relay.expectFocus;
    if (!want) return;
    if (method === "Input.dispatchKeyEvent" && !KEY_DOWN_TYPES.includes(params.type as string)) return;
    const fi = await page.focusInfo();
    const same = fi.found !== false && (fi.role ?? null) === (want.role ?? null) && (fi.name ?? "") === (want.name ?? "")
      && (fi.tag ?? null) === (want.tag ?? null);
    if (!same) {
      throw new RelayError("focus_moved", `focus is on ${fi.role ?? fi.tag ?? "nothing"} "${fi.name ?? ""}"`);
    }
  },

  async origin_granted(relay, method, params, page) {
    let url: string | null;
    if (method === "Page.navigate") {
      if (typeof params.url !== "string") throw new RelayError("not_allowed", "Page.navigate needs a url");
      url = params.url;
    } else if (method === "Page.navigateToHistoryEntry") {
      url = await page.historyUrl(isNum(params.entryId) ? params.entryId : -1);
      if (url === null) throw new RelayError("not_allowed", "unknown history entry");
    } else {
      url = await page.currentUrl();
    }
    if (!relay.run.granted.has(originOf(url))) {
      throw new RelayError("origin_not_granted", `origin ${originOf(url)} is not granted for this run`);
    }
  },

  async pacing(relay) {
    const run = relay.run;
    if (run.pages >= run.maxPages) throw new RelayError("pacing", `page budget of ${run.maxPages} pages used up`);
    if (run.lastNavigation !== null) {
      const wait = run.lastNavigation + run.minIntervalS * 1000 - relay.now();
      if (wait > 1e-3) throw new RelayError("pacing", `navigation ${(wait / 1000).toFixed(2)}s too soon`);
    }
    run.lastNavigation = relay.now();
  },

  async point_in_viewport(_relay, _method, params, page) {
    const { x, y } = params;
    if (!isNum(x) || !isNum(y)) throw new RelayError("point_outside_viewport", "mouse event needs numeric x, y");
    const vp = await page.viewport();
    if (!(x >= 0 && x < vp.width && y >= 0 && y < vp.height)) {
      throw new RelayError("point_outside_viewport", `(${x}, ${y}) is outside the viewport`);
    }
  },

  async final_guard_on_mouse_pressed(relay, _method, params, page) {
    if (params.type !== "mousePressed" || (params.button ?? "none") !== "left") return;
    await finalGuard(relay, await page.hitTest(params.x as number, params.y as number), page, "click");
  },

  async final_guard_on_enter_space(relay, _method, params, page) {
    if (!KEY_DOWN_TYPES.includes(params.type as string)) return;
    const { key, code, text } = params;
    const vk = params.windowsVirtualKeyCode;
    const enter = key === "Enter" || code === "Enter" || code === "NumpadEnter" || text === "\r" || text === "\n"
      || vk === 13;
    const space = key === " " || key === "Spacebar" || key === "Space" || code === "Space" || text === " " || vk === 32;
    if (!enter && !space) return;
    const fi = await page.focusInfo();
    await finalGuard(relay, enter ? fi.enter_target : fi.space_target, page, enter ? "Enter" : "Space");
  },

  async not_secret_field(_relay, _method, _params, page) {
    const fi = await page.focusInfo();
    if (fi.is_password) throw new RelayError("password_field", "refusing to type into a password field");
    if (fi.is_payment) throw new RelayError("payment_field", "refusing to type into a payment field");
  },

  async depth_at_most_1(_relay, _method, params) {
    const depth = params.depth ?? 1;
    if (typeof depth !== "number" || !Number.isInteger(depth) || depth < 0 || depth > 1) {
      throw new RelayError("not_allowed", "DOM.getDocument depth must be 0 or 1");
    }
  },
};

export interface BlockedEntry {
  method: string;
  code: string;
  reason: string;
}

export class Relay {
  readonly blocked: BlockedEntry[] = [];
  /** Set for the duration of one check() call. */
  expectFocus: ExpectFocus | null = null;
  private readonly events: Set<string>;

  constructor(
    readonly allowlist: Allowlist,
    readonly run: RunGuard,
    readonly now: () => number = () => Date.now(),
  ) {
    const unknown = Object.values(allowlist.commands).flatMap((c) => c.checks).filter((c) => !(c in CHECKS));
    if (unknown.length) throw new Error(`allowlist uses checks the relay does not implement: ${unknown.join(", ")}`);
    this.events = new Set(allowlist.events);
  }

  /** Throws RelayError unless the command may be forwarded. */
  async check(method: string, params: Params, page: RelayPage, expectFocus: ExpectFocus | null = null): Promise<void> {
    this.expectFocus = expectFocus;
    const domain = method.split(".", 1)[0] ?? "";
    const cmd = Object.prototype.hasOwnProperty.call(this.allowlist.commands, method)
      ? this.allowlist.commands[method]
      : undefined;
    try {
      if (this.allowlist.never.domains.includes(domain) || this.allowlist.never.methods.includes(method) || !cmd) {
        throw new RelayError("not_allowed", `${method} is not on the relay allowlist`);
      }
      for (const name of cmd.checks) await CHECKS[name]!(this, method, params, page);
    } catch (e) {
      if (e instanceof RelayError) this.blocked.push({ method, code: e.code, reason: e.message });
      throw e;
    }
  }

  forwardsEvent(method: string): boolean {
    return this.events.has(method);
  }

  /** A main-frame navigation committed (counts for pacing and the page budget). */
  noteNavigation(): void {
    this.run.lastNavigation = this.now();
    this.run.pages += 1;
  }
}

export const ALLOWLIST: Allowlist = allowlistJson as Allowlist;

export function newRunGuard(opts: {
  runId: string;
  mode: "run" | "validate";
  origin: string;
  politeness?: { min_interval_s?: number; max_pages_per_run?: number } | undefined;
}): RunGuard {
  return {
    runId: opts.runId,
    mode: opts.mode,
    granted: new Set([opts.origin]),
    minIntervalS: Math.max(MIN_INTERVAL_FLOOR_S, opts.politeness?.min_interval_s ?? MIN_INTERVAL_FLOOR_S),
    maxPages: Math.min(MAX_PAGES_CEILING, opts.politeness?.max_pages_per_run ?? MAX_PAGES_CEILING),
    lastNavigation: null,
    pages: 0,
    tokens: [],
    used: [],
  };
}
