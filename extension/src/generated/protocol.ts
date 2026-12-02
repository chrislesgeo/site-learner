/* eslint-disable */
// GENERATED from shared/protocol.schema.json by scripts/gen-types.mjs. Do not edit; run `pnpm gen:types`.

/**
 * brain <-> extension WebSocket messages (SPEC §5). Every message has a `type`. Brain requests carry an integer `id`; replies echo it.
 */
export type Message = ExtensionMessage | BrainMessage;
export type ExtensionMessage =
  | Auth
  | Hello
  | Ping
  | CdpResult
  | CdpEvent
  | HelperResult
  | UserTask
  | Approval
  | HandoffDone
  | RunPaused
  | RunStarted
  | RunRefused
  | RecordingUpload
  | JobAccept;
export type Origin = string;
export type CdpResult = {
  type: "cdp_result";
  id: RequestId;
  result?: {};
  error?: ErrorValue;
} & CdpResult1;
export type RequestId = number;
/**
 * Short machine-readable code, e.g. not_allowed, password_field, final_blocked, off_origin, not_agent_tab.
 */
export type ErrorValue = string;
export type CdpResult1 = {
  [k: string]: unknown | undefined;
};
export type RunId = string;
export type HelperResult = {
  type: "helper_result";
  id: RequestId;
  result?: unknown;
  error?: ErrorValue;
} & HelperResult1;
export type HelperResult1 = {
  [k: string]: unknown | undefined;
};
export type HandoffKind = "login" | "challenge" | "payment" | "dialog" | "unexpected";
export type BrainMessage = RunStart | Cdp | Helper | Step | RequestApproval | Handoff | RunEnd | JobOffer;

export interface Auth {
  type: "auth";
  token: string;
}
export interface Hello {
  type: "hello";
  device_id: string;
  ext_version: string;
  chrome_version: string;
  granted_origins: Origin[];
  consent: {
    share_traces: boolean;
  };
  role: "user" | "builder";
}
export interface Ping {
  type: "ping";
}
export interface CdpEvent {
  type: "cdp_event";
  run_id: RunId;
  method: string;
  params: {};
}
export interface UserTask {
  type: "user_task";
  text: string;
  active_origin?: Origin;
}
export interface Approval {
  type: "approval";
  run_id: RunId;
  fingerprint: Fingerprint;
  decision: "approve" | "deny";
}
/**
 * What an approval is bound to. The extension reads these from the page itself.
 */
export interface Fingerprint {
  origin: Origin;
  path: string;
  role: string;
  name: string;
}
export interface HandoffDone {
  type: "handoff_done";
  run_id: RunId;
  kind: HandoffKind;
}
export interface RunPaused {
  type: "run_paused";
  run_id: RunId;
  reason: "user_stop" | "banner_cancel" | "tab_closed" | "devtools_opened" | "off_origin" | "final_blocked";
}
/**
 * Reply to run_start: the agent tab is open and the debugger attached.
 */
export interface RunStarted {
  type: "run_started";
  run_id: RunId;
}
/**
 * Reply to run_start when the extension won't start the run.
 */
export interface RunRefused {
  type: "run_refused";
  run_id: RunId;
  reason: "origin_not_granted" | "forbidden_site" | "busy" | "attach_failed" | "bad_request";
  message?: string;
}
export interface RecordingUpload {
  type: "recording";
  /**
   * A Recording (skill.schema.json#/$defs/Recording); validated by the brain on receipt.
   */
  recording: {};
}
export interface JobAccept {
  type: "job_accept";
  job_ids: string[];
}
export interface RunStart {
  type: "run_start";
  run_id: RunId;
  origin: Origin;
  mode: "run" | "validate";
  site_status: "allowed" | "unclear" | "forbidden";
  title: string;
  /**
   * The site's final_button targets: the extension's final-action guard adds them (it can only get stricter).
   */
  hazards?: {
    role?: string | null;
    name?: string | null;
    alts?: string[];
  }[];
  /**
   * The site's pacing. The extension never goes below its own floor (2 s, 30 pages).
   */
  politeness?: {
    min_interval_s?: number;
    max_pages_per_run?: number;
  };
}
export interface Cdp {
  type: "cdp";
  id: RequestId;
  run_id: RunId;
  method: string;
  params: {};
  /**
   * For Input.insertText / dispatchKeyEvent: the element the brain expects to be focused. The relay refuses (focus_moved) if another element has focus.
   */
  expect_focus?: {
    role: string | null;
    name: string;
    tag: string | null;
  };
}
export interface Helper {
  type: "helper";
  id: RequestId;
  run_id: RunId;
  name: "snapshot" | "resolve" | "hitTest" | "focusInfo" | "read" | "setSelect" | "pageState";
  args: {};
}
export interface Step {
  type: "step";
  run_id: RunId;
  text: string;
}
export interface RequestApproval {
  type: "request_approval";
  run_id: RunId;
  fingerprint: Fingerprint;
  summary: string;
}
export interface Handoff {
  type: "handoff";
  run_id: RunId;
  kind: HandoffKind;
  text: string;
}
export interface RunEnd {
  type: "run_end";
  run_id: RunId;
  status: "ok" | "failed" | "aborted" | "stopped_at_final";
  summary: string;
}
export interface JobOffer {
  type: "job_offer";
  jobs: {
    job_id: string;
    site: string;
    skill: string;
    inputs: number;
    estimated_pages: number;
  }[];
}
