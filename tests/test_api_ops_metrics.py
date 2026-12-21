"""运维快照端点的 HTTP 面：一枚只读端点、一道角色闸、五区键集、三态计数。

**证明范围**：SQLite 文件库 + `TestClient`，`IDENTITY_SOURCE=trusted_headers`。真 MySQL 那一档
（`ingest_job.status` 上的枚举脏值被 `mysql.ENUM` **静默折成空串**之后 `unrecognized_status_rows`
还数不数得到它）在 `tests/test_api_ops_metrics_mysql.py`，本文件对那一档一个字都不证
（规矩 11 / 13 / 24）。`_enumerated` 的 docstring 把逐格读数点名给那一份，本文件只兑现它点名的
另一半：「枚举行按声明序且零计数档在场」与「认不出的值只进计数不回显」。

`src/kb/services/ops/reads.py`、`src/kb/services/acl/guards.py`、`docs/api.md`
三处**先于本文件存在**地点名了它：`_QUEUE_STATUSES` 的对拍锚、`unrecognized_status_rows`
那一行按函数名点的 `test_the_status_buckets_cover_every_job_status`、以及
「不够格的人 403 且八张表一次都没被读」那条
承重判据。**写这份文件之前那三处点名全是空头支票——这不是事后补的射程，是兑现欠账。**

与 `tests/test_api_audit.py` 同族（同为只读端点 + 一枚角色闸 + 同一条 `before_cursor_execute` 量具）
而**没有**分页、游标与 `meta`：本端点唯一的入参是 `window_hours`。承重发的形状因此逐字同形——
它必须自带正对照，否则「量具一条语句都没收到」也是绿。**变异复验已量（2026-12-21）**：摘掉服务层
第一句那句 `require_ops_reader` 后**只有角色那一族五发红**（承重发点名在内），其余各发**全绿**——
越权恰恰是形状与计数断言看不见的那一半，所以「五发红」不是冗余而是同一道闸的五种取样。
（那句读数当时记的是「其余四十发」，本文件此后加了发的数**由现量给**而不是抄那句：
`uv run pytest tests/test_api_ops_metrics.py --collect-only -q --no-cov` 末行。）

十一族断言各自挡的都是「看起来更简单的另一种写法」：

1. **路由与信封**：只有这一枚 GET；成功体恰两键，响应体里没有 `total` 也没有 `meta`。挡的是
   「顺手把审计那一族的分页抄过来」——`api/ops.py` 口径四说 `meta` 键全集仍由
   `tests/test_frontend_stub_contract.py` 反向守着，这里钉的是本端点今天一枚都不发。
2. **五区键集逐个点名**：四区键集在本文件里按字面重写，不用 `dataclasses.asdict` 对 `asdict`。
   挡的是「渲染函数改成 `asdict(zone)` 就少写二十行」——那一改会把 tuple 漏进 JSON，
   并把「服务层多取一列」静默变成「对外多承诺一列」。
3. **角色闸（承重）**：五档角色逐个取样；不够格者 403 且八张表**一次都没被读**；正对照里八张
   **一张不少**。另钉三条边界：查无此人与跨租户走的是身份层那句（与 ops 那句**不同句**，
   两句话都不许被顶替）、脏 `role` 是 403 而不是 500、缺头是 401 而不是 403。
4. **租户是本端点唯一的坐标**：另一租户的 `auditor` 拿到 200 而账面全零——「同角色、不同租户」
   必须是「读得到但没东西读」而不是 403，否则这枚端点就成了别租户的探针。
5. **窗口只折第③④区**：一条三十天前的 pending 作业仍在第①区计数，一条三十天前的答案不在第③区。
   挡的是「给五个区都加同一个 `created_at >= window_start`」——那恰好把运维最想看的积压抹掉。
6. **两种计数次序**：枚举行按声明序（含零计数档），开放集按 `(-count, key)`。挡的是把两族
   「统一」成一个函数——那会同时抹掉「新增一档看得见」与「并列时有确定次序」两件事。
7. **`unrecognized` 的三态**：`0`（一条脏值都没有）、`1`（数到了）、`null`（这一集不适用）在响应上
   必须可区分。脏值**不回显**：把库里一个手改的值原样交给界面，等于让运维文案跟着数据漂移。
8. **缺证据显式成格**：`null` 与 `0` 在分位数、`oldest_pending_at`、`unrecognized` 三处各自成立，
   且 `latency_samples == answers - latency_missing` 是**两条独立的读**而不是同一条的两次渲染。
9. **有界读读满即抛**：`MAX_OPS_LATENCY_ROWS + 1` 行答案 → 422 且**没有** `meta.problems`。
   挡的是「加个 `LIMIT` 悄悄截断」——那是本出口最像真话的一种假话（`api/ops.py` 口径四）。
10. **两支不同码与零提交点**：HTTP 侧越界 422 带 `problems`，服务层「类型不对」抛裸 `ValueError`
    （⇒500）而「取值越界」抛 `ValidationError`（⇒422），两支不互相顶替（规矩 10）；端点侧按
    调用式扫零角色闸、整条读路零 `commit`。
11. **第⑤区读的是本进程那枚熔断器，而读它不许有副作用**：AST 钉端点传下去的值必须是
    `request.app.state.breaker`——挡「端点里每请求现造一枚」（那条不报错，只是永远数不到桶）；
    另发把冷却配到 1 毫秒、跳闸后连刷三次页面，断桶渲染成 `half_open` 而半开探测额度一枚没烧——
    挡「用 `allow()` 实现快照」（那是读端把线上行为改了，而任何日志里都看不见，规矩 10）；
    再一发打的是**直调 `read_ops_snapshot` 而不传**那一支（`False` + 空桶）——格 10 接线后 HTTP
    恒传非 `None`，那一支从此只有直调方走得到，所以「`false` 留给直调」这句话必须有执行者，
    不能只活在 `docs/api.md` 与两份口径里（它当初正是这样漏掉一行覆盖的）。

`window_hours` 两枚边界、行数上界、五区键集、熔断桶键集与那句拒人话术在本文件里**按字面值重写
一遍**，不引用被测模块的常量——引用它就等于让「常量写错」与「用例跟着一起错」互相印证；
代价由 `test_the_frozen_literals_still_match_the_source` 偿还，那一发同时钉住
「本文件的八张表名仍对得上 `Base.metadata` 里的真表」，否则第 3 族那条负断言会在某次改名后
静默变成空转。
"""

from __future__ import annotations

import ast
import json
import time
from collections.abc import Iterator, Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from sqlalchemy import create_engine, event, func, insert, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
import roster_support as rs
from kb.api import ops as ops_module
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.db.base import Base
from kb.db.models import (
    CLAIM_TIMEOUT_SECONDS,
    AuditLog,
    Document,
    DocumentVersion,
    IngestJob,
    KnowledgeBase,
    QaMessage,
    QaSession,
    Tenant,
)
from kb.db.models.auth import UserSession
from kb.db.models.common import utc_now
from kb.db.models.enums import (
    DocumentStatus,
    JobKind,
    JobStatus,
    KnowledgeBaseStatus,
    MessageRole,
    VersionStatus,
)
from kb.llm.breaker import (
    FAILURE_GROUP_RATE_LIMIT,
    FAILURE_GROUP_SERVER,
    BreakerPolicy,
    CircuitBreaker,
)
from kb.main import create_app
from kb.services.acl import guards
from kb.services.auth.audit import LOGIN_ACTION, record_auth_event
from kb.services.ops import reads as ops_reads
from kb.services.ops.reads import ValidationError

_OPS_PATH = "/v1/ops/metrics"
_ROOT = Path(ops_module.__file__).resolve().parents[3]

#: 与 `services/ops/reads.py` 的三枚常量各抄一遍（理由见模块 docstring 末段）。
_DEFAULT_WINDOW_HOURS = 24
_MAX_WINDOW_HOURS = 168
_MAX_LATENCY_ROWS = 2000

#: 与 `acl/guards.py:_NOT_OPS_READER_MESSAGE` 逐字同串。**话术是对外契约**，改它等于改客户端
#: 看到的分支，所以这里是字面值而不是 import。
_NOT_OPS_READER_MESSAGE = "该用户无权查看运维指标"
#: 身份层那句（`services/retrieval/principals.py`）：必须与上面那句**不同句**，否则「这个人不存在」
#: 与「这个人存在但无权」在响应上同形，而两者的修复动作完全不同。
_UNKNOWN_USER_MESSAGE = "用户不存在或不属于当前租户"

#: ops 读端碰的八张表，逐字抄自 `services/ops/reads.py` 的模块头。它们是量具的名单，
#: 而「名单还对不对」由 `test_the_frozen_literals_still_match_the_source` 对拍 `Base.metadata`。
_OPS_TABLES = (
    "ingest_job",
    "knowledge_base",
    "document",
    "document_version",
    "chunk",
    "qa_message",
    "audit_log",
    "user_session",
)

