import type { NextConfig } from "next";

// The browser only ever talks to this Next.js origin. Requests to /api/* are proxied server-side
// to the DevPilot FastAPI backend, so the backend needs no CORS configuration.
const apiUrl = (process.env.DEVPILOT_API_URL || "http://localhost:8000").replace(/\/+$/, "");

const securityHeaders = [
  { key: "X-Frame-Options", value: "DENY" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "no-referrer" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
];

const nextConfig: NextConfig = {
  poweredByHeader: false,
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${apiUrl}/:path*` }];
  },
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

export default nextConfig;
