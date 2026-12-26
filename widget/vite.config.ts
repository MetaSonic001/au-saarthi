import preact from "@preact/preset-vite";
import { defineConfig } from "vite";

/** The stylesheet is a string, so the minifier leaves its comments and indentation in. */
const slimStyles = {
  name: "slim-styles",
  enforce: "pre" as const,
  apply: "build" as const,
  transform: (code: string, id: string) => (/[\\/]styles\.ts$/.test(id) ? { code: code.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\n\s+/g, "\n"), map: null } : null),
};

// Main bundle: ES module for npm users, IIFE for <script> embedding. Loaded lazily by loader.js.
export default defineConfig({
  plugins: [slimStyles, preact()],
  build: {
    target: "es2020",
    sourcemap: true,
    lib: { entry: "src/main.tsx", name: "AUSaarthi", formats: ["es", "iife"], fileName: (f) => (f === "es" ? "saarthi.es.js" : "saarthi.js") },
    emptyOutDir: true,
  },
  test: { environment: "happy-dom" },
} as any);
