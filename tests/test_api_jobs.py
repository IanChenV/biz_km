"""作业进度读端 `GET /v1/jobs/{job_id}` 的行为用例：十键、三类禁发列、四种事实同句、只读性。

**证明范围**：SQLite 文件库 + `TestClient`。这一批证的是**对外契约与读侧纪律**——哪一格里躺着什么、
哪些列不许外发、读不到时三种事实是不是同一句话、以及这一发请求有没有偷偷写库。
「读端点不取行锁」这一句在替身级**按语句证不出来**：SQLite 方言在编译期把 `FOR UPDATE` 整段丢掉，
2026-12-14 的变异复验量到「窄读里加一句 `.with_for_update()`，26 条全绿」。所以那一格改按**源码
AST** 守写法（`test_the_read_path_takes_no_row_lock`），而「另一个连接真没被挡住」
属真 MySQL 那一档，本文件不主张。

三族断言各自的存在理由：

1. **禁发列要有牙齿**，所以造数据时就把真库形状的 `last_error`、非空 `payload`、真幂等键涂进去
   （`_poison_last_error` 那段文本取自 2026-12-13 从真库读回的逐字形状）。只断「响应里没有
   `last_error` 这个键」是装饰——它本来就不是那十个键之一，一个把整行 `asdict` 出去的实现同样
   过得了那条。断的是**正文里不出现对象存储坐标**（桶名 / 对象键 / `detail=`）。
2. **三种事实同一句话，且与身份层那句不合并**。分开报就把这枚端点做成了一台 id 枚举机——它外发
   `document_id`，而全仓此前没有任何通路能把一个整数翻成本租户的文档坐标。反过来，与身份层合并
   会让「算法错了」与「数据查不到」共用一句红话。
3. **只读性分两侧**：写的一侧走 `sql_trace_support.traced` 断语句序列（对 `ingest_job` 与
   `document` 零 UPDATE/INSERT/DELETE）再配一次「读前读后整行逐字不变」；
   锁的一侧走 **AST** 断源码里没有 `with_for_update`——上面说了，后者按语句证不出来。
   **两侧都不断零 COMMIT**：`get_session` 在响应之后提交是规矩 5 钉住的提交点，
   读端点没有它自己的事务，那是设计不是泄漏。
"""

from __future__ import annotations

import ast
import inspect
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import String, cast, create_engine, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
import kb.services.ingest.progress as progress_module
import sql_trace_support
from documents_api_support import auth
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.core.errors import NotFoundError
from kb.db.base import Base
from kb.db.models import IngestJob
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.db.models.enums import JobKind, JobStatus, UserRole
from kb.main import create_app
from kb.services.ingest import read_job_progress
from kb.services.ingest.progress import _NOT_FOUND_MESSAGE
from kb.workers import enqueue

#: 时钟。naive UTC，与 `test_api_acl.py:CLOCK` 同一形状（`ingest_job.run_after` / `finished_at`
#: 都是 `UTCDateTime`，`enqueue` 还会 `require_naive_utc` 挡一次带时区的值）。
CLOCK = datetime(2026, 12, 14, 9, 8, 7, 654321)
#: 另一枚，用来让「两枚时间列不是同一格」可分辨。
FINISHED = datetime(2026, 12, 14, 10, 20, 30, 123456)

#: 成功体的十个键。写在这里而不是只靠 `test_api_docs.py`：那边证「文档与代码同步」，
#: 这一处证「这次真读回来的那十格是哪十格」。
PROGRESS_KEYS = frozenset(
    {
        "job_id",
        "kind",
        "status",
        "attempts",
        "max_attempts",
        "run_after",
        "finished_at",
        "document_id",
        "version_id",
        "request_id",
    }
)

#: 种进 `main_job` 的请求 id（0010 起的列）。剩下三条作业**不带**它，于是「有值」与「NULL」
#: 在同一份世界里同时在场——见 `test_the_request_id_is_rendered_and_null_stays_null`。
SEEDED_REQUEST = "req-2c8f4a1b0d6e47f9"

#: **永不许外发**的列。三个是内部记账（`payload` 里躺着 `batch` / `expected_chunks` 这类键名、
#: `dedupe_key` 是幂等键、`locked_by` 是 worker 进程标识），一个是失败文本（逐字形状里折进了
#: 对象存储坐标）。加一格之前先回去读 `services/ingest/progress.py` 的模块口径二。
FORBIDDEN_KEYS = frozenset(
    {"payload", "dedupe_key", "last_error", "locked_by", "locked_at", "started_at"}
)

