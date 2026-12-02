// One agent run (SPEC §4.3): the agent tab, its debugger session, the helper
// calls into it, and the relay that guards every command.
//
// Only this tab is controlled. The debugger is attached at the start and
// detached at the end; Chrome's "started debugging this browser" banner stays
// visible (no --silent-debugger-extension-api, hard rule 4).

import { ALLOWLIST, type ExpectFocus, type Fingerprint, type FocusInfo, type GuardElement, Relay, RelayError, type RelayPage,
  newRunGuard, originOf } from "./relay";

// The helpers the brain may call (shared/protocol.schema.json, Helper.name; a unit test checks they match).
export const HELPER_NAMES: readonly string[] = ["snapshot", "resolve", "hitTest", "focusInfo", "read", "setSelect",
  "pageState"];
const DEBUGGER_VERSION = "1.3";
const HELPER_FILE = "page-helpers.js";

export type PauseReason = "user_stop" | "banner_cancel" | "tab_closed" | "devtools_opened" | "off_origin"
  | "final_blocked";

export interface HazardTarget {
  role?: string | null;
  name?: string | null;
  alts?: string[];
}

export interface RunStartMsg {
  run_id: string;
  origin: string;
  mode: "run" | "validate";
  site_status: "allowed" | "unclear" | "forbidden";
  title: string;
  hazards?: HazardTarget[];
  politeness?: { min_interval_s?: number; max_pages_per_run?: number };
}

export interface RunView {
  runId: string;
  title: string;
  origin: string;
  mode: "run" | "validate";
  status: "running" | "paused" | "ended";
  pausedReason: string | null;
  steps: string[];
  approval: { fingerprint: Fingerprint; summary: string; pageOrigin: string; pagePath: string; matches: boolean } | null;
  handoff: { kind: string; text: string } | null;
}

type Invoke = { ok: true; result: unknown } | { ok: false; error: { code: string; message: string } } | { missing: true };

async function groupAsAgent(tabId: number): Promise<void> {
  try {
    const groups = await chrome.tabGroups.query({ title: "Agent" });
    const groupId = await chrome.tabs.group(groups[0] ? { tabIds: [tabId], groupId: groups[0].id } : { tabIds: [tabId] });
    await chrome.tabGroups.update(groupId, { title: "Agent", color: "purple" });
  } catch {
    // tab groups are a convenience; the run works without them
  }
}

export class AgentRun implements RelayPage {
  readonly relay: Relay;
  readonly view: RunView;
  private url = "about:blank";
  private dialogOpen = false;
  private dialogWaiters: Array<() => void> = [];
  private detached = false;

  private constructor(readonly tabId: number, readonly msg: RunStartMsg,
    private readonly onPause: (reason: PauseReason) => void) {
    this.relay = new Relay(ALLOWLIST, newRunGuard({ runId: msg.run_id, mode: msg.mode, origin: msg.origin,
      politeness: msg.politeness }));
    this.view = { runId: msg.run_id, title: msg.title, origin: msg.origin, mode: msg.mode, status: "running",
      pausedReason: null, steps: [], approval: null, handoff: null };
  }

  get runId(): string {
    return this.msg.run_id;
  }

  get hazards(): HazardTarget[] {
    return this.msg.hazards ?? [];
  }

  /** Open the agent tab, group it, attach the debugger. */
  static async start(msg: RunStartMsg, onPause: (reason: PauseReason) => void): Promise<AgentRun> {
    const tab = await chrome.tabs.create({ url: "about:blank", active: true });
    if (tab.id === undefined) throw new Error("no tab id");
    await groupAsAgent(tab.id);
    try {
      await chrome.debugger.attach({ tabId: tab.id }, DEBUGGER_VERSION);
    } catch (e) {
      await chrome.tabs.remove(tab.id).catch(() => undefined);
      throw e;
    }
    const run = new AgentRun(tab.id, msg, onPause);
    await run.raw("Page.enable", {}); // internal: the relay needs navigation and dialog events itself
    return run;
  }

  private raw(method: string, params: object): Promise<Record<string, unknown>> {
    return chrome.debugger.sendCommand({ tabId: this.tabId }, method, params) as Promise<Record<string, unknown>>;
  }

  // ---- relayed commands ------------------------------------------------------------

  async cdp(method: string, params: Record<string, unknown>, expectFocus: ExpectFocus | null = null):
    Promise<Record<string, unknown>> {
    if (this.view.status !== "running") throw new RelayError("run_paused", `run is ${this.view.status}`);
    await this.relay.check(method, params, this, expectFocus);
    if (!method.startsWith("Input.")) return this.raw(method, params);
    // Input.* doesn't return while a JS dialog blocks the page: return when one opens.
    const dialog = new Promise<Record<string, unknown>>((resolve) => this.dialogWaiters.push(() => resolve({})));
    const sent = this.raw(method, params);
    sent.catch(() => undefined);
    return Promise.race([sent, dialog]);
  }

  async helper(name: string, args: Record<string, unknown>): Promise<Invoke> {
    if (!HELPER_NAMES.includes(name)) throw new RelayError("unknown_helper", `unknown helper ${name}`);
    if (this.dialogOpen) throw new RelayError("run_paused", "a dialog is open");
    return this.invoke(name, args);
  }

