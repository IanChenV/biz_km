"""worker 常驻进程入口：`run_worker` / `sink_for` / 心跳工厂的第一个生产调用方。

P3-2 与 P5 两轮反复记着同一句欠账——「这套东西在库里能跑，但没有任何进程真的跑过它」。
本模块就是那一步：它**不含任何业务判断**，只做三件翻译，而这三件在 `workers/` 里都不允许做。

1. **`Settings` → 标量与值对象。** `build_embed_handler` 收的是 `collection` / `embedding_model` /
   `embedding_dim` 三个标量，`build_parse_handler` 收 `ParseLimits.from_settings(...)`，
   `build_chunk_handler` 收 `ChunkConfig.from_settings(...)`，没有一个收到配置对象
   （`workers/` 不得 import `Settings` 是那道 AST 门禁）。翻标的动作只发生在 `build_handlers`
   一处，测试按 kwargs 断言「传下去的没有一个成员是 Settings」——把 spec 的两个字段就地重抄一遍
   （`settings.embedding_model`）就会红，而那两个名字将来与 `EmbeddingSpec` 分叉时，
   报错会发生在入库那一批行上而不是这里。
2. **信号 → `threading.Event`。** `loop.py` docstring 第 6 条明写「不注册信号、不 `sys.exit`」，
   并给好处方：`sleeper` 传 `Event.wait` 的包装、信号处理器里 set 那个 Event。缺了这层包装，
   shutdown 的延迟下界是轮询间隔而不是即时，而 SIGTERM 会被当成一次基础设施故障计进预算。
3. **`LoopSummary` → 退出码。** 循环层的出口只有那一份账目（事实 9），编排器读的是退出码。

退出码三态沿用 `tools/reconcile_index.py` 的族（0 / 1 / 2），**1 与 2 不合并**：

- **0** = `STOPPED` 或 `ROUNDS_EXHAUSTED`。善终，包括「被 SIGTERM 打断」这种最常见的退出方式。
- **1** = `FAILURES_EXHAUSTED`。含义只有一个，且必须只有一个：**让编排器重启它**。
  库里连续故障到上限时，原地继续跑只会把同一句报错刷满日志（`loop.py` 模块末段）。
  把它与 2 合成一个非零码，就分不清「该查配置」与「该查数据库」——而这两种排查的人不一样。
- **2** = 装配失败：配置无效（含对象存储那份翻不出来）、handlers 装不出来、`--worker-id` 打错、
  **索引客户端或对象存储客户端**开不出来。一次都没跑过的进程与跑坏了的进程不是一回事，
  运维手册上它们是两节。

  「连不上」只在这一段成立**一半**（2026-12-11 本机真跑实测）：`build_sync_engine` 是惰性的
  （`create_engine` 不发 SQL，`open_connections` 也不 preflight），所以 MySQL 不可达**不**退 2，
  而是落进循环的故障预算——`--max-rounds 1` 退 **0** 且 `failures=1`，常驻跑最终退 **1**。
  刻意不加 preflight：一次失败的连接分不清「口令错」与「依赖还没起来」，preflight 只是退得更快；
  真正区分那两件事的是 `last_failure` 里的 1045 与 2003，那不是退出码能代答的。

**心跳默认关**（`--heartbeat` 才开）。理由写在 `heartbeat.py` 的两条取舍里，而今天恰好落在最坏
那一侧：`EMBED` 的单批超时在 `run_call` 层，**整作业没有总预算**，此时开心跳就是把「卡死一行
900 秒后被回收」换成「它永远卡在那儿且看起来活着」。开与关都必须注入的是**工厂**而不是
Session——`test_renewing_on_the_handlers_own_session_stays_invisible` 钉过：拿 handler 自己的
Session 续租是无效形状，改动停在未提交的事务里，对别的连接与回收器都不可见。

**未领 kind 必须点名**（启动一次、退出一次）。`claim_next_jobs` 的 `kinds` 直接取注册表的键集
（`runner.py` 口径 1），所以「有 handler 没注册」与「有 job 没 handler」这两种缺口的表现**完全相同
且都不报错**：那些 job 安静地 pending 着。这正是「导入莫名卡住」的形状，于是它写成一块
`## UNCLAIMED JOB KINDS` 的输出，并在 `tests/test_process_worker.py` 里按**数量**断言逐个在场
（不是「输出里含关键字」）。2026-12-13 步 K 起注册表是五格（PARSE / CHUNK / EMBED / INDEX /
ACL_RECOMPUTE = `JobKind` 六员里的五员），这块输出今天只剩一员：`REINDEX_ALL`，
且它连生产者都没有——所以那一行是**长期在场**的，读它的人别把它当成「等哪轮接线」的提示。

**注册到五格带来的新事实：`make worker` 一启动就会吃历史 pending。** 此前那三格在表外，
隔离栈与评测种子灌下的 PARSE / CHUNK / INDEX 行不会被领走；现在它们会，且 PARSE 与 CHUNK
真去对象存储取原件。上线前清点 `ingest_job` 是必做动作，写在
`docs/progress/p6-round2-readings.md` 的「上线前动作」里
（本入口不提供「只跑某一类 kind」的旗标——那会把 `claim` 的谓词变成第二个真值源）。

**账目走 `sink_for`，drift 走普通结构化日志**。六类事件名是要进采集查询的对外形状，
「作业快照与现数不符」不是第七类账本——它既不是模型调用也不是权限同步，硬塞会让
`embed_batch` 那类事件长出一列对不上号的 `reason`。drift 的字段本来也随分支变化
（EMBED 侧给 `version_id`，ACL 侧给 `document_id`），它属于日志而不属于账本表。

能证到哪一步要说清：`tests/test_process_worker.py` 全在假 `run_worker` / 假 client /
内存 sink 上跑，验的是**装配与出口形状**（谁被调、传了什么标量、退出码怎么映）。
「进程真的连着 MySQL、Milvus 与对象存储跑通一条 job」不在其中——那是本机真跑清单要答的，
而「两个常驻 worker 并跑会不会互相抢行」仍归 `tests/test_workers_claim_mysql.py`。
"""