#: `data` 顶层七键，次序即渲染序（`_snapshot_body` 的键序是对外承诺的一部分）。
_DATA_KEYS = (
    "generated_at",
    "window_hours",
    "queue",
    "content",
    "answer",
    "activity",
    "upstream",
)
_QUEUE_KEYS = {
    "pending",
    "running",
    "succeeded",
    "failed",
    "canceled",
    "rejected",
    "unrecognized_status_rows",
    "by_kind",
    "deferred",
    "oldest_pending_at",
    "stale_running",
    "closed_in_window",
}
#: 六档状态字段名，与 `JobStatus` 成员全集在第 4 族里对拍（双向 + 到响应上的那一跳）。
_QUEUE_STATUS_FIELDS = {"pending", "running", "succeeded", "failed", "canceled", "rejected"}
_CONTENT_KEYS = {
    "knowledge_bases",
    "knowledge_base_soft_deleted",
    "documents",
    "document_soft_deleted",
    "versions",
    "active_versions",
    "chunk_rows",
    "chunk_visible_rows",
    "chunk_tokens_estimate",
}
_ANSWER_KEYS = {
    "questions",
    "answers",
    "degraded_answers",
    "refused_answers",
    "refusal_reasons",
    "latency_samples",
    "latency_missing",
    "latency_p50_ms",
    "latency_p95_ms",
    "latency_max_ms",
    "tokens_input",
    "tokens_output",
    "tokens_unaccounted",
    "degraded_codes",
    "degraded_codes_unreadable",
}
_ACTIVITY_KEYS = {"audit_rows", "audit_actions", "distinct_actors", "active_sessions"}
#: 熔断桶的键集：**不含 `opened_at`**（那是 `time.monotonic()` 的浮点，跨进程与跨重启无意义）。
_BUCKET_KEYS = {
    "model",
    "group",
    "state",
    "consecutive_failures",
    "total_calls",
    "probes_in_flight",
    "open_for_seconds",
}
#: 服务层内部用的墓碑桶名：它**不许**出现在对外响应里（第②族那条负断言）。
_SOFT_DELETED_WORD = "soft_deleted"

#: 四枚枚举的**声明序**（不是字母序、不是计数序）。
_JOB_KIND_ORDER = ("parse", "chunk", "embed", "index", "acl_recompute", "reindex_all")
_KB_STATUS_ORDER = ("active", "archived")
_DOCUMENT_STATUS_ORDER = ("draft", "active", "archived")
_VERSION_STATUS_ORDER = ("pending", "parsing", "indexing", "ready", "failed", "stale")

#: 脏枚举行用的值。**长度是承重的**：SQLite 上 `ingest_job.status` 是 `VARCHAR(9)`、`kind` 是
#: `VARCHAR(13)`（2026-12-21 现量 `PRAGMA table_info`），超宽的值会在**宽度**上而不是在「成员外」
#: 这一判据上失真，于是这一发就不再钉它要钉的那件事了。
_DIRTY_STATUS = "paused"
_DIRTY_KIND = "bogus"


class _Api:
    """文件库 SQLite + 名册世界 + 关掉的异常上抛 + 一条 SQL 监听。

    前三件事与 `tests/test_api_audit.py::_Api` 同（`def` 端点跑在 starlette 线程池，而
    `sqlite://` 内存库**每条连接是一个独立空库**，建表那次连接的内容线程池里看不到——症状是端点
    500 而不是「夹具选错了」；`raise_server_exceptions=False` 才量得到 500 的生产形状）。
    第四件是本格独有的量具：「不够格的人根本没读那八张表」没有别的数据来源——
    `detail.gate` 只进日志不进响应体，而按日志断言会撞上一条既有事实
    （`core/logging.py` 配的是 `structlog.PrintLoggerFactory`，caplog 在本仓恒空）。

    `settings_kwargs` 是**覆盖口**而不是第二份配置：它在同一枚 `Settings(...)` 调用式里展开，
    所以构造期那道跨字段闸（规矩 23）照旧生效。它只为「必须经由配置才成立」的行为开
    （命名与 `test_api_chat.py::chat_settings` 一致，同一个概念在仓里只有一个名字）——
    第⑤区那发要用的是 `BREAKER_*`，那是生产 `create_app` 读的那几个数，不是替身。
    """

    def __init__(
        self,
        tmp_path: Path,
        settings_kwargs: Mapping[str, Any] | None = None,
    ) -> None:
        self.engine: Engine = create_engine(f"sqlite:///{tmp_path / 'ops.db'}")
        Base.metadata.create_all(self.engine)
        self.statements: list[str] = []
        event.listen(self.engine, "before_cursor_execute", self._note_statement)
        self.factory: sessionmaker[Session] = build_session_factory(self.engine)
        self.world = rs.seed_world(self.factory)
        self.app = create_app(
            Settings(
                _env_file=None,
                identity_source="trusted_headers",
                **(settings_kwargs or {}),
            ),
            session_factory=self.factory,
        )
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self._qa_id: int | None = None
        self._ordinal = 0
        self._seq = 0

    def _note_statement(self, *_listener_args: object) -> None:
        """只取第三枚位置参数（`statement`），签名理由与审计那份逐字同。"""
        self.statements.append(str(_listener_args[2]))

    def close(self) -> None:
        event.remove(self.engine, "before_cursor_execute", self._note_statement)
        self.engine.dispose()

    # ---------------------------------------------------------------- 发请求

    def headers(self, user_id: int, tenant_id: int | None = None) -> dict[str, str]:
        return {
            "x-tenant-id": str(tenant_id or self.world.tenant_id),
            "x-user-id": str(user_id),
        }

    def as_auditor(self) -> dict[str, str]:
        return self.headers(self.world.auditor_id)

    def watch(self) -> None:
        """从这一刻起计 SQL。夹具建世界时那批语句与本格无关。"""
        self.statements.clear()

    def ops_reads(self) -> set[str]:
        """收到的语句里命中了哪几张 ops 表。

        **命中即算、不分表**：`document` 是 `document_version` 的子串，所以「只命中 document」
        不能读成「只读了 document 表」。这里刻意不做分表计数——本档唯一用到的判据是
        「一个都没命中」与「八张全命中」，两者对子串重叠都不敏感。
        """
        return {name for name in _OPS_TABLES if any(name in s for s in self.statements)}

    # ---------------------------------------------------------------- 造前态

    def _slug(self) -> str:
        """自增短名：`uq_knowledge_base_tenant_slug` 要求同租户内唯一。"""
        self._seq += 1
        return f"ops-{self._seq}"

    def seed_auditor_in_other_tenant(self) -> int:
        """另一租户的一位 `auditor`：同角色、不同租户、读到空。"""
        with self.factory() as session:
            other = session.get(Tenant, self.world.other_tenant_id)
            assert other is not None
            abroad = f.make_user(session, other, "watcher-abroad", role="auditor")
            session.commit()
            return int(abroad.id)

    def seed_job(
        self,
        kind: str = JobKind.PARSE.value,
        status: str = JobStatus.PENDING.value,
        **columns: object,
    ) -> int:
        """一行作业。必填只有 `kind` / `status`（其余走列默认），故其余列一律可选。

        直构 ORM 对象而不是走工厂：`tests/factories.py` 至今没有 `make_job`，而 worker 那一族的
        测试也是直构（`tests/test_workers_claim.py`）。本档要造的正是「库里此刻有这个形状」——
        包括 `locked_at` 比整份租约更老这种生产写者不会主动造出的形状。
        """
        with self.factory() as session:
            job = IngestJob(
                tenant_id=self.world.tenant_id,
                kind=kind,  # type: ignore[arg-type]
                status=status,  # type: ignore[arg-type]
                **columns,  # type: ignore[arg-type]
            )
            session.add(job)
            session.commit()
            return int(job.id)

    def seed_kb(
        self, *, status: str = KnowledgeBaseStatus.ACTIVE.value, deleted: bool = False
    ) -> int:
        with self.factory() as session:
            tenant = session.get(Tenant, self.world.tenant_id)
            assert tenant is not None
            row = f.make_kb(
                session,
                tenant,
                self._slug(),
                status=status,  # type: ignore[arg-type]
                deleted_at=utc_now() if deleted else None,
            )
            session.commit()
            return int(row.id)

    def seed_document(
        self,
        kb_id: int,
        *,
        title: str = "报销制度",
        status: str = DocumentStatus.ACTIVE.value,
        **columns: object,
    ) -> int:
        with self.factory() as session:
            tenant = session.get(Tenant, self.world.tenant_id)
            kb = session.get(KnowledgeBase, kb_id)
            assert tenant is not None and kb is not None
            document = f.make_document(
                session,
                tenant,
                kb,
                title,
                status=status,
                **columns,  # type: ignore[arg-type]
            )
            session.commit()
            return int(document.id)

    def seed_version(
        self,
        document_id: int,
        *,
        version_no: int = 1,
        status: str = VersionStatus.READY.value,
        **columns: object,
    ) -> int:
        with self.factory() as session:
            tenant = session.get(Tenant, self.world.tenant_id)
            document = session.get(Document, document_id)
            assert tenant is not None and document is not None
            version = f.make_version(
                session,
                tenant,
                document,
                version_no,
                status=status,
                **columns,  # type: ignore[arg-type]
            )
            session.commit()
            return int(version.id)

    def seed_chunk(self, version_id: int, **columns: object) -> int:
        with self.factory() as session:
            tenant = session.get(Tenant, self.world.tenant_id)
            version = session.get(DocumentVersion, version_id)
            assert tenant is not None and version is not None
            chunk = f.make_chunk(session, tenant, version, **columns)  # type: ignore[arg-type]
            session.commit()
            return int(chunk.id)

    def _qa(self, session: Session) -> QaSession:
        """本夹具共用的一行会话，第一次用时才建（`qa_session` 不在 ops 读的八张表里）。"""
        if self._qa_id is None:
            tenant = session.get(Tenant, self.world.tenant_id)
            assert tenant is not None
            qa = f.make_qa_session(session, tenant, self.world.auditor_id, title="运维快照替身")
            self._qa_id = int(qa.id)
            return qa
        row = session.get(QaSession, self._qa_id)
        assert row is not None
        return row

    def seed_message(
        self,
        role: str = MessageRole.ASSISTANT.value,
        **columns: object,
    ) -> int:
        """一行消息，默认是**答案行**（第③区读的就是它）。

        序号由夹具自增：`uq_qa_message_session_ordinal` 会在重复序号上撞唯一键，而第 9 族要一次
        灌两千余行，让调用点自己数序号会把用例淹在簿记里。
        """
        with self.factory() as session:
            tenant = session.get(Tenant, self.world.tenant_id)
            assert tenant is not None
            qa = self._qa(session)
            self._ordinal += 1
            message = f.make_qa_message(
                session,
                tenant,
                qa,
                self._ordinal,
                role,
                **columns,  # type: ignore[arg-type]
            )
            session.commit()
            return int(message.id)

    def seed_many_messages(self, count: int) -> None:
        """一次 Core 批量插入 `count` 行答案：第 9 族要的前态规模不适合逐行 flush。

        走 `insert(QaMessage)` 的 executemany 而不是两千枚实体对象——这一格要量的只是
        「读端有没有悄悄截断」，不该把时间花在身份映射上。两枚 JSON 列**显式给值**而不是吃列默认：
        `degraded_codes` / `citations` 只有 Python 侧默认（MySQL 的 JSON 列写不了
        `server_default`），让夹具依赖「Core 插入会补列默认」这一条
        就等于把断言挂在量具自己身上。
        """
        with self.factory() as session:
            qa = self._qa(session)
            start = self._ordinal + 1
            session.execute(
                insert(QaMessage),
                [
                    {
                        "tenant_id": self.world.tenant_id,
                        "session_id": qa.id,
                        "ordinal": start + index,
                        "role": MessageRole.ASSISTANT.value,
                        "content": "差旅报销标准是什么？",
                        "degraded_codes": [],
                        "citations": [],
                        "latency_ms": 10 + index % 500,
                    }
                    for index in range(count)
                ],
            )
            session.commit()
            self._ordinal = start + count - 1

    def seed_audit(self, actor_id: int, action: str = LOGIN_ACTION) -> int:
        """走**真写者** `record_auth_event` 落一行（与审计那一档同一条理由：前态要可信）。"""
        with self.factory() as session:
            record_auth_event(
                session,
                tenant_id=self.world.tenant_id,
                actor_id=actor_id,
                action=action,
                request_id="req-ops-1",
                ip=None,
                user_agent=None,
                detail={"outcome": "ok"},
            )
            session.commit()
            newest = session.scalar(
                select(func.max(AuditLog.id)).where(AuditLog.tenant_id == self.world.tenant_id)
            )
            assert newest is not None
            return int(newest)

    def seed_session_row(
        self, *, user_id: int | None = None, revoked: bool = False, expired: bool = False
    ) -> int:
        """一行会话。**直构而不走 `services/auth/sessions.py`**：本档要的是三个时间形状并存
        （现役 / 已撤 / 自然到期），而签发通路只会造出第一种。
        """
        self._seq += 1
        with self.factory() as session:
            now = utc_now()
            row = UserSession(
                tenant_id=self.world.tenant_id,
                user_id=user_id or self.world.auditor_id,
                token_digest=f"{self._seq:064x}",
                csrf_token="csrf-ops",
                expires_at=now - timedelta(days=1) if expired else now + timedelta(days=1),
                revoked_at=now if revoked else None,
            )
            session.add(row)
            session.commit()
            return int(row.id)

    def set_column(self, table: str, row_id: int, column: str, value: object) -> None:
        """裸 SQL 改一列：造「库里此刻躺着这个形状」的唯一通路。

        表名与列名全是本文件里的字面常量，不来自用例输入。JSON 列传的是**已编码的 JSON 文本**
        （如 `'"oops"'`）而不是 Python 值——这一格要量的正是「库里存着一个非 list 的 JSON」。
        """
        with self.factory() as session:
            session.execute(
                text(f"UPDATE {table} SET {column} = :value WHERE id = :id"),
                {"value": value, "id": row_id},
            )
            session.commit()