#: 真库读回过的 `last_error` 逐字形状（2026-12-13，出处 `rules/http-entry.md` 那一族与
#: `workers/runner._failure_text`）。断言里点名的四段都从这段文本里来，别改短。
LAST_ERROR = (
    "UpstreamError: 对象存储不可达（建桶失败） "
    "detail={'bucket': 'kb-raw', 'object_key': 'raw/1/7/source.md'}"
)
LAST_ERROR_BUCKETS = ("kb-raw", "raw/1/7/source.md", "detail=", "UpstreamError")

#: 造脏值用的两枚枚举外的串。**不是合法成员**是它们的全部意义：整实体读会在行加载期抛裸
#: `LookupError`（规矩 11），窄列 + 自己判才有可归因的 409。
DIRTY_KIND = "PARSING"
DIRTY_STATUS = "done-ish"

#: 越界坐标。`2**70` 在 SQLite 绑定参数期抛 `OverflowError` → 用户侧 500（2026-12-13 实测），
#: 所以服务层那道自查是必需的，见 `test_an_absurd_job_id_is_404_not_a_driver_error`。
OVERSIZED = 2**70


@dataclass(frozen=True, slots=True)
class World:
    """一次用例的世界。所有 id 在 seed 的 Session 关闭前取成标量——脏值用例会把行 expire，
    之后再碰 ORM 属性会重载整行，撞上枚举列的行加载期炸点（与本文件要造的那个形状恰好同源）。"""

    client: TestClient
    factory: sessionmaker[Session]
    tenant_id: int
    other_tenant_id: int
    admin_id: int
    member_id: int
    stranger_id: int
    document_id: int
    #: 同租户、同库的另一篇文档，`hidden_job_id` 挂在它上面。`other_document_id` 是**跨租户**
    #: 那一篇，两者不能互换——拿跨租户那篇测「同租户的另一篇文档」会让 404 冒充成隔离生效。
    peer_document_id: int
    other_document_id: int
    version_id: int
    #: 挂着文档与版本的那一条（`parse:{version}:a1` 的真实形状）。
    job_id: int
    #: 没有文档坐标的那一条（`REINDEX_ALL`）。两条外键都可空，这一格是设计而不是缺失。
    orphan_job_id: int
    #: 挂在 `peer_document_id` 上的那一条：软删文档之后它变成「三种事实」里的第三种。
    hidden_job_id: int
    #: 属别的租户的那一条。它的 id 与 `job_id` 只差一位，于是「跨租户」与「不存在」
    #: 两种下场的区别只在我方看得见——正对照必须并列断。
    other_job_id: int

    # -------------------------------------------------------------------- 端点

    def read(self, job_id: object = None, *, as_user: int | None = None) -> Any:
        """**判 `is None` 而不是判真值**：越界那一组要发 `job_id=0`，
        `job_id or self.job_id` 会把 0 悄悄换成合法 id，于是一条本该 422 的请求变 200。"""
        target = self.job_id if job_id is None else job_id
        return self.client.get(f"/v1/jobs/{target}", headers=self._who(as_user))

    def _who(self, as_user: int | None) -> dict[str, str]:
        return auth(self.tenant_id, self.admin_id if as_user is None else as_user)

    # ---------------------------------------------------------------------- 库面

    def job_row(self, job_id: int) -> tuple[Any, ...]:
        """整行窄读（十一列），按列取而不是取实体：`kind` / `status` 是 `enum_column`。

        取用的是**位置**而不是名字，所以加列只许追加在末尾——`last_error` 现在是 9 号位，
        依赖它的用例按 `[9]` 取（原先写作 `[-1]`，0010 加了 `request_id` 后那一格会指错列）。
        """
        with self.factory() as session:
            row = session.execute(
                select(
                    IngestJob.id,
                    cast(IngestJob.kind, String()),
                    cast(IngestJob.status, String()),
                    IngestJob.attempts,
                    IngestJob.max_attempts,
                    IngestJob.run_after,
                    IngestJob.finished_at,
                    IngestJob.document_id,
                    IngestJob.version_id,
                    IngestJob.last_error,
                    IngestJob.request_id,
                ).where(IngestJob.id == job_id)
            ).first()
        if row is None:
            raise AssertionError(f"作业 {job_id} 不在库里：seed 没落住")
        return tuple(row)

    def _raw(self, statement: str, **binds: Any) -> None:
        """**必须走裸 SQL**：`enum_column` 的绑定处理会先把枚举外的值拒掉（`LookupError`），
        而脏行本来就只从绕过 ORM 的那两条路进来（同 `test_api_acl.py:_raw`）。
        SQLite 侧枚举列没有 CHECK（`create_constraint` 默认假），所以写得进去。"""
        with self.factory() as session:
            session.execute(text(statement), binds)
            session.commit()

    def set_terminal(
        self,
        job_id: int,
        *,
        status: str = JobStatus.SUCCEEDED.value,
        attempts: int = 1,
        finished_at: datetime = FINISHED,
    ) -> None:
        """把一行推到终态。三列一起写，是为了让「终态行有 `finished_at`、有 attempts」这件事
        在同一发里成立——分开写会让用例读起来像在验证夹具。"""
        self._raw(
            "UPDATE ingest_job SET status = :status, attempts = :attempts, "
            "finished_at = :at WHERE id = :id",
            status=status,
            attempts=attempts,
            at=finished_at,
            id=job_id,
        )

    def poison_last_error(self, job_id: int, text_value: str = LAST_ERROR) -> None:
        self._raw(
            "UPDATE ingest_job SET last_error = :value WHERE id = :id",
            value=text_value,
            id=job_id,
        )

    def poison_kind(self, job_id: int, raw_kind: str = DIRTY_KIND) -> None:
        self._raw("UPDATE ingest_job SET kind = :value WHERE id = :id", value=raw_kind, id=job_id)

    def poison_status(self, job_id: int, raw_status: str = DIRTY_STATUS) -> None:
        self._raw(
            "UPDATE ingest_job SET status = :value WHERE id = :id", value=raw_status, id=job_id
        )

    def soft_delete_document(self, document_id: int) -> None:
        self._raw("UPDATE document SET deleted_at = :at WHERE id = :id", at=CLOCK, id=document_id)

    # ------------------------------------------------------------------ 服务层

    def progress(self, *, tenant_id: int | None = None, job_id: object = None) -> Any:
        """直调服务层。有些形状 HTTP 走不到：路径参数在 pydantic 那一关就被挡了，
        而绕开 pydantic 的调用方（P7 回调、运维脚本）根本没有那一关。"""
        with self.factory() as session:
            return read_job_progress(
                session,
                tenant_id=self.tenant_id if tenant_id is None else tenant_id,
                job_id=self.job_id if job_id is None else job_id,  # type: ignore[arg-type]
            )


