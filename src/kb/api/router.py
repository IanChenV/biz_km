"""API 路由聚合。路由层只做请求校验与响应序列化，业务逻辑落在 services/。"""

from __future__ import annotations

from fastapi import APIRouter

from .acl import router as acl_router
from .chat import router as chat_router
from .documents import router as documents_router
from .health import router as health_router
from .jobs import router as jobs_router
from .search import router as search_router
from .whoami import router as whoami_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(whoami_router)
api_router.include_router(documents_router)
api_router.include_router(search_router)
api_router.include_router(chat_router)
api_router.include_router(acl_router)
api_router.include_router(jobs_router)

# 后续阶段在此挂载：knowledge_bases / admin