@pytest.fixture
def api(tmp_path: Path) -> Iterator[_Api]:
    harness = _Api(tmp_path)
    try:
        yield harness
    finally:
        harness.close()


# ------------------------------------------------------------------ 取数助手


def _send(api: _Api, query: str = "", *, headers: dict[str, str] | None = None) -> Any:
    return api.client.get(
        _OPS_PATH + query,
        headers=headers if headers is not None else api.as_auditor(),
    )


def _data(response: Any) -> dict[str, Any]:
    return dict(response.json()["data"])


def _zone(response: Any, name: str) -> dict[str, Any]:
    return dict(_data(response)[name])


def _code(response: Any) -> str:
    return str(response.json()["error"]["code"])


def _message(response: Any) -> str:
    return str(response.json()["error"]["message"])


def _entries(tally: dict[str, Any]) -> list[tuple[str, int]]:
    return [(str(item["key"]), int(item["count"])) for item in tally["entries"]]


def _problem_fields(response: Any) -> set[str]:
    """pydantic 422 与服务层 422 的唯一分辨器（点分路径，如 `query.window_hours`）。"""
    meta = response.json().get("meta") or {}
    return {str(item["field"]) for item in meta.get("problems") or []}


def _ops_source() -> ast.Module:
    return ast.parse(Path(ops_module.__file__).read_text(encoding="utf-8"))


# ================================================== 一、路由、信封与五区键集


def _leaf_routes(app: FastAPI) -> set[tuple[str, str]]:
    """装配后的运行时路由树里的 `(方法, 路径)`。

    **必须递归**：fastapi 0.165.2 的 `include_router` 不扁平化，真路由挂在顶层 `_IncludedRouter`
    的 `original_router.routes` 里；只扫顶层会一枚都收不到，这一发就退成「空集合与空集合比」的
    假绿（同款 walker 在 `tests/test_api_docs.py` 的 `_leaf_api_routes`）。
    """
    found: set[tuple[str, str]] = set()

    def walk(routes: object) -> None:
        for route in routes if isinstance(routes, list) else []:
            if isinstance(route, APIRoute):
                for method in route.methods or ():
                    if method != "HEAD":
                        found.add((method, route.path))
            inner = getattr(getattr(route, "original_router", None), "routes", None)
            if inner:
                walk(inner)

    walk(app.routes)
    assert found, "一枚路由都没收到，量具在跟空集合比"
    return found


def test_the_router_mounts_exactly_the_one_read_endpoint(api: _Api) -> None:
    """运行时路由树与模块路由表两侧都只有一枚 GET：多挂一枚、漏挂一枚都在这里红。"""
    routes = _leaf_routes(api.app)
    assert ("GET", _OPS_PATH) in routes
    assert {key for key in routes if key[1].startswith("/v1/ops")} == {("GET", _OPS_PATH)}
    assert len(ops_module.router.routes) == 1


def test_the_success_envelope_is_success_and_data_only(api: _Api) -> None:
    """成功体恰 `{success, data}` 两键，且响应体里搜不到 `total` 也搜不到 `meta`。

    本端点不分页，因此没有任何游标可交（`api/ops.py` 口径四）。这一发挡的是「照抄审计那一族顺手
    补一枚 `meta`」——`meta` 键全集由 `tests/test_frontend_stub_contract.py` 反向守着，但那一守
    要等有人真加了键才生效，这里钉的是「今天一枚都不发」。
    """
    response = _send(api)
    assert response.status_code == 200
    body = dict(response.json())
    assert set(body) == {"success", "data"}
    assert body["success"] is True
    assert "total" not in json.dumps(body, ensure_ascii=False)
    assert "meta" not in json.dumps(body, ensure_ascii=False)


def test_the_data_carries_seven_zones_in_the_rendered_order(api: _Api) -> None:
    """七键**且带次序**：`list(data)` 与文档表次序全等，不只是集合相等。"""
    assert list(_data(_send(api))) == list(_DATA_KEYS)


