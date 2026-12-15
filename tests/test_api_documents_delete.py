"""文档删除端点 `DELETE /v1/documents/{document_id}` 的用例：四键、幂等、冻结的射程、闸的次序。

**证明范围**：SQLite 文件库 + `TestClient`。这一批证的是**对外契约与那两次写的形状**——成功体躺着
哪四格、重放回的是库里那个时刻还是自己的时钟、冻结覆盖到哪一行不该覆盖哪一行、以及角色闸是不是
真排在文档读之前。两件事在替身级**按语句证不出来**，因此本文件的对应格换了量具：

- **`FOR UPDATE` 在 SQLite 方言里编译期就被整段丢掉**（`tests/test_api_jobs.py:641-664` 量过的同一
  件事），「录下的 SQL 里出现了 FOR UPDATE」是恒绿断言。所以锁那一维按**源码 AST** 守，且与详情
  那一格（`test_the_read_path_takes_no_row_lock`）**正好相反**：那个模块不许出现 `with_for_update`，
  本模块**必须**出现——没有锁读，「墓碑早就在」这件事就看不见。
- **另一条连接能否落进这个窗口**属真库（`tests/test_api_documents_delete_mysql.py`）。库级写锁让
  「并发提交墓碑」在 SQLite 上结构上跑不起来（`rules/workers.md` 的实测结论），所以本文件不主张
  「删除的竞态已验」，只主张语句形状与**同一事务内的次序**。

**「冻结」这句话由两半合成**（`services/documents/removal.py` 口径二）：pending 一族由本端点冻，
running 一族由 `workers/handlers.py` 的入口判定接住。本文件只管前半，后半在
`tests/test_workers_handlers.py`；**别把本文件的绿读成「整条链停了」**——只冻 pending 时，一条正在
running 的 PARSE 跑完照样排 CHUNK。

与 `test_api_documents_detail.py` 的**造世界差**同样是判定：那边不走上传通路也不排作业（详情只要
主档与指针的形状），这边**必须走 `enqueue`**——`ingest_job` 的行正是被测对象，而且它们要盖住
`discard_pending` 的四种不该一视同仁的输入（pending / running / 已终态 / 白名单外的 kind）。
"""

from __future__ import annotations

import ast
import inspect
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
import kb.services.documents.removal as removal_module
import sql_trace_support
from documents_api_support import auth
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.core.errors import NotFoundError, PermissionDeniedError, ValidationError
from kb.db.base import Base
from kb.db.models import Document, IngestJob
from kb.db.models.enums import JobKind, JobStatus, UserRole
from kb.main import create_app
from kb.services.acl.guards import _NOT_DOCUMENT_ADMIN_MESSAGE, _NOT_GRANT_ADMIN_MESSAGE
from kb.services.documents.reads import _NOT_FOUND_MESSAGE
from kb.services.documents.removal import _FREEZE_TOKEN, _FROZEN_KINDS, soft_delete_document
from kb.services.ingest.progress import _NOT_FOUND_MESSAGE as _JOB_NOT_FOUND_MESSAGE
from kb.workers.claim import claim_next_jobs
from kb.workers.queue import enqueue

#: seed 用的两枚时刻。naive UTC。`SEED_AT` 落 `run_after`（非空才有「冻结不许清它」可断），
#: `LOCKED_AT` 落那条 running 行的租约列——它的**值不变**就是「本端点不碰别人的租约」的读数。
SEED_AT = datetime(2026, 12, 14, 9, 30, 0)
LOCKED_AT = datetime(2026, 12, 14, 9, 31, 0)

#: 成功体的四个键。写在这里而不是只靠 `test_api_docs.py`：那边证「文档与代码同步」，
#: 这里证「这次真删回来的那四格是哪四格」——平铺一层，不嵌 `data.document`。
REMOVAL_KEYS = frozenset({"document_id", "deleted_at", "already_applied", "jobs_rejected"})

#: 身份层那句 403。全仓没有可 import 的常量（`ActorContext` 装配处直接抛带字面串的
#: `PermissionDeniedError`），所以这里按字面值钉。三句必须互不相同——其中一句没有产地是
#: 最该红的那一格。
IDENTITY_SENTENCE = "用户不存在或不属于当前租户"

#: 会被本轮判死的五档，**从 `JobKind` 现取**而不是把 `removal._FROZEN_KINDS` 展开当地基：
#: seed 与逐行 status 读数都以这份清单为准，于是「判死了哪五档」由端点行为证，不由常量自证。
#: 那个私有名只出现在最后那格白名单守卫里（它数的是「新增 kind 会不会自动被扫掉」）。
FROZEN_KINDS = (
    JobKind.PARSE,
    JobKind.CHUNK,
    JobKind.EMBED,
    JobKind.INDEX,
    JobKind.ACL_RECOMPUTE,
)

#: `remove_direct` 的「没传这个参数」标记。刻意不是 `None`——`None` 是被测坐标之一。
_UNSET = object()

#: `2**70` 与 `0` 在路径上被 `DocumentIdPath` 双界挡成 422；直调方没有那一关，服务层的
#: `is_plausible_id` 得把它们翻成与「查无此行」同一句 404——SQLite 绑定期那是裸 `OverflowError`，
#: 越过 pydantic 逃出来就是用户侧 500。
OVERSIZED = 2**70


