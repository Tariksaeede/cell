import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In development the API is proxied so the browser sees one origin, as in the demo
// where the control backend serves the built dashboard itself.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { "/api": { target: "https://localhost:8443", secure: false, changeOrigin: false } },
  },
});
