// Side panel (SPEC §4.7): pairing, site access, the run view, approvals,
// handoffs and STOP. Every Approve here is a real click by the user: it is the
// only way an approval token comes to exist.

import type { PanelReply, PanelRequest, PanelState } from "./messages";

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

async function ask(req: PanelRequest): Promise<PanelReply> {
  const reply = (await chrome.runtime.sendMessage(req)) as PanelReply;
  showError(reply.ok ? null : reply.error ?? "something went wrong");
  render(reply.state);
  return reply;
}

function showError(msg: string | null): void {
  const el = $("error");
  el.hidden = !msg;
  el.textContent = msg ?? "";
}

const HANDOFF_TITLES: Record<string, string> = {
  login: "Please log in", challenge: "Please check the page", payment: "Payment is up to you",
  dialog: "The page is asking something", unexpected: "Please take a look",
};

function render(s: PanelState): void {
  const conn = $("conn");
  conn.textContent = s.connection;
  conn.className = `pill ${s.connection}`;
  $("pairing").hidden = s.connection !== "unpaired";
  $("unpair").hidden = s.connection === "unpaired";
  if (s.lastError && s.connection !== "connected") showError(s.lastError);

  const granted = $("granted");
  granted.replaceChildren(...s.grantedOrigins.map((o) => {
    const li = document.createElement("li");
    const span = document.createElement("span");
    span.textContent = o.replace(/\/\*$/, "");
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = "Revoke";
    btn.addEventListener("click", async () => {
      await chrome.permissions.remove({ origins: [o] });
      await ask({ kind: "permissions_changed" });
    });
    li.append(span, btn);
    return li;
  }));

  const run = s.run;
  $("run").hidden = !run;
  if (!run) return;
  $("run-title").textContent = run.title;
  $("run-origin").textContent = run.origin;
  $("run-mode").textContent = run.mode === "validate" ? "checking only" : "live run";
  $("run-status").textContent = run.status + (run.pausedReason ? ` (${run.pausedReason.replace(/_/g, " ")})` : "");
  ($("stop") as HTMLButtonElement).disabled = run.status === "ended";
  $("steps").replaceChildren(...run.steps.map((t) => Object.assign(document.createElement("li"), { textContent: t })));

  const a = run.approval;
  $("approval").hidden = !a;
  if (a) {
    // Show what the extension itself reads, next to the brain's summary.
    $("approval-summary").textContent = a.summary;
    $("approval-what").textContent = `${a.fingerprint.role} "${a.fingerprint.name}"`;
    $("approval-where").textContent = `${a.pageOrigin.replace(/^https?:\/\//, "")}${a.pagePath}`;
    $("approval-mismatch").hidden = a.matches;
    ($("approve") as HTMLButtonElement).disabled = !a.matches;
  }
  const h = run.handoff;
  $("handoff").hidden = !h;
  if (h) {
    $("handoff-title").textContent = HANDOFF_TITLES[h.kind] ?? "Please take a look";
    $("handoff-text").textContent = h.text;
  }
}

$("pair-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const code = ($("code") as HTMLInputElement).value.trim();
  if (/^\d{6}$/.test(code)) await ask({ kind: "pair", code });
  else showError("the code has 6 digits");
});

$("grant-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  let origin: string;
  try {
    const u = new URL(($("grant-origin") as HTMLInputElement).value.trim());
    if (u.protocol !== "https:") throw new Error("https only");
    origin = `${u.protocol}//${u.hostname}/*`;
  } catch {
    showError("enter a site address like https://www.example.com");
    return;
  }
  // chrome.permissions.request must run in this click handler (a user gesture).
  const ok = await chrome.permissions.request({ origins: [origin] });
  if (!ok) showError("access was not granted");
  await ask({ kind: "permissions_changed" });
});

$("stop").addEventListener("click", () => void ask({ kind: "stop" }));
$("approve").addEventListener("click", () => void ask({ kind: "approve" }));
$("deny").addEventListener("click", () => void ask({ kind: "deny" }));
$("handoff-done").addEventListener("click", () => void ask({ kind: "handoff_done" }));
$("unpair").addEventListener("click", () => void ask({ kind: "unpair" }));

chrome.runtime.onMessage.addListener((m: { kind?: string; state?: PanelState }, sender) => {
  if (sender.id === chrome.runtime.id && m.kind === "state" && m.state) render(m.state);
});

void ask({ kind: "get_state" });
