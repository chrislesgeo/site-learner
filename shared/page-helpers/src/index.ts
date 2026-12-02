// Page helpers (SPEC §4.5): bundled TypeScript that runs in an isolated world
// of the agent tab. The brain calls them by name with JSON args; they read the
// page and return data. Only setSelect changes the page.
//
// The IIFE bundle exposes `SiteLearnerHelpers` in that isolated world. Callers
// (the extension, the brain's DirectCdpDriver) use a fixed template:
//   SiteLearnerHelpers.invoke(<name>, <JSON args>)
// No other code is ever evaluated there.

import { HelperError, viewport as viewportInfo } from "./core";
import { focusInfo, hitTest, pageState, read, resolve, setSelect, snapshot } from "./helpers";

export type { Target, RecordedTarget } from "./generated/skill";
export { HelperError } from "./core";

export const HELPER_NAMES = [
  "snapshot",
  "resolve",
  "hitTest",
  "focusInfo",
  "read",
  "setSelect",
  "pageState",
] as const;

export type HelperName = (typeof HELPER_NAMES)[number];
export type HelperArgs = Record<string, unknown>;
export type HelperFn = (args: HelperArgs) => unknown;

export const helpers: Readonly<Record<HelperName, HelperFn>> = Object.freeze({
  snapshot,
  resolve,
  hitTest,
  focusInfo,
  read,
  setSelect,
  pageState,
});

export function isHelperName(name: string): name is HelperName {
  return (HELPER_NAMES as readonly string[]).includes(name);
}

/** Call a helper by name. Throws HelperError. */
export function callHelper(name: string, args: HelperArgs = {}): unknown {
  if (!isHelperName(name)) throw new HelperError("unknown_helper", `unknown helper ${name}`);
  if (args === null || typeof args !== "object" || Array.isArray(args)) {
    throw new HelperError("bad_args", "args must be an object");
  }
  return helpers[name](args);
}

export type InvokeResult =
  | { ok: true; result: unknown }
  | { ok: false; error: { code: string; message: string } };

/** callHelper with errors as data, so a caller gets JSON back either way. */
export function invoke(name: string, args: HelperArgs = {}): InvokeResult {
  try {
    return { ok: true, result: callHelper(name, args) };
  } catch (e) {
    if (e instanceof HelperError) return { ok: false, error: { code: e.code, message: e.message } };
    return { ok: false, error: { code: "helper_failed", message: e instanceof Error ? e.message : String(e) } };
  }
}

/** Viewport size for the relay's point-in-viewport check (not a brain-callable helper). */
export function viewport() {
  return viewportInfo();
}
