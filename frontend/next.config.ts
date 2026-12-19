import type { NextConfig } from "next";

// The browser talks only to this origin. /api/* is proxied to the FastAPI service, so auth cookies are
// first-party and host-only, and the API's Origin check sees the web app's own origin.
// A bare host:port (as a platform's private network reports it) means plain HTTP inside that network.
const rawApiOrigin = process.env.API_ORIGIN ?? "http://127.0.0.1:8000";
const apiOrigin = rawApiOrigin.includes("://") ? rawApiOrigin : `http://${rawApiOrigin}`;

const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
  { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
  // Everything the app loads is same-origin, so it can be cross-origin isolated (ZAP 90004).
  { key: "Cross-Origin-Embedder-Policy", value: "require-corp" },
  { key: "Cross-Origin-Resource-Policy", value: "same-origin" },
];

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${apiOrigin}/api/:path*` }];
  },
  // A config redirect answers with headers only; redirect() in a page also streams an HTML shell (ZAP 10044).
  async redirects() {
    return [{ source: "/", destination: "/dashboard", permanent: false }];
  },
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

export default nextConfig;
