import preact from "@preact/preset-vite";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [preact()],
  build: {
    target: "es2020",
    lib: { entry: "admin/admin.tsx", name: "SaarthiAdmin", formats: ["iife"], fileName: () => "admin.js" },
    emptyOutDir: false,
  },
});
