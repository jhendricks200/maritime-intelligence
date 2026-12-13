import { defineConfig } from "vite";
import { svelte } from "@sveltejs/vite-plugin-svelte";

export default defineConfig({
  plugins: [svelte()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: process.env.SHIP_API ?? "http://127.0.0.1:8012",
        changeOrigin: true,
        ws: true,
      },
    },
  },
});