  private async invoke(name: string, args: Record<string, unknown>): Promise<Invoke> {
    for (let attempt = 0; attempt < 4; attempt++) {
      let res: chrome.scripting.InjectionResult<unknown> | undefined;
      try {
        [res] = await chrome.scripting.executeScript({
        target: { tabId: this.tabId },
        world: "ISOLATED",
        // Fixed call into the bundled helpers: only a name and JSON args travel.
        func: (n: string, a: Record<string, unknown>) => {
          const h = (globalThis as { SiteLearnerHelpers?: { invoke(n: string, a: object): unknown } }).SiteLearnerHelpers;
          return h ? h.invoke(n, a) : { missing: true };
        },
        args: [name, args],
        });
      } catch {
        // the document went away mid-call (a navigation): try again on the new one
        await new Promise((r) => setTimeout(r, 100));
        continue;
      }
      const v = res?.result as Invoke | undefined;
      if (v && "missing" in v) {
        try {
          await chrome.scripting.executeScript({ target: { tabId: this.tabId }, world: "ISOLATED", files: [HELPER_FILE] });
        } catch {
          await new Promise((r) => setTimeout(r, 100));
        }
        continue;
      }
      if (v) return v;
      await new Promise((r) => setTimeout(r, 100));
    }
    throw new RelayError("helper_failed", `helper ${name} gave no result`);
  }

  private async helperResult<T>(name: string, args: Record<string, unknown>): Promise<T> {
    const v = await this.invoke(name, args);
    if ("ok" in v && v.ok) return v.result as T;
    throw new RelayError("helper_failed", `${name} failed`);
  }

  // ---- RelayPage (what the guards look at) --------------------------------------------

  async currentUrl(): Promise<string> {
    try {
      const tab = await chrome.tabs.get(this.tabId);
      return tab.url || this.url;
    } catch {
      return this.url;
    }
  }

  async historyUrl(entryId: number): Promise<string | null> {
    const h = (await this.raw("Page.getNavigationHistory", {})) as { entries: Array<{ id: number; url: string }> };
    return h.entries.find((e) => e.id === entryId)?.url ?? null;
  }

  async viewport(): Promise<{ width: number; height: number }> {
    const [res] = await chrome.scripting.executeScript({
      target: { tabId: this.tabId }, world: "ISOLATED",
      func: () => ({ width: window.innerWidth, height: window.innerHeight }),
    });
    return res?.result as { width: number; height: number };
  }

  hitTest(x: number, y: number): Promise<GuardElement> {
    return this.helperResult<GuardElement>("hitTest", { x, y, hazards: this.hazards });
  }

  focusInfo(): Promise<FocusInfo> {
    return this.helperResult<FocusInfo>("focusInfo", { hazards: this.hazards });
  }

  // ---- events ------------------------------------------------------------------------

  /** Handle a CDP event from the agent tab. Returns true if it goes to the brain. */
  onEvent(method: string, params: Record<string, unknown>): boolean {
    if (method === "Page.frameNavigated") {
      const frame = (params.frame ?? {}) as { parentId?: string; url?: string };
      if (!frame.parentId) {
        this.url = frame.url ?? this.url;
        this.relay.noteNavigation();
        const leaving = !this.relay.run.granted.has(originOf(this.url))
          && !this.url.startsWith("about:") && !this.url.startsWith("chrome-error:");
        if (leaving && this.view.status === "running") this.pause("off_origin");
      }
    } else if (method === "Page.navigatedWithinDocument") {
      this.url = (params.url as string | undefined) ?? this.url;
    } else if (method === "Page.javascriptDialogOpening") {
      this.dialogOpen = true;
      for (const w of this.dialogWaiters.splice(0)) w();
    } else if (method === "Page.javascriptDialogClosed") {
      this.dialogOpen = false;
    }
    return this.relay.forwardsEvent(method);
  }

  pause(reason: PauseReason): void {
    this.view.status = "paused";
    this.view.pausedReason = reason;
    this.onPause(reason);
  }

  /** Detach the debugger (STOP, run end, banner cancel...). The tab stays open. */
  async detach(): Promise<void> {
    if (this.detached) return;
    this.detached = true;
    await chrome.debugger.detach({ tabId: this.tabId }).catch(() => undefined);
  }

  markDetached(): void {
    this.detached = true;
  }

  // ---- approvals -------------------------------------------------------------------

  async showApproval(fingerprint: Fingerprint, summary: string): Promise<void> {
    const url = await this.currentUrl();
    let pagePath = "/";
    try {
      pagePath = new URL(url).pathname;
    } catch {
      pagePath = "/";
    }
    const pageOrigin = originOf(url);
    const matches = fingerprint.origin === pageOrigin && fingerprint.path === pagePath && fingerprint.origin === this.msg.origin;
    this.view.approval = { fingerprint: { ...fingerprint, run_id: this.runId }, summary, pageOrigin, pagePath, matches };
  }

  /** The user clicked Approve in the side panel: one token, bound to this fingerprint. */
  approve(): Fingerprint | null {
    const a = this.view.approval;
    this.view.approval = null;
    if (!a || !a.matches) return null;
    this.relay.run.tokens.push(a.fingerprint);
    return a.fingerprint;
  }

  deny(): Fingerprint | null {
    const a = this.view.approval;
    this.view.approval = null;
    return a ? a.fingerprint : null;
  }
}