@dataclass(frozen=True, slots=True)
class World:
    """一次用例的世界。所有 id 在 seed 的 Session 关闭前取成标量（同详情那份）。"""

    client: TestClient
    factory: sessionmaker[Session]
    tenant_id: int
    other_tenant_id: int
    admin_id: int
    boss_id: int
    member_id: int
    dept_admin_id: int
    stranger_id: int
    victim_id: int
    version_id: int
    peer_id: int
    other_doc_id: int
    #: 被冻的那五档 → job id（按 kind 索引，五处断言都要按档点名）
    frozen: dict[JobKind, int]
    #: 不该被冻的三行：一条 running、一条已 succeeded、一条 `REINDEX_ALL`（白名单外）
    running_job_id: int
    done_job_id: int
    reindex_job_id: int
    #: 同租户另一篇文档的 pending 行——「按 document_id 过滤」的反面对照
    peer_job_id: int

    # -------------------------------------------------------------------- 端点

    def delete(self, document_id: object = None, *, as_user: int | None = None) -> Any:
        """**判 `is None` 而不是判真值**：越界那一组要发 `document_id=0`，
        `document_id or self.victim_id` 会把 0 悄悄换成合法 id，一条本该 422 的请求变 200。"""
        target = self.victim_id if document_id is None else document_id
        return self.client.delete(f"/v1/documents/{target}", headers=self._who(as_user))

    def detail(self, document_id: int, *, as_user: int | None = None) -> Any:
        return self.client.get(f"/v1/documents/{document_id}", headers=self._who(as_user))

    def progress(self, job_id: int, *, as_user: int | None = None) -> Any:
        return self.client.get(f"/v1/jobs/{job_id}", headers=self._who(as_user))

    def grants(self, document_id: int, *, as_user: int | None = None) -> Any:
        return self.client.get(f"/v1/documents/{document_id}/acl", headers=self._who(as_user))

    def _who(self, as_user: int | None) -> dict[str, str]:
        tenant = self.tenant_id if as_user != self.stranger_id else self.other_tenant_id
        return auth(tenant, self.admin_id if as_user is None else as_user)

    # ---------------------------------------------------------------------- 库面

    def tombstone(self, document_id: int | None = None) -> tuple[Any, ...]:
        """主档窄读三列：墓碑、指针、`updated_at`。**不取实体**——`deleted_at` 用例之后整实体读
        会把枚举列一起拉进来，而这里只需要三列（`rules/http-entry.md` 的窄读那一族）。"""
        target = self.victim_id if document_id is None else document_id
        with self.factory() as session:
            row = session.execute(
                select(
                    Document.deleted_at,
                    Document.current_version_id,
                    Document.updated_at,
                ).where(Document.id == target)
            ).first()
        if row is None:
            raise AssertionError(f"文档 {target} 不在库里：seed 没落住")
        return tuple(row)

    def job(self, job_id: int) -> dict[str, Any]:
        """作业行窄读七列。`status` 按 cast 取原始串：判死后的那一行要能比出**逐字**没变，
        而枚举结果处理器会把 running 那行读成成员（比较起来等价于另一种写法，看不出方言侧差异）。"""
        with self.factory() as session:
            row = session.execute(
                select(
                    IngestJob.status,
                    IngestJob.last_error,
                    IngestJob.finished_at,
                    IngestJob.locked_by,
                    IngestJob.locked_at,
                    IngestJob.attempts,
                    IngestJob.run_after,
                ).where(IngestJob.id == job_id)
            ).first()
        if row is None:
            raise AssertionError(f"作业 {job_id} 不在库里：seed 没落住")
        status, last_error, finished_at, locked_by, locked_at, attempts, run_after = row
        return {
            "status": str(status),
            "last_error": last_error,
            "finished_at": finished_at,
            "locked_by": locked_by,
            "locked_at": locked_at,
            "attempts": attempts,
            "run_after": run_after,
        }

    def pending_ids(self) -> set[int]:
        with self.factory() as session:
            rows = session.execute(
                select(IngestJob.id).where(IngestJob.status == JobStatus.PENDING)
            ).all()
        return {int(row[0]) for row in rows}

    def clear_tombstone(self) -> None:
        """绕过 ORM 把墓碑擦掉，模拟「恢复」那一档（今天的库里 `deleted_at` 只有本模块写过，
        所以这个形状只能由裸 SQL 造）。它存在的唯一理由：让第二次删除走进**新删**那一支而不是
        幂等支，从而观察「无 pending 可冻」时通道返回什么。"""
        with self.factory() as session:
            session.execute(
                text("UPDATE document SET deleted_at = NULL WHERE id = :id"),
                {"id": self.victim_id},
            )
            session.commit()

    def queue_late_job(self) -> int:
        """**删除之后**再排一条本篇的 pending 作业。幂等重放那一支不许碰它——这是「幂等」与
        「每次都扫一遍」的分界（`removal.py` 口径三），也是本文件最容易被写反的一格。"""
        with self.factory() as session:
            job = enqueue(
                session,
                tenant_id=self.tenant_id,
                kind=JobKind.PARSE,
                dedupe_key=f"late-parse-{self.version_id}",
                document_id=self.victim_id,
                version_id=self.version_id,
            )
            session.commit()
            return int(job.id)

    def claim_round(self) -> set[int]:
        """领一轮。返回领到的 id。**不提交**，Session 退出即回滚——这一发只为读「哪些行还可领」，
        不许把领取写进被后续用例读的那个状态。"""
        with self.factory() as session:
            claimed = claim_next_jobs(
                session,
                worker_id="worker-a",
                now=SEED_AT + timedelta(days=1),
                kinds=list(FROZEN_KINDS),
            )
            session.rollback()
            return {int(job.job_id) for job in claimed}

    # ------------------------------------------------------------------ 服务层

    def remove_direct(
        self,
        *,
        tenant_id: int | None = None,
        operator_id: int | None = None,
        document_id: object = _UNSET,
        now: datetime | None = None,
    ) -> Any:
        """直调服务层。HTTP 走不到的形状都在这里：越界坐标被 pydantic 先挡，aware 时钟端点不传。

        两个形状要记住。**缺省标记不能用 `None`**：`None` 本身是被测坐标之一（`is_plausible_id`
        的一种坏法），拿它当「没传」就等于把那一格偷偷换成合法 id。「不提交」也是刻意的——服务层
        只 flush，退出 `with` 时那次写入随之作废，所以**本通道只能用于断言抛出与语句形状**；
        要观察落住的结果就走 `delete()`（`get_session` 才是本仓唯一的 HTTP 提交点）。
        """
        with self.factory() as session:
            return soft_delete_document(
                session,
                tenant_id=self.tenant_id if tenant_id is None else tenant_id,
                operator_id=self.admin_id if operator_id is None else operator_id,
                document_id=self.victim_id if document_id is _UNSET else document_id,  # type: ignore[arg-type]
                now=SEED_AT if now is None else now,
            )


def _seed_job(
    session: Session,
    *,
    tenant_id: int,
    kind: JobKind,
    document_id: int,
    dedupe_key: str,
    version_id: int | None = None,
    status: JobStatus = JobStatus.PENDING,
    run_after: datetime | None = None,
) -> int:
    """排一行并按需涂成目标状态。**走 `enqueue` 而不是直构造 `IngestJob`**：坐标对账
    （`_require_target`）与被测通路共用同一份真实形状，直构造会绕过它并让「版本行不在」这类
    seed 错误静默落库。状态用赋值而不是 claim——本轮要的是「已经 running」的**结果**，不是领取。

    `dedupe_key` 由调用方逐行给定：**按 `(kind, document_id)` 自动拼会让同一 kind 的第二行
    静默顶掉第一行**（`enqueue` 命中幂等就返回既有行），于是 running 那一发其实是 pending 那一发，
    而「running 不被冻」那格绿得毫无内容。
    """
    job = enqueue(
        session,
        tenant_id=tenant_id,
        kind=kind,
        dedupe_key=dedupe_key,
        document_id=document_id,
        version_id=version_id,
        run_after=run_after,
    )
    if status is not JobStatus.PENDING:
        job.status = status
    session.flush()
    return int(job.id)