def test_every_zone_publishes_exactly_the_documented_keys(api: _Api) -> None:
    """四区键集逐个对拍。

    用的是**逐字重抄的键集**而不是 `asdict`：渲染函数一旦改成 `asdict(zone)` 直出，键集会跟着
    服务层漂移，而形状测试若也用 `asdict` 就会跟着一起绿。
    """
    response = _send(api)
    assert set(_zone(response, "queue")) == _QUEUE_KEYS
    assert set(_zone(response, "content")) == _CONTENT_KEYS
    assert set(_zone(response, "answer")) == _ANSWER_KEYS
    assert set(_zone(response, "activity")) == _ACTIVITY_KEYS
    assert set(_zone(response, "upstream")) == {"instrumented", "buckets"}
    # entries 是数组不是对象：次序有语义，交给 JSON 对象就等于交给客户端的哈希序。
    assert isinstance(_zone(response, "queue")["by_kind"]["entries"], list)


def test_an_empty_tenant_is_200_and_not_404(api: _Api) -> None:
    """空库是 200 且五区齐：本端点没有坐标，「库里一条都没有」是它能给出的最完整的一个答案。

    `SUM()` 在空集上返回 NULL 已由服务层翻成 0，而分位数在无样本时是 `null` 不是 0——
    两种「空」在同一份响应里并存，正是这一发要钉的东西（规矩 10）。
    """
    response = _send(api)
    assert response.status_code == 200
    queue, content, answer, activity, upstream = (
        _zone(response, name) for name in ("queue", "content", "answer", "activity", "upstream")
    )
    assert queue["pending"] == 0
    assert queue["oldest_pending_at"] is None
    assert queue["unrecognized_status_rows"] == 0
    # 枚举行**零计数档在场**：空库上这一格不是 `[]` 而是「每一档都在、都是 0」，
    # 而界面据此说「今天没有 active 知识库」而不是「这一档不存在」。
    assert _entries(content["knowledge_bases"]) == [(key, 0) for key in _KB_STATUS_ORDER]
    assert content["chunk_rows"] == 0
    assert content["chunk_tokens_estimate"] == 0
    assert [key for key, _ in _entries(content["versions"])] == list(_VERSION_STATUS_ORDER)
    assert answer["answers"] == 0
    assert answer["latency_p50_ms"] is None
    assert answer["latency_p95_ms"] is None
    assert answer["latency_max_ms"] is None
    assert answer["latency_samples"] == 0
    assert _entries(answer["refusal_reasons"]) == []
    assert activity["audit_rows"] == 0
    assert activity["distinct_actors"] == 0
    assert activity["active_sessions"] == 0
    # 第⑤区在空库上是 `instrumented: True` + 空桶：前者说「本进程装配了熔断器」，后者说
    # 「它还没见过一次失败」。**这两件事不许互相顶替**（规矩 10）——把桶写空不等于上游没问题，
    # 而 `create_app` 装的正是本进程那枚（`api/ops.py` 口径二），所以旗标为真。
    assert upstream == {"instrumented": True, "buckets": []}


def test_the_timestamps_are_naive_utc_iso_strings(api: _Api) -> None:
    """`generated_at` 不带 `Z` 也不带 `+00:00`（库里存的就是裸值），界面只许走那一根管子。"""
    generated = str(_data(_send(api))["generated_at"])
    assert not generated.endswith("Z")
    assert "+00:00" not in generated
    assert datetime.fromisoformat(generated).tzinfo is None


# ================================================== 二、角色闸（承重）


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("auditor_id", 200),
        ("super_id", 200),
        ("admin_id", 403),
        ("dept_admin_id", 403),
        ("member_id", 403),
    ],
)
def test_exactly_two_roles_clear_the_ops_endpoint(api: _Api, role: str, expected: int) -> None:
    """五档角色逐个取样：放行集恰 `{auditor, super_admin}`。

    `kb_admin` 403 是本族唯一一枚「能改内容却看不见运维账」的读数。只放 `_ADMIN_ROLES`
    （把它「顺手统一」成管理面那一集合）在这里当场红。
    """
    response = _send(api, headers=api.headers(getattr(api.world, role)))
    assert response.status_code == expected, role


def test_an_insufficient_role_never_reads_the_eight_ops_tables(api: _Api) -> None:
    """**承重发**：不够格的人 403，且八张表一次都没被读；正对照里八张**一张不少**。

    这一发是本文件存在的理由——`api/ops.py` 口径三与 `guards.py:require_ops_reader` 两处都把它
    写成判据，而全仓在写本文件之前零处兑现。摘掉服务层第一句那道闸它**当场红**（2026-12-21 变异
    复验，退码 1 且红在断言而不是红在错误），与它同批红的另有角色那一族四发，其余四十发全绿。

    正对照排在本用例内而不是另开一发：负断言的可信度完全依赖「同一条量具确实收得到这八张表」，
    把它挪到别处就等于允许两半在不同前提下各自成立。
    """
    api.seed_kb()
    api.seed_job()
    api.seed_message(latency_ms=10)
    api.seed_audit(api.world.auditor_id)
    api.seed_session_row()

    for user_id in (api.world.admin_id, api.world.member_id, api.world.dept_admin_id):
        api.watch()
        response = _send(api, headers=api.headers(user_id))
        assert response.status_code == 403, user_id
        assert _code(response) == "permission_denied", user_id
        assert _message(response) == _NOT_OPS_READER_MESSAGE, user_id
        assert api.ops_reads() == set(), (user_id, api.ops_reads())

    api.watch()
    assert _send(api).status_code == 200
    assert api.ops_reads() == set(_OPS_TABLES), api.ops_reads()


def test_the_identity_refusal_and_the_gate_refusal_are_two_sentences(api: _Api) -> None:
    """查无此人与跨租户走身份层那句，与 ops 那句**不同句**，且同样不触库。

    两种成因（不存在 / 属于别的租户）在身份层**刻意同句**——能区分就等于交付一台用户名枚举器。
    但它们与「这个人存在、也看得见，只是无权」必须不同句：前者的出路是「查网关与名册」，
    后者的出路是「找管理员开角色」。并成一句就把两种修复动作塞进同一个格子（规矩 10）。
    """
    api.seed_kb()
    api.watch()
    missing = _send(api, headers=api.headers(999_999))
    assert missing.status_code == 403
    assert _message(missing) == _UNKNOWN_USER_MESSAGE

    foreign = _send(api, headers=api.headers(api.world.foreign_admin_id))
    assert foreign.status_code == 403
    assert _message(foreign) == _UNKNOWN_USER_MESSAGE
    assert _message(foreign) != _NOT_OPS_READER_MESSAGE
    assert api.ops_reads() == set(), api.ops_reads()


def test_a_dirty_role_fails_closed_instead_of_crashing(api: _Api) -> None:
    """库里 `role` 是脏值的人打这枚端点得 403，不是 500，也不读那八张表。

    身份层那条不读 `role`，所以脏 role 的人**能过身份**，第一次真正撞上 ops 闸；
    `_require_role` 走 `cast(User.role, String())` 再自判，认不出来就 fail-closed 成 403。
    换成整实体加载，SQLite 会在行加载期抛裸 `LookupError` ⇒ 用户侧 500（规矩 11 的其中一种坏法；
    真 MySQL 那一支的静默折空串在 `tests/test_api_ops_metrics_mysql.py` 与本仓
    `tests/test_acl_role_gates.py` 的口径里同判，但本档未量）。
    """
    api.seed_kb()
    api.watch()
    response = _send(api, headers=api.headers(api.world.poisoned_user_id))
    assert response.status_code == 403
    assert _message(response) == _NOT_OPS_READER_MESSAGE
    assert api.ops_reads() == set()


def test_a_request_without_identity_headers_is_401_not_403(api: _Api) -> None:
    """「身份没建立」与「身份清楚了但无权」是两码（P6 定案），且 401 那一支也不触库。"""
    api.watch()
    response = api.client.get(_OPS_PATH)
    assert response.status_code == 401
    assert _code(response) == "unauthorized"
    assert api.ops_reads() == set()


def test_a_same_role_caller_from_another_tenant_sees_an_empty_book(api: _Api) -> None:
    """同角色、不同租户 → 200 且账面全零。

    本端点没有坐标，租户是唯一的隔离维度。这一发挡的是「把角色闸写成唯一判据」——那样的另一租户
    `auditor` 会拿到本租户的积压与会话数，而 200 看起来完全正常。
    """
    api.seed_kb()
    api.seed_job()
    abroad = api.seed_auditor_in_other_tenant()

    response = _send(api, headers=api.headers(abroad, api.world.other_tenant_id))
    assert response.status_code == 200
    assert _zone(response, "queue")["pending"] == 0
    assert {count for _, count in _entries(_zone(response, "content")["knowledge_bases"])} == {0}
    assert _zone(response, "activity")["active_sessions"] == 0
    # 对照：本租户同一时刻确实有一条。
    assert _zone(_send(api), "queue")["pending"] == 1


