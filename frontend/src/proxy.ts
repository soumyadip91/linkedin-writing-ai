import { NextResponse, type NextRequest } from "next/server";

import { buildCsp, newNonce } from "@/lib/csp";

// Sets a per-request Content-Security-Policy with a fresh script nonce. Next.js reads the nonce from the request's
// CSP header and adds it to the scripts it renders, so every page is rendered per request (see app/layout.tsx).
export function proxy(request: NextRequest) {
  const https =
    request.nextUrl.protocol === "https:" || request.headers.get("x-forwarded-proto")?.split(",")[0]?.trim() === "https";
  if (request.nextUrl.pathname === "/") {
    // Redirect here rather than with redirect() in a page, which streams a whole HTML shell (ZAP 10044), and so
    // the redirect carries HSTS. The server still writes the target path as the body (ZAP 10019, scoped out).
    const redirect = NextResponse.redirect(new URL("/dashboard", request.url), 307);
    if (https) redirect.headers.set("Strict-Transport-Security", "max-age=31536000; includeSubDomains");
    return redirect;
  }
  const nonce = newNonce();
  const csp = buildCsp(nonce, { dev: process.env.NODE_ENV === "development", https });

  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-nonce", nonce);
  requestHeaders.set("Content-Security-Policy", csp);
  const response = NextResponse.next({ request: { headers: requestHeaders } });
  response.headers.set("Content-Security-Policy", csp);
  if (https) response.headers.set("Strict-Transport-Security", "max-age=31536000; includeSubDomains");
  return response;
}

export const config = {
  matcher: [
    {
      // Pages only: not the proxied API, static assets or prefetches.
      source: "/((?!api|_next/static|_next/image|favicon.ico).*)",
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
  ],
};
