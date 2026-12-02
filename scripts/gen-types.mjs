// Generate TypeScript types from the JSON Schemas in shared/.
// Never hand-edit the outputs; run `pnpm gen:types` after changing a schema.
// Tests (extension/tests/unit/generated-types.test.ts) fail if an output is stale.

import { readFile, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { compile } from "json-schema-to-typescript";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");

export const OUTPUTS = [
  { schema: "shared/protocol.schema.json", out: "extension/src/generated/protocol.ts", name: "Message" },
  { schema: "shared/skill.schema.json", out: "shared/page-helpers/src/generated/skill.ts", name: "SkillFormats" },
];

const BANNER = (src) =>
  `/* eslint-disable */\n// GENERATED from ${src} by scripts/gen-types.mjs. Do not edit; run \`pnpm gen:types\`.\n\n`;

export async function generate(entry) {
  const schema = JSON.parse(await readFile(join(ROOT, entry.schema), "utf8"));
  const ts = await compile(schema, entry.name, {
    bannerComment: "",
    unreachableDefinitions: true,
    additionalProperties: false,
    strictIndexSignatures: true,
    format: true,
    cwd: join(ROOT, "shared"),
  });
  return BANNER(entry.schema) + ts.replace(/\r\n/g, "\n");
}

export function outputPath(entry) {
  return join(ROOT, entry.out);
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  for (const entry of OUTPUTS) {
    await writeFile(outputPath(entry), await generate(entry), "utf8");
    console.log(`wrote ${entry.out}`);
  }
}
