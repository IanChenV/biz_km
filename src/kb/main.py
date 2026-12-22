"""FastAPI 应用工厂：装配的唯一入口，也是 `app.state` 那几个把手的唯一写入点。

`create_app(settings=None, *, session_factory=None, index_probe=None, object_storage=None,
index_client=None, embedder=None, reranker=None, chat=None)`
的可选参数不是「方便起见」：测试注入 `session_factory` 才能把数据库指向自己的 engine，多个应用
共用一个进程级 engine 时 A 用例建的表会泄漏进 B 用例（见 `core/db_sync.py` 第 3 条）；注入
`index_probe` 才能让 `/readyz` 的用例不去开真的 Milvus 句柄；注入 `object_storage` 才能让上传
端点的用例不碰 RustFS；后四个是让 `POST /v1/search` 与 `POST /v1/chat/stream` 的用例不碰
Milvus / 百炼（凭据为空时
`BailianEmbedder` 在构造期就抛，装配一个应用不该要先配好上游）。那七个缝的 `None` 都读作
「用模块里的真默认实现」，不是「关掉那一项」——见 `create_app` 自己的 docstring，
上游那几处的默认实现都是**请求期**才取（装配期取等于把 `make test` 耦到上游连接上）。
第八格 `web_dist` 是唯一的反例（`None` 就读作「不挂前端」），理由写在那份 docstring 里；
`uvicorn kb.main:app` 走的是缺省那条路，即按 `Settings` 自建 engine，并在 lifespan 结束时 dispose，
外加按 `KB_WEB_DIST` 决定挂不挂同源静态面（未设即不挂）。

**`app.state` 上还多出四枚把手，而它们都不是缝**（缝的枚数由 `tests/test_api_wiring.py` 钉的参数名
集合管着，每一批改动都一字未改）：`app.state.breaker` 是本进程唯一那张熔断器，
由 `Settings` 的 `BREAKER_*` 四枚翻译出来，装配期直接构造（纯对象，不碰凭据也不碰网络，
所以不适用上面那套「装配期不碰」）。它没有注入位，理由与逐格后果写在构造点旁边。
`app.state.login_rate_limits`（2026-12-22 任务 5）与它同形：本进程唯一那张滑动窗，
由 `LOGIN_RATE_*` 三枚翻译出来，同样不给注入位——**它的「本进程这一张」就是被验对象**，
能换掉它的那些用例不再证的是接线形状。
`app.state.mcp_servers`（2026-12-22 任务 6）与那两枚同族但**构造方式不同**：它不是策略对象，
而是 `AGENT_MCP_SERVERS` 那一行配置在装配期解析出的**声明序列**，解析一次、两个消费点共读
（`api/chat.py` 的 agent 档与 `api/mcp.py` 的管理端）。它的「不给注入位」多一层理由：换掉它
等于换掉被解析的那份配置，而「坏配置起不来」这一格只能由构造点证（判据在
`tests/test_mcp_servers.py` 的 `test_a_malformed_declaration_stops_the_process_from_starting`）。
`app.state.mcp_ledger` 与它同批装配、读同一份解析结果的名字：那台「配了但没有账」与「有账但没配」
两种形状都不存在，代价是它同样是**本进程一份**——跨副本不可聚合，界面不许把它画成集群健康度。

两处收口是本轮（P6 第一轮 ③）补的，都长在这个文件里：

1. **`x-request-id` 先验形再用作关联键**（`_resolve_request_id`）。不合格的**丢弃并自生成**，
   不拒请求。
2. **响应信封只有一个构造点**（`core/errors.py:error_envelope`）。本文件此前那段手拼的
   `JSONResponse(content={...})` 恰好长得对——「恰好对」正是漂移的开始：`error_envelope`
   日后统一加一个字段（比如把 `request_id` 放进 `meta`），手拼那份不会跟上，而四类既有 handler
   与它会安静地变成两种形状。`tests/test_app.py` 因此按 AST 数 `JSONResponse(...)` 调用点，
   全仓只允许 `core/errors.py` 那一处。

**`ValueError` 不是 API 面**（P6 第一轮定案）：越过 pydantic 入口逃出来的 `ValueError` 是我方
bug——`require_naive_utc`、`ActorContext` 的等值与宽度、`principal_ref` 拒 slug，全都是。
生产侧的下场必须是 500 + 异常日志，因为要改的是我们，不是客户端；把它翻译成 422 会把运维支到
「让调用方改参数」那一条死路上。`local` 那一条例外**只是给直连进程调试的人少绕一步**，
它不是对外契约的一部分，也不随 `staging` 开放（用例三态对拍）。
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .api import identity
from .api.health import IndexProbe
from .api.router import api_router
from .api.static import mount_web, web_dist_from_env
from .core.config import Settings, get_settings
from .core.db_sync import build_session_factory, build_sync_engine
from .core.errors import error_envelope, register_error_handlers
from .core.logging import bind_request_context, clear_request_context, get_logger, setup_logging
from .core.rate_limit import SlidingWindowLimiter, rate_limit_policy_from_settings
from .llm.breaker import CircuitBreaker
from .llm.chat import ChatClient
from .llm.embeddings import Embedder
from .llm.wiring import breaker_policy_from_settings
from .services.agent.context import REQUEST_ID_MAX_CHARS
from .services.mcp.ledger import McpLedger
from .services.mcp.servers import declared_server_names, parse_agent_mcp_servers
from .services.retrieval.rerank import Reranker
from .services.storage.s3 import ObjectStorage

logger = get_logger(__name__)

#: 关联 id 允许的字符：**白名单**，不是「剔除危险字符」。这个串要进响应头、进每一条结构化
#: 日志的 `request_id`，日后还要进 `audit_log.request_id`（`String(64)` 且建了索引）。
#: 为什么必须挡在写入之前——本机实测（h11 0.16）：把含 CR/LF 或前后空白的头值递给
#: `h11.Response(headers=[...])` 序列化，得 `LocalProtocolError: Illegal header value`。
#: 那个响应头是我们自己 `response.headers["x-request-id"] = request_id` 写上去的，于是
#: 「客户端递一个换行」的结局是**我方**响应写不出去，而不是一次可归因的 4xx。
_REQUEST_ID_SHAPE = re.compile(r"\A[A-Za-z0-9._-]+\Z")


def _resolve_request_id(raw: str | None) -> str:
    """客户端带来的 id 只在「发得出去、存得下」时沿用，否则整体丢弃、自生成。

    三条判据都是**丢弃**而不是拒请求或截断：

    - 拒请求会让一个观测字段决定业务成败，而它坏的方向恰好是「上游网关多塞了两个空格」。
    - 截断（取前 64 字符）在响应上看不出问题，坏在关联键上：两个客户端带同一长前缀的请求会在
      `audit_log.request_id` 上并成一行，一次排查里两批审计行合成一批，且没有任何地方说
      「这是截断出来的」。`tests/test_app.py` 用「同一个超长输入发两次必须拿到两个不同 id」挡它
      （变异复验 M8）。
    - 长度上限取 `services/agent/context.py` 的 `REQUEST_ID_MAX_CHARS` 而不是再抄一个 64：
      那一处已在构造期挡同一个值，且 `tests/test_agent_context.py` 反射钉过它等于列宽。

    **不做 strip**：与身份头那条接缝相反（`api/identity.py` 归一化空白与前导零），这里一个
    带空白的 id 直接换成我们自己的。理由是两处输入的性质不同——身份写法的差异会让「同一个人
    有两种写法」，必须归一；关联 id 只是不透明串，归一化反而要新答一个问题
    （「去掉的空格算不算字符」），而真实网关不该发带空白的值。
    """
    if raw is not None and len(raw) <= REQUEST_ID_MAX_CHARS and _REQUEST_ID_SHAPE.match(raw):
        return raw
    return uuid.uuid4().hex


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    setup_logging(settings.log_level)
    logger.info(
        "app_started",
        env=settings.app_env,
        milvus_target=settings.milvus_target,
        lite=settings.use_milvus_lite,
    )
    yield
    engine: Engine | None = app.state.db_engine
    if engine is not None:
        # 谁开的谁关：注入了 session_factory 时 engine 属于调用方，替它 dispose 等于拆别人的池
        engine.dispose()
    logger.info("app_stopped")


def create_app(
    settings: Settings | None = None,
    *,
    session_factory: sessionmaker[Session] | None = None,
    index_probe: IndexProbe | None = None,
    object_storage: ObjectStorage | None = None,
    index_client: object | None = None,
    embedder: Embedder | None = None,
    reranker: Reranker | None = None,
    chat: ChatClient | None = None,
    web_dist: Path | None = None,
) -> FastAPI:
    """装配一个应用。前七个注入缝都是**默认走真实现、注入即替换**。

    `web_dist` 是第八格，且**读法刻意相反**：这里的 `None` 就是「关掉这一项」，不是「用模块里的
    真默认实现」。这处偏离要点名给理由——静态面根本没有「真默认实现」可言（它要的是磁盘上一份构建
    产物，不是一个可以被默认构造的客户端），而「测试世界恒无静态面」是那一面全部确定性的地基：
    `tests/conftest.py` 的 `client` 夹具裸调 `create_app()` 并吃进程级 `Settings`，若这一项跟着
    配置走，谁本地 build 过前端、5958 通测试看到的路由树就变了。口径与三条判据在
    `.claude/rules/http-entry.md`「静态挂载与 SPA fallback」一节。

    `index_probe=None` 的含义是「用 `api/health.py:probe_index` 那个真探针」，**不是**
    「不探索引」。这一字之差要紧：若 `None` 读成「跳过」，一个忘记接线的部署会把
    「索引连不上」一路报成 ready——留静默绿灯比多一项 critical 危险得多。反过来也**不在装配期**
    调它：探针在请求期取，所以 `create_app()` 本身不碰 `open_client`，测试注入替身即可
    躲开 Lite 的 `.db` 句柄（`make test` 全程不开索引文件）。

    `object_storage` 是同一个读法、同一个理由，并多一条硬约束：装配期**不能**碰它——
    `ObjectStoreConfig.from_settings` 在凭据为空时构造期就抛 `ValueError`
    （`services/storage/config.py:_validate_credentials`），而测试用的
    `Settings(_env_file=None)` 凭据恒为空，于是「装配一个应用」会变成一件必须先配好 RustFS
    才能做的事。缝的形状照抄探针，消费点在 `api/storage.py:get_object_storage`。

    `index_client` / `embedder` / `reranker` 是 `POST /v1/search` 的三个上游，同一套读法与同一
    条「装配期不碰」（`BailianEmbedder` 与 `BailianReranker` 在空 key 上是构造期抛
    `RuntimeError`，`open_client` 会真建连接）。三条都挂在 `api/wiring.py`，理由写在那儿。
    `index_client` 的类型是 `object` 而不是 `MilvusClient`：`retrieve_by_text` 收的就是 `object`
    （真服务端与 Lite 是两种结构兼容的客户端），替身也不是那个类，收窄会逼出一条 cast。

    `chat` 是第四格上游，消费点是问答流式端点（`api/chat.py` 调 `api/wiring.py:make_chat`）。
    步 O 交付时这里刻意**没有**这一格（当时全仓零调用方，`main` 的签名会先于链路承诺一个还
    不存在的能力），本轮把它补上。它同样装配期不碰：`BailianChatClient.__init__` 在空 key 且
    未注入 client 时抛 `RuntimeError`，与另两条一样。
    """
    resolved = settings or get_settings()
    # 不依赖 lifespan 也要有结构化日志：启动期报错与未经 lifespan 的测试都走这里
    setup_logging(resolved.log_level)
    # MCP 声明**在装配期解析且只解析一次**（`services/mcp/servers.py` 是唯一住所）：坏配置的症状
    # 必须是「进程起不来并点名第几项」，不能活到某一次问答里才失败（规矩 23——worker 与请求路径的
    # 失败没有「这是运维配错」的形状）。放在建 app 之前，是为了让失败不留下半截引擎。
    mcp_servers = parse_agent_mcp_servers(resolved.agent_mcp_servers)

    app = FastAPI(
        title="biz-km",
        description="企业级智能知识库：文档导入、混合检索与 RAG 问答",
        version="0.1.0",
        lifespan=lifespan,
    )

    # engine 与工厂是进程级的（两者都线程安全），Session 不是——所以只挂到这一层，
    # 每请求的 Session 由 core/db_sync.get_session 造。
    app.state.settings = resolved
    # 显式存 None 而不是「不挂这个属性」：端点读 `app.state.index_probe` 要么拿到替身、要么拿到
    # None，不会是一个 AttributeError。少挂一次就是把 500 换成「探针没跑」的另一种写法。
    app.state.index_probe = index_probe
    # 同上：显式挂 None，让「没注入」在 `get_object_storage` 里读成「用真实现」而不是 AttributeError
    app.state.object_storage = object_storage
    # 检索一跳的三个上游，同一条读法（`api/wiring.py`）。三个都挂：只挂其中两个的话，第三个的
    # 读取点会是一个 AttributeError 而不是「用真实现」，而那正是显式挂 None 要排掉的形状。
    app.state.index_client = index_client
    app.state.embedder = embedder
    app.state.reranker = reranker
    # 问答一跳的生成客户端，同一套读法。它与 `reranker` 那一格是同一族「工厂注入位」：
    # 挂的是**替身客户端**，不是工厂——档位每请求才算得出来，所以造它的函数留在
    # `api/wiring.py:make_chat`，那里先读这一格再决定要不要现造（同 `make_reranker`）。
    app.state.chat = chat
    # 进程级熔断器，与 `LLMClient` 同生命周期而**不挂 Session**（`api/chat.py` 把它递给 agent 档，
    # `api/ops.py` 从第⑤区读它）。它不是第九枚注入缝：构造它是纯函数（一枚策略 + 一张空表 +
    # 一把锁），不碰凭据也不碰网络，所以装配期就挂得起——与上面那几格「装配期不碰」的上游客户端
    # 正相反。**不给注入位**是有意的：测试世界要的就是「本进程这一张」，换掉它等于换掉被验对象，
    # 而阈值那一路已经由 `Settings` 的 `BREAKER_*` 四枚通着（`llm/wiring.py`）。
    app.state.breaker = CircuitBreaker(breaker_policy_from_settings(resolved))
    # 登录面的入站限流（2026-12-22 P8 第三轮 任务 5），**又一枚进程把手而不是注入缝**，
    # 与 `breaker` 同一套取舍：构造是纯函数（一枚策略 + 一张空表 + 一把锁），装配期挂得起，
    # 而给它开注入位等于让测试能换掉「本进程这一张」——那正是被验对象本身。
    # 为什么不是中间件：限流的条件是「这一枚端点付 0.074s CPU」，中间件按路径前缀判条件就把
    # 业务事实搬进了传输层；`api/auth.py` 里那一跳与它的 scrypt 相邻，位置本身是口径。
    app.state.login_rate_limits = SlidingWindowLimiter(rate_limit_policy_from_settings(resolved))
    # 又一枚进程把手而不是注入缝：`api/chat.py` 的 agent 档与 `api/mcp.py` 的两枚端点共读这一份。
    # 各解析一遍就会漂移成「管理界面列出了这台，而工具注册表里没有它的工具」——那恰好是这一格
    # 存在的理由（「哪行 allowlist 没生效」）反过来骗人的形状。空声明挂的是空 tuple，不是 None，
    # 于是「一台都没配」与「配了但都没连上」在读端是两个结果而不是一个。
    app.state.mcp_servers = mcp_servers
    # 同一份解析结果的第二个消费点：账的键集就是声明表，因此「配了哪台」与「账里有哪台」结构上
    # 不可能分叉（分叉的形状是界面列出一台而它永远读不出结果，或反之）。它也不是注入缝——
    # 与 `login_rate_limits` 同一条理由：**「本进程这一张」就是被验对象**，跨副本不可聚合那句
    # 是口径而非缺陷（`rules/http-entry.md` 第⑤区同族），界面不许把它画成集群健康度。
    app.state.mcp_ledger = McpLedger(declared_server_names(mcp_servers))
    if session_factory is not None:
        # 注入方仍持有 engine，lifespan 据此跳过 dispose（谁开的谁关）
        app.state.db_engine = None
        app.state.session_factory = session_factory
    else:
        engine = build_sync_engine(resolved)
        app.state.db_engine = engine
        app.state.session_factory = build_session_factory(engine)

    # 装配期而不是请求期：这句话的受众是「读部署日志的人」，不是「读某次请求的人」。
    # 每请求一条会让它在一分钟内出现几百次，然后就等于没有。走 `identity.` 前缀而不直接
    # import 函数名，是为了让测试能替换这一个名字（`tests/test_api_identity.py`）。
    identity.warn_identity_source(resolved)

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        request_id = _resolve_request_id(request.headers.get("x-request-id"))
        # 写回 scope 供端点读取：`api/identity.resolve_actor` 取的就是它，好让「日志里的
        # request_id」「响应头」「将来审计行的 request_id」是同一个串。
        request.state.request_id = request_id
        bind_request_context(request_id=request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception as exc:
            # 中间件里补一层日志：handler 之前抛出的异常也要可追踪
            logger.exception("request_failed", path=request.url.path, error=repr(exc))
            raise
        finally:
            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.info(
                "request",
                method=request.method,
                path=request.url.path,
                elapsed_ms=elapsed_ms,
            )
            clear_request_context()
        response.headers["x-request-id"] = request_id
        return response

    register_error_handlers(app)
    app.include_router(api_router)

    # 顺序是承重的：Starlette 按注册序匹配，把挂载排在 `include_router` **之前**会让静态面
    # 抢下 `/v1/...`，而没有任何机制能事后修正。`tests/test_static.py` 钉的就是这一条序。
    if web_dist is not None:
        mount_web(app, web_dist)

    if resolved.app_env == "local":
        # **只有 local**：这是给直连进程调试的人少绕一步的糖，不是对外契约。`staging` 与
        # `production` 一律走 `register_error_handlers` 的 `Exception` 分支（500 `internal_error`
        # + 异常日志，不回显原文）。「顺手也给 staging 开着」是这类临时 handler 的标准腐化路径，
        # 所以 `tests/test_app.py` 把三个 env 拉在一起对拍，并断两个非 local 的响应里看不见
        # 异常原文（信封由 `error_envelope` 产出，见文件头第 2 条）。
        @app.exception_handler(ValueError)
        async def _value_error(_: Request, exc: ValueError) -> JSONResponse:
            logger.warning("value_error", error=str(exc))
            return error_envelope("validation_failed", str(exc), 422)

    return app


#: 环境变量 → 缝值的那一读只有这一处，且**只在模块级**：用例调 `create_app()` 就是裸的，
#: 「测试世界恒无静态面」因此不依赖测试进程的环境，只有真进程入口（`uvicorn kb.main:app`）
#: 才吃这一位。判据 `grep -rn "web_dist_from_env(" src/` 现量 2 = 定义与这一发的调用
#: （按调用式扫，裸名扫会把 `__all__` 里那枚字符串也算进去，同 `password_length_issue` 那一课）。
app = create_app(web_dist=web_dist_from_env())