@contextmanager
def build_world(tmp_path: Path) -> Iterator[World]:
    """装配一个只开了数据库的应用：删除端点不碰索引、不碰对象存储、不碰模型——与详情同一条主张，
    而它在写端点上更值得钉（「删了就顺手刷索引」是本端点最容易被顺手加上去的一半，那半属后续轮）。
    """
    engine: Engine = create_engine(f"sqlite:///{tmp_path / 'delete.db'}")
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)
    with factory() as session:
        tenant = f.make_tenant(session, "acme")
        other = f.make_tenant(session, "globex")
        kb = f.make_kb(session, tenant, "hr")
        other_kb = f.make_kb(session, other, "ops")
        admin = f.make_user(session, tenant, "admin", role=UserRole.KB_ADMIN)
        boss = f.make_user(session, tenant, "boss", role=UserRole.SUPER_ADMIN)
        member = f.make_user(session, tenant, "member")
        dept = f.make_user(session, tenant, "dept", role=UserRole.DEPT_ADMIN)
        stranger = f.make_user(session, other, "stranger", role=UserRole.KB_ADMIN)

        victim = f.make_document(session, tenant, kb, "差旅报销制度")
        peer = f.make_document(session, tenant, kb, "考勤制度")
        other_doc = f.make_document(session, other, other_kb, "竞业协议")
        version = f.make_version(session, tenant, victim, 1, is_active=True)
        peer_version = f.make_version(session, tenant, peer, 1, is_active=True)
        victim.current_version_id = int(version.id)
        peer.current_version_id = int(peer_version.id)
        session.flush()

        frozen: dict[JobKind, int] = {}
        for kind in FROZEN_KINDS:
            frozen[kind] = _seed_job(
                session,
                tenant_id=int(tenant.id),
                kind=kind,
                document_id=int(victim.id),
                dedupe_key=f"queued:{kind.value}:{version.id}",
                # ACL_RECOMPUTE 的 version_id 恒 NULL（生产形状），按版本过滤恰好漏掉它
                version_id=None if kind is JobKind.ACL_RECOMPUTE else int(version.id),
                run_after=SEED_AT + timedelta(minutes=5) if kind is JobKind.EMBED else None,
            )
        running = _seed_job(
            session,
            tenant_id=int(tenant.id),
            kind=JobKind.PARSE,
            document_id=int(victim.id),
            dedupe_key=f"running:parse:{version.id}",
            version_id=int(version.id),
            status=JobStatus.RUNNING,
        )
        done = _seed_job(
            session,
            tenant_id=int(tenant.id),
            kind=JobKind.INDEX,
            document_id=int(victim.id),
            dedupe_key=f"done:index:{version.id}",
            version_id=int(version.id),
            status=JobStatus.SUCCEEDED,
        )
        reindex = _seed_job(
            session,
            tenant_id=int(tenant.id),
            kind=JobKind.REINDEX_ALL,
            document_id=int(victim.id),
            dedupe_key=f"queued:reindex:{version.id}",
        )
        peer_job = _seed_job(
            session,
            tenant_id=int(tenant.id),
            kind=JobKind.CHUNK,
            document_id=int(peer.id),
            dedupe_key=f"queued:chunk:{peer_version.id}",
            version_id=int(peer_version.id),
        )

        # running 那一行要有租约才像现场：持有者、租约起点、`attempts` 三列**逐字不许被冻覆盖**
        job_row = session.get(IngestJob, running)
        assert job_row is not None
        job_row.locked_by = "worker-a"
        job_row.locked_at = LOCKED_AT
        job_row.started_at = LOCKED_AT
        job_row.attempts = 1
        done_row = session.get(IngestJob, done)
        assert done_row is not None
        done_row.finished_at = LOCKED_AT
        done_row.attempts = 1
        session.commit()

        seeded: dict[str, Any] = {
            "tenant_id": int(tenant.id),
            "other_tenant_id": int(other.id),
            "admin_id": int(admin.id),
            "boss_id": int(boss.id),
            "member_id": int(member.id),
            "dept_admin_id": int(dept.id),
            "stranger_id": int(stranger.id),
            "victim_id": int(victim.id),
            "version_id": int(version.id),
            "peer_id": int(peer.id),
            "other_doc_id": int(other_doc.id),
            "frozen": frozen,
            "running_job_id": running,
            "done_job_id": done,
            "reindex_job_id": reindex,
            "peer_job_id": peer_job,
        }

    settings = Settings(_env_file=None, identity_source="trusted_headers")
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


def only_update_on(captured: list[tuple[str, Any]], table: str, column: str) -> tuple[str, Any]:
    """`sql_trace_support.only_update` 的本地薄封装，只为把红话换成带表名列名的说法。

    不改量具本身（它被六个文件共用），也不在这层加判据——「恰好一条」已经住在量具里，
    这里重复数一遍就会有两处「什么叫恰好」。
    """
    return sql_trace_support.only_update(captured, table, column)


# ---------------------------------------------------------------------- 成功体


def test_the_success_body_has_exactly_four_keys(tmp_path: Path) -> None:
    """四键同集、平铺一层，且 `jobs_rejected` 报的是**计数**而不是 id 清单。

    键集用同集而不是子集：少一格是文档漂移，多一格是把内部列（`locked_by`、`version_id` 那类）
    升级成对外契约。`jobs_rejected` 是整数而非数组——终态行不可回退，清单对外没有可跟进的动作
    （`api/documents.py:_removal_reads`）。
    """
    with build_world(tmp_path) as world:
        data = data_of(world.delete())

        assert frozenset(data) == REMOVAL_KEYS
        assert data["document_id"] == world.victim_id
        assert data["already_applied"] is False
        assert data["jobs_rejected"] == len(FROZEN_KINDS)
        assert isinstance(data["deleted_at"], str)


def test_the_tombstone_echoes_what_the_database_stored(tmp_path: Path) -> None:
    """响应里的 `deleted_at` 逐字等于库里那一列，且**不带 `Z` 也不带 `+00:00`**。

    返回值来自回读而不是内存里那个 `moment`（`removal.py` 口径五）：并发已经落过一个更早的时刻时，
    报那个真值。替身级证不了「更早的那个时刻」（库级写锁挡着），但证得了**取的是列值**——把返回
    改成 `now.isoformat()` 在这一格同样过，所以并列一条库里回读的逐字比较；两条否定挡的是「顺手
    补时区」，那是凭空造一个库没有的事实。
    """
    with build_world(tmp_path) as world:
        data = data_of(world.delete())
        stored = world.tombstone()[0]

        assert stored is not None
        assert data["deleted_at"] == stored.isoformat()
        assert not data["deleted_at"].endswith("Z")
        assert "+00:00" not in data["deleted_at"]


