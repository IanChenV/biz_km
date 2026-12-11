"""API 路由聚合。路由层只做请求校验与响应序列化，业务逻辑落在 services/。"""

from __future__ import annotations

from fastapi import APIRouter

from .health import router as health_router
from .whoami import router as whoami_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(whoami_router)

# 后续阶段在此挂载：documents / knowledge_bases / search / chat / admin
