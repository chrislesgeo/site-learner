import { resolve } from "node:path";
import { defineConfig } from "vite";

const here = import.meta.dirname;

// One self-contained bundle, injected into an isolated world of the agent tab
// by the extension (chrome.scripting.executeScript) and by the brain's
// DirectCdpDriver. No runtime dependencies beyond what is bundled.
export default defineConfig({
  build: {
    outDir: resolve(here, "dist"), // the extension build copies it into extension/dist*/
    emptyOutDir: true,
    minify: false,
    lib: {
      entry: resolve(here, "src/index.ts"),
      name: "SiteLearnerHelpers",
      formats: ["iife"],
      fileName: () => "page-helpers.js",
    },
  },
});