def test_the_tombstone_and_the_frozen_rows_share_one_instant(tmp_path: Path) -> None:
    """墓碑与五条被冻行的 `finished_at` **是同一个时刻**——端点只读一次时钟。

    这格挡的是一个具体改法：`removal.py` 自己 `utc_now()` 一次、`discard_pending` 内部再读一次。
    两次读在提交后仍然全是 200，只有排障时看得出来——「同一次删除落的两行，时间差 4 毫秒」会让人
    怀疑中间还有一次往返。时钟在端点读一次、一路透传，是 `rules/workers.md` 那条「一轮只读一次时钟」
    在 HTTP 侧的同族。
    """
    with build_world(tmp_path) as world:
        data = data_of(world.delete())
        moment = datetime.fromisoformat(data["deleted_at"])

        assert world.tombstone()[0] == moment
        for job_id in world.frozen.values():
            assert world.job(job_id)["finished_at"] == moment, job_id


def test_a_frozen_row_names_the_condition_that_killed_it(tmp_path: Path) -> None:
    """`last_error` 带 `document_deleted` 前缀，且**不是** worker 侧那族的形状。

    留痕不许静默（规矩 10）：一行停在 `rejected` 而不说为什么，运维只能猜。而 HTTP 侧这族与
    handler 入口那族（`JobDocumentDeletedError` 经 `runner._failure_text` 折成「类名: 消息
    detail=…」那一串）
    **必须分得开**——「谁把这行判死的」是两件事：删除请求 vs 领取后的入口判定，处置路径完全不同
    （前者查调用方，后者查排队侧）。所以这里同时断前缀在场与那条形状**不在**场。
    """
    with build_world(tmp_path) as world:
        world.delete()

        for job_id in world.frozen.values():
            text = str(world.job(job_id)["last_error"])
            assert text.startswith(f"{_FREEZE_TOKEN}: ")
            assert str(world.victim_id) in text
            assert "Error:" not in text
            assert "detail=" not in text


def test_the_message_names_the_condition_without_leaking_coordinates(tmp_path: Path) -> None:
    """四键之外不许多给：`last_error` 全文不进响应体（与 `GET /v1/jobs/{id}` 同一取舍）。

    `docs/api.md` 的字段表只有那四格。把 `last_error` 顺手回显等于让删除端点成为「作业失败文案」
    的第二个出口——那个出口在册欠账里挂着（`rules/http-entry.md` 末节：要放开得先给
    `runner._failure_text` 补一个码）。
    """
    with build_world(tmp_path) as world:
        body = world.delete().json()

        assert frozenset(body) == frozenset({"success", "data"})
        assert _FREEZE_TOKEN not in str(body)


# -------------------------------------------------------------- 冻结的射程与后果


def test_only_the_pending_rows_of_the_whitelist_are_frozen(tmp_path: Path) -> None:
    """八行作业四种下场，逐行点名。这一格是「定点按 kind 终态化」那句话的全部含义。

    - 五档 pending → `rejected` + `finished_at` + `last_error`；
    - 那条 **running** 行不动（它由 handler 入口判定接住，本端点抢它的持有者就是伪造留痕）；
    - 那条 **succeeded** 行不动（已是终态，重写成 rejected 等于改写历史）；
    - 那条 **REINDEX_ALL** 仍在 pending（白名单刻意不是全集，见下面那条守卫用例）；
    - **同租户另一篇文档**的 pending 行不动（按 `document_id` 过滤，不是按租户扫）。

    「五档」里包含一条 `version_id` 为 NULL 的 ACL_RECOMPUTE——按版本过滤会恰好漏掉软删最该清的
    那一族，所以它在这批里是承重样本，不是凑数。
    """
    with build_world(tmp_path) as world:
        before = {kind: world.job(job_id) for kind, job_id in world.frozen.items()}
        running_before = world.job(world.running_job_id)
        done_before = world.job(world.done_job_id)
        reindex_before = world.job(world.reindex_job_id)
        peer_before = world.job(world.peer_job_id)

        data = data_of(world.delete())

        assert data["jobs_rejected"] == len(FROZEN_KINDS)
        for kind, job_id in world.frozen.items():
            row = world.job(job_id)
            assert row["status"] == JobStatus.REJECTED.value, kind
            assert row["finished_at"] is not None, kind
            assert before[kind]["finished_at"] is None, kind
        assert world.job(world.running_job_id) == running_before
        assert world.job(world.done_job_id) == done_before
        assert world.job(world.reindex_job_id) == reindex_before
        assert world.job(world.peer_job_id) == peer_before


def test_the_frozen_rows_keep_their_history_columns(tmp_path: Path) -> None:
    """判死只写三列：`status` / `last_error` / `finished_at`。`attempts` 与 `run_after` 原样留着。

    那条 EMBED 行 seed 了非空 `run_after`。清它等于抹掉「它本来还要等多久」这条留痕，而留着它对
    worker 无威胁——领取谓词是 `status = pending`（`tests/test_workers_discard.py` 已按语句证过
    SET 列集；这格证的是端点通路上的同一件事，两条不重叠）。
    """
    with build_world(tmp_path) as world:
        embed = world.job(world.frozen[JobKind.EMBED])
        assert embed["run_after"] == SEED_AT + timedelta(minutes=5)

        world.delete()

        after = world.job(world.frozen[JobKind.EMBED])
        assert after["run_after"] == embed["run_after"]
        assert after["attempts"] == embed["attempts"] == 0
        assert after["locked_by"] is None


def test_a_frozen_job_is_no_longer_claimable(tmp_path: Path) -> None:
    """删完再领一轮：**五条一行都领不到**，而对照那两条（peer / REINDEX_ALL）仍在可领集合里。

    这格把「冻结」从「列值改了」升成「链路真的停了」——`status` 写对但领取谓词漏判的话，前面那些
    断言全绿而作业照跑。反面对照是必需的：只断「那五条领不到」对一个「领取恒返回空」的实现同样过。
    领取那一发**不提交**（`World.claim_round` 里回滚），否则它自己就把剩下的行改成了 running。
    """
    with build_world(tmp_path) as world:
        assert world.frozen.keys() <= set(FROZEN_KINDS)
        assert world.peer_job_id in world.claim_round()

        world.delete()
        claimed = world.claim_round()

        assert not (set(world.frozen.values()) & claimed), claimed
        assert world.peer_job_id in claimed