def test_the_frozen_literals_still_match_the_source() -> None:
    """本文件抄了一遍的字面值与被测模块对拍，并钉住量具名单仍指向真表。

    三件事各挡一种坏法：
    1. 三枚数值常量与那句拒人话术在两侧**各写一个字面量**，只能 `==`——`is` 会在数值相同时红，
       那是量具坏掉而不是契约坏掉。
    2. 八张表名与 `Base.metadata` 对拍。这一条最硬：若某张表改了名而本文件没跟上，第 3 族那条
       `ops_reads() == set()` 会**永远绿**，因为量具在追一串不存在的名字。
    3. 身份层那句仍住在被点名的那份文件里（换成 import 会让「删掉那句」这件事不红）。
    """
    assert ops_reads.DEFAULT_OPS_WINDOW_HOURS == _DEFAULT_WINDOW_HOURS
    assert ops_reads.MAX_OPS_WINDOW_HOURS == _MAX_WINDOW_HOURS
    assert ops_reads.MAX_OPS_LATENCY_ROWS == _MAX_LATENCY_ROWS
    assert guards._NOT_OPS_READER_MESSAGE == _NOT_OPS_READER_MESSAGE
    assert set(_OPS_TABLES) <= set(Base.metadata.tables), (
        f"量具名单里有不存在的表：{set(_OPS_TABLES) - set(Base.metadata.tables)}"
    )
    identity_layer = Path(ops_module.__file__).resolve().parent.parent / "services" / "retrieval"
    assert _UNKNOWN_USER_MESSAGE in (identity_layer / "principals.py").read_text(encoding="utf-8")


# ================================================== 三、窗口只折第③④区


def test_the_window_folds_traffic_but_never_stock(api: _Api) -> None:
    """同一条时间边界，第①②区不折、第③④区折。

    挡的是「给五个区都加同一个 `created_at >= window_start`」——一句看起来更整齐的改动，下场是一条
    排了三天的积压作业从视图里消失，而运维打开这一页恰恰是为了看它（`api/ops.py` 口径三）。
    """
    long_ago = utc_now() - timedelta(days=30)
    stamp = long_ago.strftime("%Y-%m-%d %H:%M:%S")
    api.seed_job(created_at=long_ago)
    api.seed_job(status=JobStatus.SUCCEEDED.value, created_at=long_ago)
    api.seed_message(latency_ms=10, created_at=long_ago)
    api.seed_audit(api.world.member_id)
    stale_audit = api.seed_audit(api.world.member_id)
    api.set_column("audit_log", stale_audit, "created_at", stamp)
    api.seed_audit(api.world.member_id)

    data = _data(_send(api))
    queue, answer, activity = data["queue"], data["answer"], data["activity"]
    assert queue["pending"] == 1, "存量被折进窗口了"
    assert queue["succeeded"] == 1, "存量被折进窗口了"
    assert queue["closed_in_window"] == 0, "终态存量折了窗"
    assert answer["answers"] == 0, "第③区没折窗"
    assert activity["audit_rows"] == 2, "第④区没折窗"
    assert data["window_hours"] == _DEFAULT_WINDOW_HOURS


# ================================================== 四、队列区：存量、桶与脏值


def test_the_status_buckets_cover_every_job_status(api: _Api) -> None:
    """`JobStatus` 成员全集对 `_QUEUE_STATUSES` **双向**求差为空，且六档字段逐个在场。

    `docs/api.md` 的 `unrecognized_status_rows` 那一行按**这个函数名**点名本发，所以名字不能改。
    单向求差漏的是「新增一档而这里没跟上」（那一档会落进兜底格，可见），反向漏的是「这里列了一档
    而枚举里没有」（那一档永远是 0，读起来像「今天没有 canceled 作业」而实际是这一档根本不存在）。
    第三向是它到响应上的那一跳：六档字段名与成员 value 全等——不然对拍的是两个内部常量。
    """
    for status in JobStatus:
        api.seed_job(status=status.value)
    declared = {status.value for status in JobStatus}
    live = set(ops_reads._QUEUE_LIVE_STATUSES)
    terminal = set(ops_reads._QUEUE_TERMINAL_STATUSES)
    modeled = set(ops_reads._QUEUE_STATUSES)

    assert declared - modeled == set()
    assert modeled - declared == set()
    assert live | terminal == declared
    assert live & terminal == set()
    assert declared == _QUEUE_STATUS_FIELDS

    queue = _zone(_send(api), "queue")
    for name in _QUEUE_STATUS_FIELDS:
        assert queue[name] == 1, name
    assert queue["unrecognized_status_rows"] == 0


def test_the_enumerated_tally_keeps_declaration_order_and_counts_dirty_rows(api: _Api) -> None:
    """枚举行按**声明序**、零计数档在场、脏 kind 只进计数不回显。

    三件事各挡一种写法：
    - 按计数排（与开放集那一族「统一」成一个函数）→ 声明序断言红；
    - 「没计数就不输出这一档」（少写那枚 0）→ 与 `_JOB_KIND_ORDER` 的全序断言红；
    - 把脏串回显成一条 entry → `_DIRTY_KIND not in response.text` 红。那条脏值一旦进文案，
      库里一个手改的值就成了对外话术。
    """
    api.seed_job(kind=JobKind.INDEX.value)
    api.seed_job(kind=JobKind.REINDEX_ALL.value)
    api.seed_job()
    dirty = api.seed_job()
    api.set_column("ingest_job", dirty, "kind", _DIRTY_KIND)

    response = _send(api)
    tally = _zone(response, "queue")["by_kind"]
    assert [key for key, _ in _entries(tally)] == list(_JOB_KIND_ORDER)
    assert dict(_entries(tally)) == {
        "parse": 1,
        "chunk": 0,
        "embed": 0,
        "index": 1,
        "acl_recompute": 0,
        "reindex_all": 1,
    }
    assert tally["unrecognized"] == 1
    assert _DIRTY_KIND not in response.text


def test_a_status_outside_the_six_buckets_is_counted_and_never_echoed(api: _Api) -> None:
    """状态落在六档之外：它从所有档位里消失，但**必须**出现在兜底格里。

    这是 `docs/api.md` 那句「新加一档而这里没跟上时，那一档的行会落进这一格（可见）而不是从响应里
    消失（静默）」的正面兑现。同时钉住「数得到」与「不回显」是两件事：只断前者会放过
    「把脏串并进 entries」这种把内部脏值交给界面的写法。

    另钉一条连带的**读法**：`by_kind` 只数 live 两档，所以那条脏状态行**根本不在 kind 的样本里**——
    它的 kind 是合法的 `parse` 也不被计入，于是 `by_kind.unrecognized` 仍是 0。这一格钉的是
    「两个计数各自的谓词不同」，别读成「脏行只是状态看不见」。
    """
    api.seed_job(status=JobStatus.RUNNING.value)
    dirty = api.seed_job(status=JobStatus.PENDING.value)
    api.set_column("ingest_job", dirty, "status", _DIRTY_STATUS)

    response = _send(api)
    queue = _zone(response, "queue")
    assert queue["pending"] == 0
    assert queue["running"] == 1
    assert queue["unrecognized_status_rows"] == 1
    assert _DIRTY_STATUS not in response.text
    assert dict(_entries(queue["by_kind"]))["parse"] == 1
    assert queue["by_kind"]["unrecognized"] == 0


def test_deferred_and_stale_running_are_subsets_not_complements(api: _Api) -> None:
    """`deferred < pending`、`stale_running < running`，两格都不是补集。

    挡的是「拿到 pending 就直接相减得到未排队数 / 僵尸数」：`stale_running` 的谓词带
    `locked_at IS NOT NULL` 且老于一整份租约，而 `running` 里还含未过期与 `locked_at` 为空的行；
    `deferred` 只数 `run_after > now`，`run_after` 为 NULL 的那条 pending 压根不排队等点。
    真正的回收数住在 `workers/settle.reclaim_stale`，本层一条也不改。
    """
    now = utc_now()
    api.seed_job(run_after=now + timedelta(hours=1))
    api.seed_job()
    api.seed_job(status=JobStatus.RUNNING.value, locked_at=now)
    api.seed_job(status=JobStatus.RUNNING.value, locked_at=None)
    api.seed_job(
        status=JobStatus.RUNNING.value,
        locked_at=now - timedelta(seconds=CLAIM_TIMEOUT_SECONDS + 60),
    )

    queue = _zone(_send(api), "queue")
    assert queue["pending"] == 2
    assert queue["deferred"] == 1
    assert queue["running"] == 3
    assert queue["stale_running"] == 1
    assert queue["deferred"] < queue["pending"]
    assert queue["stale_running"] < queue["running"]


def test_the_oldest_pending_stamp_is_the_backlog_age(api: _Api) -> None:
    """`oldest_pending_at` 取最老那条 pending 的入队时刻，且不受窗口影响。

    空库那一族钉的是它 `None`（说的是「没有 pending 行」而不是「没读过」）；这一族钉的是它有值时
    确实是那一条，且仍是 naive UTC 串。
    """
    api.seed_job(created_at=utc_now() - timedelta(days=30))
    api.seed_job(created_at=utc_now() - timedelta(days=2))

    raw = str(_zone(_send(api), "queue")["oldest_pending_at"])
    assert not raw.endswith("Z") and "+00:00" not in raw
    assert datetime.fromisoformat(raw) < utc_now() - timedelta(days=29)


# ================================================== 五、内容账面


