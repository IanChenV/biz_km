"""存活与就绪探针。就绪探针实际探测依赖，避免流量打到未就绪实例。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from ..core.config import Settings
from ..core.logging import get_logger
from ..vectorstore.client import open_client

router = APIRouter(tags=["health"])
logger = get_logger(__name__)

#: 就绪检查里索引那一项的键名。写成常量是因为「是否关键」的判定要读它，
#: 而响应体的键名是对外形状（看板按它建查询维度），两处必须是同一个串。
INDEX_CHECK = "milvus"

#: 探针返回的两个语义值。**`absent` 算可用**——见 `_INDEX_AVAILABLE` 那条注释。
INDEX_OK = "ok"
INDEX_ABSENT = "absent"

#: 探针的注入缝签名。收 `Settings` 而不是零参：默认实现要它拿地址与集合名，
#: 而替身一般不读——形参在替身那边写成 `_settings` 就行。
IndexProbe = Callable[[Settings], str]


def probe_index(settings: Settings) -> str:
    """默认索引探针：开一次客户端，问一次集合在不在，**立刻关掉**。

    为什么是连通性判定而不是健康判定（P6 第一轮定案 9）：

    - 一次 `has_collection` 足够区分「连不上」与「连着」。它失败即地址 / 认证 / 服务本身坏了，
      而这正是「别把流量打给我」的唯一含义。schema 漂移（`schema_drift_issues`）**不进**
      readiness：那是「要重灌」的运维决定，不是一个流量开关——把它判成 degraded 会让一份
      内容仍可查、只是需要重建的部署整体下线。
    - 不缓存客户端，所以每次探测现开现关（`vectorstore/client.py:158` 每次新建）。长持一个
      客户端属于真检索端点那一轮；在探针里长持会让 `/readyz` 自己被编排器按秒级频率敲成
      句柄泄漏源，而 Lite 上还有一个「单集合不能并发写」的额外风险。

    `close()` 放在取值**之后**、`finally` 之内：判定已经完成，关闭失败仍要透传（那说明连接
    确实坏了），但它不能顶掉一个已经拿到的答复——否则「集合存在」会被报成 `error:`，
    把一个可用实例判死。
    """
    client = open_client(settings)
    try:
        present = client.has_collection(collection_name=settings.milvus_collection)
    finally:
        client.close()
    return INDEX_OK if present else INDEX_ABSENT


@router.get("/healthz")
async def liveness(request: Request) -> dict[str, Any]:
    """存活探针。不碰任何依赖，唯一含义是「进程活着」。

    `env` 读的是**这个应用**的配置（`request.app.state.settings`），不是 `Depends(get_settings)`
    那份进程级缓存——缓存先建的话，`create_app(settings=...)` 注入的那份会被静默顶掉，于是
    「本实例跑在哪个环境」这块看板格子会说谎（2026-12-12 实测：注入 `app_env=production` 的
    应用回答 `local`）。同一条读法在上传上限上钉过（`api/documents.py:_upload_cap` 的注释），
    `readiness` 也一直是这么读的。**这是 HTTP 侧最后一个 `get_settings()` 调用点**，摘掉之后
    它只剩两个合法去处：`main.create_app` 的默认值、`processes/worker.py` 的进程入口。
    """
    settings: Settings = request.app.state.settings
    return {"success": True, "data": {"status": "ok", "env": settings.app_env}}


def _failure(exc: BaseException) -> str:
    """失败值的唯一写法：**只有异常类型名**。

    pymysql 与 milvus 的原文里都可能有账号与主机（实测
    `'kbadmin'@'10.0.0.3' (using password: YES)`），而这份响应体是给编排器与看板读的。
    两个检查共用这一个函数而不是各写一遍 f-string——「只取类型名」是对外契约，
    复制两次迟早有一次加上 `str(exc)`，而那次改动看起来只是在让报错更详细。
    """
    return f"error: {type(exc).__name__}"


#: 索引这一项算「可用」的取值集。`absent` 在里面是刻意的：全新部署在第一次导入之前
#: 本来就没有集合，把它判成 degraded 会让编排器**永远不放行**一个完全正常的实例，
#: 而那个形状（服务健康、集合未建、一直 503）比集合名配错更难排查。
#: `absent` 仍然**原样出现在响应体里**（不折进 `ok`），所以「配错集合名」在看板上看得见。
_INDEX_AVAILABLE = frozenset({INDEX_OK, INDEX_ABSENT})


@router.get("/readyz")
def readiness(request: Request, response: Response) -> dict[str, Any]:
    """degraded 必须同时体现在状态码上：编排器只看 HTTP code，200 等于继续接流量。

    三处与「其它端点」刻意不同，都不是省事：

    - **`def` 而不是 `async def`。** 探测走的是同步 driver，写成协程会在事件循环里阻塞；
      `def` 端点由 starlette 丢进线程池，阻塞的是工作线程而不是整个进程。
    - **不走 `core.db_sync.get_session`。** 那个依赖在正常返回前会 `commit()`——而「探测失败」
      在本函数里是被 catch 住的正常返回路径，于是会对着一条已经坏了的 Session 再 commit 一次，
      第二次异常没人接，**503 变成 500**。503 是「我知道哪个依赖坏了，别打流量给我」，
      500 是「探针自己挂了」，两者的运维处置完全不同；而且响应体会从 `checks` 变成通用错误信封，
      恰好丢掉这份报告唯一有价值的部分。所以这里自开自关，只读不提交。
    - **两个检查都跑完才裁决，不是第一个失败就早退。** 只报「第一个坏掉的依赖」会让一次
      MySQL 故障把索引也坏了这件事藏起来，而运维要的是「今天哪几项不行」。

    关键依赖只有这两项，且**都是 critical**。Redis 仍无客户端（`redis_url` 只是配置项，
    接入队列/缓存的那天必须在这里补探测，否则 Redis 挂掉实例仍然显示 ready）。

    RustFS **有**客户端，而且 `POST /v1/documents` 已经每请求开一个——它比第一轮时更贴近链路，
    却**仍然不进** readiness。这里的理由与第一轮那句「检索不需要 IR 回读」已经不是一条了，
    别说成同一条：`/readyz` 回答的是「这个实例现在能不能服务查询」，而对象存储只在**写路径**上。
    把它算进 critical，一次 RustFS 抖动会让一批**查询完全正常**的实例拿到 503 被摘出流量池，
    恰好制造它本想防的那种不可用。上传侧的失败另有归宿：502 `upstream_error` 带可读的
    `error.message`，且整条请求回滚、不留半行（`tests/test_api_documents.py` 的 502 那条）。
    **读路径哪天用上 IR 回读，这条要重判**——判据变了，不是「顺手加一项」。
    """
    settings: Settings = request.app.state.settings
    checks: dict[str, str] = {}

    try:
        factory: sessionmaker[Session] = request.app.state.session_factory
        with factory() as session:
            session.execute(text("SELECT 1"))
        checks["mysql"] = "ok"
    except Exception as exc:  # 依赖不可用要暴露，不能假装就绪
        checks["mysql"] = _failure(exc)
        logger.warning("readiness_mysql_failed", error=repr(exc))

    # 探针在请求期取，不在装配期取：`create_app` 期间绝不能碰 `open_client`
    # （否则 `make test` 会在 import 阶段开出 Lite 的 `.db` 句柄，把测试与索引层耦在一起）。
    probe: IndexProbe | None = request.app.state.index_probe
    if probe is None:
        probe = probe_index
    try:
        checks[INDEX_CHECK] = probe(settings)
    except Exception as exc:
        checks[INDEX_CHECK] = _failure(exc)
        # 集合名只进日志不进响应体：它是内部标识，且这份报告是给看板贴的
        logger.warning(
            "readiness_index_failed",
            collection=settings.milvus_collection,
            error=repr(exc),
        )

    healthy = checks["mysql"] == "ok" and checks[INDEX_CHECK] in _INDEX_AVAILABLE
    if not healthy:
        response.status_code = 503
    return {
        "success": healthy,
        "data": {"status": "ready" if healthy else "degraded", "checks": checks},
    }