from __future__ import annotations

import argparse
import os
import signal
import socket
import sys
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from types import FrameType

from pymilvus import MilvusClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session
from structlog.typing import FilteringBoundLogger

from ..core.config import Settings, get_settings
from ..core.db_sync import build_session_factory, build_sync_engine
from ..core.errors import AppError
from ..core.logging import get_logger, setup_logging
from ..core.observability import EventName, sink_for
from ..db.models.enums import JobKind
from ..llm.breaker import CircuitBreaker
from ..llm.embeddings import BailianEmbedder, BatchReport
from ..llm.wiring import (
    breaker_policy_from_settings,
    embedding_retry_policy_from_settings,
    embedding_spec_from_settings,
)
from ..services import storage as object_storage
from ..services.chunking import ChunkConfig
from ..services.indexing.acl_sync import AclSyncResult
from ..services.parsing import ParseLimits
from ..services.storage import ObjectStorage, ObjectStoreConfig
from ..vectorstore.client import open_client
from ..workers.checks import WORKER_ID_MAX_LENGTH, require_worker_id
from ..workers.heartbeat import SessionFactory
from ..workers.hop_acl import build_acl_recompute_handler
from ..workers.hop_chunk import build_chunk_handler
from ..workers.hop_embed import build_embed_handler
from ..workers.hop_index import build_index_handler
from ..workers.hop_parse import build_parse_handler
from ..workers.loop import LoopStop, LoopSummary, run_worker
from ..workers.runner import JobHandler, unhandled_kinds

logger = get_logger(__name__)

__all__ = [
    "EXIT_GREEN",
    "EXIT_UNAVAILABLE",
    "EXIT_UNHEALTHY",
    "Connections",
    "StopChannel",
    "WorkerArgs",
    "build_handlers",
    "build_sinks",
    "default_worker_id",
    "exit_code_for",
    "main",
    "open_connections",
    "parse_args",
    "render_unclaimed",
]

