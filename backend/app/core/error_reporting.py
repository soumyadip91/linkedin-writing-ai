"""Optional error reporting to Sentry (DEVELOPMENT.md §5.3).

Off unless SENTRY_DSN is set. Reports carry the exception, the route, the request id and the release, never what a
person wrote: request bodies, cookies, query strings, credentials headers, local variables and logged messages are
not sent (NFR-13, SECURITY.md).
"""

from __future__ import annotations

from typing import Any

from app.core.config import Settings, get_settings

_SAFE_HEADERS = {"user-agent", "x-request-id", "content-type", "content-length", "accept"}


def scrub_event(event: dict[str, Any], _hint: dict[str, Any] | None = None) -> dict[str, Any]:
    """Remove anything that can hold user content or credentials from an event before it leaves the process."""
    request = event.get("request")
    if isinstance(request, dict):
        for key in ("data", "cookies", "query_string", "env"):
            request.pop(key, None)
        headers = request.get("headers")
        if isinstance(headers, dict):
            request["headers"] = {k: v for k, v in headers.items() if k.lower() in _SAFE_HEADERS}
        url = request.get("url")
        if isinstance(url, str):
            request["url"] = url.split("?", 1)[0]
    event.pop("user", None)
    event.pop("extra", None)
    # Log lines can quote user input; keep only the logger name and level of each breadcrumb.
    crumbs = event.get("breadcrumbs")
    if isinstance(crumbs, dict) and isinstance(crumbs.get("values"), list):
        crumbs["values"] = [
            {k: v for k, v in c.items() if k in ("category", "level", "timestamp", "type")}
            for c in crumbs["values"]
            if isinstance(c, dict)
        ]
    for exception in (event.get("exception") or {}).get("values", []) or []:
        for frame in (exception.get("stacktrace") or {}).get("frames", []) or []:
            frame.pop("vars", None)
    if "logentry" in event:
        event["logentry"] = {"message": "(log message removed)"}
    return event


def init_error_reporting(component: str, settings: Settings | None = None) -> bool:
    """Start Sentry for the API or a worker. Returns whether it was started."""
    settings = settings or get_settings()
    if settings.sentry_dsn is None:
        return False
    import sentry_sdk

    sentry_sdk.init(
        dsn=settings.sentry_dsn.get_secret_value(),
        environment=settings.app_env.value,
        release=settings.release,
        send_default_pii=False,
        include_local_variables=False,
        max_request_body_size="never",
        traces_sample_rate=settings.sentry_traces_sample_rate,
        before_send=scrub_event,  # type: ignore[arg-type]
    )
    sentry_sdk.set_tag("component", component)
    return True