def test_a_restored_row_freezes_nothing_yet_still_reports_zero(tmp_path: Path) -> None:
    """墓碑被绕过 ORM 擦掉后再删一次：走**新删**那一支，冻 0 条，且 `UPDATE ingest_job` 一次都不发。

    上面那条重放用例证的是「幂等支不进通道」；这一格证的是通道**自己**的第二道闸——第一次删除
    已把那五行判成 `rejected`，第二次的候选 SELECT 带 `status = pending`，因此候选集为空，而
    `discard_pending` 在候选为空时**根本不发 UPDATE**（`settle.py` 三遍形状的第三格）。摘掉那个
    status 谓词，这一格就红：五行会被重写 `last_error`，「谁把它们判死的」改成第二次的原因
    （规矩 10）。

    它也把 `jobs_rejected` 与 `already_applied` 拆成两件独立的事：这一发 `already_applied` 为假
    （库里刚才没有墓碑）而计数仍为 0——把两者当同一个布尔的实现会在这里红。墓碑本身要重新落住，
    否则「冻了 0 条」只是因为压根没删成，那一格就退化成装饰。所以这一发走 **HTTP** 而不是直调：
    直调那条通道不提交（`removal.py` 零 commit 是硬口径），落不住就读不到。
    """
    with build_world(tmp_path) as world:
        world.delete()
        first = {kind: world.job(job_id) for kind, job_id in world.frozen.items()}
        world.clear_tombstone()
        assert world.tombstone()[0] is None  # 正对照：恢复真的落住了，否则下面全是装饰

        with world.factory() as probe, sql_trace_support.traced(probe) as captured:
            again = data_of(world.delete())
        updates = sql_trace_support.updates(captured, "ingest_job")

        assert again["already_applied"] is False
        assert again["jobs_rejected"] == 0
        assert updates == [], updates
        for kind, job_id in world.frozen.items():
            assert world.job(job_id) == first[kind], kind
        assert world.tombstone()[0] is not None


# ------------------------------------------------------------------------ 幂等


def test_a_replay_reports_the_stored_tombstone_and_touches_nothing(tmp_path: Path) -> None:
    """重放 ⇒ 200 + `already_applied=True` + **库里那个时刻**，且那支零 `UPDATE ingest_job`。

    三个易写错的地方同时被这格挡住：

    1. 回自己的时钟（`now`）而不是库里的值——等于把「什么时候删的」这件已发生的事改写一次；
    2. 「每次都扫一遍」——**在两次删除之间排出去的那条 pending 行**（`queue_late_job`）会被第二次
       删除判死。那句话在 `removal.py` 口径三里写着，这格是它唯一的牙齿；
    3. 把重放报成 404——一次网络重试逼出客户端一个本该不存在的错误分支。
    """
    with build_world(tmp_path) as world:
        first = data_of(world.delete())
        late = world.queue_late_job()
        tombstone = world.tombstone()

        with world.factory() as probe, sql_trace_support.traced(probe) as captured:
            again = data_of(world.delete())
        statements = [" ".join(sql.split()) for sql, _ in captured]

        assert again["already_applied"] is True
        assert again["deleted_at"] == first["deleted_at"]
        assert again["jobs_rejected"] == 0
        assert sql_trace_support.updates(captured, "ingest_job") == []
        assert sql_trace_support.updates(captured, "document") == []
        assert world.job(late)["status"] == JobStatus.PENDING.value
        assert world.tombstone() == tombstone
        # 正对照：这一发确实读了那行（幂等判据不是「什么都没做所以什么都没查」）
        assert any("FROM document " in sql for sql in statements), statements


def test_a_replay_still_needs_not_see_the_jobs_at_all(tmp_path: Path) -> None:
    """重放那支对 `ingest_job` **一条语句都不发**。

    与上一条分开的理由：上一条断「没有 UPDATE」，这一条断「连候选读都没发」。一个先 `SELECT`
    再判幂等的实现过得了上一条、红在这一条——它多花一次往返，更重要的是它把「重放也扫了一遍队列」
    做成了可见成本（一篇被反复重试删除的文档会持续敲作业表）。
    """
    with build_world(tmp_path) as world:
        world.delete()

        with world.factory() as probe, sql_trace_support.traced(probe) as captured:
            assert data_of(world.delete())["already_applied"] is True
        statements = [" ".join(sql.split()).upper() for sql, _ in captured]

        assert not [sql for sql in statements if "FROM INGEST_JOB" in sql], statements


# ------------------------------------------------------------ 闸的次序与三句话


@pytest.mark.parametrize("coordinate", [9_999_999, 1])
def test_the_gate_answers_before_any_document_row_is_read(tmp_path: Path, coordinate: int) -> None:
    """非管理员拿坐标（存在的与不存在的各一发）都得到 403，且**一条 `FROM document` 都没发**。

    不可枚举性靠的是**次序**（`removal.py` 口径一）：闸先跑，读后跑。不是靠把两种下场并成一句
    ——那是详情端点的做法，这一侧刻意相反（详情的读端不设闸）。
    「没读 document」必须由语句证：只断 403 的话，一个「先查存在性再判角色」的实现同样过，
    而那正是把「这篇存在吗」泄露给越权调用方的形状。第二发取的是**合法但不存在**的 id——
    「403 还是 404」这个问题本身就是探测，两种答案都要在同一格里被否掉。
    """
    with build_world(tmp_path) as world:
        with world.factory() as probe, sql_trace_support.traced(probe) as captured:
            response = world.delete(coordinate, as_user=world.member_id)
        statements = [" ".join(sql.split()) for sql, _ in captured]

        assert response.status_code == 403, response.text
        assert message_of(response) == _NOT_DOCUMENT_ADMIN_MESSAGE
        assert not [sql for sql in statements if "FROM document " in sql], statements
        assert any("FROM user " in sql for sql in statements), statements


@pytest.mark.parametrize("as_user", ["member_id", "dept_admin_id"])
def test_the_gate_shuts_the_roles_outside_the_allowed_set(tmp_path: Path, as_user: str) -> None:
    """`member` 与 `dept_admin` 都是 403，且回的是**删除**那句而不是授权那句。

    `dept_admin` 在场是有意义的：它的语义是「只管本部门那份」，而闸手里只有「调用者是谁」，
    放行它等于凭空承诺一条从没实现的部门范围判定（`guards.py` 的 `_ADMIN_ROLES` 注记）。
    话术不并用的那半：把「无权修改文档授权」回给一个想删文档的人，运维会去翻 `acl_grant` 并在那里
    找不到原因（规矩 10）。
    """
    with build_world(tmp_path) as world:
        response = world.delete(as_user=getattr(world, as_user))
        body = world.delete(world.peer_id, as_user=getattr(world, as_user))

        assert response.status_code == 403, response.text
        assert code_of(response) == "permission_denied"
        assert message_of(response) == _NOT_DOCUMENT_ADMIN_MESSAGE
        assert body.status_code == 403
        assert world.tombstone(world.peer_id)[0] is None


