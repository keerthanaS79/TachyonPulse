import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// `npm run dev` serves the UI with hot reload on :5173 and forwards /api to the
// Python flamegraph server (start it with: python tachyonPulse.py flamegraph -i stacks.txt --no-browser).
export default defineConfig({
  plugins: [react()],
  base: "./",
  server: { proxy:
     { "/api": "http://127.0.0.1:8765",
      "/ws":{target: "ws://127.0.0.1:8765", ws: true}
     } },
});