#: 退出码三态。字面值是给编排器与 shell 读的，不是内部枚举——改数值等于改部署手册。
EXIT_GREEN = 0
EXIT_UNHEALTHY = 1
EXIT_UNAVAILABLE = 2

#: 要接的两个信号。SIGHUP 刻意不接：终端关闭与「运维要它退出」是两件事，
#: 前者该由进程被内核收掉处理，把它翻成一次优雅退出会让日志里出现一句没发生过的 `stopped`。
_STOP_SIGNALS: tuple[signal.Signals, ...] = (signal.SIGINT, signal.SIGTERM)

#: 未领 kind 那一段输出的标题前缀。与 `reconcile_index` 的 `## VERDICT` 同族：
#: 一块人无法在扫日志时忽略的 header，而不是一条 `logger.info`。
UNCLAIMED_HEADER = "## UNCLAIMED JOB KINDS"


@dataclass(frozen=True, slots=True)
class WorkerArgs:
    """命令行翻出来的三个决定。全是标量，且都是**运维真会敲**的。

    没有 `idle_poll_seconds` 一类旋钮是刻意的：那几个间隔在 `loop.py` 里与租期成比例校验
    （`RECLAIM_CADENCE_TO_LEASE_RATIO`），暴露在命令行就等于让人能构造出一个过不了校验的
    组合，而那句报错的形状是「参数不对」，不是「这个旗标不该敲」。
    """

    worker_id: str
    max_rounds: int | None = None
    heartbeat: bool = False


def default_worker_id() -> str:
    """`<hostname>-<pid>`，超宽时只截主机名段。

    主机名截断而 pid **永不截**：区分两个持有者的正是 pid 那一段。截它才会造出两个同名
    worker，而 `renew` / `settle` / `reclaim_stale` 全靠 `locked_by` 认持有者——两个进程同名
    意味着 A 可以把 B 正在跑的 job 判成自己的终态（`workers` 那节记的僵尸 worker 形状）。
    截断会留一条 warning：与 `x-request-id` 那条「截断等于让两批审计行并成一行」不同，
    这里被截的是**我们自己生成**的默认值，且运维有 `--worker-id` 可以显式接管。

    `--worker-id` 走的是另一套处置（`parse_args` 里的 `require_worker_id`）：显式给的值是
    一次「这名字唯一」的声明，我们无权替它改写，超宽就报错退出 2。
    """
    tail = f"-{os.getpid()}"
    host = socket.gethostname().strip() or "worker"
    keep = WORKER_ID_MAX_LENGTH - len(tail)
    if len(host) > keep:
        logger.warning(
            "worker_id_truncated",
            host_chars=len(host),
            kept_chars=keep,
            hint="传 --worker-id 显式指定",
        )
        host = host[:keep]
    return f"{host}{tail}"


def parse_args(argv: Sequence[str] | None = None) -> WorkerArgs:
    """旗标解析。次序仍是**旗标 → 配置 → 连接**：打错一个字母就去查数据库，
    是把人支到错的那一侧（`reconcile_index` 同一口径）。
    """
    parser = argparse.ArgumentParser(
        prog="python -m kb.processes.worker",
        description="任务队列的常驻 worker：领取 ingest_job 并跑掉",
    )
    parser.add_argument(
        "--worker-id",
        default=None,
        help=(
            "写进 ingest_job.locked_by 的标识，缺省 <hostname>-<pid>"
            f"（上限 {WORKER_ID_MAX_LENGTH} 字符）"
        ),
    )
    parser.add_argument(
        "--max-rounds",
        type=int,
        default=None,
        help="跑满就退（一次性维护与本机验收用），缺省为常驻",
    )
    parser.add_argument(
        "--heartbeat",
        action="store_true",
        help="每条 job 另开一条连接续租。作业没有总预算时不要开，理由见模块 docstring",
    )
    namespace = parser.parse_args(list(argv) if argv is not None else None)
    raw = namespace.worker_id if namespace.worker_id is not None else default_worker_id()
    return WorkerArgs(
        # 入口就验，不等 `run_worker`：坏 worker_id 的报错应当发生在连上库之前
        worker_id=require_worker_id(raw),
        max_rounds=namespace.max_rounds,
        heartbeat=bool(namespace.heartbeat),
    )