@contextmanager
def build_world(
    tmp_path: Path, *, settings_kwargs: Mapping[str, Any] | None = None
) -> Iterator[World]:
    """装配一个只开了数据库的应用：这一枚读端点不碰索引、不碰对象存储、不碰模型。

    这一点本身就是口径——**查作业进度不该需要 embedding 凭据**。`create_app` 的上游缝全按
    「没注入 = 用真默认实现」读，默认实现要到请求期才构造（`tests/test_api_search.py` 钉的是
    同一件事的检索侧）。

    `raise_server_exceptions=False` 沿用 `tests/test_app.py:107` 的取舍：让用例的红话是状态码与
    信封，而不是线程池 traceback。本文件**没有**一条走「我方 bug ⇒ 生产侧 500 信封」的 HTTP 用例——
    那一条（`tenant_id` 坏成非正整数）在 `ActorContext` 那关就过不了，只能直调服务层，
    见 `test_a_broken_tenant_coordinate_is_a_bug_not_a_404`。
    """
    engine: Engine = create_engine(f"sqlite:///{tmp_path / 'jobs.db'}")
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)
    with factory() as session:
        tenant = f.make_tenant(session, "acme")
        other = f.make_tenant(session, "globex")
        kb = f.make_kb(session, tenant, "hr")
        other_kb = f.make_kb(session, other, "ops")
        admin = f.make_user(session, tenant, "admin", role=UserRole.KB_ADMIN)
        member = f.make_user(session, tenant, "member")
        stranger = f.make_user(session, other, "stranger", role=UserRole.KB_ADMIN)
        document = f.make_document(session, tenant, kb, title="差旅报销制度")
        peer_document = f.make_document(session, tenant, kb, title="考勤制度")
        other_document = f.make_document(session, other, other_kb, title="竞业协议")
        version = f.make_version(session, tenant, document)
        session.flush()

        # 四条作业：挂着文档与版本的、没有坐标的、挂在待软删文档上的、属别的租户的。
        # `dedupe_key` 用生产形状而不是 `None`——禁发列的断言要有东西可发才有牙齿。
        main_job = enqueue(
            session,
            tenant_id=int(tenant.id),
            kind=JobKind.PARSE,
            dedupe_key=f"parse:{int(version.id)}:a1",
            payload={"batch": "intake", "expected_chunks": 11},
            document_id=int(document.id),
            version_id=int(version.id),
            run_after=CLOCK,
            request_id=SEEDED_REQUEST,
        )
        orphan_job = enqueue(
            session,
            tenant_id=int(tenant.id),
            kind=JobKind.REINDEX_ALL,
            dedupe_key="reindex_all:nightly",
            payload={},
        )
        hidden_job = enqueue(
            session,
            tenant_id=int(tenant.id),
            kind=JobKind.CHUNK,
            dedupe_key=f"chunk:{int(version.id)}:a1",
            payload={"expected_chunks": 11},
            document_id=int(peer_document.id),
        )
        other_job = enqueue(
            session,
            tenant_id=int(other.id),
            kind=JobKind.PARSE,
            dedupe_key="parse:999:a1",
            payload={},
            document_id=int(other_document.id),
        )
        session.flush()
        seeded: dict[str, int] = {
            "tenant_id": int(tenant.id),
            "other_tenant_id": int(other.id),
            "admin_id": int(admin.id),
            "member_id": int(member.id),
            "stranger_id": int(stranger.id),
            "document_id": int(document.id),
            "peer_document_id": int(peer_document.id),
            "other_document_id": int(other_document.id),
            "version_id": int(version.id),
            "job_id": int(main_job.id),
            "orphan_job_id": int(orphan_job.id),
            "hidden_job_id": int(hidden_job.id),
            "other_job_id": int(other_job.id),
        }
        session.commit()

    settings = Settings(
        _env_file=None, identity_source="trusted_headers", **(settings_kwargs or {})
    )
    client = TestClient(
        create_app(settings, session_factory=factory), raise_server_exceptions=False
    )
    try:
        yield World(client=client, factory=factory, **seeded)
    finally:
        engine.dispose()


