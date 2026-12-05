import { defineConfig } from "vite";

const upstream = process.env.TRAVEL_V2_API_ORIGIN ?? "http://127.0.0.1:8760";
export default defineConfig(({ command }) => ({
  base: command === "build" ? "/static/react-chat/" : "/chat/react/",
  server: {
    host: "127.0.0.1",
    proxy: Object.fromEntries(["/api/v2", "/map-workspace", "^/chat(?:[?]|$)", "/static/shared"].map(path => [
      path, { target: upstream, changeOrigin: true, configure(proxy) {
        proxy.on("proxyReq", request => { request.setHeader("Origin", new URL(upstream).origin); });
      } }
    ])),
  },
}));

