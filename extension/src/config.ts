// Build-time settings (vite.config.ts `define`).

declare const __BRAIN_URL__: string;

/** The brain's HTTP base; the WebSocket hub is at /ws on the same host. */
export const BRAIN_HTTP: string = __BRAIN_URL__;
export const BRAIN_WS: string = `${BRAIN_HTTP.replace(/^http/, "ws")}/ws`;

/**
 * Sites the extension refuses whatever the brain says (SPEC §4.3: "the extension
 * keeps its own blocklist too"). Hard rule 8: terms forbid automated access.
 */
export const BLOCKED_HOSTS: readonly string[] = [
  "myntra.com", // terms forbid any robot, spider or automatic device (docs/ISSUES.md #2)
];
