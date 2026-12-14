import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// dev（vite）与 preview（vite preview）都要把 /api 转到 FastAPI 薄壳。
// Vite 8 目前会把 server.proxy 沿用给 preview，但这不属于契约，
// 显式写一份，避免升级后突然 404。
const apiProxy = {
  "/api": {
    target: "http://127.0.0.1:8010",
    changeOrigin: true,
  },
};

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5180,
    proxy: apiProxy,
  },
  preview: {
    port: 5180,
    proxy: apiProxy,
  },
});