def code_of(response: Any) -> str:
    return str(response.json()["error"]["code"])


def message_of(response: Any) -> str:
    return str(response.json()["error"]["message"])


def data_of(response: Any) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    assert response.json()["success"] is True
    return dict(response.json()["data"])


# ---------------------------------------------------------------------- 成功体


def test_the_success_body_has_exactly_ten_keys(tmp_path: Path) -> None:
    """十个键一个不多一个不少，且三个内部记账列不在里面。

    键集用**同集**而不是子集：少一格是文档漂移，多一格是把内部列升级成对外契约，两种坏法
    都要在这里红。`FORBIDDEN_KEYS` 单断一次是为了让「多了一格」的红话指向具体是哪一列。
    """
    with build_world(tmp_path) as world:
        data = data_of(world.read())

        assert frozenset(data) == PROGRESS_KEYS
        assert not (frozenset(data) & FORBIDDEN_KEYS)
        assert data["job_id"] == world.job_id


def test_a_queued_job_reads_back_the_queue_shape(tmp_path: Path) -> None:
    """pending 那一拍的十格逐字读数。

    `attempts == 0` 与 `finished_at is None` 是「还没跑过」的形状；`run_after` 是 seed 进去的
    那枚时刻的 ISO 串（**不带时区标记**，见下一格）；`kind` / `status` 是枚举的**落库值**
    而不是 repr——写成 `asdict` 直出时这两格会长成 `<JobKind.PARSE: 'parse'>`，端点仍回 200。
    """
    with build_world(tmp_path) as world:
        data = data_of(world.read())

        assert data == {
            "job_id": world.job_id,
            "kind": "parse",
            "status": "pending",
            "attempts": 0,
            "max_attempts": 3,
            "run_after": CLOCK.isoformat(),
            "finished_at": None,
            "document_id": world.document_id,
            "version_id": world.version_id,
            "request_id": SEEDED_REQUEST,
        }


def test_the_two_time_columns_carry_no_timezone_marker(tmp_path: Path) -> None:
    """`finished_at` 是 naive UTC 的 ISO 串：**不含 `Z` 也不含 `+00:00`**。

    库里存的就是裸值（`db/models/common.py` 的 `UTCDateTime`），我方在这里补时区等于凭空造一个
    库没有的事实。断的是**整串逐字相等**加两条否定，而不是只断「不含 Z」——后者对一个返回
    `str(datetime)` 的实现同样成立，而那个形状里没有微秒，调用方按 ISO 解析会拿到另一个时刻。
    """
    with build_world(tmp_path) as world:
        world.set_terminal(world.job_id, status=JobStatus.SUCCEEDED.value, finished_at=FINISHED)

        data = data_of(world.read())

        assert data["finished_at"] == FINISHED.isoformat()
        assert "Z" not in str(data["finished_at"])
        assert "+00:00" not in str(data["finished_at"])
        assert data["status"] == "succeeded"
        assert data["attempts"] == 1


