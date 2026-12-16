"""API 路由聚合。路由层只做请求校验与响应序列化，业务逻辑落在 services/。"""

from __future__ import annotations

from fastapi import APIRouter

from .acl import router as acl_router
from .auth import router as auth_router
from .chat import router as chat_router
from .documents import router as documents_router
from .health import router as health_router
from .jobs import router as jobs_router
from .roster import router as roster_router
from .search import router as search_router
from .whoami import router as whoami_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(whoami_router)
# 登录排在 whoami 之后：这两枚是全仓唯一**不挂 `ActorDep`** 的业务端点（`api/auth.py` 模块头），
# 挂在 documents 之后会让人以为它们与其余端点共享同一条身份前置——顺序在这里是文档，不是偏好。
api_router.include_router(auth_router)
# 名册排在登录之后、文档之前：这个顺序讲的是**依赖**而不是匹配（路径互不相交，谁在前都能命中）。
# 「有谁、在哪个部门」是「这篇文档给谁看」的输入，而 B'/C' 的落地次序就是这条依赖次序。
api_router.include_router(roster_router)
api_router.include_router(documents_router)
api_router.include_router(search_router)
api_router.include_router(chat_router)
api_router.include_router(acl_router)
api_router.include_router(jobs_router)

# 后续阶段在此挂载：knowledge_bases / admin