def test_a_tombstone_is_its_own_field_and_never_a_status_bucket(api: _Api) -> None:
    """软删行进 `*_soft_deleted`，**不**进状态 tally，且它自己的状态列在这一读法下不可见。

    挡的是把 `deleted_at IS NOT NULL` 也当成一档塞进 tally：那会让界面把「已删」显示成一种状态，
    而 `KnowledgeBaseStatus` / `DocumentStatus` 里没有它。这里同时钉另一半——一条软删的 active
    知识库**不会**把 `active` 数到 2，因为分组表达式把墓碑折进了同一个桶再 pop 掉。
    """
    api.seed_kb()
    api.seed_kb(status=KnowledgeBaseStatus.ARCHIVED.value)
    api.seed_kb(deleted=True)
    kb_id = api.seed_kb()
    api.seed_document(kb_id, status=DocumentStatus.DRAFT.value)
    api.seed_document(kb_id, title="第二篇")
    api.seed_document(
        kb_id,
        title="第三篇",
        status=DocumentStatus.ARCHIVED.value,
        deleted_at=utc_now(),
    )

    content = _zone(_send(api), "content")
    assert [key for key, _ in _entries(content["knowledge_bases"])] == list(_KB_STATUS_ORDER)
    assert dict(_entries(content["knowledge_bases"])) == {"active": 2, "archived": 1}
    assert content["knowledge_base_soft_deleted"] == 1
    assert [key for key, _ in _entries(content["documents"])] == list(_DOCUMENT_STATUS_ORDER)
    assert dict(_entries(content["documents"])) == {"draft": 1, "active": 1, "archived": 0}
    assert content["document_soft_deleted"] == 1
    # 墓碑**不许成为 tally 里的一档**：断的是键集而不是整段 JSON 不含那个词——两枚
    # `*_soft_deleted` 字段名本身含它，按子串断会把契约自己抓成违规。
    tally_keys = {
        key
        for name in ("knowledge_bases", "documents", "versions")
        for key, _ in _entries(content[name])
    }
    assert _SOFT_DELETED_WORD not in tally_keys, tally_keys


def test_chunk_rows_split_visible_from_total(api: _Api) -> None:
    """`chunk_rows` 含未翻开的块，`chunk_visible_rows` 只含 `is_active`，差额不是丢失。

    `chunk_tokens_estimate` 是**估算**（规矩 18）：这一发钉它把写进去的 `token_count` 求和
    （含未翻开那行的 token），而不给它任何「这就是计费口径」的读法——界面与文档必须带「估算」字样。
    """
    kb_id = api.seed_kb()
    document_id = api.seed_document(kb_id)
    first = api.seed_version(document_id, is_active=True)
    api.seed_chunk(first, token_count=120)
    api.seed_chunk(first, ordinal=1, token_count=80, is_active=False)
    api.seed_version(document_id, version_no=2, is_active=True)

    content = _zone(_send(api), "content")
    assert content["chunk_rows"] == 2
    assert content["chunk_visible_rows"] == 1
    # token 求和**不筛 is_active**：它是「账面写了多少估算」而不是「索引里有多少」，
    # 与上一行的可见块数是两条谓词（规矩 10：两族计数不许互相顶替）。
    assert content["chunk_tokens_estimate"] == 200
    assert content["active_versions"] == 2
    assert dict(_entries(content["versions"]))["ready"] == 2


# ================================================== 六、答案区：次序、三态与有界读


def test_the_percentile_is_nearest_rank_and_never_interpolated(api: _Api) -> None:
    """p50 取**样本里真存在的那个值**，不是插值出来的中间数。

    三样本 [100,200,300] 的插值 p50 是 200、nearest-rank 也是 200，量不出差别；
    四样本 [100,200,300,400] 才是分界：插值给 250（库里从来没有 250 这个读数），
    nearest-rank 给 200。p95 同理按秩上取整。
    """
    for latency in (300, 100, 200):
        api.seed_message(latency_ms=latency)

    answer = _zone(_send(api), "answer")
    assert (answer["latency_p50_ms"], answer["latency_p95_ms"], answer["latency_max_ms"]) == (
        200,
        300,
        300,
    )
    assert answer["latency_samples"] == 3

    api.seed_message(latency_ms=400)
    answer = _zone(_send(api), "answer")
    assert answer["latency_p50_ms"] == 200, "插值把 p50 造成了一个库里没有的读数"
    assert answer["latency_p95_ms"] == 400
    assert answer["latency_max_ms"] == 400
    assert answer["latency_samples"] == 4


def test_a_missing_reading_is_null_not_zero(api: _Api) -> None:
    """`latency_ms` 为 NULL 的答案进 `latency_missing`，分位数保持 `null`。

    `latency_samples` 与 `answers - latency_missing` **各能独立崩**，所以两条都给、并断它们恒等：
    只给前者看不出「有多少行压根没写耗时」，只给后者看不出分位数按几个样本算。写者改了列或计数
    漏了一档，其中一条会先红。「没有样本」与「样本说 0 毫秒」是相反的两件事（规矩 10）。
    """
    api.seed_message(role=MessageRole.USER.value)
    for _ in range(4):
        api.seed_message()
    api.seed_message(latency_ms=250)

    answer = _zone(_send(api), "answer")
    assert answer["questions"] == 1
    assert answer["answers"] == 5
    assert answer["latency_missing"] == 4
    assert answer["latency_samples"] == 1
    assert answer["latency_samples"] == answer["answers"] - answer["latency_missing"]
    assert answer["latency_p50_ms"] == 250
    assert answer["tokens_output"] == 0, "SUM() 在空集上是 0（服务层显式翻译过）"
    assert answer["tokens_unaccounted"] == 5


def test_the_open_tally_sorts_by_count_then_key(api: _Api) -> None:
    """开放集按 `(-count, key)`：并列时按键升序，且 `unrecognized` 是 `null` 不是 0。

    `refusal_reason` 是自由串列，没有枚举基线，所以「不适用」与「一条脏值都没有」必须分开——
    这里交 `null`。而第①区的 `by_kind` 在同一次响应里交 `0`（第四族那一发），两态并存
    才是这一族真正钉住的东西。
    """
    for reason in ("no_source", "no_source", "no_source", "weak_evidence", "weak_evidence"):
        api.seed_message(refusal_reason=reason)
    api.seed_message(refusal_reason="ambiguous")
    api.seed_message(refusal_reason="aaa_least")

    answer = _zone(_send(api), "answer")
    assert _entries(answer["refusal_reasons"]) == [
        ("no_source", 3),
        ("weak_evidence", 2),
        ("aaa_least", 1),
        ("ambiguous", 1),
    ]
    assert answer["refusal_reasons"]["unrecognized"] is None
    assert answer["refused_answers"] == 7
    assert _zone(_send(api), "queue")["by_kind"]["unrecognized"] == 0


def test_degraded_codes_are_counted_per_entry_and_unreadable_ones_are_separate(api: _Api) -> None:
    """JSON 列逐行在 Python 侧数：非 list 的列值算 1 条 unreadable，list 里非串的每个算 1 条。

    这一发同时钉「两族留痕不互顶」（规矩 10）：`degraded_answers` 读的是 `is_degraded` 布尔列，
    `degraded_codes` 读的是码集合。两者今天从真写者必然同向，但**码非零而布尔为假**恰恰是
    「有写者绕过构造点」的形状，这一格非零就是要让人看见它。
    """
    api.seed_message(degraded_codes=["model_fallback", "stream_stalled"])
    api.seed_message(degraded_codes=["model_fallback"])
    api.seed_message(degraded_codes=[])
    api.seed_message(degraded_codes=["hardcoded_code", 7])
    stringy = api.seed_message(degraded_codes=[])
    # 库里躺着一个非 list 的 JSON 标量：只能来自绕过 ORM 的写者，故裸 SQL 造前态。
    api.set_column("qa_message", stringy, "degraded_codes", '"oops"')

    answer = _zone(_send(api), "answer")
    # 开放集：先按计数降序，并列的按键升序（`hardcoded_code` 排在 `stream_stalled` 前）。
    assert _entries(answer["degraded_codes"]) == [
        ("model_fallback", 2),
        ("hardcoded_code", 1),
        ("stream_stalled", 1),
    ]
    assert answer["degraded_codes"]["unrecognized"] is None
    assert answer["degraded_codes_unreadable"] == 2
    assert answer["degraded_answers"] == 0
    assert answer["answers"] == 5
    assert "oops" not in json.dumps(answer, ensure_ascii=False)


def test_the_latency_bound_rejects_instead_of_truncating(api: _Api) -> None:
    """第③区读满 `MAX_OPS_LATENCY_ROWS + 1` → 422，且这一支**没有** `meta.problems`。

    挡的是「把 `limit` 改成截断」：那会把「p95 是最新 2000 条的 p95」读成「全窗口的 p95」，
    是本出口最像真话的一种假话（`api/ops.py` 口径四）。`problems` 那一格用来把「服务层 422」与
    「pydantic 422」分开——两者共用 `validation_failed`，不区分会让客户端以为改参数写法就能过。
    """
    api.seed_many_messages(_MAX_LATENCY_ROWS + 1)

    response = _send(api)
    assert response.status_code == 422
    assert _code(response) == "validation_failed"
    assert _problem_fields(response) == set()
    assert str(_MAX_LATENCY_ROWS) in _message(response)


