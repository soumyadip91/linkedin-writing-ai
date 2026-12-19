import { describe, expect, it } from "vitest";

import { buildCsp, newNonce } from "./csp";

describe("buildCsp", () => {
  it("allows scripts only from this origin or with the nonce", () => {
    const csp = buildCsp("abc", { dev: false, https: true });
    expect(csp).toContain("script-src 'self' 'nonce-abc' 'strict-dynamic'");
    expect(csp).not.toContain("unsafe-eval");
    expect(csp).toContain("object-src 'none'");
    expect(csp).toContain("frame-ancestors 'none'");
    expect(csp).toContain("connect-src 'self'");
    expect(csp).toContain("upgrade-insecure-requests");
    expect(csp).not.toMatch(/script-src[^;]*unsafe-inline/);
  });

  it("adds eval only in development and upgrades only over HTTPS", () => {
    const csp = buildCsp("abc", { dev: true, https: false });
    expect(csp).toContain("'unsafe-eval'");
    expect(csp).not.toContain("upgrade-insecure-requests");
  });
});

describe("newNonce", () => {
  it("is fresh and long enough", () => {
    const a = newNonce();
    expect(a).not.toEqual(newNonce());
    expect(atob(a)).toHaveLength(16);
  });
});
