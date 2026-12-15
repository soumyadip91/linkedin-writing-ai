"""CSRF protection: SameSite cookies + double-submit token + Origin check.

The client obtains a token from GET /api/v1/auth/csrf (also set as a cookie) and sends it back in
the X-CSRF-Token header on every state-changing request. The header value must match the cookie.
"""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.core.config import get_settings
from app.core.errors import problem
from app.core.security import constant_time_equals

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
EXEMPT_PATHS = frozenset({"/api/v1/auth/csrf"})


class CsrfMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.method in SAFE_METHODS or request.url.path in EXEMPT_PATHS:
            return await call_next(request)
        s = get_settings()
        origin = request.headers.get("origin")
        if origin and origin not in s.cors_origins:
            return problem(403, "Forbidden", "Origin not allowed.", "origin_not_allowed", request.url.path)
        cookie = request.cookies.get(s.csrf_cookie_name, "")
        header = request.headers.get("x-csrf-token", "")
        if not cookie or not header or not constant_time_equals(cookie, header):
            return problem(403, "Forbidden", "Missing or invalid CSRF token.", "csrf_failed", request.url.path)
        return await call_next(request)
