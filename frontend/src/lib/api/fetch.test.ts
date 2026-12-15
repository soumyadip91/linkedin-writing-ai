import { describe, expect, it, vi } from "vitest";

import { createApiFetch } from "./fetch";

const ORIGIN = "http://localhost:3000";

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

/** A fake backend that records every request it receives. */
function backend(handler: (req: Request, n: number) => Response | Promise<Response>) {
  const calls: { method: string; path: string; csrf: string | null; body: string }[] = [];
  const fn = vi.fn(async (req: Request) => {
    const body = req.method === "GET" ? "" : await req.clone().text();
    calls.push({ method: req.method, path: new URL(req.url).pathname, csrf: req.headers.get("x-csrf-token"), body });
    return handler(req, calls.length);
  });
  return { fn, calls };
}

describe("createApiFetch", () => {
  it("adds the CSRF header to unsafe requests only and caches the token", async () => {
    const { fn, calls } = backend((req) =>
      new URL(req.url).pathname === "/api/v1/auth/csrf" ? json(200, { csrf_token: "tok-1" }) : json(200, {}),
    );
    const apiFetch = createApiFetch({ baseFetch: fn });
    await apiFetch(new Request(`${ORIGIN}/api/v1/auth/me`));
    await apiFetch(new Request(`${ORIGIN}/api/v1/account/profile`, { method: "PUT", body: "{}" }));
    await apiFetch(new Request(`${ORIGIN}/api/v1/auth/logout`, { method: "POST" }));
    expect(calls.map((c) => [c.method, c.path, c.csrf])).toEqual([
      ["GET", "/api/v1/auth/me", null],
      ["GET", "/api/v1/auth/csrf", null],
      ["PUT", "/api/v1/account/profile", "tok-1"],
      ["POST", "/api/v1/auth/logout", "tok-1"],
    ]);
  });

  it("refreshes once on 401 and retries the original request with its body", async () => {
    let refreshed = false;
    const { fn, calls } = backend((req) => {
      const path = new URL(req.url).pathname;
      if (path === "/api/v1/auth/csrf") return json(200, { csrf_token: "tok" });
      if (path === "/api/v1/auth/refresh") {
        refreshed = true;
        return json(200, {});
      }
      return refreshed ? json(200, { ok: true }) : json(401, { code: "unauthorized" });
    });
    const apiFetch = createApiFetch({ baseFetch: fn });
    const response = await apiFetch(
      new Request(`${ORIGIN}/api/v1/account/profile`, { method: "PUT", body: '{"headline":"x"}' }),
    );
    expect(response.status).toBe(200);
    const puts = calls.filter((c) => c.method === "PUT");
    expect(puts).toHaveLength(2);
    expect(puts[1]?.body).toBe('{"headline":"x"}');
    expect(calls.filter((c) => c.path === "/api/v1/auth/refresh")).toHaveLength(1);
  });

  it("shares a single refresh between concurrent requests", async () => {
    let refreshed = false;
    const { fn, calls } = backend(async (req) => {
      const path = new URL(req.url).pathname;
      if (path === "/api/v1/auth/csrf") return json(200, { csrf_token: "tok" });
      if (path === "/api/v1/auth/refresh") {
        await new Promise((r) => setTimeout(r, 10));
        refreshed = true;
        return json(200, {});
      }
      return refreshed ? json(200, {}) : json(401, { code: "unauthorized" });
    });
    const apiFetch = createApiFetch({ baseFetch: fn });
    const results = await Promise.all([
      apiFetch(new Request(`${ORIGIN}/api/v1/auth/me`)),
      apiFetch(new Request(`${ORIGIN}/api/v1/jobs`)),
      apiFetch(new Request(`${ORIGIN}/api/v1/account/sessions`)),
    ]);
    expect(results.map((r) => r.status)).toEqual([200, 200, 200]);
    expect(calls.filter((c) => c.path === "/api/v1/auth/refresh")).toHaveLength(1);
  });

  it("treats a superseded refresh as success", async () => {
    let attempts = 0;
    const { fn } = backend((req) => {
      const path = new URL(req.url).pathname;
      if (path === "/api/v1/auth/csrf") return json(200, { csrf_token: "tok" });
      if (path === "/api/v1/auth/refresh") return json(401, { code: "refresh_superseded" });
      attempts += 1;
      return attempts === 1 ? json(401, { code: "unauthorized" }) : json(200, {});
    });
    const response = await createApiFetch({ baseFetch: fn })(new Request(`${ORIGIN}/api/v1/auth/me`));
    expect(response.status).toBe(200);
  });

  it("reports an expired session when the refresh fails", async () => {
    const onSessionExpired = vi.fn();
    const { fn } = backend((req) => {
      const path = new URL(req.url).pathname;
      if (path === "/api/v1/auth/csrf") return json(200, { csrf_token: "tok" });
      return json(401, { code: path === "/api/v1/auth/refresh" ? "session_expired" : "unauthorized" });
    });
    const response = await createApiFetch({ baseFetch: fn, onSessionExpired })(new Request(`${ORIGIN}/api/v1/auth/me`));
    expect(response.status).toBe(401);
    expect(onSessionExpired).toHaveBeenCalledOnce();
  });

  it("never refreshes after a failed login", async () => {
    const { fn, calls } = backend((req) =>
      new URL(req.url).pathname === "/api/v1/auth/csrf"
        ? json(200, { csrf_token: "tok" })
        : json(401, { code: "invalid_credentials" }),
    );
    const response = await createApiFetch({ baseFetch: fn })(
      new Request(`${ORIGIN}/api/v1/auth/login`, { method: "POST", body: "{}" }),
    );
    expect(response.status).toBe(401);
    expect(calls.some((c) => c.path === "/api/v1/auth/refresh")).toBe(false);
  });

  it("fetches a new CSRF token and retries once when the token is rejected", async () => {
    let issued = 0;
    const { fn, calls } = backend((req) => {
      const path = new URL(req.url).pathname;
      if (path === "/api/v1/auth/csrf") return json(200, { csrf_token: `tok-${++issued}` });
      return req.headers.get("x-csrf-token") === "tok-2" ? json(200, {}) : json(403, { code: "csrf_failed" });
    });
    const response = await createApiFetch({ baseFetch: fn })(
      new Request(`${ORIGIN}/api/v1/account/profile`, { method: "PUT", body: "{}" }),
    );
    expect(response.status).toBe(200);
    expect(calls.filter((c) => c.method === "PUT").map((c) => c.csrf)).toEqual(["tok-1", "tok-2"]);
  });
});
