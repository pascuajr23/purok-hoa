import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig(({ isSsrBuild }) => ({
  plugins: [react()],
  base: "/static/dist/",
  build: isSsrBuild ? {} : {
    outDir: "../core/static/dist",
    emptyOutDir: true,
    manifest: "manifest.json",
    target: ["chrome90", "safari14", "firefox90"],
    rollupOptions: { input: ["src/app.jsx", "src/site.jsx"] },
  },
}));
