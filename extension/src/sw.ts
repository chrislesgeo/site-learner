// Service worker: the connection to the brain (SPEC §4.2), the run lifecycle
// (§4.3), the relay (§4.4) and the side panel's state.
//
// No interpreter: each brain message is one of a fixed set of types, each
// handled by fixed code here. CDP commands pass the relay; helpers are called
// by name.

import { AgentRun, type PauseReason, type RunStartMsg } from "./agent";
import { BLOCKED_HOSTS, BRAIN_HTTP, BRAIN_WS } from "./config";
import type { JobOffer, PanelRequest, PanelState } from "./messages";
import {
  discardRecording, finishRecording, loadRecording, onRecorderMessage, onTabUrl, recView, recordingTab,
  startRecording, stopRecording,
} from "./recording";
import { type ExpectFocus, type Fingerprint, RelayError, originOf } from "./relay";

const PING_MS = 20_000;
const BACKOFF_MIN_MS = 1_000;
const BACKOFF_MAX_MS = 30_000;
const AUTH_FAILED = 4401;

type Msg = Record<string, unknown> & { type: string };

let ws: WebSocket | null = null;
let pingTimer: ReturnType<typeof setInterval> | null = null;
let backoff = BACKOFF_MIN_MS;
let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
let connection: PanelState["connection"] = "unpaired";
let lastError: string | null = null;
let run: AgentRun | null = null;
let jobs: JobOffer[] = [];
let lastSiteTab: number | null = null; // the last http(s) tab the builder looked at (Record targets it)

// ---- storage -----------------------------------------------------------------------

async function stored(): Promise<{ token?: string; device_id?: string; share_traces?: boolean; role?: string }> {
  return chrome.storage.local.get(["token", "device_id", "share_traces", "role"]);
}

async function deviceId(): Promise<string> {
  const { device_id } = await stored();
  if (device_id) return device_id;
  const id = `dev_${crypto.randomUUID()}`;
  await chrome.storage.local.set({ device_id: id });
  return id;
}

// ---- side panel ------------------------------------------------------------------------

async function panelState(): Promise<PanelState> {
  const perms = await chrome.permissions.getAll();
  return {
    connection,
    brainUrl: BRAIN_HTTP,
    lastError,
    grantedOrigins: (perms.origins ?? []).filter((o) => !o.includes("*.")),
    run: run ? structuredClone(run.view) : null,
    role: (await stored()).role === "builder" ? "builder" : "user",
    recording: recView(),
    jobs: structuredClone(jobs),
  };
}

async function pushState(): Promise<void> {
  const state = await panelState();
  await chrome.storage.session.set({ run: state.run }); // run view survives a service worker restart
  chrome.runtime.sendMessage({ kind: "state", state }).catch(() => undefined); // no panel open: fine
}

function setConnection(c: PanelState["connection"], err: string | null = null): void {
  connection = c;
  lastError = err;
  void pushState();
}

// ---- connection ------------------------------------------------------------------------

function send(msg: Msg): void {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
}

