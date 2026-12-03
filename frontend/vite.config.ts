import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
        ws: true,
        // DeepSeek 产业链/点评生成可能耗时 ~20s，放宽代理超时
        timeout: 180000,
        proxyTimeout: 180000,
      },
    },
  },
});