def test_a_pending_job_may_have_no_run_after(tmp_path: Path) -> None:
    """`run_after` 可以是 `null`，那不是「读漏了」而是「立刻可跑」的形状。

    与 `claim` 谓词里的 `OR run_after IS NULL` 是同一件事（`workers/queue.py:enqueue` 的注记）：
    读端把 null 折成某个默认时刻，调用方就会把「现在就能领」读成「要等到那一刻」。
    """
    with build_world(tmp_path) as world:
        data = data_of(world.read(world.orphan_job_id))

        assert data["run_after"] is None
        assert data["kind"] == "reindex_all"


def test_a_job_without_document_coordinates_is_still_readable(tmp_path: Path) -> None:
    """两个坐标列都 `null` 的作业照样 200。

    `REINDEX_ALL` 这一类不挂在单个文档上（`db/models/job.py:60` 的注记），把「没有文档」当成
    「读不到」会让这一族作业永久不可查——而它恰好是最需要看进度的那种（全库回填）。
    """
    with build_world(tmp_path) as world:
        data = data_of(world.read(world.orphan_job_id))

        assert data["document_id"] is None
        assert data["version_id"] is None


def test_the_request_id_is_rendered_and_null_stays_null(tmp_path: Path) -> None:
    """`request_id` 回的是**库里那一行**的串；没有的那一行回 `null` 而不是空串（0010 的读端半边）。

    两向同格是因为它们合起来才挡住三种坏法：恒 `null`（漏渲染那一列）、恒本轮响应头的 id
    （`request.state.request_id` 顶替库里的值——读一次就把关联改写成了「这次读的动作」）、
    把 `None` 折成 `""`（历史行与 0010 之后漏接的那一发从此分不清，规矩 10）。第三种的判据是
    `is None` 而不是 `== ""` 或「假值」。

    与响应头那枚的**不等**也钉一句：seed 进去的是常量串而头里那枚是本轮生成的，两者相等只能是
    渲染取错了地方。
    """
    with build_world(tmp_path) as world:
        seeded = data_of(world.read())
        empty = data_of(world.read(world.orphan_job_id))

        assert seeded["request_id"] == SEEDED_REQUEST
        assert empty["request_id"] is None
        # 正对照：orphan 那一行在库里确实写着 NULL，否则上面两句断的是「读不到」而不是「没有」
        assert world.job_row(world.orphan_job_id)[10] is None
        assert world.job_row(world.job_id)[10] == SEEDED_REQUEST

        header = str(world.read().headers.get("x-request-id"))
        assert header, "本轮响应头没有 x-request-id：这一格的正对照失效，下面的断言会空过"
        assert header != SEEDED_REQUEST


def test_an_uploader_who_is_not_an_admin_can_read_it(tmp_path: Path) -> None:
    """普通成员读得到——这是与 `api/acl.py` 三枚端点**刻意相反**的一格。

    那份列表正面回答「谁能看这篇」，是裁决结果，所以必须管理员视图；这一份回答「我排的那条作业
    走到哪儿了」，而排队的人正是普通上传者（`POST /v1/documents` 对上传者不放管理员角色）。
    给它加角色闸等于让最需要的读者拿不到最需要的那句话。断言要跑在**真作业**上而不是一个
    不存在的 id 上，否则 403 与 404 都过得了「不是 200」那半句。
    """
    with build_world(tmp_path) as world:
        response = world.read(as_user=world.member_id)

        assert response.status_code == 200, response.text
        assert data_of(response)["job_id"] == world.job_id


# ---------------------------------------------------------------------- 禁发列


def test_the_failure_text_is_never_echoed(tmp_path: Path) -> None:
    """判死的那一行，响应里看不见失败文本的任何一段。

    `last_error` 的逐字形状是「异常类名: 消息 detail={…}」，里面折进了对象存储坐标（桶名与对象键
    经 `s3.object_coords` 进 detail）——那正是提交 `a9523b5` 从错误响应里摘掉的东西，没有理由从
    另一扇门放回来。断的是**整个正文**（不只是 `data`）：`error_envelope` 之外还有别的地方可能
    把它带出去，而这一格要的是「客户端拿到的字节里没有」。
    """
    with build_world(tmp_path) as world:
        world.set_terminal(world.job_id, status=JobStatus.REJECTED.value)
        world.poison_last_error(world.job_id)
        # 正对照：那一列在库里真的写着这段文本，否则下面的否定断言是空的。
        # 取 `[9]` 而不是 `[-1]`——0010 之后尾格是 `request_id`，`[-1]` 会指到那一列上去而这条
        # 断言仍然「看着像 last_error 的形状」（一段非空文本），只在下一句的否定上静默失效。
        assert str(world.job_row(world.job_id)[9]) == LAST_ERROR

        response = world.read()

        assert response.status_code == 200, response.text
        assert data_of(response)["status"] == "rejected"
        for fragment in LAST_ERROR_BUCKETS:
            assert fragment not in response.text


