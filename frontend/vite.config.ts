import { defineConfig } from "vite";

export default defineConfig({
  build: {
    lib: {
      entry: "src/floormap-card.ts",
      formats: ["es"],
      fileName: () => "floormap-card.js",
    },
    outDir: "../custom_components/floormap/frontend",
    emptyOutDir: false,
    target: "es2022",
  },
});