@dataclass(frozen=True, slots=True)
class Sinks:
    """两个账本 sink + 一条 drift 痕。字段类型就是两个 builder 注入位的类型。

    做成一个值对象而不是让 `build_handlers` 自己调三次 `sink_for`，是为了让「事件名绑在
    工厂上」这条在入口也成立：调用点只剩「把对象交给它」，把引用丢弃发成答案账那种
    类型合法、采集侧才发现的错法在结构上不存在（`observability.sink_for` 的立意）。
    """

    embed: Callable[[BatchReport], None]
    acl: Callable[[AclSyncResult], None]
    drift: Callable[[Mapping[str, object]], None]


def build_sinks(*, event_logger: FilteringBoundLogger | None = None) -> Sinks:
    """造三个回调。`event_logger=None` 时由发射器用它自己那条链（默认路径）。

    `drift` 走 `logger.warning` 而不是 `sink_for`：见模块 docstring 最后一条。它的字段
    由 `handlers._report_drift` 在构造那一刻就摊平成标量了，这里不再翻译一遍——
    第二次 `str()` 会把「这个值本来是不是标量」这条判据从两个产账点之间抹掉。
    """

    def log_drift(fields: Mapping[str, object]) -> None:
        logger.warning("job_drift", **fields)

    return Sinks(
        embed=sink_for(EventName.EMBED_BATCH, logger=event_logger),
        acl=sink_for(EventName.ACL_SYNC, logger=event_logger),
        drift=log_drift,
    )


