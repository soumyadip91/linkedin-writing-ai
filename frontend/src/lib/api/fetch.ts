/**
 * Fetch wrapper used by the typed API client.
 *
 * - Adds the double-submit CSRF header to state-changing requests (token from GET /api/v1/auth/csrf).
 * - On 401 from a protected endpoint, refreshes the session once (single-flight across concurrent
 *   requests) and retries the original request.
 * - On a CSRF failure (e.g. the cookie expired), fetches a fresh token and retries once.
 */

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);
const CSRF_PATH = "/api/v1/auth/csrf";
const REFRESH_PATH = "/api/v1/auth/refresh";
// Endpoints whose 401 means "bad credentials" or "no session", never "access token expired".
const NO_REFRESH_PATHS = ["/api/v1/auth/login", "/api/v1/auth/refresh", "/api/v1/auth/register", "/api/v1/auth/logout"];

type FetchLike = (input: Request) => Promise<Response>;

export interface ApiFetchOptions {
  baseFetch?: FetchLike;
  onSessionExpired?: () => void;
}

export function createApiFetch({ baseFetch = (r) => fetch(r), onSessionExpired }: ApiFetchOptions = {}) {
  let csrfToken: string | null = null;
  let csrfPending: Promise<string> | null = null;
  let refreshPending: Promise<boolean> | null = null;

  async function getCsrf(origin: string, force = false): Promise<string> {
    if (csrfToken && !force) return csrfToken;
    csrfPending ??= (async () => {
      const response = await baseFetch(new Request(new URL(CSRF_PATH, origin), { credentials: "include" }));
      if (!response.ok) throw new TypeError("Could not obtain a CSRF token");
      const body = (await response.json()) as { csrf_token: string };
      csrfToken = body.csrf_token;
      return csrfToken;
    })().finally(() => {
      csrfPending = null;
    });
    return csrfPending;
  }

  async function prepare(request: Request, forceCsrf = false): Promise<Request> {
    if (SAFE_METHODS.has(request.method)) return request;
    const token = await getCsrf(new URL(request.url).origin, forceCsrf);
    const headers = new Headers(request.headers);
    headers.set("X-CSRF-Token", token);
    return new Request(request, { headers, credentials: "include" });
  }

  async function refresh(origin: string): Promise<boolean> {
    refreshPending ??= (async () => {
      const request = await prepare(new Request(new URL(REFRESH_PATH, origin), { method: "POST", credentials: "include" }));
      const response = await baseFetch(request);
      if (response.ok) return true;
      if (response.status === 401) {
        const code = await problemCode(response);
        // Another tab or request rotated the token first; its new cookies are already in place.
        if (code === "refresh_superseded") return true;
      }
      return false;
    })().finally(() => {
      refreshPending = null;
    });
    return refreshPending;
  }

  return async function apiFetch(input: Request): Promise<Response> {
    const path = new URL(input.url).pathname;
    const origin = new URL(input.url).origin;
    const spare = input.clone();
    let response = await baseFetch(await prepare(input));

    if (response.status === 403 && (await problemCode(response)) === "csrf_failed") {
      response = await baseFetch(await prepare(spare.clone(), true));
    }

    if (response.status === 401 && !NO_REFRESH_PATHS.includes(path)) {
      if (await refresh(origin)) {
        response = await baseFetch(await prepare(spare.clone()));
      }
      if (response.status === 401) onSessionExpired?.();
    }
    return response;
  };
}

async function problemCode(response: Response): Promise<string | null> {
  try {
    const body = (await response.clone().json()) as { code?: unknown };
    return typeof body.code === "string" ? body.code : null;
  } catch {
    return null;
  }
}