@pytest.mark.parametrize("as_user", ["admin_id", "boss_id"])
def test_the_gate_opens_for_both_admin_roles(tmp_path: Path, as_user: str) -> None:
    """`kb_admin` 与 `super_admin` 放行集相同——两枚管理员角色都删得动。

    只测 `kb_admin` 会放过一个「放行集写成单个成员」的实现；只测 `super_admin` 会把最常见的
    部署（只有知识库管理员）留在没验的位置上。
    """
    with build_world(tmp_path) as world:
        data = data_of(world.delete(as_user=getattr(world, as_user)))

        assert data["already_applied"] is False
        assert world.tombstone()[0] is not None


def test_the_three_denial_sentences_are_three_sentences(tmp_path: Path) -> None:
    """身份层、授权侧、删除侧三句 403 互不相同。

    这一格是「话术不许互相顶替」在 HTTP 面上的读数：`detail.reason` 词汇两枚闸共用（区分进日志），
    但**对客户端说的话**按端点分。合并任意两句都会让运维少一个方向——读到「无权修改文档授权」的人
    不会去查 `document.deleted_at`，反之亦然。未知 user_id 那一句是身份层的（`api/identity.py`），
    它排在角色闸之前，所以那发请求压根到不了删除侧。
    """
    with build_world(tmp_path) as world:
        delete_denied = world.delete(as_user=world.member_id)
        grant_denied = world.grants(world.peer_id, as_user=world.member_id)
        identity_denied = world.delete(as_user=999_999)

        assert [delete_denied.status_code, grant_denied.status_code] == [403, 403]
        assert message_of(delete_denied) == _NOT_DOCUMENT_ADMIN_MESSAGE
        assert message_of(grant_denied) == _NOT_GRANT_ADMIN_MESSAGE
        assert message_of(identity_denied) == IDENTITY_SENTENCE
        assert identity_denied.status_code == 403
        three = {
            message_of(delete_denied),
            message_of(grant_denied),
            message_of(identity_denied),
        }
        assert len(three) == 3, three


# ------------------------------------------------------------------ 读不到的形状


def test_a_missing_coordinate_and_a_foreign_one_share_one_404(tmp_path: Path) -> None:
    """「不存在」与「属别的租户」逐字同句同体，且**外租那篇没被动过**。

    这里只有**两**种事实共用一句，与详情的三种差一格：已软删在删除端点上是幂等成功（200），
    不是 404。那句话不是遗漏而是本端点的定义——分叉它才回得出 `already_applied`。
    跨租户那一发拿的是**本租真实存在的一篇**（peer，属 acme）由另一租户的管理员发起：他的闸是开的
    （自己是 globex 的 kb_admin），挡他的是锁读谓词里的 `tenant_id`（规矩 14）。拿 peer 而不是拿
    「另一租户自己的那篇」——后者会 200，因为那篇真在他的租户里（正对照第三发量的就是这件事）。
    并列断墓碑仍为 NULL，否则「404 但顺手把别人的删了」这种实现照样绿。
    """
    with build_world(tmp_path) as world:
        missing = world.delete(9_999_999)
        foreign = world.delete(world.peer_id, as_user=world.stranger_id)
        own = world.delete(world.other_doc_id, as_user=world.stranger_id)

        assert [missing.status_code, foreign.status_code] == [404, 404]
        assert message_of(missing) == _NOT_FOUND_MESSAGE
        assert message_of(foreign) == message_of(missing)
        assert code_of(foreign) == code_of(missing)
        assert world.tombstone()[0] is None
        assert world.tombstone(world.peer_id)[0] is None
        assert own.status_code == 200
        assert world.tombstone(world.other_doc_id)[0] is not None


def test_the_delete_does_not_wash_the_columns_it_promised_to_keep(tmp_path: Path) -> None:
    """删成之后：指针与现役版一字未动，`GET /v1/documents/{id}` 与 `GET /v1/jobs/{id}` 双双隐身。

    `current_version_id` 与 `DocumentVersion.is_active` 是**日后恢复的前提**（口径四），
    洗掉它们等于把软删做成物理删除的前半。隐身那一半第一次可达：progress 的「所属文档已软删」
    那一支此前没有生产者（写 `deleted_at` 的通路今天只有本模块），所以这格同时是那条谓词的
    第一个真调用样本——`SET NULL` 外键让作业行仍在库里且读得到，缺那道谓词它就是个 200。
    """
    with build_world(tmp_path) as world:
        pointer = world.tombstone()[1]
        assert pointer == world.version_id
        assert world.detail(world.peer_id).status_code == 200

        world.delete()

        assert world.tombstone()[1] == pointer
        assert world.detail(world.victim_id).status_code == 404
        assert world.progress(world.frozen[JobKind.PARSE]).status_code == 404
        assert message_of(world.progress(world.frozen[JobKind.PARSE])) == _JOB_NOT_FOUND_MESSAGE
        # 正对照：同租户另一篇的详情与它的作业仍读得到，隐身不是全局失效
        assert world.detail(world.peer_id).status_code == 200
        assert world.progress(world.peer_job_id).status_code == 200


# ------------------------------------------------------------ 越界：两关各挡一次


def test_out_of_range_coordinates_are_422_over_http(tmp_path: Path) -> None:
    """路径坐标越界在 pydantic 那一关就 422，压根进不到服务层。

    `DocumentIdPath` 与详情**是同一个对象**（`api/fields.py`），所以这一格顺带证了「同一对边界」
    不是两处各抄一份——`fields.py` 改掉上界，详情与删除会一起红。
    """
    with build_world(tmp_path) as world:
        responses = [world.delete(raw) for raw in (0, -1, OVERSIZED, "abc")]

        assert [response.status_code for response in responses] == [422, 422, 422, 422]
        assert world.tombstone()[0] is None


@pytest.mark.parametrize("coordinate", [0, -1, OVERSIZED, True, None, "7"])
def test_an_out_of_range_coordinate_is_a_404_at_the_service_layer(
    tmp_path: Path, coordinate: object
) -> None:
    """绕开 pydantic 的直调方：`is_plausible_id` 把六种「不可能是一行主键」翻成同一句 404，
    并且**在读 document 之前就短路**。

    `True` 与 `"7"` 是刻意并列的两种坏法：`isinstance(True, int)` 为真，而 `"7"` 在 SQLite 会被
    隐式转成 7——短路判据是**类型 + 区间**两件事，缺一样就把一个布尔说成「1 号文档」并把一个字符串
    说成合法坐标。越界那格在 SQLite 上原本的下场是裸 `OverflowError` → 用户侧 500（规矩 21 反面）。
    """
    with build_world(tmp_path) as world:
        with (
            world.factory() as probe,
            sql_trace_support.traced(probe) as captured,
            pytest.raises(NotFoundError) as raised,
        ):
            world.remove_direct(document_id=coordinate)
        statements = [" ".join(sql.split()) for sql, _ in captured]

        assert raised.value.message == _NOT_FOUND_MESSAGE
        assert not [sql for sql in statements if "FROM document " in sql], statements
        assert world.tombstone()[0] is None


