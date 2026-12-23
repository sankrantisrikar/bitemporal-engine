import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Relative asset paths, so the replay build also works from a sub-path such as GitHub Pages.
export default defineConfig({
  base: "./",
  // The recording is only part of the replay build.
  publicDir: process.env.VITE_REPLAY === "1" ? "public-replay" : false,
  build: { chunkSizeWarningLimit: 700 },
  plugins: [react()],
  server: { proxy: { "/api": "http://127.0.0.1:8000" } },
});
