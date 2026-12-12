import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Saat dev, /api diteruskan ke FastAPI lokal (uvicorn api.main:app --port 8000).
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://localhost:8000" } },
});