async function grantedOrigins(): Promise<string[]> {
  const perms = await chrome.permissions.getAll();
  return (perms.origins ?? [])
    .map((p) => p.replace(/\/\*$/, ""))
    .filter((o) => /^https?:\/\/[^/*]+$/.test(o));
}

function chromeVersion(): string {
  return /Chrome\/([\d.]+)/.exec(navigator.userAgent)?.[1] ?? "unknown";
}

async function hello(): Promise<Msg> {
  const { share_traces, role } = await stored();
  return {
    type: "hello", device_id: await deviceId(), ext_version: chrome.runtime.getManifest().version,
    chrome_version: chromeVersion(), granted_origins: await grantedOrigins(),
    consent: { share_traces: share_traces === true }, role: role === "builder" ? "builder" : "user",
  };
}

async function connect(): Promise<void> {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  const { token } = await stored();
  if (!token) {
    setConnection("unpaired");
    return;
  }
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
  setConnection(connection === "connected" ? "reconnecting" : "connecting");
  const sock = new WebSocket(BRAIN_WS);
  ws = sock;
  sock.onopen = async () => {
    backoff = BACKOFF_MIN_MS;
    // A browser WebSocket can't set headers: authenticate with the first message.
    sock.send(JSON.stringify({ type: "auth", token }));
    sock.send(JSON.stringify(await hello()));
    if (pingTimer) clearInterval(pingTimer);
    pingTimer = setInterval(() => send({ type: "ping" }), PING_MS); // keeps the service worker alive (Chrome 116+)
    setConnection("connected");
  };
  sock.onmessage = (ev) => {
    let msg: Msg;
    try {
      msg = JSON.parse(String(ev.data));
    } catch {
      return;
    }
    if (msg && typeof msg.type === "string") void handle(msg);
  };
  sock.onclose = async (ev) => {
    if (ws === sock) ws = null;
    if (pingTimer) clearInterval(pingTimer);
    pingTimer = null;
    if (ev.code === AUTH_FAILED) {
      await chrome.storage.local.remove("token");
      setConnection("unpaired", "the brain no longer knows this device: pair again");
      return;
    }
    setConnection("reconnecting", ev.reason || null);
    reconnectTimer = setTimeout(() => void connect(), backoff);
    backoff = Math.min(backoff * 2, BACKOFF_MAX_MS);
  };
}

async function pair(code: string): Promise<void> {
  const res = await fetch(`${BRAIN_HTTP}/pair`, {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ code, device_id: await deviceId() }),
  });
  if (!res.ok) throw new Error(res.status === 403 ? "wrong or expired code" : `pairing failed (${res.status})`);
  const body = (await res.json()) as { token?: string };
  if (!body.token) throw new Error("pairing failed");
  await chrome.storage.local.set({ token: body.token });
  backoff = BACKOFF_MIN_MS;
  await connect();
}

// ---- runs ----------------------------------------------------------------------------------

function onPause(reason: PauseReason): void {
  if (!run) return;
  send({ type: "run_paused", run_id: run.runId, reason });
  void pushState();
}

async function endRun(reason: PauseReason | null): Promise<void> {
  const r = run;
  if (!r || r.view.status === "ended") return;
  await r.detach();
  r.view.status = "ended";
  r.view.approval = null;
  if (reason) {
    r.view.pausedReason = reason;
    send({ type: "run_paused", run_id: r.runId, reason });
  }
  await pushState();
}

function hostBlocked(origin: string): boolean {
  try {
    const host = new URL(origin).hostname;
    return BLOCKED_HOSTS.some((b) => host === b || host.endsWith(`.${b}`));
  } catch {
    return true;
  }
}

async function originGranted(origin: string): Promise<boolean> {
  try {
    const u = new URL(origin);
    return await chrome.permissions.contains({ origins: [`${u.protocol}//${u.hostname}/*`] });
  } catch {
    return false;
  }
}

async function startRun(msg: RunStartMsg): Promise<void> {
  const refuse = (reason: string, message?: string) =>
    send({ type: "run_refused", run_id: msg.run_id, reason, ...(message ? { message } : {}) });
  if (typeof msg.run_id !== "string" || !msg.run_id || originOf(msg.origin) !== msg.origin
    || (msg.mode !== "run" && msg.mode !== "validate")) {
    return refuse("bad_request");
  }
  if (run && run.view.status !== "ended") return refuse("busy", "one run at a time");
  if (msg.site_status === "forbidden" || hostBlocked(msg.origin)) {
    return refuse("forbidden_site", "this site's terms forbid automation");
  }
  if (!(await originGranted(msg.origin))) return refuse("origin_not_granted", `grant ${msg.origin} in the side panel`);
  try {
    run = await AgentRun.start(msg, onPause);
  } catch (e) {
    return refuse("attach_failed", e instanceof Error ? e.message : String(e));
  }
  send({ type: "run_started", run_id: msg.run_id });
  await pushState();
}

function activeRun(runId: unknown): AgentRun | null {
  return run && run.runId === runId && run.view.status !== "ended" ? run : null;
}

const errorCode = (e: unknown): string => (e instanceof RelayError ? e.code : "cdp_error");

async function handle(msg: Msg): Promise<void> {
  switch (msg.type) {
    case "run_start":
      return startRun(msg as unknown as RunStartMsg);
    case "cdp": {
      const r = activeRun(msg.run_id);
      if (!r) return send({ type: "cdp_result", id: msg.id, error: "no_active_run" });
      try {
        const expect = msg.expect_focus && typeof msg.expect_focus === "object" ? msg.expect_focus as ExpectFocus : null;
        const result = await r.cdp(String(msg.method), (msg.params ?? {}) as Record<string, unknown>, expect);
        send({ type: "cdp_result", id: msg.id, result: result ?? {} });
      } catch (e) {
        send({ type: "cdp_result", id: msg.id, error: errorCode(e) });
        if (e instanceof RelayError && e.code === "final_action_blocked") void pushState();
      }
      return;
    }
    case "helper": {
      const r = activeRun(msg.run_id);
      if (!r) return send({ type: "helper_result", id: msg.id, error: "no_active_run" });
      try {
        const v = await r.helper(String(msg.name), (msg.args ?? {}) as Record<string, unknown>);
        if ("ok" in v && v.ok) send({ type: "helper_result", id: msg.id, result: v.result ?? null });
        else send({ type: "helper_result", id: msg.id, error: "ok" in v ? v.error.code : "helper_failed" });
      } catch (e) {
        send({ type: "helper_result", id: msg.id, error: e instanceof RelayError ? e.code : "helper_failed" });
      }
      return;
    }
    case "step": {
      const r = activeRun(msg.run_id);
      if (r) {
        r.view.steps.push(String(msg.text).slice(0, 300));
        await pushState();
      }
      return;
    }
    case "request_approval": {
      const r = activeRun(msg.run_id);
      if (!r) return;
      await r.showApproval({ ...(msg.fingerprint as Omit<Fingerprint, "run_id">), run_id: r.runId },
        String(msg.summary ?? ""));
      await pushState();
      return;
    }
    case "handoff": {
      const r = activeRun(msg.run_id);
      if (!r) return;
      r.view.handoff = { kind: String(msg.kind), text: String(msg.text ?? "") };
      await pushState();
      return;
    }
    case "run_end": {
      const r = activeRun(msg.run_id);
      if (r) await endRun(null);
      return;
    }
    case "job_offer": {
      // validation jobs for a builder (SPEC §6.4): shown in the side panel, run only after Accept
      const offered = Array.isArray(msg.jobs) ? (msg.jobs as JobOffer[]) : [];
      jobs = [...jobs.filter((j) => !offered.some((o) => o.job_id === j.job_id)), ...offered].slice(-20);
      await pushState();
      return;
    }
    default:
      return;
  }
}

// ---- kill switch and tab lifecycle ------------------------------------------------------------

chrome.debugger.onDetach.addListener((source, reason) => {
  if (!run || source.tabId !== run.tabId || run.view.status === "ended") return;
  run.markDetached();
  const why: PauseReason = reason === "canceled_by_user" ? "banner_cancel"
    : reason === "target_closed" ? "tab_closed" : "devtools_opened";
  void endRun(why);
});

chrome.tabs.onRemoved.addListener((tabId) => {
  if (run && tabId === run.tabId && run.view.status !== "ended") {
    run.markDetached();
    void endRun("tab_closed");
  }
});

chrome.debugger.onEvent.addListener((source, method, params) => {
  if (!run || source.tabId !== run.tabId || run.view.status === "ended") return;
  const p = (params ?? {}) as Record<string, unknown>;
  if (run.onEvent(method, p)) send({ type: "cdp_event", run_id: run.runId, method, params: p });
});

// ---- side panel requests ---------------------------------------------------------------------

async function siteTab(): Promise<chrome.tabs.Tab> {
  const [active] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (active?.url && /^https?:/.test(active.url)) return active;
  if (lastSiteTab !== null) return chrome.tabs.get(lastSiteTab);
  throw new Error("open the site's page in this window first");
}

chrome.runtime.onMessage.addListener((raw: { kind?: string }, sender, reply) => {
  // The recorder content script, only from the tab being recorded.
  if (raw?.kind === "rec_event") {
    if (sender.id === chrome.runtime.id && sender.tab?.id !== undefined && sender.tab.id === recordingTab()) {
      void onRecorderMessage(raw as Record<string, unknown>).then(() => pushState());
    }
    return false;
  }
  // Everything else only from our own extension pages (the side panel).
  if (sender.id !== chrome.runtime.id || !sender.url?.startsWith(chrome.runtime.getURL(""))) return false;
  const req = raw as PanelRequest;
  void (async () => {
    try {
      switch (req.kind) {
        case "get_state":
          break;
        case "pair":
          await pair(req.code);
          break;
        case "unpair":
          await chrome.storage.local.remove("token");
          ws?.close(1000, "unpaired");
          setConnection("unpaired");
          break;
        case "stop":
          await endRun("user_stop");
          break;
        case "approve":
        case "deny": {
          if (!run) break;
          const fp = req.kind === "approve" ? run.approve() : run.deny();
          if (fp) {
            const { run_id: _r, ...fingerprint } = fp;
            send({ type: "approval", run_id: run.runId, fingerprint, decision: req.kind });
          }
          await pushState();
          break;
        }
        case "handoff_done":
          if (run?.view.handoff) {
            send({ type: "handoff_done", run_id: run.runId, kind: run.view.handoff.kind });
            run.view.handoff = null;
            await pushState();
          }
          break;
        case "permissions_changed":
          send(await hello());
          break;
        case "set_role":
          await chrome.storage.local.set({ role: req.builder ? "builder" : "user" });
          send(await hello());
          break;
        case "rec_start":
          if ((await stored()).role !== "builder") throw new Error("recording is for builders");
          await startRecording(await siteTab(), req.name, req.goal, req.site);
          break;
        case "rec_stop":
          await stopRecording();
          break;
        case "rec_discard":
          await discardRecording();
          break;
        case "rec_upload": {
          if (connection !== "connected") throw new Error("not connected to the brain");
          send({ type: "recording", recording: await finishRecording(req.params) });
          break;
        }
        case "job_accept":
          if (jobs.some((j) => j.job_id === req.job_id)) {
            send({ type: "job_accept", job_ids: [req.job_id] });
            jobs = jobs.filter((j) => j.job_id !== req.job_id);
          }
          break;
      }
      reply({ ok: true, state: await panelState() });
    } catch (e) {
      reply({ ok: false, error: e instanceof Error ? e.message : String(e), state: await panelState() });
    }
  })();
  return true; // reply asynchronously
});

chrome.tabs.onUpdated.addListener((tabId, info, tab) => {
  if (info.url) void onTabUrl(tabId, info.url).then(() => pushState());
  if (tab.url && /^https?:/.test(tab.url) && tab.active) lastSiteTab = tabId;
});

chrome.tabs.onActivated.addListener(async ({ tabId }) => {
  const tab = await chrome.tabs.get(tabId).catch(() => null);
  if (tab?.url && /^https?:/.test(tab.url)) lastSiteTab = tabId;
});

void loadRecording();
chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => undefined);
chrome.runtime.onStartup.addListener(() => void connect());
chrome.runtime.onInstalled.addListener(() => void connect());
void connect();