def build_handlers(
    settings: Settings,
    *,
    client: MilvusClient,
    store: ObjectStorage,
    bucket: str,
    sinks: Sinks,
) -> dict[JobKind, JobHandler]:
    """装出注册表里的**五格**（2026-12-13 步 K）。导入链只剩 `REINDEX_ALL` 无 handler。

    **只传标量与已翻好的配置对象**——`workers/` 不得 import `Settings` 是那道 AST 门禁，
    翻标的动作只发生在这里一处。`ParseLimits.from_settings` / `ChunkConfig.from_settings`
    是同一件事的另一种形状：它们收 Settings、返回不可变值对象，翻译点仍在入口。

    `bucket` 与 `store` 只给真读对象存储的两跳（PARSE / CHUNK）。INDEX 一格连 `client` 都不收
    （`workers/hop_index.py` 的设计声明，由 `tests/test_workers_index.py` 钉住形状），
    顺手把三个参数都喂给它是「接线员觉得对称」的典型产物：多给的那两个从此没人读，
    而哪天激活真需要读桶时，签名已经在那里骗人了。

    `bucket` 必须由调用方给，且**取 `Connections.store_bucket` 而不是 `settings.s3_bucket`**：
    桶名口径的唯一来源是 `ObjectStoreConfig.from_settings`（它会做 S3 规则校验与规整），
    两处各读一次迟早漂——漂了的表现是 PARSE 去一个不存在的那个桶里取原件，报「对象不存在」，
    看图的人以为文件被删了。

    `collection` 取 `settings.milvus_collection`，`embedding_model` / `embedding_dim` 取
    `embedding_spec_from_settings(settings)` 的 `.model` / `.dim`——不是再读一次
    `settings.embedding_model`。`EmbeddingSpec.__post_init__` 是「声明维度与实际回来的向量
    长度是否一致」这条判据的唯一探测器（`wiring.py` 明写它不预先清洗），绕开 spec 取值
    就等于让声明与校验分叉成两处。CHUNK 那一格也拿 `spec.model`：它写进 `chunk.embedding_model`
    列，与 EMBED 声明的不是一个来源时对账会在烧完 embedding 之后才 409。

    `breaker` 只给 EMBED：熔断是**进程内**状态（`CircuitBreaker` 非分布式），而任何**常驻进程**
    才是它有意义的生命期（HTTP 应用进程 2026-12-21 起也装了一张，见 `main.create_app`；
    一次性通路上一枚 breaker 与没有等价）——一次导入会连着跑几十条 EMBED，
    没有它每条都重新捶一遍上游。
    构造点只能在入口，因为 `workers/` 不得 import `Settings`，而策略全在 `Settings` 里。

    ACL_RECOMPUTE 侧不传 `breaker` / `retry`：那条通路是索引写与 MySQL 对齐写，
    不走上游模型，`build_acl_recompute_handler` 的签名里就没有这两个参数。

    三个内容 hop（PARSE / CHUNK / INDEX）只接 `on_drift`，**没有 report 面**：`Sinks` 里那两个
    账本事件名（`embed_batch` / `acl_sync`）是对外可查询的形状，重解析痕与切分留痕不是第七类账本
    （见模块 docstring 末段）。给它们补一个 `on_report` 就等于把日志族塞进账本表。
    """
    spec = embedding_spec_from_settings(settings)
    embedder = BailianEmbedder(
        api_key=settings.require_dashscope_key(),
        base_url=settings.dashscope_base_url,
        spec=spec,
    )
    return {
        JobKind.PARSE: build_parse_handler(
            client=store,
            bucket=bucket,
            limits=ParseLimits.from_settings(settings),
            on_drift=sinks.drift,
        ),
        JobKind.CHUNK: build_chunk_handler(
            client=store,
            embedding_model=spec.model,
            config=ChunkConfig.from_settings(settings),
            on_drift=sinks.drift,
        ),
        JobKind.EMBED: build_embed_handler(
            client=client,
            embedder=embedder,
            retry=embedding_retry_policy_from_settings(settings),
            collection=settings.milvus_collection,
            embedding_model=spec.model,
            embedding_dim=spec.dim,
            breaker=CircuitBreaker(breaker_policy_from_settings(settings)),
            on_report=sinks.embed,
            on_drift=sinks.drift,
        ),
        JobKind.INDEX: build_index_handler(on_drift=sinks.drift),
        JobKind.ACL_RECOMPUTE: build_acl_recompute_handler(
            client=client,
            collection=settings.milvus_collection,
            on_report=sinks.acl,
            on_drift=sinks.drift,
        ),
    }


@dataclass(frozen=True, slots=True)
class Connections:
    """进程级的外部资源。四个字段都要**具名**取，理由各不相同。

    不用四元组：`session_factory` 之外有三个都是客户端对象，位置写反（把索引客户端与存储
    客户端互换）不报错也不改变类型，只有到第一次真调用才炸——而那次调用在 worker 里是
    某条 PARSE 作业，报错会指向 handler 而不是装配根。

    `store_bucket` 取的是**桶名字符串**而不是整个 `ObjectStoreConfig`：作业期唯一需要的是
    `RawLocation.bucket`（`document` 表没有桶名列，见 `tests/test_storage_raw_store.py`），
    而把 config 传下去等于让每个持有者都摸得到凭据字段。
    """

    session_factory: SessionFactory
    index_client: MilvusClient
    store_client: ObjectStorage
    store_bucket: str


