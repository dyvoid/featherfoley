import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  build: {
    // Vite warns above 500 kB. The app is served locally or over a LAN, so warn only on a real jump.
    chunkSizeWarningLimit: 700,
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8765",
        changeOrigin: true,
        // The backend accepts writes only from its own page (ADR 0037). The dev server's own
        // page (Origin equal to the loopback address it was opened at) is presented as that,
        // whatever port the dev server ended up on. Any other Origin, such as a website
        // posting to the dev server, goes through unchanged and the backend refuses it.
        configure: (proxy) => {
          proxy.on("proxyReq", (proxyReq, req) => {
            const origin = req.headers.origin;
            const host = req.headers.host ?? "";
            const name = host.replace(/:\d+$/, "").replace(/^\[|\]$/g, "");
            const loopback = ["localhost", "127.0.0.1", "::1"].includes(name);
            if (origin && loopback && origin === `http://${host}`) {
              proxyReq.setHeader("origin", "http://127.0.0.1:8765");
            }
          });
        },
      },
    },
  },
});
