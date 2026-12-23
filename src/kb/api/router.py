"""API 路由聚合。路由层只做请求校验与响应序列化，业务逻辑落在 services/。"""

from __future__ import annotations

from fastapi import APIRouter

from .acl import router as acl_router
from .audit import router as audit_router
from .auth import router as auth_router
from .chat import router as chat_router
from .documents import router as documents_router
from .health import router as health_router
from .jobs import router as jobs_router
from .knowledge_bases import router as knowledge_bases_router
from .mcp import router as mcp_router
from .ops import router as ops_router
from .qa_sessions import router as qa_sessions_router
from .qa_trace import router as qa_trace_router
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
# 知识库排在名册之后、文档之前：讲的仍是**依赖**而不是匹配（路径互不相交）。
# `document.kb_id` 要求一个已存在的库，所以「容器」排在「内容」前面——
# 与上面那句「有谁、在哪个部门」是「这篇文档给谁看」的输入同一条读法。
api_router.include_router(knowledge_bases_router)
api_router.include_router(documents_router)
api_router.include_router(search_router)
api_router.include_router(chat_router)
# 历史会话读端紧跟在写它的端点之后：次序讲的是**写与读的对偶**——`POST /v1/chat/stream`
# 落两行，`GET /v1/qa-sessions*` 把那些行读回来，中间插进 acl 会把这一对拆散。
# 与上面两处同判：路径互不相交，顺序在这里是文档而不是匹配。
api_router.include_router(qa_sessions_router)
# 归因读端紧跟历史读端：同一对偶的第二层——`POST /v1/chat/stream` 除两行会话外还落一张榜
# （`qa_retrieval_trace`），本模块把那张榜读回来。它与上一枚**同族而不同组**（`tags` 分成
# `qa-trace` / `qa-sessions`，路径前缀也分成 `/v1/qa/messages/…` 与 `/v1/qa-sessions`），
# 因为归属粒度换了主体：前者按消息取，后者按会话取。路径互不相交，顺序在这里仍是文档而不是匹配。
api_router.include_router(qa_trace_router)
api_router.include_router(acl_router)
api_router.include_router(jobs_router)
# 审计读端排在**所有**写者之后：次序讲的仍是依赖，而这里的依赖是反向的——
# 别的端点写下 `audit_log` 的行（登录/登出、工具轨迹），本模块把那批行读回来。
# 挂在中间会让读者以为「审计是别人的前置」，而它今天只是后置的一层出口。
api_router.include_router(audit_router)
# 运维出口紧跟审计读端：这里的次序是**出口叠出口**，与上面那条「后置的一层出口」同一条理由但多一格。
# 第④区聚合的正是审计那一族写下的 `audit_log` 行，所以它排在读那些行的端点之后——
# 反过来挂会让人以为运维快照是审计读端的前置。路径互不相交，顺序在这里仍是文档而不是匹配。
api_router.include_router(ops_router)
# MCP 管理端排在运维出口之后，理由与审计/出口叠出口同一条但多一格：它读的那本账
# (`app.state.mcp_ledger`) 的**写者是问答那一跳**（`api/chat.py` 里 `with mcp_turn(...)` 记
# `turn` 栏）。挂在 `chat` 之前会让人以为 MCP 声明是问答的前置——它是，但账不是：
# 「配了哪台」来自装配期的 `app.state.mcp_servers`，「连没连上」只能等有人问过。
# 路径互不相交，顺序在这里仍是文档而不是匹配。
api_router.include_router(mcp_router)

# `knowledge_bases` 已于 2026-12-17 步 A 挂在名册与文档之间；`audit` 与 `ops` 两枚只读出口
# 已于 2026-12-20 挂在末尾，MCP 管理端两枚于 2026-12-22 格 22 的 D 格挂在它们之后。
# 剩余挂载位是 admin 一族的其余几枚（在册未开）。
