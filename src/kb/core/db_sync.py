"""同步引擎与 Session 装配——今天全仓唯一一条数据库通路。

P6 第一轮之前这里有两个东西：`core/db.py` 的异步四件套（`get_engine` / `get_sessionmaker` /
`session_scope` / `dispose_engine`）与 worker 侧各自 `Session(engine)`。异步那套的**真实消费者
只有三处**——lifespan 的 dispose、`/readyz` 的一句 `SELECT 1`、测试里的 monkeypatch——而
`get_sessionmaker()` 与 `session_scope()` **零消费者**。也就是说「HTTP 层管事务」这件事从来没有
真的发生过，而服务层签名（`write_chunks` / `principals_for_user` / `answer` / `enqueue`）早已
全部是同步 `Session`。留着第二条通路的结果不是「Web 侧更快」，而是：A 端点走有回滚的那条、
B 端点走没有的那条，且两边都能跑绿。所以本轮把它收敛成一条，并删掉异步那套。

四个决定要留在这里，别当成疏漏「顺手改掉」：

1. **同步 `Session`，不是 `AsyncSession`。** 理由与 `services/indexing/__init__.py`、
   `workers/__init__.py` 那两条同源，且今天多了一条更强的：Web 层已经是唯一的**新**消费者，
   而服务层已经是同步的——要异步只能把 `services/**` 整层重写一遍签名。FastAPI 对 `def`
   （非 async）端点走 starlette 线程池，所以同步 DB 调用并不阻塞事件循环；真正的代价是
   **并发上限由连接池决定而不是由事件循环决定**（见第 4 条）。
   **翻案条件**：装上 `aiosqlite` 且服务层签名改异步——**两处一起动**才翻，只动一处会得到
   「异步引擎 + 同步服务层」这种两边都不成立的形状。
2. **每请求一个 Session，绝不共享。** `Session` 既非线程安全也非可重入（`services/agent/context.py`
   的头注释已经警告过），而第 1 条把请求放进了线程池。所以 engine 与工厂挂 `app.state`
   （进程级、线程安全），Session 由 `get_session` 每请求造一个。把 Session 挂 `app.state` 是
   本轮最容易写出且最难查的形状：单用例全绿，并发时两个请求交错写同一个 unit of work。
3. **不做模块级全局单例。** 旧 `core/db.py` 的 `_engine` 全局靠测试 monkeypatch 绕开，代价是
   多个 `TestClient(create_app())` 共用一个进程级 engine——A 用例建的表会泄漏进 B 用例，
   而且「测试顺序相关」的失败极难归因。现在是显式装配 + 依赖注入：`create_app(session_factory=…)`
   注入即生效，**且注入的 engine 不由应用 dispose**（谁开的谁关，与 `tools/reconcile_index.py`
   同一条口径）。
4. `get_session` 覆盖普通请求，而 HTTP 侧今天有**两处**提交点。第二处是
   `api/chat.py` 的答案线程：问答的响应体在依赖 teardown **之后**才产生（Starlette 0.106+ 的语义），
   让线程复用 `get_session` 那份 Session 等于读写一个已经 close 的 unit of work，而 SQLAlchemy 的
   `Session` 既非线程安全也非可重入。所以那条旧口径「HTTP 侧唯一提交点」在 2026-12-13 改成两处，
   并由 `tests/test_app.py::test_the_commit_sites_are_exactly_the_four_adjudicated_ones`
   按**数量**钉死（HTTP 侧那两格是 `{core/db_sync.py: 1, api/chat.py: 1}`，`workers/` 另有一张）。
   2026-12-17 步 D' 起那张表多了第三键 `processes/bootstrap.py: 1`，2026-12-19 格 5 又多了第四键
   `tools/probe_retrieval_baseline.py: 1`，**这两格都不在 HTTP 侧也不在 `workers/` 里**：一次性 CLI
   没有请求，走不到 `get_session` 那条通路，引导的四行必须是**一个**原子单位（半途而废的引导比拒绝
   启动更难排查）；那枚探针造的是临时世界里的一次性事件，与任何一条请求路径都没有交集，
   登记它是为了让「多了一处写边界」这件事**看得见**，不是为了让它合法。
   所以「本决定只管 HTTP 侧」这一读法到步 D' 为止，闸的名字
   跟着数目改过两次（旧名里的 `http`、再旧名里的 `three` 各成过一句假话）；裁决本身没动——
   **本模块仍是普通请求那一路的唯一提交点**。
   推论：**新写端点不要照抄 `api/chat.py`**——它是流式响应逼出来的例外，不是给「我也想在流里写库」
   开的口子；理由与三条线程口径见 `.claude/rules/http-entry.md`。

   本决定原来要钉的坏形状不变：「异常路径提交了半套」（清单里那条红）与「没 close」
   （连接不还池，表现为排队而不是报错）。**不包括「异常路径没 rollback」**——`close()` 隐式回滚兜着，
   删掉那句不会红（实测，见 `get_session` 的注释）。也不动服务层的 flush：worker 那条「写块与记
   job 进度在同一个 unit of work 里」的边界一旦被挪，红的是 `tests/test_workers_claim.py` 的配额表。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings

# 池参数走模块常量而不是 Settings：与 `identity_source` 那条同一取舍——每多一个字段就多一条
# 「模板与代码分叉」的跨人协作债，而这几个数没有按环境改的理由（改它们是部署事件，不是配置事件）。
#
# `pool_size + max_overflow` 是**进程内并发上限**：超过它不是报错而是**等待**，等待满
# `pool_timeout` 才抛 `TimeoutError`。所以「接口变慢但没有异常」是本池的故障形状，
# 排查时要看的是排队而不是日志里的 error。取 5 + 10 = 15 与 uvicorn 默认线程池的量级同阶。
POOL_SIZE = 5
MAX_OVERFLOW = 10
POOL_TIMEOUT_SECONDS = 30
# 预检与回收两个值与旧异步侧逐字相同：`wait_timeout` 杀掉的静默死连接在这里第一次变成
# Web 侧的可见故障（worker 侧此前由 `migrations/env.py` 的单次连接规避），不能顺手关掉。
POOL_PRE_PING = True
POOL_RECYCLE_SECONDS = 1800


def build_sync_engine(settings: Settings) -> Engine:
    """按配置造同步 engine。不连接——`create_engine` 是惰性的，第一发 SQL 才握手。

    惰性这一点是**可测的**（`test_core_db_sync.py` 断装配一个应用不触发 `first_connect`），
    它保证 `TestClient` 与进程启动都不会因为库里没起而卡住；真正的连通性判定归 `/readyz`。
    """
    return create_engine(
        settings.mysql_sync_dsn,
        pool_size=POOL_SIZE,
        max_overflow=MAX_OVERFLOW,
        pool_timeout=POOL_TIMEOUT_SECONDS,
        pool_pre_ping=POOL_PRE_PING,
        pool_recycle=POOL_RECYCLE_SECONDS,
    )


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    """`expire_on_commit=False` 与旧异步侧同源：端点在 commit 之后仍要序列化刚写的那行。

    默认的 `True` 会在 commit 后把所有实例置为过期，于是响应装配期的每一次属性访问都是一次
    **新的 SELECT**（N+1），而且——因为 Session 尚未 close——它照样返回正确值，所以这个形状
    在测试里是绿的，只在负载上露出来。
    """
    return sessionmaker(engine, expire_on_commit=False)


def get_session(request: Request) -> Iterator[Session]:
    """每请求一个 Session：正常提交，任何异常回滚，无论如何 close。

    两个不那么显然的口径：

    - **`except BaseException` 而不是 `Exception`。** 生成器退出时抛进来的不只是业务异常——
      客户端断开（starlette 的 `ClientDisconnect` 走 `anyio` 取消，是 `BaseException` 支系）
      与线程池取消都到这儿。只捕 `Exception` 会让取消路径留下一个未回滚的事务，而连接是还池
      复用的：下一个请求会在那条连接上看见上一个被取消的事务。
    - **`close` 放在 `finally` 而不是 `else`。** 本仓 SQLAlchemy 2.1.10 的 `Session` 没有
      close 类事件，也没有 `__del__`（实测），漏掉一次 close 不会「自己还回去」。

    **`rollback()` 这一句今天删掉不会让任何用例变红，这一点是实测出来的**（2026-12-11 变异复验）：
    紧跟着的 `close()` 对未提交事务**隐式回滚**，两种写法在结果上等价。它仍然留着，是为了不把
    「异常路径不落库」寄托在 `close` 的内部行为上；但**别以为用例在守它**。用例真正守着的是反
    方向——**异常路径不得 commit**（把 `except` 分支改成 commit 就会红）。这两个方向的差异在
    「每请求新建一个 Session、用完即关」的形状下才会这么小；一旦有人复用 Session（例如把
    Session 挂上 `app.state`，正是上面决定 2 挡的那个形状），隐式回滚就不再兜得住，那句显式
    `rollback` 会从冗余变成承重。
    """
    factory: sessionmaker[Session] = request.app.state.session_factory
    session = factory()
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


SessionDep = Annotated[Session, Depends(get_session)]

__all__ = [
    "SessionDep",
    "build_session_factory",
    "build_sync_engine",
    "get_session",
]
