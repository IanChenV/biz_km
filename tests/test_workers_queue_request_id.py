"""`ingest_job.request_id`（0010）在入队这一层的形状：三条返回路径与第二道守卫。

这一列是**关联键不是判定输入**，所以它全部的坏法都不报错：

- 幂等命中时若覆盖，归因就**易主**——用户点两次导入，第二次把 id 换成自己的，于是第一次那发
  请求在库里再没有指向这条作业的坐标，而它的日志里明明白白写着「已受理」（规矩 10 的同族）。
  本文件三枚用例一返回径一枚，正对照都是「库里仍只有那条行」而不是「返回值对不对」——
  返回的是同一行，覆盖与否在返回值上逐字同形，只有回读分得开（`_reload`）。
- 兜底生成（`or uuid4()`）会把「没有请求」说成「有一个我们造的请求」，故 `None` 必须原样落 NULL。
  这条与「空串折成 NULL」是两件事：空串在库里是一枚**能按等值匹配上所有空串作业**的关联键，
  比 NULL 更坏，所以它在守卫层就抛。
- 守卫是**第二道**：真值在 `main.py:_resolve_request_id` 与 `services/agent/context.py`。
  这里挡的是绕开那两道的调用方——worker 四跳继承的是库里上游那一行，那条行可能来自库外脚本。
  抛裸 `ValueError` 不翻错误码（规矩 21：越过 pydantic 的 ValueError 是我方装配错 ⇒ 生产 500）。

宽度断言带边界两侧（列宽那格与列宽 + 1 那格），只测「超长会红」测不出 `<=` 与 `<` 的差一档。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from factories import make_tenant
from kb.db.models import IngestJob
from kb.db.models.enums import JobKind
from kb.db.models.job import REQUEST_ID_MAX_LENGTH
from kb.workers import enqueue
from kb.workers import queue as queue_module

#: 与 `tests/test_workers_abandon.py` 同一取向：基准常量各文件自持，抽公共反而把两次独立改动绑在一起
FIRST = "req-first-0001"
SECOND = "req-second-0002"


def _reload(session: Session, job_id: int) -> IngestJob:
    """读库里真值而不是 identity map 里的内存对象（同 `test_workers_claim.py` 的理由）。"""
    session.expire_all()
    row = session.get(IngestJob, job_id)
    assert row is not None
    return row


def _job_count(session: Session, tenant_id: int) -> int:
    return len(session.scalars(select(IngestJob.id).where(IngestJob.tenant_id == tenant_id)).all())


def test_a_fresh_job_keeps_the_request_that_enqueued_it(db_session: Session) -> None:
    tenant = make_tenant(db_session, slug="acme")
    job = enqueue(
        db_session,
        tenant_id=tenant.id,
        kind=JobKind.PARSE,
        dedupe_key="parse-1",
        request_id=FIRST,
    )
    assert _reload(db_session, int(job.id)).request_id == FIRST


def test_an_unkeyed_job_also_keeps_it(db_session: Session) -> None:
    """无键那一支是**另一条返回路径**（`dedupe_key=None` 直接 `_insert`），别让它漏传。

    它与带键新建支在代码里分叉，因此「新建支写对了」推不出这一支也写对了。
    """
    tenant = make_tenant(db_session, slug="acme")
    job = enqueue(
        db_session,
        tenant_id=tenant.id,
        kind=JobKind.PARSE,
        request_id=SECOND,
    )
    assert _reload(db_session, int(job.id)).request_id == SECOND


def test_a_none_request_id_lands_as_null_and_is_not_invented(db_session: Session) -> None:
    """`None` 是合法值而不是缺省占位：不许在这里造一枚 id 顶掉「没有请求上下文」这件事。

    变异复验：把 `_insert` 里那行改成 `request_id or uuid4().hex` 会让本条红，
    且**只有**本条红——另两条路径都给了真值，兜底在那两格上看不出来。
    """
    tenant = make_tenant(db_session, slug="acme")
    job = enqueue(db_session, tenant_id=tenant.id, kind=JobKind.PARSE, dedupe_key="parse-1")
    assert _reload(db_session, int(job.id)).request_id is None


def test_a_dedupe_hit_does_not_move_the_attribution(db_session: Session) -> None:
    """命中既有键就返回既有那一行，**连 request_id 一起不动**——判定不是省事。"""
    tenant = make_tenant(db_session, slug="acme")
    first = enqueue(
        db_session,
        tenant_id=tenant.id,
        kind=JobKind.PARSE,
        dedupe_key="parse-1",
        request_id=FIRST,
    )
    again = enqueue(
        db_session,
        tenant_id=tenant.id,
        kind=JobKind.PARSE,
        dedupe_key="parse-1",
        request_id=SECOND,
    )
    assert int(again.id) == int(first.id)
    assert _reload(db_session, int(first.id)).request_id == FIRST
    assert _job_count(db_session, tenant.id) == 1


def test_a_dedupe_hit_on_a_null_row_stays_null(db_session: Session) -> None:
    """历史行（0010 之前或无上下文通路排出的）被后来的带 id 请求撞上，**不补写**。

    「命中即不动库」是本层唯一的安全形状：一旦允许补写，就出现「同一枚键的归属取决于谁先到」，
    而那种归属在库里没有任何一格记录它是后补的。
    """
    tenant = make_tenant(db_session, slug="acme")
    legacy = enqueue(db_session, tenant_id=tenant.id, kind=JobKind.PARSE, dedupe_key="parse-1")
    late = enqueue(
        db_session,
        tenant_id=tenant.id,
        kind=JobKind.PARSE,
        dedupe_key="parse-1",
        request_id=SECOND,
    )
    assert int(late.id) == int(legacy.id)
    assert _reload(db_session, int(legacy.id)).request_id is None


def test_the_race_loser_keeps_the_winner_request(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """抢先回读那一支：前置查询瞎了、INSERT 撞唯一键，回读到的那一行也不覆盖。

    替身级不会自然发生并发（SQLite 上单连接），所以按 `tests/test_api_acl.py` 那一族的先例
    monkeypatch `_find_by_dedupe_key`：第一次瞎、第二次走真函数。那是**代码分支对不对**的读数，
    不是「两个人同时点导入会怎样」的读数（后者属真库并发族，在册未跑）。
    """
    tenant = make_tenant(db_session, slug="acme")
    winner = enqueue(
        db_session,
        tenant_id=tenant.id,
        kind=JobKind.PARSE,
        dedupe_key="parse-1",
        request_id=FIRST,
    )
    db_session.expunge_all()

    real = queue_module._find_by_dedupe_key
    calls = {"n": 0}

    def flaky(session: Session, tenant_id: int, key: str):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 1:
            return None
        return real(session, tenant_id, key)

    monkeypatch.setattr(queue_module, "_find_by_dedupe_key", flaky)
    # `_insert` 真撞一次唯一键（SQLite 上 (tenant_id, dedupe_key) 的约束在场），
    # 存盘点吃掉那次失败，`enqueue` 走第二次回读——**返回 200 那一支而不是 500**，
    # 所以这里断的是「没抛」加上「归属仍是第一次」。
    returned = enqueue(
        db_session,
        tenant_id=tenant.id,
        kind=JobKind.PARSE,
        dedupe_key="parse-1",
        request_id=SECOND,
    )
    assert int(returned.id) == int(winner.id)
    assert calls["n"] == 2
    assert _reload(db_session, int(winner.id)).request_id == FIRST
    assert _job_count(db_session, tenant.id) == 1


def test_blank_and_oversized_and_non_string_are_refused(db_session: Session) -> None:
    """第二道守卫三档各一发，且**都不落库**。

    空白与超宽的坏法不同：空白在库里是一枚能等值匹配上一批不相干作业的关联键（规矩 10 的
    「两类事实并成一类」），超宽在真库 strict 下是 1406——而 1406 是在**上传那次请求的事务里**
    浮出来的，离因最远的那扇门先响。两种都不许靠截断或 strip 洗掉。
    """
    tenant = make_tenant(db_session, slug="acme")
    oversized = "r" * (REQUEST_ID_MAX_LENGTH + 1)
    for bad in ("", "   ", "\t\n", oversized, 7, True):
        with pytest.raises(ValueError):
            enqueue(
                db_session,
                tenant_id=tenant.id,
                kind=JobKind.PARSE,
                dedupe_key=f"parse-{type(bad).__name__}",
                request_id=bad,  # type: ignore[arg-type]
            )
    db_session.rollback()
    assert _job_count(db_session, tenant.id) == 0


def test_the_column_width_edge_is_enforced_on_both_sides(db_session: Session) -> None:
    """列宽那一格两侧都测：恰好装得下要绿，多一个字符要红。

    只测超长那一侧的话，守卫写成 `>=` 也绿，而 `ActorContext` 那边是 `>`——两道的界不一致时，
    「HTTP 侧放行的值在入队侧被拒」这种分裂只有边界用例认得出来。
    """
    tenant = make_tenant(db_session, slug="acme")
    exact = "r" * REQUEST_ID_MAX_LENGTH
    job = enqueue(
        db_session,
        tenant_id=tenant.id,
        kind=JobKind.PARSE,
        request_id=exact,
    )
    assert _reload(db_session, int(job.id)).request_id == exact
    with pytest.raises(ValueError):
        enqueue(
            db_session,
            tenant_id=tenant.id,
            kind=JobKind.PARSE,
            request_id=exact + "x",
        )
