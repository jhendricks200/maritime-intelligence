import { defineConfig } from "vitest/config";
import { svelte } from "@sveltejs/vite-plugin-svelte";

// The svelte plugin compiles .svelte components and runes modules
// (*.svelte.ts / *.svelte.js) so tests can import them directly.
export default defineConfig({
  plugins: [svelte()],
  resolve: {
    // Resolve Svelte's browser build (not the SSR build) under jsdom.
    conditions: process.env.VITEST ? ["browser"] : [],
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.ts"],
  },
});
