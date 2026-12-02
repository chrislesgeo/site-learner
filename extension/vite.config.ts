import { copyFileSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { type Plugin, defineConfig } from "vite";

const here = import.meta.dirname;
const HELPERS = resolve(here, "../shared/page-helpers/dist/page-helpers.js");

// Two builds:
//   dist/       `vite build`              the extension as it ships (manifest.json unchanged)
//   dist-test/  `vite build --mode test`  e2e only: also granted http://127.0.0.1 (the fixture
//                                          sites) at install, and talks to the test brain on :8797
const TEST_HOST_PERMISSIONS = ["http://127.0.0.1/*"];

function manifestAndHelpers(outDir: string, test: boolean): Plugin {
  return {
    name: "site-learner-manifest",
    closeBundle() {
      const manifest = JSON.parse(readFileSync(resolve(here, "manifest.json"), "utf8"));
      if (test) {
        manifest.name = `${manifest.name} (test build)`;
        manifest.host_permissions = TEST_HOST_PERMISSIONS;
      }
      writeFileSync(resolve(outDir, "manifest.json"), `${JSON.stringify(manifest, null, 2)}\n`);
      copyFileSync(HELPERS, resolve(outDir, "page-helpers.js"));
    },
  };
}

export default defineConfig(({ mode }) => {
  const test = mode === "test";
  const outDir = resolve(here, test ? "dist-test" : "dist");
  return {
    define: { __BRAIN_URL__: JSON.stringify(test ? "http://127.0.0.1:8797" : "http://127.0.0.1:8787") },
    build: {
      outDir,
      emptyOutDir: true,
      minify: false,
      target: "chrome116",
      modulePreload: false,
      rollupOptions: {
        input: { sw: resolve(here, "src/sw.ts"), sidepanel: resolve(here, "sidepanel.html") },
        output: { entryFileNames: "[name].js", chunkFileNames: "chunks/[name].js", assetFileNames: "assets/[name][extname]" },
      },
    },
    plugins: [manifestAndHelpers(outDir, test)],
  };
});
