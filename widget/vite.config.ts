import preact from "@preact/preset-vite";
import { defineConfig } from "vite";

// Main bundle: ES module for npm users, IIFE for <script> embedding. Loaded lazily by loader.js.
export default defineConfig({
  plugins: [preact()],
  build: {
    target: "es2020",
    sourcemap: true,
    lib: { entry: "src/main.tsx", name: "AUSaarthi", formats: ["es", "iife"], fileName: (f) => (f === "es" ? "saarthi.es.js" : "saarthi.js") },
    emptyOutDir: true,
  },
  test: { environment: "happy-dom" },
} as any);
