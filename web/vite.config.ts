import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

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
