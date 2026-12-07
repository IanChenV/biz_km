"""存活与就绪探针。就绪探针实际探测依赖，避免流量打到未就绪实例。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response
from sqlalchemy import text

from ..core.config import Settings, get_settings
from ..core.db import get_engine
from ..core.logging import get_logger

router = APIRouter(tags=["health"])
logger = get_logger(__name__)


@router.get("/healthz")
async def liveness(settings: Annotated[Settings, Depends(get_settings)]) -> dict[str, Any]:
    return {"success": True, "data": {"status": "ok", "env": settings.app_env}}


@router.get("/readyz")
async def readiness(response: Response) -> dict[str, Any]:
    """degraded 必须同时体现在状态码上：编排器只看 HTTP code，200 等于继续接流量。

    当前唯一真实依赖是 MySQL。`redis_url` 只是配置项，应用侧还没有 Redis 客户端；
    接入队列/缓存的那天必须在这里补探测，否则 Redis 挂掉实例仍然显示 ready。
    """
    checks: dict[str, str] = {}
    try:
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
        checks["mysql"] = "ok"
    except Exception as exc:  # 依赖不可用要暴露，不能假装就绪
        checks["mysql"] = f"error: {type(exc).__name__}"
        logger.warning("readiness_mysql_failed", error=repr(exc))

    healthy = checks.get("mysql") == "ok"
    if not healthy:
        response.status_code = 503
    return {
        "success": healthy,
        "data": {"status": "ready" if healthy else "degraded", "checks": checks},
    }