# ================================================== 七、活动区


def test_active_sessions_counts_tickets_not_people(api: _Api) -> None:
    """`active_sessions` 是「发出去多少张还活着的票」，不是「几个人在线」。

    同一人两枚现役会话数两行，另两行分别是已撤与自然过期——它们**不许**并成一档：
    自然过期是「我们不再认」，撤销是「有人主动撤」，一个时间戳答不出这两件事的差别。
    界面文案因此不许写「在线人数」。
    """
    for _ in range(2):
        api.seed_session_row()
    api.seed_session_row(revoked=True)
    api.seed_session_row(user_id=api.world.member_id, expired=True)

    assert _zone(_send(api), "activity")["active_sessions"] == 2


def test_the_activity_zone_counts_actions_as_an_open_set(api: _Api) -> None:
    """审计动作是自由串：按 `(-count, key)` 排、`unrecognized` 交 `null`、只数窗口内的行。

    `distinct_actors` 与 `audit_rows` 各数一件事（几人 / 几行），所以两枚计数不许互相顶替：
    这里三行 login 出自同一人，`audit_rows` 是 4 而 `distinct_actors` 是 2。
    """
    for _ in range(3):
        api.seed_audit(api.world.member_id)
    api.seed_audit(api.world.auditor_id, action="logout")

    activity = _zone(_send(api), "activity")
    assert activity["audit_rows"] == 4
    assert activity["distinct_actors"] == 2
    assert _entries(activity["audit_actions"]) == [(LOGIN_ACTION, 3), ("logout", 1)]
    assert activity["audit_actions"]["unrecognized"] is None


# ================================================== 八、入参与两支不同码


def test_http_rejects_an_out_of_range_window_with_problems(api: _Api) -> None:
    """越界与不是整数都从 pydantic 走：422 且带 `meta.problems`，且**不触库**。

    形状错与取值错都归 pydantic（是给客户端笔误的），服务层那两支在下面单独钉。
    `problems` 在场是这一族的判据：没有它就无法把它与服务层的 422 分开。
    """
    for query in ("?window_hours=0", "?window_hours=169", "?window_hours=abc"):
        api.watch()
        response = _send(api, query)
        assert response.status_code == 422, query
        assert _code(response) == "validation_failed", query
        assert _problem_fields(response) == {"query.window_hours"}, query
        assert api.ops_reads() == set(), query

    assert _data(_send(api, f"?window_hours={_MAX_WINDOW_HOURS}"))["window_hours"] == (
        _MAX_WINDOW_HOURS
    )


@pytest.mark.parametrize("window", [0, -1, _MAX_WINDOW_HOURS + 1])
def test_the_service_turns_an_out_of_range_window_into_422(api: _Api, window: int) -> None:
    """绕开 pydantic 直调：越界是 `ValidationError`（→422），不是裸 `ValueError`。"""
    with api.factory() as session:
        with pytest.raises(ValidationError) as caught:
            ops_reads.read_ops_snapshot(
                session,
                tenant_id=api.world.tenant_id,
                operator_id=api.world.auditor_id,
                window_hours=window,
            )
        assert type(caught.value) is ValidationError


@pytest.mark.parametrize("window", ["24", 24.0, True, None])
def test_the_service_refuses_a_non_integer_window_with_a_bare_value_error(
    api: _Api, window: object
) -> None:
    """类型不对是我方装配错：抛**裸** `ValueError`（越过 pydantic ⇒ 规矩 21 的 500 + 日志）。

    与上一发是**两支不同码**，而 `True` 那一枚是这一族最容易被放过的一格——`isinstance(True, int)`
    为真，所以实现里必须先判 bool。写成 `except ValueError` 兜住两支，就把「我方 bug」与
    「调用方给了个不合理的数」洗成同一个 500。
    """
    with api.factory() as session:
        with pytest.raises(ValueError) as caught:
            ops_reads.read_ops_snapshot(
                session,
                tenant_id=api.world.tenant_id,
                operator_id=api.world.auditor_id,
                window_hours=window,  # type: ignore[arg-type]
            )
        assert type(caught.value) is ValueError


# ================================================== 九、第⑤区的两条通路（注入缝 / 进程级那枚）


