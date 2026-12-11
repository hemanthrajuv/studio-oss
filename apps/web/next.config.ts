// SPDX-License-Identifier: AGPL-3.0-or-later
import type { NextConfig } from "next";

// The browser only ever talks to this origin: /api/* is proxied to the FastAPI service,
// so cookies stay first-party and no CORS is needed (design.md, "Same-origin API").
// STUDIO_API_URL is read when the server starts (rewrites are resolved at build for
// `next build`, so the Docker image sets it at build time and again at run time).
const apiUrl = (process.env.STUDIO_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

const nextConfig: NextConfig = {
  // The Docker image builds with STUDIO_WEB_STANDALONE=1 (node server.js); local runs use `next start`.
  output: process.env.STUDIO_WEB_STANDALONE === "1" ? "standalone" : undefined,
  // Parallel build sessions in one checkout each build into their own folder (e.g. .next-pbweb).
  distDir: process.env.STUDIO_WEB_DIST || ".next",
  poweredByHeader: false,
  // keep SSE responses streaming through the proxy
  compress: false,
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${apiUrl}/api/:path*` }];
  },
};

export default nextConfig;