def test_the_idempotency_key_and_payload_are_not_upgraded_into_a_contract(tmp_path: Path) -> None:
    """`dedupe_key` 与 `payload` 不外发。

    把键的形状（`parse:{version}:a1`）吐出去等于把「键怎么拼」升级成对外契约，而规矩 14 的键作用域
    是明确要留改动余地的；`payload` 里躺着 `batch` / `expected_chunks` 这类我方内部键名。
    这一格与上一格分开是因为坏法不同：上一格是**泄漏**，这一格是**冻结**。
    """
    with build_world(tmp_path) as world:
        response = world.read()

        assert response.status_code == 200, response.text
        body = response.text
        assert "parse:" not in body
        assert "expected_chunks" not in body
        assert "intake" not in body


# ------------------------------------------------------------------------ 404


def test_the_three_facts_share_one_404_sentence(tmp_path: Path) -> None:
    """不存在 / 属别的租户 / 所属文档已软删——三种事实逐字同一句话。

    第三种要**先证它本来是 200**：软删文档不删作业（外键是 `SET NULL`），所以那一行还在库里，
    「一篇已经不存在的文档的导入进度」没有对外含义。不先跑正对照的话，一个恒 404 的实现同样绿。
    """
    with build_world(tmp_path) as world:
        assert world.read(world.hidden_job_id).status_code == 200
        world.soft_delete_document(world.peer_document_id)

        responses = [
            world.read(BIGINT_SIGNED_MAX),  # 本租户下没有这样一个作业
            world.read(world.other_job_id),  # 属别的租户
            world.read(world.hidden_job_id),  # 所属文档已软删
        ]

        assert [r.status_code for r in responses] == [404, 404, 404]
        assert {code_of(r) for r in responses} == {"not_found"}
        assert len({message_of(r) for r in responses}) == 1
        # 跨租户那条的正文里不许出现对面那一行的坐标，否则「同句」只是文案相同而数据仍在漏
        assert str(world.other_document_id) not in responses[1].text


def test_the_coordinate_404_is_not_merged_with_the_identity_403(tmp_path: Path) -> None:
    """身份层那句与坐标这句**不合并**：那是身份，这是坐标，运维据此分得清算法还是查数据。

    正对照排在同一条用例里：陌生用户拿一个**真**作业 id 打进来必须 403（身份先答），
    而不是 404（坐标后答）。反过来（先读坐标再判身份）会让「这个 id 存在吗」变成
    越权者可探测的问题——而两种下场的实现都「看起来是拒了」。
    """
    with build_world(tmp_path) as world:
        forbidden = world.read(as_user=world.stranger_id)
        absent = world.read(BIGINT_SIGNED_MAX)

        assert forbidden.status_code == 403
        assert absent.status_code == 404
        assert message_of(forbidden) != message_of(absent)
        assert message_of(absent) == _NOT_FOUND_MESSAGE
        # 两句各有各的指向：身份那句不许提坐标，坐标那句不许提用户。
        # 只断「不等」是不够的——`register_error_handlers` 换文案时两句可能悄悄并成一句。
        assert "作业" not in message_of(forbidden)
        assert "用户" not in message_of(absent)


# ------------------------------------------------------------------------ 422


@pytest.mark.parametrize(
    "raw",
    ["0", "-1", "abc", str(OVERSIZED), "1.5", "", " "],
    ids=lambda v: repr(v),
)
def test_a_garbage_coordinate_is_never_a_500(tmp_path: Path, raw: str) -> None:
    """垃圾坐标要么 422（pydantic 那一关）要么 404（路由匹配不到），**绝不 500**。

    越界那一档（`2**70`）尤其要紧：`BIGINT_SIGNED_MAX` 那道上界挡的是「SQLite 绑定参数期抛
    `OverflowError` → 用户侧 500」这条既有实测（2026-12-13）。`ValueError` 不是 API 面（规矩 21），
    但 422 与 500 是两种不同的运维处置。空串与纯空白走的是路由匹配（`/v1/jobs/` 命中不到这一枚），
    所以判据只钉**不是 5xx**，而不是钉一个具体码。
    """
    with build_world(tmp_path) as world:
        response = world.read(raw)

        assert response.status_code < 500, response.text
        if response.status_code == 422:
            assert code_of(response) == "validation_failed"


