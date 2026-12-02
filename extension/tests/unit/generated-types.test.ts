// Generated protocol/skill types must match the schemas in shared/.
// If this fails, run `pnpm gen:types` and commit the result.

import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
// @ts-expect-error: plain .mjs script without type declarations
import { OUTPUTS, generate, outputPath } from "../../../scripts/gen-types.mjs";
import type { BrainMessage, ExtensionMessage, Message } from "../../src/generated/protocol";

describe("generated types", () => {
  for (const entry of OUTPUTS as { schema: string; out: string }[]) {
    it(`${entry.out} is up to date with ${entry.schema}`, async () => {
      const onDisk = readFileSync(outputPath(entry), "utf8").replace(/\r\n/g, "\n");
      expect(onDisk).toBe(await generate(entry));
    });
  }

  it("types the protocol messages (checked by tsc in `pnpm -r build`)", () => {
    const fromExtension = [
      { type: "auth", token: "t" },
      { type: "ping" },
      { type: "run_paused", run_id: "r1", reason: "banner_cancel" },
    ] satisfies ExtensionMessage[];
    const fromBrain = [
      { type: "cdp", id: 1, run_id: "r1", method: "Page.navigate", params: { url: "https://a.test/" } },
      { type: "run_end", run_id: "r1", status: "stopped_at_final", summary: "stopped" },
    ] satisfies BrainMessage[];
    const all: Message[] = [...fromExtension, ...fromBrain];
    expect(all).toHaveLength(5);
  });
});