class _TestClock:
    """可推进的测试时钟。

    它是**量具而不是领域值对象**，所以这里允许就地推进——同一个理由见 `llm/breaker.py` 模块头
    「状态是刻意可变的」那一段。不做成「返回新实例」是因为熔断器持有的是这枚 callable，
    换新实例它读不到。
    """

    def __init__(self, start: float = 0.0) -> None:
        self._now = start

    def __call__(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds


def test_the_fifth_zone_renders_an_injected_breaker_without_a_hidden_field(api: _Api) -> None:
    """经**注入缝**给服务层一枚熔断器时，第⑤区交出七键且不含 `opened_at`。

    HTTP 通路现在也注入（注入的是 `app.state.breaker`，那一格由下面两发钉），这一发仍要留着，
    理由换了：`app.state` 那枚的时钟是 `time.monotonic()` 而 `main.py` 刻意不给它注入位，
    于是**多枚桶的定序**与**推进冷却到半开**这两件事只能从服务层这枚假时钟量得到——
    从 HTTP 那枚量就得真等 30 秒。`opened_at` 不进桶是有理由的：那是 `time.monotonic()`
    的浮点，交出去就会有人拿它算「开了多久」，而那个减法跨重启是负的。

    后半段量的是 `_view` 的**渲染而不写回**：冷却已过，快照把 OPEN 说成 half_open（回答的是
    「现在会不会放行」），而 `probes_in_flight` 仍是 0。同一条性质在 HTTP 通路上反复刷的那一发
    （`test_refreshing_the_ops_page_leaves_the_half_open_probe_budget_untouched`）才是
    `api/ops.py` 口径二承诺的那道闸——这里只证一次。
    """
    clock = _TestClock()
    breaker = CircuitBreaker(
        policy=BreakerPolicy(
            failure_threshold=1, min_calls=1, open_seconds=60.0, max_open_seconds=300.0
        ),
        clock=clock,
    )
    breaker.record_success("a-model")
    breaker.record_failure("m-model")
    breaker.record_failure("z-model", FAILURE_GROUP_RATE_LIMIT)

    rendered = _render(api, breaker)
    buckets = rendered["upstream"]["buckets"]
    assert rendered["upstream"]["instrumented"] is True
    assert [bucket["model"] for bucket in buckets] == ["a-model", "m-model", "z-model"]
    for bucket in buckets:
        assert set(bucket) == _BUCKET_KEYS
    assert [bucket["state"] for bucket in buckets] == ["closed", "open", "open"]
    assert "opened_at" not in json.dumps(rendered)
    assert buckets[2]["open_for_seconds"] == 60.0

    clock.advance(120.0)
    later = _render(api, breaker)["upstream"]["buckets"]
    assert later[2]["state"] == "half_open"
    assert later[2]["probes_in_flight"] == 0, "快照烧掉了半开探测额度"


def _render(api: _Api, breaker: CircuitBreaker | None) -> dict[str, Any]:
    """服务层取数 + 端点渲染，绕开 HTTP。

    只越界一枚私有函数（`_snapshot_body`）而不是两枚：走 `read_ops_snapshot(breaker=...)` 这唯一
    的注入缝，不直接调 `_read_upstream`——后者是区内实现，绕过它就把「第⑤区怎么并进快照」这件事
    变成用例自己拼的。
    """
    with api.factory() as session:
        snapshot = ops_reads.read_ops_snapshot(
            session,
            tenant_id=api.world.tenant_id,
            operator_id=api.world.auditor_id,
            breaker=breaker,
        )
    return dict(ops_module._snapshot_body(snapshot))


def _dotted(node: ast.expr) -> str:
    """属性链翻成点分串（`request.app.state.breaker`）；翻不动就交节点类型名。

    量具要能区分「拿到了那枚进程级熔断器」与「拿到了一枚自己造的」——按子串在源码文本里找
    `app.state.breaker` 会把 docstring 里那几段解释一起数进来（`api/ops.py` 口径二正是成段写它）。
    """
    parts: list[str] = []
    current: ast.expr | None = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
    return ".".join(reversed(parts)) if len(parts) > 1 else type(node).__name__


def test_the_http_path_hands_the_process_breaker_to_the_fifth_zone(api: _Api) -> None:
    """端点把 `app.state.breaker` 交给第⑤区：那里从此是真读数，而不是恒「本进程未装配」。

    按 AST 钉关键字实参而不是子串（`_dotted` 的理由见它自己）。两件事分开挡：
    **关键字集合**挡「顺手少传一个参数」（少传就退回 `instrumented is False`，而那句在响应里
    读起来像「上游没问题」）；**值必须是那枚属性链**挡「端点里每请求现造一枚」——后者不报错，
    只会让第⑤区永远数不到任何桶，与漏接在同一次响应里同形。属性链含形参名 `request`，
    改 FastAPI 那个形参会红在这里，那是**提醒**而不是脆弱：它同时会改掉读取点的语义。

    空桶 + `instrumented: True` 这一格是有意留在这发的：它是「装配了而还没见过失败」的形状，
    与「压根没装配」必须可区分（规矩 10）。
    """
    calls = [
        node
        for node in ast.walk(_ops_source())
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "read_ops_snapshot"
    ]
    assert calls, "端点里找不到那次调用，量具在跟空集合比"
    for node in calls:
        keywords = {kw.arg: kw.value for kw in node.keywords if kw.arg}
        assert set(keywords) == {
            "tenant_id",
            "operator_id",
            "window_hours",
            "breaker",
        }, node.lineno
        assert _dotted(keywords["breaker"]) == "request.app.state.breaker", node.lineno
    assert _zone(_send(api), "upstream") == {"instrumented": True, "buckets": []}


def test_a_direct_caller_that_hands_over_no_breaker_gets_the_negative_fact(
    api: _Api,
) -> None:
    """直调方不传 `breaker` 时第⑤区回 `instrumented is False` + 空桶——**而这句话今天有读者了**。

    这一发是 2026-12-21 格 10 补的，起因不是「想到要测」而是**覆盖率基线把它照出来**：
    `services/ops/reads.py` 那条 `if breaker is None` 分支此前唯一的读者就是 HTTP 档（空库那发），
    而格 10 把 HTTP 通路接上 `app.state.breaker` 并把那发的期望从 `False` 翻成 `True` 之后，
    那一行就**再没人走了**。基线读数对上：`reads.py` 同为 188 语句，覆盖率从 100% 掉到 99%，
    而全库 TOTAL 的 miss 恰好 +1（逐格对账在格 10 §2 末三条，跑法与限定在 §4 首条）。
    于是「`false` 那一支从此只留给直调不传的调用方」这句写进 `docs/api.md` 与本仓两份口径的话，
    在写下它的同一刻**没有任何用例走得到**。补一发比把它登记成未验项便宜，且后者会让那句话
    继续以「已裁口径」的样子流传。

    断的仍是**两件事不许互顶**（规矩 10）：`False` + 空桶 = 「这里没有证据」，
    `True` + 空桶 = 「装配了而还没见过失败」（后者由上面那发与空库那发钉）。
    所以本发不复用那两处断言，而是把两个键集并排写出来。
    """
    assert _render(api, None)["upstream"] == {"instrumented": False, "buckets": []}


#: 让「冷却已过」在这一发里等得起的那组配置。**只改冷却长度，不改判定形状**：阈值 1/1 是
#: 「一次失败即跳闸」，`breaker_open_seconds` 取 1 毫秒而不是生产的 30 秒——本发要验的性质
#: （刷新烧不烧探测额度）与等了多久无关。
#:
#: 这里**不**给 `CircuitBreaker` 的时钟开注入位，那是 `main.py` 的既有裁决（`app.state.breaker`
#: 不是第九枚缝，测试世界要的就是「本进程这一张」）。代价就是真等一小段墙钟：20 毫秒，
#: 是阈值的 20 倍余量。想免掉它得先翻那条裁决，而不是在本用例里换掉被验对象。
_BREAKER_COOLDOWN: dict[str, Any] = {
    "breaker_failure_threshold": 1,
    "breaker_min_calls": 1,
    "breaker_open_seconds": 0.001,
}
_OPS_MODEL = "ops-model"
_COOLDOWN_WAIT_SECONDS = 0.02


def test_refreshing_the_ops_page_leaves_the_half_open_probe_budget_untouched(
    tmp_path: Path,
) -> None:
    """冷却到点后反复刷运维页：桶渲染成 half_open，而半开探测额度一枚没烧。

    这一发兑现 `api/ops.py` 口径二点名承诺的那条用例，也是 `llm/breaker.py:snapshot()` 那句
    「一条副作用都不许有」在 **HTTP 通路上**唯一的锚（上面那发只从服务层证一次）。
    挡的坏法是**拿 `allow()` 逐桶探一遍来实现快照**——那是这一格最省字的写法，而且前半段照绿：
    它同样把 OPEN 渲染成 half_open，而每刷一次吃掉一枚 `half_open_max_probes`（默认 2），
    第三次刷新之后第一个真实请求就被拒。**读端把线上行为改了，而任何日志里都看不见**（规矩 10）。

    三段各挡一种坏法，缺一就归不了因：
    1. 逐次刷新都是 `half_open` + `probes_in_flight == 0` —— 挡「快照写回桶」。
    2. 刷完之后 `allow()` 仍放行 —— 那是「探测额度还在」唯一可直接观测的形态；只断计数
       渲染会放过「渲染的是另一个字段」。
    3. **拿到探测额度之后**再刷一次必须显示 1 —— 第 1 段的正对照。少了它，「恒 0」既可能
       来自只读实现，也可能来自把 0 写死在读端。

    另带一格 `open_for_seconds == 0.001`：它证第⑤区交出的冷却窗口是**本进程 `Settings` 翻译
    出来的那枚**而不是出厂 30 秒——漏了这一格，「运维改了 `BREAKER_OPEN_SECONDS` 而页面仍写 30」
    在这一发上是看不见的。
    """
    cooldown_dir = tmp_path / "cooldown"
    cooldown_dir.mkdir()
    api = _Api(cooldown_dir, settings_kwargs=_BREAKER_COOLDOWN)
    try:
        breaker = api.app.state.breaker
        breaker.record_failure(_OPS_MODEL, FAILURE_GROUP_SERVER)
        time.sleep(_COOLDOWN_WAIT_SECONDS)

        for attempt in range(1, 4):
            zone = _zone(_send(api), "upstream")
            assert zone["instrumented"] is True, f"第 {attempt} 次刷新"
            assert [
                (
                    bucket["model"],
                    bucket["group"],
                    bucket["state"],
                    bucket["probes_in_flight"],
                    bucket["open_for_seconds"],
                )
                for bucket in zone["buckets"]
            ] == [
                (_OPS_MODEL, FAILURE_GROUP_SERVER, "half_open", 0, 0.001)
            ], f"第 {attempt} 次刷新"

        assert breaker.allow(_OPS_MODEL, FAILURE_GROUP_SERVER) is True, (
            "刷运维页烧掉了半开探测额度——快照走的是 allow() 而不是 _view()"
        )
        probes = _zone(_send(api), "upstream")["buckets"][0]["probes_in_flight"]
        assert probes == 1, "第⑤区的探测数不是读数——那句 0 是写死的"
    finally:
        api.close()


# ================================================== 十、事务边界与端点侧形状


def test_the_endpoint_writes_no_role_gate_and_no_query_of_its_own(api: _Api) -> None:
    """端点侧按调用式零 `require_*`、零 `select(...)`：判定只住服务层。

    风险是反向的：端点作者若以为「反正服务层会挡」而在这里自拼一次 select，漏闸报 200 而不是 403
    且零痕迹（`.claude/rules/acl.md`「角色闸住服务层，不住端点」）。按**调用式**扫而不是按名字扫：
    docstring 里写着 `require_ops_reader` 这个词，按子串会抓到解释本身。
    """
    offenders: list[int] = []
    for node in ast.walk(_ops_source()):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        if isinstance(name, str) and (name.startswith("require_") or name == "select"):
            offenders.append(node.lineno)
    assert offenders == []
    assert api.app is not None


def test_the_read_path_opens_no_commit_anywhere_it_touches() -> None:
    """端点与**整个 `services/ops/` 包**零 `commit` / `begin` / `rollback`。

    全局那道 `tests/test_app.py::_COMMIT_QUOTA` 按目录扫、红话只说「哪个文件超了」；本发钉的是
    「这两处里三种调用一个都不许有」——按 AST 数节点，理由同上（docstring 里成段写着被数的那几个
    词）。本格**不给**配额表加表项：新文件配额 0 正是想要的形状（补表项等于批准）。
    """
    root = Path(ops_module.__file__).resolve().parent.parent / "services" / "ops"
    targets = [Path(ops_module.__file__), *sorted(root.glob("*.py"))]
    assert any(path.name == "__init__.py" for path in targets), "量具漏掉了那份带解释的包 docstring"

    offenders: list[str] = []
    for path in targets:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"commit", "begin", "rollback"}
            ):
                offenders.append(f"{path.name}:{node.lineno} {node.func.attr}")
    assert offenders == []


def test_the_route_is_documented_and_the_field_table_is_not_empty() -> None:
    """`docs/api.md` 里有这一节，且它的字段表不是空表。

    机器闸（`tests/test_api_docs.py`）比的是运行时路由树与文档小节集合，本发只补一条它管不到的：
    文档里那张字段表**确实存在且非空**——把端点写进文档而字段表留空，在前者那里也是绿的。
    路径由模块位置推出而不是 cwd：`cwd` 漂移那一课在 P8 第三轮格 7 §3 已经量过两次误读。
    """
    documented = (_ROOT / "docs" / "api.md").read_text(encoding="utf-8")
    assert "### GET /v1/ops/metrics" in documented
    assert "`unrecognized_status_rows`" in documented
    assert "| `stale_running` |" in documented