@contextmanager
def open_connections(
    settings: Settings,
    store_config: ObjectStoreConfig,
) -> Iterator[Connections]:
    """开三样外部资源（MySQL 引擎、索引客户端、对象存储客户端），退出时**逆序**释放。

    索引那个 `open_client` 每次调用都新建一个客户端（事实 10），所以这个 contextmanager 的
    存活期就是三个客户端的存活期——常驻进程里只开一次，不是每条 job 一个。

    用 `ExitStack` 而不是两段 `finally`，靠的是它的三条性质，逐条都是手写版本给不了的：

    1. **后开的先关**（LIFO）。引擎最先建、最后 dispose，`Session` 才可能在释放前还回连接。
    2. **某个清理抛错不会跳过后面的**。写成 `finally: a.close(); b.dispose()` 时，`a.close()`
       一抛，`b.dispose()` 那一行根本不会执行——一次退出期的连接池异常就变成永久泄漏。
    3. **中途开不出来就把已经开掉的部分退掉**。`object_storage.open_client` 抛错时引擎与索引
       客户端都在栈上，`close()` 会把它们收走；手写版本要为每个新资源补一对
       `except BaseException: 前面全部释放; raise`，加第三个资源就漏一处。

    两个 `open_client` 同名不同物（索引那个在 `vectorstore/client.py`，存储那个在
    `services/storage/`），所以后者一律带 `object_storage.` 前缀取——与 `vectorize.py` 里
    `vc.` / `vs.` 是同一套写法。存储那个还有一条要记住：**它不发请求**（`s3.py` 文件头），
    挂进装配里因此不构成「启动时验过对象存储可用」，那句话只能在真打一发请求之后主张。
    对象存储也**不进** `/readyz`：它只在写路径上，判成 degraded 会让一次上传故障把一批查询正常的
    实例摘出流量池（判据见 `api/health.py:readiness`）。worker 这一侧不必补那一项——它自己就在
    写路径上，配置翻不出来时装配直接退 2，真打请求才暴露的故障则进循环的失败账。
    """
    stack = ExitStack()
    try:
        engine: Engine = build_sync_engine(settings)
        stack.callback(engine.dispose)
        index_client = open_client(settings)
        stack.callback(index_client.close)
        store_client = object_storage.open_client(store_config)
        stack.callback(object_storage.close_client, store_client)
        session_factory = build_session_factory(engine)
    except BaseException:
        stack.close()
        raise

    try:
        yield Connections(
            session_factory=session_factory,
            index_client=index_client,
            store_client=store_client,
            store_bucket=store_config.bucket,
        )
    finally:
        stack.close()


class StopChannel:
    """一个 Event 同时回答「该退了吗」与「还要睡吗」。

    信号处理器里**只做 `set`**：那是 Python 里唯一可靠的异步安全动作。抛异常会被解释器
    吞掉，写日志会在被中断的那把锁上死锁——两者都表现为「SIGTERM 没反应」，
    于是运维只能 kill -9，而那条 job 就留在 running 里等租约超时。
    """

    def __init__(self) -> None:
        self._event = threading.Event()

    def request_stop(self, signum: int, frame: FrameType | None) -> None:  # noqa: ARG002 - 信号处理器的固定签名
        self._event.set()

    def should_stop(self) -> bool:
        return self._event.is_set()

    def sleep(self, seconds: float) -> None:
        """`Event.wait` 的包装：被 stop 打断时立刻返回，不等满间隔。

        返回值刻意丢掉（`Event.wait` 回的是「是不是被 set 唤醒的」）。循环层的口径是
        「睡完之后再读一次 `should_stop`」，多一个真值来源就会与 `should_stop` 迟早互相矛盾。
        """
        self._event.wait(seconds)