def test_the_rejected_coordinate_is_not_echoed(tmp_path: Path) -> None:
    """422 只回字段路径与原因，**不回显提交值**（`register_error_handlers` 那条口径）。

    挑的三个值都是「不会在别处巧合出现」的串：`abc`、一枚 22 位十进制、`1.5`。
    拿 `0` 或 `1` 断不回显会被响应里另一个计数巧合满足，那条断言就是空的。
    """
    with build_world(tmp_path) as world:
        for raw in ("abc", str(OVERSIZED), "1.5"):
            response = world.read(raw)

            assert response.status_code == 422, response.text
            assert raw not in response.text


def test_a_zero_padded_coordinate_is_normalized(tmp_path: Path) -> None:
    """`0007` 读的是 7 号作业，不是「另一个坐标」。

    非 strict 的整数路径注解放行前导零（pydantic 宽松模式），于是同一个作业有两种写法。
    这一格不是主张「前导零是契约」，而是钉住**归一化之后读的是同一行**——一个把它当字符串
    比对的实现会在这里 404，而那看起来像「作业不存在」。
    """
    with build_world(tmp_path) as world:
        padded = f"{world.job_id:04d}"
        assert padded != str(world.job_id)

        response = world.read(padded)

        assert response.status_code == 200, response.text
        assert data_of(response)["job_id"] == world.job_id


# ------------------------------------------------------------------------ 409


@pytest.mark.parametrize("column", ["kind", "status"], ids=lambda v: v)
def test_a_dirty_enum_is_a_409_that_points_at_the_column(tmp_path: Path, column: str) -> None:
    """枚举列躺着成员外的值 → 409，message 指名列与作业号，**脏值本身只进 detail**。

    为什么不「原样回显库里那个串」：调用方是按 `status` 分支的（`succeeded` 就该去检索、
    `rejected` 就不必再等），一条没约定过的值让它分支不进任何一支，而端点仍回 200——
    那比 409 更坏，因为它假装契约没变。列名进 message 是必要的指向（读者要知道该修哪一列），
    表名不进（那是把 schema 发给客户端）。
    """
    with build_world(tmp_path) as world:
        poison = getattr(world, f"poison_{column}")
        poison(world.job_id)

        response = world.read()

        assert response.status_code == 409, response.text
        assert code_of(response) == "conflict"
        message = message_of(response)
        assert column in message
        assert str(world.job_id) in message
        assert "ingest_job" not in message
        dirty = DIRTY_KIND if column == "kind" else DIRTY_STATUS
        assert dirty not in message


# -------------------------------------------------------------------- 只读性


def test_the_read_writes_nothing(tmp_path: Path) -> None:
    """这一发请求：对 `ingest_job` 与 `document` 零写、整行逐字不变。

    读端点偷偷写库在这枚端点上有两种真坏法：「顺手把 `attempts` 记一下」「读不到就补一行占位」——
    两种都不报错，而后者会让一枚 GET 变成写路径（并且撞上规矩 5 的提交点配额）。
    所以判据是**语句序列 + 整行回读**并列：只断响应字段看不出来，只断回读也看不出「写了又改回来」。

    **不断零 COMMIT**：`get_session` 在响应之后提交是规矩 5 钉住的那一处，读端点没有自己的事务，
    断「没有 COMMIT」等于把框架的提交点算成本端点的泄漏。
    """
    with build_world(tmp_path) as world:
        before = world.job_row(world.job_id)
        with world.factory() as probe, sql_trace_support.traced(probe) as captured:
            response = world.read()

        assert response.status_code == 200, response.text
        statements = [sql for sql, _ in captured]
        assert sql_trace_support.updates(captured, "ingest_job") == []
        assert sql_trace_support.updates(captured, "document") == []
        writes = [
            sql
            for sql in statements
            if sql.lstrip().upper().startswith(("UPDATE", "INSERT", "DELETE"))
        ]
        assert writes == [], writes
        assert world.job_row(world.job_id) == before


def test_the_read_path_takes_no_row_lock() -> None:
    """本模块的语法树里没有 `with_for_update`，也没有 `commit`。

    这条**只能按源码 AST 证，不能按语句证**——2026-12-14 的变异复验量到的：给窄读加一句
    `.with_for_update()`，26 条用例**全绿**。因为 SQLite 的方言在编译期把 `FOR UPDATE` 整段丢掉
    （同 `tests/test_workers_claim.py:987-1002` 钉的那件事），于是「录下的 SQL 里没有 FOR UPDATE」
    是一条**恒绿断言**。恒绿的守卫比没有守卫更糟：它让人以为那一格被守着。

    不取锁的理由在 `services/ingest/progress.py` 口径一：`get_session` 在响应**之后**才提交，
    读端点若持住行锁，锁的持有期等于整个响应期，而结算侧 `settle._lock_job` 对同一行加的是
    **阻塞**的 `FOR UPDATE`——一次慢客户端的轮询就能挡住 worker 落终态。
    AST 守的是写法（有人加回来当场红），「另一个连接真没被挡住」属真 MySQL 那一档，本文件不主张。
    """
    calls = {
        node.func.attr
        for node in ast.walk(ast.parse(inspect.getsource(progress_module)))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }

    assert "with_for_update" not in calls
    assert "commit" not in calls
    assert "rollback" not in calls
    # 正对照：判据不是「AST 里一个调用都没有」
    assert {"execute", "first"} <= calls


