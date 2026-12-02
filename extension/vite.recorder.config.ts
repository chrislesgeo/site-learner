import { resolve } from "node:path";
import { defineConfig } from "vite";

const here = import.meta.dirname;

// The recorder content script: one classic script (content scripts can't be ES
// modules), added to dist/ or dist-test/ next to the main build.
export default defineConfig(({ mode }) => ({
  build: {
    outDir: resolve(here, mode === "test" ? "dist-test" : "dist"),
    emptyOutDir: false,
    minify: false,
    target: "chrome116",
    lib: { entry: resolve(here, "src/recorder.ts"), name: "SiteLearnerRecorder", formats: ["iife"], fileName: () => "recorder.js" },
  },
}));