@contextmanager
def handled_signals(channel: StopChannel) -> Iterator[None]:
    """把 `channel.request_stop` 装到两个信号上，退出时逐个**还原**。

    还原不是礼节：`signal.signal` 是进程全局的。测试里跑一次 `main` 而不还原，SIGINT 就
    永久交给了一个早已报废的 Event——之后终端 Ctrl-C 打断的是 pytest 自己的处理器与否，
    取决于它当时有没有装过，而不是你想不想停。

    只能在主线程调用（非主线程时 `signal.signal` 抛 `ValueError`）。这不是限制而是事实：
    Python 只允许主线程收信号，所以「把 worker 塞进某个线程池里跑」这个形状压根不成立，
    要嵌进别的进程就自己传 `should_stop` 给 `run_worker`。
    """
    previous = {number: signal.getsignal(number) for number in _STOP_SIGNALS}
    for number in _STOP_SIGNALS:
        signal.signal(number, channel.request_stop)
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def render_unclaimed(kinds: Sequence[JobKind]) -> str:
    """未领 kind 的那一段文本。启动与退出各打一次，内容是同一份判据。

    写成纯函数（返回串而不是直接打印）是为了让「点名了几员」可断言——按数量断，
    不是「输出里含 REINDEX_ALL」。删掉这一行输出（变异复验 M7）会让三件事一起消失：
    标题里的计数、那几行 kind、以及那句「不会被领走」。

    文案刻意**不写具体是哪个链路**：2026-12-13 步 K 之前这里指着「导入链路今天正卡在这里」，
    注册到五格以后那句话就成了假话，而假话比空着一行更难查。现在这一段的含义随 `kinds` 变，
    今天到场的是 `REINDEX_ALL`——它连生产者都没有，所以这块输出对它是**长期在场**的，
    不是「等哪一轮接线」的提示。
    """
    if not kinds:
        return f"{UNCLAIMED_HEADER} (0)\n  全部 kind 都有 handler\n"
    lines = [
        f"{UNCLAIMED_HEADER} ({len(kinds)})",
        "  这些 kind 没有 handler：它们的 job 不会被领走，也不会报错，",
        "  会一直 pending 到有人注册为止。",
    ]
    lines += [f"  - {kind.value}" for kind in kinds]
    return "\n".join(lines) + "\n"


def exit_code_for(summary: LoopSummary) -> int:
    """`LoopSummary` → 退出码。**只读 `stop_reason`**，不读计数。

    按「有没有 failed」判会把一次正常的重放（坏 job 被结算成 failed、队列继续推进）报成
    进程故障，编排器就会重启一个完全健康的 worker，而重启次数曲线恰好掩盖真故障。
    `aborted` 同理不读：`LeaseLostError` 是常规竞争结果（`loop.py` 第 4 条）。
    """
    if summary.stop_reason is LoopStop.FAILURES_EXHAUSTED:
        return EXIT_UNHEALTHY
    return EXIT_GREEN


def _describe(exc: BaseException) -> str:
    """装配失败的话术。非 `AppError` **只取类型名**（抄 `reconcile_index` 的判据）。

    pymysql 的原文里躺着 `'kbadmin'@'10.0.0.3' (using password: YES)`，而这一行会被贴进工单。
    `AppError.detail` 也不透传：它按设计只进日志。
    """
    if isinstance(exc, AppError):
        return f"{type(exc).__name__}：{exc.message}"
    return type(exc).__name__