def test_a_broken_tenant_coordinate_is_422_before_anything_reads(tmp_path: Path) -> None:
    """`tenant_id=0` 直调 ⇒ `ValidationError`（422 那一族），且没读 document。

    租户形状由闸内部的 `positive_id` 负责，本函数刻意**不再补一遍** `require_positive_id`
    （`removal.py` 那句「补了也够不到」的用例侧兑现）：闸排在最前，非正整数在那一关就是 422，
    走不到坐标自查。这一格是那条说法的牙齿——若有人「顺手补上」，红话会是这里的异常类型变了，
    而不是多出一条对外不可达的死分支被谁发现。
    """
    with build_world(tmp_path) as world:
        with (
            world.factory() as probe,
            sql_trace_support.traced(probe) as captured,
            pytest.raises(ValidationError),
        ):
            world.remove_direct(tenant_id=0)
        statements = [" ".join(sql.split()) for sql, _ in captured]

        assert not [sql for sql in statements if "FROM document " in sql], statements
        assert world.tombstone()[0] is None


def test_an_aware_clock_is_a_bug_and_not_a_404(tmp_path: Path) -> None:
    """`now` 带时区抛裸 `ValueError`（不洗成 naive），且一条 document 读都没发。

    按规矩 21 这是**我方调用方的 bug**：生产侧 500 + 日志，处置人是写调用点的人。翻成 422 会把
    运维支到「让客户端改参数」的死路上——客户端根本没填过任何时间。与上一条同属「越过 pydantic 的
    入参」，下场刻意不同：租户是网关能影响的形状（有 422 话术），时钟只有我方自己能写错。
    """
    with build_world(tmp_path) as world:
        with pytest.raises(ValueError):
            world.remove_direct(now=datetime.now(UTC))

        assert world.tombstone()[0] is None


def test_the_gate_runs_before_the_coordinate_check(tmp_path: Path) -> None:
    """非管理员 + 越界坐标 ⇒ **403**，不是 422 也不是 404。

    守卫次序（闸 → 时钟 → 坐标形状 → 才碰 document 行）在这里第二次起作用：坐标自查若排在闸前面，
    一个 member 就能用两种越界值的**话术差**探测我方哪道闸先跑——探测的不是文档存在性，同样是白送的
    信息。（经 HTTP 到不了服务层：`0` 在 pydantic 那一关就是 422，所以这格走直调反证「闸先到」。）
    """
    with build_world(tmp_path) as world:
        with (
            world.factory() as probe,
            sql_trace_support.traced(probe) as captured,
            pytest.raises(PermissionDeniedError),
        ):
            world.remove_direct(operator_id=world.member_id, document_id=0)
        statements = [" ".join(sql.split()) for sql, _ in captured]

        assert not [sql for sql in statements if "FROM document " in sql], statements


# -------------------------------------------------------------- 两次写的语句形状


def test_the_delete_writes_two_tables_in_a_hard_order(tmp_path: Path) -> None:
    """一次删除 = 恰好两条 UPDATE，且**墓碑先于冻结**；零 INSERT、零 DELETE、不碰版本表。

    次序是 `removal.py` 口径二的全部内容，而它**不需要并发就能观察**——同一事务内的语句序列是
    录下来的，于是这一格在替身级就有牙齿（与「并发只能断形状」那条排除项不同族）。反排的代价要说白：
    作业先进终态而墓碑没落，等于把一篇**还活着**的文档的链路掐了，且终态行不可回退
    （`uq_ingest_job_tenant_dedupe_key` 是永久的，重传同一文件会命中那条死行）。
    「提交后终态看不出区别」正是它此前只由 docstring 自律的原因；本格把它换成用例。
    """
    with build_world(tmp_path) as world:
        with world.factory() as probe, sql_trace_support.traced(probe) as captured:
            assert data_of(world.delete())["jobs_rejected"] == len(FROZEN_KINDS)
        statements = [sql for sql, _ in captured]
        doc_updates = sql_trace_support.updates(captured, "document")
        job_updates = sql_trace_support.updates(captured, "ingest_job")

        def _first_index(table: str) -> int:
            head = sql_trace_support.update_head(table)
            return next(
                index for index, sql in enumerate(statements) if head.match(sql.lstrip().upper())
            )

        assert len(doc_updates) == 1
        assert len(job_updates) == 1
        assert _first_index("document") < _first_index("ingest_job")
        assert sql_trace_support.updates(captured, "document_version") == []
        writes = [
            sql for sql in statements if sql.lstrip().upper().startswith(("INSERT", "DELETE "))
        ]
        assert writes == [], writes


def test_the_tombstone_update_is_guarded_and_tenant_scoped(tmp_path: Path) -> None:
    """墓碑那条 UPDATE：SET 恰好两列（`deleted_at` + `updated_at`），WHERE 三件齐全。

    `updated_at` 是 `TimestampMixin.onupdate` 带的，属既有列语义而不是「顺手多写一列」——但它必须
    **在场**：写进 SET 列集而不是靠排除串维持，才能让「多写一列」这个变异与「没写」分得清
    （`rules/workers.md` 的 PARSE 第 4 条同一条取舍）。谓词三件里 `deleted_at IS NULL` 是守卫
    （不覆盖已经落过的墓碑），`tenant_id` 是规矩 14，`id` 是坐标——少了守卫这一支时两侧报的数
    还相同（都是 0），拿 rowcount 当判据就把「翻成了」与「没翻」并成一件事（规矩 12）。
    """
    with build_world(tmp_path) as world:
        with world.factory() as probe, sql_trace_support.traced(probe) as captured:
            world.delete()
        statement, _ = only_update_on(captured, "document", "deleted_at")
        flat = " ".join(statement.split())

        assert sql_trace_support.update_setting(flat) == {"deleted_at", "updated_at"}
        where = sql_trace_support.where_clause(flat)
        assert "deleted_at IS NULL" in where
        assert "tenant_id" in where
        assert "id" in where


