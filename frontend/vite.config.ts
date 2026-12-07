import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    // Forward /api/* to the Python backend, so the frontend can call fetch("/api/ask").
    proxy: { "/api": "http://127.0.0.1:8000" },
  },
});
