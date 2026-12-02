// Messages between the side panel and the service worker (chrome.runtime, local only).

import type { RunView } from "./agent";
import type { RecView } from "./recording";

export type PanelRequest =
  | { kind: "get_state" }
  | { kind: "pair"; code: string }
  | { kind: "unpair" }
  | { kind: "stop" }
  | { kind: "approve" }
  | { kind: "deny" }
  | { kind: "handoff_done" }
  | { kind: "permissions_changed" }
  | { kind: "set_role"; builder: boolean }
  | { kind: "rec_start"; name: string; goal: string; site: string }
  | { kind: "rec_stop" }
  | { kind: "rec_discard" }
  | { kind: "rec_upload"; params: Record<string, string> }
  | { kind: "job_accept"; job_id: string };

export interface JobOffer {
  job_id: string;
  site: string;
  skill: string;
  inputs: number;
  estimated_pages: number;
}

export interface PanelState {
  connection: "unpaired" | "connecting" | "connected" | "reconnecting";
  brainUrl: string;
  lastError: string | null;
  grantedOrigins: string[];
  run: RunView | null;
  role: "user" | "builder";
  recording: RecView | null;
  jobs: JobOffer[];
}

export type PanelReply = { ok: boolean; error?: string; state: PanelState };
