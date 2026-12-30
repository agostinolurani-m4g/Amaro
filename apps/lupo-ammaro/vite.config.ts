import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// @ts-expect-error process is a nodejs global
const host = process.env.TAURI_DEV_HOST;
// @ts-expect-error process is a nodejs global
const appBase = process.env.VITE_APP_BASE || "/";

// @ts-expect-error process is a nodejs global
const withoutWorld = process.env.VITE_WORLD === "0";

/** Build web: le pagine dei Percorsi diventano vuote, altrimenti Vite copierebbe comunque i file della mappa. */
const emptyWorld = {
  name: "senza-amaralta",
  enforce: "pre" as const,
  resolveId: (id: string) => (/pages\/World(Ride)?Page$/.test(id) ? "\0senza-amaralta" : null),
  load: (id: string) =>
    id === "\0senza-amaralta" ? "export const WorldPage = null; export const WorldRidePage = null;" : null,
};

// https://vite.dev/config/
export default defineConfig(async () => ({
  base: appBase,
  plugins: [react(), ...(withoutWorld ? [emptyWorld] : [])],

  // Vite options tailored for Tauri development and only applied in `tauri dev` or `tauri build`
  //
  // 1. prevent Vite from obscuring rust errors
  clearScreen: false,
  // 2. tauri expects a fixed port, fail if that port is not available
  server: {
    port: 1420,
    strictPort: true,
    // true = anche il telefono sulla stessa Wi-Fi raggiunge il dev server
    host: host || true,
    allowedHosts: true,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
      },
    },
    hmr: host
      ? {
          protocol: "ws",
          host,
          port: 1421,
        }
      : undefined,
    watch: {
      // 3. tell Vite to ignore watching `src-tauri`
      ignored: ["**/src-tauri/**"],
    },
  },
}));
