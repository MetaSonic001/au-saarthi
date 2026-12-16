import preact from "@preact/preset-vite";
import { resolve } from "node:path";
import { defineConfig } from "vite";

// Browser extension: content script bundle + static files → ../extension/dist.
export default defineConfig({
  plugins: [preact()],
  publicDir: resolve(__dirname, "../extension/static"),
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: {
    target: "chrome116",
    outDir: resolve(__dirname, "../extension/dist"),
    emptyOutDir: true,
    lib: { entry: resolve(__dirname, "../extension/src/content.tsx"), name: "AUSaarthi", formats: ["iife"], fileName: () => "content.js" },
  },
});
