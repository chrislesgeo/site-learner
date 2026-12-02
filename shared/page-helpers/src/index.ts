// Page helpers (SPEC §4.5): bundled TypeScript that runs in an isolated world
// of the agent tab. The brain calls them by name with JSON args; they read the
// page and return data. Only setSelect changes the page.
//
// Phase 0: the registry and names only. The helpers land in phase 1.

export type { Target, RecordedTarget } from "./generated/skill";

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

export class HelperError extends Error {
  constructor(public readonly code: string, message?: string) {
    super(message ?? code);
    this.name = "HelperError";
  }
}

const notYet = (name: HelperName): HelperFn => () => {
  throw new HelperError("not_implemented", `${name}: not implemented yet (phase 1)`);
};

export const helpers: Readonly<Record<HelperName, HelperFn>> = Object.freeze(
  Object.fromEntries(HELPER_NAMES.map((n) => [n, notYet(n)])) as Record<HelperName, HelperFn>,
);

export function isHelperName(name: string): name is HelperName {
  return (HELPER_NAMES as readonly string[]).includes(name);
}

/** Entry point used by the extension and DirectCdpDriver: call a helper by name. */
export function callHelper(name: string, args: HelperArgs = {}): unknown {
  if (!isHelperName(name)) throw new HelperError("unknown_helper", `unknown helper ${name}`);
  return helpers[name](args);
}
