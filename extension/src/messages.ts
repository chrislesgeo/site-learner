// Messages between the side panel and the service worker (chrome.runtime, local only).

import type { RunView } from "./agent";

export type PanelRequest =
  | { kind: "get_state" }
  | { kind: "pair"; code: string }
  | { kind: "unpair" }
  | { kind: "stop" }
  | { kind: "approve" }
  | { kind: "deny" }
  | { kind: "handoff_done" }
  | { kind: "permissions_changed" };

export interface PanelState {
  connection: "unpaired" | "connecting" | "connected" | "reconnecting";
  brainUrl: string;
  lastError: string | null;
  grantedOrigins: string[];
  run: RunView | null;
}

export type PanelReply = { ok: boolean; error?: string; state: PanelState };
