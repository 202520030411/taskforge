import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The api serves the built files at /ui. With `npm run dev`, calls to /api go to the api on port 58800.
export default defineConfig({
  base: "/ui/",
  plugins: [react()],
  server: {
    proxy: { "/api": "http://127.0.0.1:58800" },
  },
});