def test_the_freeze_selects_by_document_and_updates_by_locked_ids(tmp_path: Path) -> None:
    """冻结的两句话按各自该带的谓词：**候选按 `document_id`，批更新按 `id IN`**。

    `settle.discard_pending` 是三遍形状（候选 `SELECT … FOR UPDATE` → 空集直接返回 → 按候选 id
    批 UPDATE → 回读），所以按版本过滤这件事只会出现在**候选那句**里。`version_id IN (…)` 是这一族
    最省字的错法——`ACL_RECOMPUTE` 行的 `version_id` 恒 NULL，按版本过滤恰好漏掉软删最该清的那一族，
    而漏掉的样子是「已删文档的主体集下次物化时才被发现」，一条 409 而不是报错。上面那条按 kind 逐行
    点名的用例已挡住行为，这里挡的是语句：改成「先取版本 id 清单再 IN」在替身级仍可能过（NULL 不进
    IN 清单），但候选那句一旦带上 `version_id` 就红。

    UPDATE 那句反过来要**不**带 `document_id`——它按加过锁的那批 id 打，换成按文档重筛等于把
    「候选集」与「被改的行」交给两个不同的谓词，中间任何人都能排进一条新的 pending（规矩 12 的回读
    判据也因此失去对象）。SET 三列 + `updated_at`，逐列点名。
    """
    with build_world(tmp_path) as world:
        with world.factory() as probe, sql_trace_support.traced(probe) as captured:
            world.delete()
        statement, _ = only_update_on(captured, "ingest_job", "status")
        flat = " ".join(statement.split())
        selects = [
            sql_trace_support.where_clause(" ".join(sql.split()))
            for sql, _ in captured
            if " FROM ingest_job " in " ".join(sql.split())
        ]

        assert sql_trace_support.update_setting(flat) == {
            "status",
            "last_error",
            "finished_at",
            "updated_at",
        }
        update_where = sql_trace_support.where_clause(flat)
        assert "ingest_job.id IN (" in update_where, update_where
        assert "tenant_id" in update_where
        assert "status" in update_where, "第二道闸：只改仍是 pending 的那几行"
        assert "document_id" not in update_where, update_where
        assert selects, captured
        assert any("document_id" in where for where in selects), selects
        assert not [where for where in selects if "version_id" in where], selects


# ---------------------------------------------------------------- AST 与守卫


def test_the_removal_module_locks_and_never_opens_a_transaction() -> None:
    """`removal.py` 的语法树里**必须有** `with_for_update`，且没有 `commit` / `rollback`。

    这一格与 `test_api_documents_detail.py::test_the_read_path_takes_no_row_lock` 是**反方向**的：
    读端不许锁，写端必须锁——没有锁读，「墓碑早就在」这件事看不见（本事务的第一次读是角色闸那句
    `SELECT user`，普通读会落进它的一致性视图，看不见并发提交的墓碑，于是把「已删」报成本次新删。
    SQLite 上 `FOR UPDATE` 不报错也不生效，这句话只能按源码证）
    按源码证而不是按语句证的理由在文件头。扫描按**函数节点**取（同文件的 `_stamp_tombstone` 不带锁，
    按模块扫「有没有出现」也够，但零 `commit` 那一半要数**调用次数**，所以整棵模块树走一遍）。
    """
    tree = ast.parse(inspect.getsource(removal_module))
    locks = 0
    commits = 0
    rollbacks = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute):
                if func.attr == "with_for_update":
                    locks += 1
                elif func.attr == "commit":
                    commits += 1
                elif func.attr == "rollback":
                    rollbacks += 1
    names = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}

    assert locks == 1, locks
    assert commits == 0
    assert rollbacks == 0
    assert {"soft_delete_document", "_lock_deleted_at", "_stamp_tombstone"} <= names


def test_the_idempotent_branch_returns_before_touching_the_jobs() -> None:
    """幂等支在源码上就**不含** `discard_pending`——它是在返回前分岔，不是冻完再说 0。

    「不调 `discard_pending`」与「调了但返回空」在响应体上逐字相同（`jobs_rejected=0`），只在
    「第二次删除会不会判掉别人刚排出去的行」上分叉。上面两条用例各挡一侧的行为（重放不碰迟排的那条、
    恢复后再删冻不到已判死的行），这一格挡的是**代码顺序**：万一有人把分岔挪到冻结之后（先扫一遍
    再判 `already_applied`），前两条在替身级未必同时红（取决于种子行状态），而这格的红话直接指向
    「幂等支里出现了一次冻结调用」。三格不重叠：两枚行为 + 一枚结构。

    顺带钉本模块**只直写 `document` 一张表**：作业那一半只许走第四枚通道。`discard_pending` 的
    调用点全仓唯一（两处调用点之一，另一处属回收站那一族，今天没有），数死它挡的是「在 `removal.py`
    里另起一条 UPDATE ingest_job」——那会绕开候选加锁、空集不发 UPDATE、回读代替 rowcount 三件事。
    """
    tree = ast.parse(inspect.getsource(removal_module))
    func = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "soft_delete_document"
    )
    discards = [
        node
        for node in ast.walk(func)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "discard_pending"
    ]
    gate = next(
        node
        for node in func.body
        if isinstance(node, ast.If) and any(isinstance(n, ast.Return) for n in node.body)
    )

    assert len(discards) == 1, discards
    assert gate.lineno < discards[0].lineno, (gate.lineno, discards[0].lineno)
    assert "already_applied=True" in ast.unparse(gate), ast.unparse(gate)
    assert not [
        node
        for node in ast.walk(gate)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "discard_pending"
    ], ast.unparse(gate)
    assert [ast.unparse(node) for node in ast.walk(tree) if isinstance(node, ast.Call)].count(
        "update(Document)"
    ) == 1, "本模块应当只落墓碑一处直写"
    assert "IngestJob" not in {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}


def test_the_frozen_kinds_are_every_kind_but_the_exempted_ones() -> None:
    """白名单守卫：`JobKind` 全集减去 `_FROZEN_KINDS` 必须**恰好是**豁免集。

    这条不是装饰而是「新增 kind 时不许自动被软删扫掉」的唯一闸口：`_FROZEN_KINDS` 刻意不是全集，
    理由写在那份常量注释里（「以后新增的 kind 自动被扫掉」是一件没人审过的默认行为）。红话会精确
    指出多出来的是哪一员——那是「该来改这里」的点名，比在 review 里靠人记着强（同
    `tests/test_job_chain_closed.py` 的双向守卫一族，两条不重叠：那条数的是「有没有生产者」）。

    豁免的判据是「这条 kind 的作业挂在谁身上」，不是「它有没有 handler」，别把两者混成一条：
    `REINDEX_ALL` 进豁免集是因为压根没有 handler、跑都没跑过，谈不上「被删文档掐掉」；反过来，
    **不挂 `document_id` 的那一类作业**也**不该**进白名单——`discard_pending` 的谓词是
    `(tenant_id, document_id, kind, status)`，按文档扫本来就扫不到它，放进去等于给一条永不误伤
    的谓词加成员，还会让读者误以为「删一篇文档会冻结那一类作业」。
    两条理由一起留着，下一员进来时按「挂在谁身上」判；集合大小由 `JobKind` 现算，
    不写进本函数的名字也不写进散文（同 `rules/http-entry.md` 那条「散文不写端点总数」）。
    """
    assert set(JobKind) - set(_FROZEN_KINDS) == {JobKind.REINDEX_ALL}
    assert JobKind.ACL_RECOMPUTE in _FROZEN_KINDS
    assert len(_FROZEN_KINDS) == len(FROZEN_KINDS)
