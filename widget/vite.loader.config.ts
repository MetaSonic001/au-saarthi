import { defineConfig } from "vite";

// ~1 KB loader: renders nothing heavy; fetches the main bundle on first interaction or idle time.
export default defineConfig({
  build: {
    target: "es2018",
    lib: { entry: "src/loader.ts", name: "AUSaarthiLoader", formats: ["iife"], fileName: () => "loader.js" },
    emptyOutDir: false,
  },
});
