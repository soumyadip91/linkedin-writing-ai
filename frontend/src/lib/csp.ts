/**
 * Content-Security-Policy for the web app (SECURITY.md; Next.js "Content Security Policy" guide).
 *
 * Scripts run only from this origin or with the per-request nonce; 'strict-dynamic' lets those scripts load the
 * app's own chunks. Styles allow inline attributes because a few components set a computed width or color
 * (meters, highlights); style injection cannot run code. Everything else is limited to this origin: the browser
 * talks only to it, and /api is proxied to the API.
 */
export function buildCsp(nonce: string, options: { dev: boolean; https: boolean }): string {
  const directives = [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${options.dev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' blob: data:",
    "font-src 'self'",
    "connect-src 'self'",
    "media-src 'none'",
    "object-src 'none'",
    "worker-src 'self' blob:",
    "manifest-src 'self'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    "frame-src 'none'",
  ];
  if (options.https) directives.push("upgrade-insecure-requests");
  return directives.join("; ");
}

/** A fresh, unguessable nonce for one response. */
export function newNonce(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  let binary = "";
  for (const b of bytes) binary += String.fromCharCode(b);
  return btoa(binary);
}