def test_the_visibility_check_carries_the_tenant_predicate(tmp_path: Path) -> None:
    """软删隐身那一发的 SELECT 里，`document` 的谓词带 `tenant_id`。

    规矩 14 那一族：不带就是把跨租户存在性做成可探测的。谓词少这一列在单租户测试库里
    **完全看不出来**（两个租户的行都在，而跨租户那一篇恰好也软删不掉），只有看编译出的语句
    才能发现。配一次正对照：同租户软删 → 404。
    """
    with build_world(tmp_path) as world:
        with world.factory() as probe, sql_trace_support.traced(probe) as captured:
            assert world.read().status_code == 200

        # `where_clause` 按 `" WHERE "`（单个空格）切，而编译出的语句在 `FROM` 与 `WHERE` 之间
        # 是换行——先归一化空白，否则切出空串、断言恒绿（这一族的假绿形状：装饰而非闸）
        flat = [" ".join(sql.split()) for sql, _ in captured]
        # 尾随空格是承重的：`FROM document` 也匹配 `FROM document_version`
        document_selects = [sql for sql in flat if "FROM document " in sql]
        assert document_selects, captured
        assert all("tenant_id" in sql_trace_support.where_clause(sql) for sql in document_selects)

        world.soft_delete_document(world.document_id)
        assert world.read().status_code == 404


# ------------------------------------------------------------------ 服务层直调


def test_an_absurd_job_id_is_404_not_a_driver_error(tmp_path: Path) -> None:
    """绕开 pydantic 的直调方：`job_id=True` 与 `2**70` 都是 404，而不是「1 号作业」或 500。

    两条各自挡一种坏法。`bool` 是 `int` 的子类，`job_id=True` 会让谓词变成 `id == 1`——
    把「输入是垃圾」读成「租户的第一条作业」，而那是一条**真存在的行**。越界整数不挡的话，
    在 SQLite 上抛的是绑定参数期的 `OverflowError`（不在 `AppError` 映射表里 ⇒ 用户侧 500）。
    HTTP 那层 `le=` 挡的是这次请求，挡不住 P7 回调与运维脚本。
    """
    with build_world(tmp_path) as world:
        for absurd in (True, OVERSIZED, 0, -1):
            with pytest.raises(NotFoundError) as excinfo:
                world.progress(job_id=absurd)
            assert excinfo.value.detail["job_id"] == str(absurd)


def test_a_broken_tenant_coordinate_is_a_bug_not_a_404(tmp_path: Path) -> None:
    """`tenant_id` 坏成非正整数是**我方装配错了**，走裸 `ValueError`（规矩 21 → 500 + 日志）。

    与上一格刻意分两侧：`job_id` 是这次请求填的坐标，坏值说「本租户下没有这样一个作业」完全成立；
    `tenant_id` 来自已过闸的 `ActorContext`，让它带着越界值触库的话谓词只是恒不成立，
    于是把「装配错了」读成「查无此作业」——那是把 bug 藏进一条正常响应。
    """
    with build_world(tmp_path) as world:
        with pytest.raises(ValueError) as excinfo:
            world.progress(tenant_id=0)

        assert "tenant_id" in str(excinfo.value)
        assert not isinstance(excinfo.value, NotFoundError)


def test_the_service_read_returns_scalars_not_entities(tmp_path: Path) -> None:
    """返回的是标量与枚举，不挂 ORM 实体——会话关掉之后仍读得到。

    挂实体的返回值一旦被调用方在会话关闭后读属性就是 `DetachedInstanceError`
    （与 `intake.IntakeResult` / `activation.ActivationResult` 同一条理由）。这条用例的形状
    就是那个坏法的正对照：`progress()` 里的 Session 在返回前已经退出。
    """
    with build_world(tmp_path) as world:
        progress = world.progress()

        assert progress.kind is JobKind.PARSE
        assert progress.status is JobStatus.PENDING
        assert progress.document_id == world.document_id
        assert progress.version_id == world.version_id
        assert progress.run_after == CLOCK
