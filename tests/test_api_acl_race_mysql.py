"""`acl_grant` 两支写端在同一篇文档上互撞，在真 MySQL 8.4 上的读数（默认 skip）。

对上 `docs/progress/p6-round2.md:203-225` 的并发族清单，以及 `.claude/rules/acl.md` 里那句
「加锁点放在任何 grant 读写之前」。这个文件审的是**授权写端的串行到底靠什么成立**——`grants.py`
在纸面上给了两层保护，而它们的承重完全不同：

- `_lock_document`（`grants.py:418-435`）先锁文档主行；
- `_find_grant`（`grants.py:455-478`）的 docstring 主张「这条读走唯一索引、在 InnoDB 上顺带对
  **未存在的那一行**加 next-key 锁，让『查了再插』是原子的」。

第 1 格的读数是：**生产通路上真正串行的是父行锁**——两发同键 `add_grant` 排到同一条 `document`
行锁上，后发那支在 `already` 那一支上落地，库里一行、`ingest_job` 一条。第 2 格把 next-key 那句
**单独**量出来（直接调 `_find_grant`，不经 `_lock_document`），因为它是那句 docstring 唯一能被
证伪的形状：量到「挡得住」就说明主张独立成立，量到「挡不住」就说明**兜住重复的是那条唯一索引
而不是锁**，文档要改（本轮只测不修）。

顺带第 1 格还证了 `_lock_document` 口径 2 那句「锁定读不受该视图约束」：B 的一致性读视图建立在
A 提交**之前**（B 的第一句是角色闸那句 `SELECT user`），而 B 的 `_find_grant` 仍然看见了 A 刚提交
的那一行。这是本仓第一次有真库读数把「快照读」与「锁定读」分开钉住——与
`tests/test_qanswer_records_mysql.py` 第 2 格是同一件事的两面（那一格证快照读**会**读旧值）。

跑法（只有 MySQL 必须真。**库名那一格是占位**：本文件不建表也不迁移，要指一枚**已在 head**
的 scratch 库——2026-12-14 那批读数用的 `kb_p6r4` 自 2026-12-19 起已不在主栈，在册清单与
口径见 `.claude/rules/environment.md`「主栈在册库清单」一节）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \\
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=<已在 head 的 scratch 库> \\
      uv run pytest tests/test_api_acl_race_mysql.py -q --no-cov
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator

import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

import factories as f
from kb.db.models import AclGrant, IngestJob, Tenant
from kb.db.models.enums import PrincipalType, UserRole
from kb.services.acl import grants as grants_module
from kb.services.acl.grants import GrantResult, add_grant, revoke_grant
from mysql_race_support import SessionBook, ThreadCall, mysql8_engine

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

_TENANT = 990_105

#: 防挂死：同 `test_qanswer_records_mysql.py`。这一族若不串行，代价是「插出两行同键授权」而不是红
_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

#: A 持锁时长，同时是「B 至少等这么久」的下界来源
_HOLD_SECONDS = 0.6

_REASON = "跨部门项目需要看到这篇"


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    eng = mysql8_engine(lock_wait_seconds=_LOCK_WAIT_SECONDS, statement=_LOCK_WAIT_STATEMENT)
    _wipe(eng)
    yield eng
    _wipe(eng)
    eng.dispose()


@pytest.fixture()
def sessions(engine: Engine) -> Iterator[SessionBook]:
    book = SessionBook(engine)
    _wipe(engine)
    yield book
    book.close_all()
    _wipe(engine)


def _wipe(eng: Engine) -> None:
    """按外键次序清场，只按那一个租户删。表名是本文件写死的字面量。"""
    with eng.begin() as conn:
        for table in ("ingest_job", "acl_grant", "document_version", "document", "knowledge_base"):
            conn.execute(
                text(f"delete from {table} where tenant_id = :t"),
                {"t": _TENANT},
            )
        for table in ("user", "department"):
            conn.execute(
                text(f"delete from {table} where tenant_id = :t"),
                {"t": _TENANT},
            )
        conn.execute(text("delete from tenant where id = :t"), {"t": _TENANT})


class _World:
    """种好的四个坐标：操作者、被授权主体、文档。"""

    def __init__(self, admin_id: int, principal_id: int, document_id: int) -> None:
        self.admin_id = admin_id
        self.principal_id = principal_id
        self.document_id = document_id


def _seed(sessions: SessionBook) -> _World:
    """租户 + 一个 KB_ADMIN + 一个被授权用户 + 一篇文档，**全部已提交**。

    对面那条连接看不见未提交的行，而本文件每格都要「A 持着锁、B 同时在跑」。
    主体行用真 `user` 行：`_writable_subject` 会查主体存在性，缺行是 422 而不是竞态。
    """
    session = sessions.make()
    tenant = Tenant(id=_TENANT, name="并发族授权复核", slug="aclrace")
    session.add(tenant)
    session.flush()
    admin_id = int(f.make_user(session, tenant, "admin", role=UserRole.KB_ADMIN).id or 0)
    principal_id = int(f.make_user(session, tenant, "bob").id or 0)
    kb = f.make_kb(session, tenant, slug="aclrace")
    document_id = int(f.make_document(session, tenant, kb).id or 0)
    session.commit()
    return _World(admin_id, principal_id, document_id)


def _add(world: _World, session: Session) -> grants_module.GrantChange:
    """一发真 `add_grant` + 提交（端点由 `get_session` 提交，测试里自己补那一步）。"""
    change = add_grant(
        session,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        document_id=world.document_id,
        principal_type=PrincipalType.USER,
        principal_id=world.principal_id,
        reason=_REASON,
    )
    session.commit()
    return change


def _grant_rows(sessions: SessionBook, world: _World) -> list[int]:
    """这篇文档下现在有几条授权行，回它们的 id（新事务，看见的是已提交的账面）。"""
    probe = sessions.make()
    try:
        return list(
            probe.scalars(
                select(AclGrant.id).where(AclGrant.document_id == world.document_id)
            ).all()
        )
    finally:
        sessions.forget(probe)


def _job_keys(sessions: SessionBook, world: _World) -> list[str]:
    """本租户排出去的作业幂等键（按 id 升序）。用于「四种结果只有两种派发」那条口径的并发版。"""
    probe = sessions.make()
    try:
        return list(
            probe.scalars(
                select(IngestJob.dedupe_key)
                .where(IngestJob.tenant_id == _TENANT)
                .order_by(IngestJob.id)
            ).all()
        )
    finally:
        sessions.forget(probe)


def test_two_admins_adding_the_same_grant_serialise_on_the_document_row_lock(
    sessions: SessionBook,
) -> None:
    """第 1 格：同键两发 `add_grant` → 一支 created 一支 already，一行一作业，B 等过 A 的提交。

    三条读数各自都在承重：

    1. **B 的耗时 >= A 的持锁时长**：串行是真的发生了，而不是「两发恰好没撞上」。
    2. **`grant_rows == 1`**：那条 `(document_id, principal_type, principal_ref)` 唯一索引没有
       被迫出场——它今天仍是兜底，不是常态路径。
    3. **`keys` 只有一条 `grant_added`**：口径三「四种结果只有两种派发」在**并发**下也成立，
       输的那一支既不写行也不排作业（`change.job_id is None`）。

    另外这一格顺手钉住 `_lock_document` 口径 2 那句「锁定读不受该视图约束」：B 的读视图建立在
    A 提交之前（B 的第一句语句是角色闸那句 `SELECT user`，那时 A 还持着锁），而 B 的 `_find_grant`
    仍回读到 A 那一行 ⇒ 落 `already`。**如果**哪天 `_find_grant` 被改成普通 SELECT，这一格会先红。
    """
    world = _seed(sessions)
    holder = sessions.make()
    first = add_grant(
        holder,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        document_id=world.document_id,
        principal_type=PrincipalType.USER,
        principal_id=world.principal_id,
        reason=_REASON,
    )
    assert first.result is GrantResult.CREATED

    rival = ThreadCall(lambda: _add(world, sessions.make()), name="grant-rival").start()
    time.sleep(_HOLD_SECONDS)
    holder.commit()
    rival.finish()

    assert rival.error is None, f"对面那一发没等到锁，而是直接失败：{rival.error!r}"
    assert rival.elapsed >= _HOLD_SECONDS, (
        f"B 只用了 {rival.elapsed:.2f}s：它没在文档行锁上排队，那句「加锁点在任何读写之前」是错话"
    )
    second = rival.value
    assert second.result is GrantResult.ALREADY, (
        f"并发同键落成了 {second.result}：`_find_grant` 的锁定读没看见刚提交的那一行，口径二要看"
    )
    assert second.job_id is None, f"already 那一支还排了作业 {second.job_id}：口径三在并发下失效"
    assert _grant_rows(sessions, world) == [first.grant_id]
    assert _job_keys(sessions, world) == [
        f"acl_recompute:grant_added:{world.document_id}:grant:{first.grant_id}"
    ]


def test_a_locking_read_on_a_missing_unique_key_blocks_the_concurrent_insert(
    sessions: SessionBook,
) -> None:
    """第 2 格：单独量 `_find_grant` 那句 next-key 主张——**不经** `_lock_document`。

    生产通路量不到它（第 1 格说明父行锁先把两发排开了），所以这一格直接使那同一个函数：
    A 对**还不存在**的那一行做锁定读（唯一键三列齐备 ⇒ 走唯一索引），不提交；B 插同一键。

    - 挡住（B 等满 `_LOCK_WAIT_SECONDS` 拿 1205）⇒ 那句 docstring 独立成立，「查了再插」的原子性
      有两层而不是一层。
    - 挡不住（B 立刻插进去）⇒ 兜住重复的**只有**那条唯一索引，而 `_write_grant_row` 的
      `except IntegrityError` 回读会在「对面未提交」时回读落空 ⇒ 原样抛 → 用户侧 500。那时要改
      的是 docstring 与那句「顺带加 next-key 锁」的主张，本轮只把读数记下来。
    """
    world = _seed(sessions)
    waiter = sessions.make()
    waiter_session = sessions.make()
    found = grants_module._find_grant(
        waiter,
        tenant_id=_TENANT,
        document_id=world.document_id,
        kind=PrincipalType.USER,
        identity=str(world.principal_id),
    )
    assert found is None, "预置行不该存在：这一格审的是缺行时的锁形状"

    inserter = ThreadCall(lambda: _raw_insert(world, waiter_session), name="grant-inserter").start()
    time.sleep(_HOLD_SECONDS)
    inserter.finish()
    waiter.rollback()

    if isinstance(inserter.error, OperationalError) and "1205" in str(inserter.error):
        assert inserter.elapsed >= _LOCK_WAIT_SECONDS - 0.5, (
            f"1205 来得太早（{inserter.elapsed:.2f}s）：不像等满了超时"
        )
        assert _grant_rows(sessions, world) == []
        return
    assert inserter.error is None, f"对面那一发红的不是锁：{inserter.error!r}"
    pytest.fail(
        f"next-key 主张不成立：B 在 {inserter.elapsed:.2f}s 内直接插入了同一唯一键，"
        "`_find_grant` 的 docstring 那句「让查了再插是原子的」要改成「靠唯一索引兜」"
    )


def _raw_insert(world: _World, fresh: Session) -> int:
    """另一条连接上裸插一行同键授权（不写 grant 之外的东西，也不排作业）。

    Session 由主线程建好交进来：`SessionBook` 的台账不是线程安全的。
    """
    grant = AclGrant(
        tenant_id=_TENANT,
        document_id=world.document_id,
        principal_type=PrincipalType.USER,
        principal_ref=str(world.principal_id),
        reason=_REASON,
        created_by=world.admin_id,
    )
    fresh.add(grant)
    fresh.flush()
    grant_id = int(grant.id)
    fresh.commit()
    return grant_id


def test_revoke_then_add_on_one_document_take_two_jobs_and_two_grant_ids(
    sessions: SessionBook,
) -> None:
    """第 3 格：撤与加交错在同一篇文档上 → 两个 grant id、两条作业，旧 id 不复用。

    A 撤掉那条授权并**按住不提交**，B 同键加回。B 排在同一把文档行锁后面；A 提交后 B 的
    `_find_grant` 看不见被删的行（它已提交删除），于是走 `created` 落一条**新行**。

    读数的价值在那两个键：`batch` 是 `grant:{grant_id}`，旧行与新行 id 不同 ⇒
    `acl_recompute:grant_revoked:{doc}:grant:{old}` 与 `acl_recompute:grant_added:{doc}:grant:{new}`
    是两个键，**不会互相吞**。这是「同一文档先撤后加不能折叠成一条」这件事第一次有真库读数——
    它在替身级是靠数作业条数证的，而 SQLite 上没有行锁，两支其实从未真的并过。
    """
    world = _seed(sessions)
    opener = sessions.make()
    created = _add(world, opener)
    old_id = int(created.grant_id or 0)

    holder = sessions.make()
    revoked = revoke_grant(
        holder,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        document_id=world.document_id,
        grant_id=old_id,
    )
    assert revoked.result is GrantResult.REVOKED

    rival = ThreadCall(lambda: _add(world, sessions.make()), name="grant-again").start()
    time.sleep(_HOLD_SECONDS)
    holder.commit()
    rival.finish()

    assert rival.error is None, f"重新授权那一发失败了：{rival.error!r}"
    assert rival.elapsed >= _HOLD_SECONDS, (
        f"它只等了 {rival.elapsed:.2f}s，没排在那把文档锁后面：撤与加是两个世界"
    )
    again = rival.value
    assert again.result is GrantResult.CREATED, (
        f"撤完之后同键加回落成了 {again.result}：撤销其实没落住"
    )
    new_id = int(again.grant_id or 0)
    assert new_id != old_id, "新旧同 id：`grant:{id}` 这个 batch 会把撤与加折叠成同一个键"
    assert _grant_rows(sessions, world) == [new_id]
    assert _job_keys(sessions, world) == [
        f"acl_recompute:grant_added:{world.document_id}:grant:{old_id}",
        f"acl_recompute:grant_revoked:{world.document_id}:grant:{old_id}",
        f"acl_recompute:grant_added:{world.document_id}:grant:{new_id}",
    ]


def test_two_revokes_of_one_grant_leave_exactly_one_job(sessions: SessionBook) -> None:
    """第 4 格：两发撤同一条 → 一支 `revoked` 一支 `absent`，作业只有一条。

    `absent` 是**零写入**（口径三）。并发下这一条最容易破：后发那支的 `revoke_grant` 锁定读如果
    读到了未提交的删除，就会「撤成功」两次、排两条 `GRANT_REVOKED`——而两条键相同
    （`grant:{同一 id}`）⇒ 会被 `(tenant_id, dedupe_key)` 幂等吞回一条，账面看着对，实际是
    **靠幂等键遮掉了锁的失效**。所以这一格要断的是 `absent` 那个**分类**，不是作业条数。
    """
    world = _seed(sessions)
    created = _add(world, sessions.make())
    grant_id = int(created.grant_id or 0)

    holder = sessions.make()
    first = revoke_grant(
        holder,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        document_id=world.document_id,
        grant_id=grant_id,
    )
    assert first.result is GrantResult.REVOKED

    def _revoke_again() -> GrantResult:
        session = sessions.make()
        change = revoke_grant(
            session,
            tenant_id=_TENANT,
            operator_id=world.admin_id,
            document_id=world.document_id,
            grant_id=grant_id,
        )
        session.commit()
        return change.result

    rival = ThreadCall(_revoke_again, name="revoke-rival").start()
    time.sleep(_HOLD_SECONDS)
    holder.commit()
    rival.finish()

    assert rival.error is None, f"第二次撤销失败了：{rival.error!r}"
    assert rival.elapsed >= _HOLD_SECONDS, (
        f"第二次撤销没等锁（{rival.elapsed:.2f}s）：SQLite 式「两发都成功」在真库上也成立了"
    )
    assert rival.value is GrantResult.ABSENT, (
        f"撤第二下落成 {rival.value}：它读到了不该看见的那一行，或那句 absent 的幂等只是纸面"
    )
    assert _grant_rows(sessions, world) == []
    assert _job_keys(sessions, world) == [
        f"acl_recompute:grant_added:{world.document_id}:grant:{grant_id}",
        f"acl_recompute:grant_revoked:{world.document_id}:grant:{grant_id}",
    ]
