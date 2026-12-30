import type { NextConfig } from "next";

const API = "http://127.0.0.1:8601";
const paths = ["login", "callback", "commit", "me", "ask", "resume", "logout"];

const config: NextConfig = {
  poweredByHeader: false,
  turbopack: { rules: { "*.css": { loaders: ["@tailwindcss/turbopack"] } } },
  // エージェントの応答は 30 秒を超えることがある
  experimental: { proxyTimeout: 130_000 },
  rewrites: async () => paths.map((p) => ({ source: `/${p}`, destination: `${API}/${p}` })),
};

export default config;
