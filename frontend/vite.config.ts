import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The API base is resolved at runtime in src/lib/api.ts:
//   dev  -> VITE_API_BASE, default http://127.0.0.1:8000
//   prod -> VITE_API_BASE, default window.location.origin
export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
  },
  build: {
    outDir: "dist",
    sourcemap: false,
  },
});
