// Recording sessions in the service worker (SPEC §4.8): start/stop, events
// from the recorder content script, the builder's review (param or literal),
// upload. Only builders record, only on a granted origin, one tab at a time.

const SCRIPT_ID = "site-learner-recorder";
const MAX_SNAPSHOTS = 30;
const MAX_EVENTS = 500;

export interface RecTarget {
  role: string | null;
  name: string | null;
  testid: string | null;
  label: string | null;
  text: string | null;
  css: string | null;
  rect?: { x: number; y: number; width: number; height: number };
}

export interface RecEvent {
  t: number;
  type: "navigate" | "click" | "input" | "select" | "key";
  url?: string;
  target?: RecTarget;
  value?: string;
  value_kind?: string;
  key?: string;
  options?: Array<{ value: string; label: string }>;
}

export interface RecState {
  tabId: number;
  origin: string;
  site: string;
  name: string;
  goal: string;
  started: number;
  events: RecEvent[];
  snapshots: Array<{ t: number; url: string; refs: string }>;
  final_target: RecTarget | null;
  status: "recording" | "review";
}

/** What the side panel shows for the review step. */
export interface RecView {
  status: RecState["status"];
  name: string;
  site: string;
  events: number;
  final: string | null;
  values: Array<{ index: number; kind: "input" | "select"; label: string; value: string | null; secret: boolean }>;
}

let rec: RecState | null = null;

export async function loadRecording(): Promise<void> {
  const { recording } = await chrome.storage.session.get("recording");
  rec = (recording as RecState | undefined) ?? null;
}

async function save(): Promise<void> {
  await chrome.storage.session.set({ recording: rec });
}

export function recView(): RecView | null {
  if (!rec) return null;
  return {
    status: rec.status, name: rec.name, site: rec.site, events: rec.events.length,
    final: rec.final_target ? `${rec.final_target.role ?? ""} "${rec.final_target.name ?? rec.final_target.text ?? ""}"` : null,
    values: rec.events.flatMap((e, index) => (e.type === "input" || e.type === "select")
      ? [{ index, kind: e.type, label: e.target?.label ?? e.target?.name ?? e.target?.css ?? "field",
        value: e.value ?? null, secret: e.value_kind === "secret" }]
      : []),
  };
}

export const recordingTab = (): number | null => (rec && rec.status === "recording" ? rec.tabId : null);

export async function startRecording(tab: chrome.tabs.Tab, name: string, goal: string, site: string): Promise<void> {
  if (rec) throw new Error("a recording is already open: stop or discard it first");
  if (!/^[a-z][a-z0-9_]*$/.test(name)) throw new Error("the skill name is lowercase letters, digits and _ (like search_products)");
  if (tab.id === undefined || !tab.url || !/^https?:/.test(tab.url)) throw new Error("open the site's page in this window first");
  const u = new URL(tab.url);
  const pattern = `${u.protocol}//${u.hostname}/*`;
  if (!(await chrome.permissions.contains({ origins: [pattern] }))) throw new Error(`grant ${u.origin} first`);
  rec = {
    tabId: tab.id, origin: u.origin, site: site || u.hostname.replace(/^www\./, ""), name, goal,
    started: Date.now(), events: [{ t: 0, type: "navigate", url: tab.url }], snapshots: [],
    final_target: null, status: "recording",
  };
  await save();
  // Registered only while recording; removed on stop (SPEC §4.1).
  await chrome.scripting.unregisterContentScripts({ ids: [SCRIPT_ID] }).catch(() => undefined);
  await chrome.scripting.registerContentScripts([{
    id: SCRIPT_ID, matches: [pattern], js: ["recorder.js"], runAt: "document_idle", persistAcrossSessions: false,
  }]);
  await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["recorder.js"] });
}

export async function stopRecording(): Promise<void> {
  await chrome.scripting.unregisterContentScripts({ ids: [SCRIPT_ID] }).catch(() => undefined);
  if (rec && rec.status === "recording") {
    rec.status = "review";
    await save();
  }
}

export async function discardRecording(): Promise<void> {
  await chrome.scripting.unregisterContentScripts({ ids: [SCRIPT_ID] }).catch(() => undefined);
  rec = null;
  await save();
}

/** From the recorder content script in the recorded tab. Returns true when it auto-stopped. */
export async function onRecorderMessage(msg: Record<string, unknown>): Promise<boolean> {
  if (!rec || rec.status !== "recording") return false;
  const t = Date.now() - rec.started;
  if (msg.event && rec.events.length < MAX_EVENTS) {
    rec.events.push({ t, ...(msg.event as Omit<RecEvent, "t">) });
  } else if (msg.snapshot && rec.snapshots.length < MAX_SNAPSHOTS) {
    const s = msg.snapshot as { url: string; refs: string };
    rec.snapshots.push({ t, url: s.url, refs: s.refs.slice(0, 8000) });
  } else if (msg.final_target) {
    rec.final_target = msg.final_target as RecTarget; // the final click was blocked by the recorder
    await save();
    await stopRecording();
    return true;
  }
  await save();
  return false;
}

/** The recorded tab moved to a new URL (page load or pushState). */
export async function onTabUrl(tabId: number, url: string): Promise<void> {
  if (!rec || rec.status !== "recording" || tabId !== rec.tabId) return;
  const last = [...rec.events].reverse().find((e) => e.type === "navigate");
  if (last?.url === url) return;
  rec.events.push({ t: Date.now() - rec.started, type: "navigate", url });
  await save();
}

function recordingId(): string {
  const rand = Array.from(crypto.getRandomValues(new Uint8Array(6)), (b) => (b % 36).toString(36)).join("");
  return `rec_${Date.now().toString(36)}${rand}`;
}

/**
 * The builder's review: `params` maps an event index to a param name; every other
 * typed value stays a literal. Secret events never had a value.
 */
export async function finishRecording(params: Record<string, string>): Promise<Record<string, unknown>> {
  if (!rec || rec.status !== "review") throw new Error("nothing to upload");
  for (const name of Object.values(params)) {
    if (!/^[a-z][a-z0-9_]*$/.test(name)) throw new Error(`param names are lowercase letters, digits and _: ${name}`);
  }
  const events = rec.events.map((e, i) => {
    if (e.type !== "input" && e.type !== "select") return e;
    if (e.value_kind === "secret") {
      const { value: _v, ...rest } = e;
      return rest;
    }
    const p = params[String(i)];
    return { ...e, value_kind: p ? `param:${p}` : "literal" };
  });
  const recording = {
    recording_id: recordingId(), site: rec.site, name: rec.name, goal: rec.goal, events,
    snapshots: rec.snapshots, final_target: rec.final_target,
  };
  rec = null;
  await save();
  return recording;
}