def main(argv: Sequence[str] | None = None) -> int:
    """跑一个常驻 worker。返回退出码，**不调 `sys.exit`**（`__main__` 那句才转交）。

    次序是旗标 → 配置 → 连接 → 装配 → 循环，每一段的失败都退 2 并写一行原因到 stderr；
    只有真的跑过循环之后才可能拿到 0 或 1。

    「连接」段兜的是**索引**与**对象存储**两个客户端（`open_client` 真建连接），MySQL 那一路是
    惰性的：库不可达时装配成功，失败发生在循环里，于是 `--max-rounds` 到点会退 **0** 而不是 2。
    读退出码的人要配 `failures` 与 `last_failure` 一起看，别把「退 0」读成「库是通的」。

    资源的作用域与循环的作用域**必须交叠**：`Connections` 在 `run_worker` 返回之前不能释放，
    否则 handler 拿到的是一批已关的客户端（形状见 `tests/test_process_worker.py` 里那条
    「循环跑的时候三样都还开着」）。所以两个 `with` 是套着的而不是并排的。
    """
    try:
        args = parse_args(argv)
    except ValueError as exc:
        # argparse 自己的错走 SystemExit（也是 2），到这里的一律是 `require_worker_id`
        sys.stderr.write(f"旗标无效：{exc}\n")
        return EXIT_UNAVAILABLE

    try:
        settings = get_settings()
    except Exception as exc:
        sys.stderr.write(f"配置无效：{_describe(exc)}\n")
        return EXIT_UNAVAILABLE

    # 对象存储的配置翻译也归「配置」段，且排在 `setup_logging` 之前：所有配置类失败都要在日志
    # 装好之前落到 stderr，否则一次坏配置只剩一行 JSON 让人去翻等级。
    # 这一行带原文而上面那行不带，判据是**报错里回显的是什么**：`ObjectStoreConfig` 只回显
    # endpoint / 桶名与凭据的**字节长度**（`_validate_credentials` 刻意不打串），所以原文可行动；
    # pydantic 的 `ValidationError` 会回显提交值，那一路仍只取类型名（`_describe` 的口径）。
    try:
        store_config = ObjectStoreConfig.from_settings(settings)
    except Exception as exc:
        sys.stderr.write(f"配置无效：对象存储：{type(exc).__name__}：{exc}\n")
        return EXIT_UNAVAILABLE

    # P5 记的那条债在这一行销账：发射器此前没有入口，`setup_logging` 在 worker 进程里
    # 根本没人调用，而 structlog 未 configure 时默认阈值是 WARNING——`emit` 的账会被静默丢弃。
    setup_logging(settings.log_level)
    logger.info(
        "worker_starting",
        worker_id=args.worker_id,
        env=settings.app_env,
        milvus_target=settings.milvus_target,
        max_rounds=args.max_rounds if args.max_rounds is not None else "unbounded",
        heartbeat=args.heartbeat,
    )

    # 这个栈必须**罩住循环**：`open_connections` 在自己的 `with` 退出时就释放三样资源，而 handler
    # 是在循环里被调用的。写成「连接段与循环段并排的两个 with」就是 P6 第二轮探查抓出来的那个作用域
    # 错——装配成功、循环里拿到已关的客户端，形状与「上游坏了」无法区分。
    with ExitStack() as stack:
        try:
            conns = stack.enter_context(open_connections(settings, store_config))
            handlers = build_handlers(
                settings,
                client=conns.index_client,
                store=conns.store_client,
                bucket=conns.store_bucket,
                sinks=build_sinks(),
            )
        except Exception as exc:
            # 从 with 里 `return` 照样解栈，所以「配置阶段之后才失败就不释放」这个形状不成立
            sys.stderr.write(f"连接不可用：{_describe(exc)}\n")
            return EXIT_UNAVAILABLE

        sys.stdout.write(render_unclaimed(unhandled_kinds(handlers)))

        channel = StopChannel()
        session: Session = conns.session_factory()
        try:
            with handled_signals(channel):
                summary = run_worker(
                    session,
                    worker_id=args.worker_id,
                    handlers=handlers,
                    sleeper=channel.sleep,
                    should_stop=channel.should_stop,
                    max_rounds=args.max_rounds,
                    # 心跳要的是**工厂**：每拍一个新 Session，且提交在另一条连接上
                    heartbeat_session_factory=conns.session_factory if args.heartbeat else None,
                )
        finally:
            session.close()

    sys.stdout.write(render_unclaimed(summary.unhandled))
    logger.info(
        "worker_stopped",
        worker_id=args.worker_id,
        stop_reason=summary.stop_reason.value,
        rounds=summary.rounds,
        claimed=summary.claimed,
        succeeded=summary.succeeded,
        failed=summary.failed,
        reclaimed=summary.reclaimed,
        aborted=summary.aborted,
        failures=summary.failures,
        last_failure=summary.last_failure or "",
    )
    if summary.error is not None:
        logger.error("worker_failure_budget", error=_describe(summary.error))
    return exit_code_for(summary)


if __name__ == "__main__":
    raise SystemExit(main())
