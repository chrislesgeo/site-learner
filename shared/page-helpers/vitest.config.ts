import { defineConfig } from "vitest/config";

// jsdom has no layout: tests/setup.ts gives every element a fixed on-screen
// rect. Rects, visibility under :hover and hit-testing are covered against
// real Chromium by the brain's driver tests (brain/tests/browser/).
export default defineConfig({
  test: {
    include: ["tests/**/*.test.ts"],
    environment: "jsdom",
    environmentOptions: { jsdom: { url: "http://shop.fixture.test/" } },
    setupFiles: ["tests/setup.ts"],
  },
});
