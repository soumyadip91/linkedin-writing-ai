from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.ai.registry import ai_configuration_status
from app.core.config import get_settings
from app.core.db import get_engine
from app.core.redis import get_redis

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready() -> JSONResponse:
    checks: dict[str, str] = {}
    ok = True
    try:
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
            row = (
                await conn.execute(text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user"))
            ).scalar()
            checks["database"] = "ok"
            if row:
                checks["database_role"] = "unsafe: connected role bypasses row-level security"
                ok = ok and not get_settings().is_production_like
            else:
                checks["database_role"] = "ok"
            version = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar()
            checks["migrations"] = f"at {version}"
    except Exception as exc:  # noqa: BLE001 - reported in the response
        checks["database"] = f"error: {type(exc).__name__}"
        ok = False
    try:
        await get_redis().ping()
        checks["redis"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["redis"] = f"error: {type(exc).__name__}"
        ok = False
    degraded = ai_configuration_status()
    body = {"status": "ok" if ok else "unavailable", "checks": checks, "degraded_features": degraded}
    return JSONResponse(body, status_code=200 if ok else 503)
