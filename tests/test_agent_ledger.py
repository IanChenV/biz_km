"""`ToolTrace → audit_log`：这张表在本仓的第一个生产者，真库语义在 SQLite 上真跑。

三件事只能靠真 `Session` 证，替身给不出：

1. **`actor_id` 是一个 FK 而不是工号**（列定义 `BigInteger, FK("user.id")`，而
   `tests/conftest.py` 开着 `PRAGMA foreign_keys=ON`）——塞一个不存在的外部 id 必须当场
   `IntegrityError`，而不是安静落成一行对不上任何人的审计。
2. **`target_id` 的宽度是 64**——超长工具名如果原样落库，报错会发生在真库的 INSERT（1406）
   而不是本机测试。`reflow.trace_name` 那一手在生产路径上是幂等的，这里验的是「绕过 `reflow`
   直接构造轨迹」的形状还有人挡。
3. **只 flush 不 commit**——回滚之后行数必须归零。「图跑完调用方回滚，审计行一起回滚」是
   `ledger.py` docstring 里明写的取舍，只有真事务才测得出它成立。

第四件事反过来：`created_at` **不能**定序，这一点用结构事实钉而不是用时序断言（同秒批量写入
在 SQLite 上是否真同值取决于测试跑在哪一瞬间，那是 flaky 的来源）。列上没有 ORM 侧
`default=utc_now`（`TimestampMixin` 有，这张表刻意没有），唯一的写入来源是
`server_default=func.now()`，而 `now()` 不带 fsp——所以定序依据只能是 `detail["step"]`。
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from factories import make_tenant, make_user
from kb.db.models import AuditLog
from kb.services.agent.context import ActorContext
from kb.services.agent.ledger import (
    AUDIT_ACTION,
    AUDIT_TARGET_TYPE,
    record_tool_traces,
)
from kb.services.agent.outcome import ToolTrace, summarize_arguments
from kb.services.agent.reflow import UNKNOWN_TOOL_NAME
from kb.services.retrieval.principals import PrincipalView


class _SpySession:
    """记录本层碰了几次数据库。空批次那条断的是「连一次往返都不花」。"""

    def __init__(self) -> None:
        self.add_all_batches: list[list[Any]] = []
        self.flushes = 0

    def add_all(self, values: Any) -> None:
        self.add_all_batches.append(list(values))

    def flush(self) -> None:
        self.flushes += 1


def _actor(
    session: Any,
    *,
    tenant_id: int = 1,
    user_id: int = 7,
    request_id: str = "req-ledger",
) -> ActorContext:
    view = PrincipalView(user_id=user_id, refs=(f"user:{user_id}",), dept_ids=(), label_ids=())
    return ActorContext(
        tenant_id=tenant_id,
        actor_user_id=user_id,
        principal_view=view,
        request_id=request_id,
        session=session,
    )


def _trace(step: int = 1, **overrides: Any) -> ToolTrace:
    values: dict[str, Any] = {
        "step": step,
        "call_id": f"call-{step}",
        "tool": "kb_search",
        "ok": True,
        "elapsed_ms": 12 * step,
        "arguments": summarize_arguments({"query": "差旅报销标准", "top_k": 3}),
        "codes": ("business_data_simulated",) if step == 2 else (),
    }
    values.update(overrides)
    return ToolTrace(**values)


def _rows(session: Session) -> list[AuditLog]:
    return list(session.scalars(select(AuditLog).order_by(AuditLog.id)))


def _identity(session: Session, slug: str, *, request_id: str = "req-ledger") -> ActorContext:
    """真库用例的公共前奏：一个真租户 + 一个真用户（`actor_id` 是活的 FK）。"""
    tenant = make_tenant(session, slug=slug)
    user = make_user(session, tenant, slug)
    return _actor(session, tenant_id=tenant.id, user_id=user.id, request_id=request_id)


# ---------------------------------------------------------------- 1. 空批次


def test_an_empty_batch_costs_no_database_round_trip() -> None:
    """模型没发工具调用是常态，那一轮不该在库里留下任何活动。

    断的是 `flushes == 0` 而不是「返回 0」——`add_all([])` 之后跟一次 flush 是**合法 SQL**，
    一次空往返；本仓对「为空集合花一次网络/事务活动」的口径与 `write_chunks` 一致。
    正对照是同一个替身收到一条轨迹时确实 add 且 flush 各一次。
    """
    spy = _SpySession()
    actor = _actor(spy)

    assert record_tool_traces(actor, ()) == 0
    assert spy.add_all_batches == []
    assert spy.flushes == 0

    assert record_tool_traces(actor, (_trace(),)) == 1
    assert [len(batch) for batch in spy.add_all_batches] == [1]
    assert spy.flushes == 1


def test_the_count_is_what_was_written_not_what_the_database_changed() -> None:
    """返回的是**条数**，让调用方能对账「执行了几条 / 落了几条」。

    用 spy 断而不是真库断，是因为真库的 `rowcount` 正是本仓已经认过的坑（CLAUDE.md 规矩 12、
    `rules/indexing.md`「结算不信任 rowcount」那一格）——这个返回值不能是它。
    括号里原先举的理由是「MySQL 报改变行数、SQLite 报匹配行数」，**那句方言归因已于
    2026-12-16 步 C' 撤掉**；本发不受影响：spy 断的是「返回的是条数」，与库报什么数无关。
    """
    spy = _SpySession()

    assert record_tool_traces(_actor(spy), (_trace(1), _trace(2), _trace(3))) == 3
    assert len(spy.add_all_batches[0]) == 3


# ---------------------------------------------------------------- 2. 真库落行


def test_every_trace_becomes_exactly_one_row(db_session: Session) -> None:
    """行数 == 轨迹数，且逐行带上下文的三个坐标（租户 / 请求 / 动作）。

    `request_id` 是这张表唯一的关联键：P6 的「一次请求 → 若干工具行」靠它 join，落成 NULL
    就再也串不起来。`tenant_id` 走 `TenantMixin`，缺了它就是一条跨租户可读的审计。
    """
    actor = _identity(db_session, "ledger-owner", request_id="req-thread-9")

    assert record_tool_traces(actor, (_trace(1), _trace(2))) == 2
    db_session.flush()
    rows = _rows(db_session)

    assert len(rows) == 2
    assert {row.tenant_id for row in rows} == {actor.tenant_id}
    assert {row.request_id for row in rows} == {"req-thread-9"}
    assert {row.action for row in rows} == {AUDIT_ACTION}
    assert {row.target_type for row in rows} == {AUDIT_TARGET_TYPE}
    assert {row.actor_id for row in rows} == {actor.actor_user_id}


def test_the_step_integer_is_the_only_ordering_basis(db_session: Session) -> None:
    """按 `detail["step"]` 排序能还原轨迹序；按 `created_at` 不能指望它。

    这里钉的是**结构**而不是时间：这一列没有 ORM 侧默认值（`TimestampMixin` 的
    `default=utc_now` 在审计表上刻意不存在——它会把「谁写的」变成应用时钟），唯一的写入来源
    是 `server_default=func.now()`，而 `now()` 不带 fsp，默认值只到秒。因此同一批里的三行
    在库里可以完全同值，唯一可靠的读数只有那个整数。少一个 step 键，这张表退化成
    「发生过若干次工具调用，顺序未知」。
    """
    record_tool_traces(_identity(db_session, "ledger-order"), (_trace(1), _trace(2), _trace(3)))
    db_session.flush()
    rows = _rows(db_session)

    assert [row.detail["step"] for row in sorted(rows, key=lambda r: r.detail["step"])] == [
        1,
        2,
        3,
    ]
    column = AuditLog.__table__.c.created_at
    assert column.default is None
    assert "now" in str(column.server_default.arg)  # type: ignore[union-attr]


def test_the_persisted_detail_is_the_traces_own_shape(db_session: Session) -> None:
    """`detail` 的键集是对外形状（P6 看板与合规查询按它取），且原样穿过 JSON 列。

    往返这一步要紧：`elapsed_ms` / `codes` 是会被读出来做统计的，若某一支在序列化时变成
    字符串，看板的「平均耗时」会静默算成 0。`codes` 从 tuple 变成 list 是 JSON 的固有行为，
    这里把它钉成事实而不是留成「大概是数组」。
    """
    record_tool_traces(
        _identity(db_session, "ledger-detail"),
        (_trace(1, ok=False, codes=("tool_unavailable",), elapsed_ms=250),),
    )
    db_session.flush()
    detail = _rows(db_session)[0].detail

    assert set(detail) == {"step", "call_id", "ok", "elapsed_ms", "arguments", "codes"}
    assert detail["elapsed_ms"] == 250
    assert detail["ok"] is False
    assert detail["codes"] == ["tool_unavailable"]
    assert detail["arguments"] == {"query": "<masked:6 chars>", "top_k": 3}


def test_the_row_carries_no_amount_and_no_question_text(db_session: Session) -> None:
    """留痕的**内容**口径：库里那一列的原始文本里没有报销金额，也没有用户问题。

    断的是回读出来的**序列化文本**而不是 Python 对象——那才是运维 grep 到的东西。四个 marker
    各挡一类：金额（`1288.55`）、问题正文（`超标`、`机票`）、政策原文的形状（`限额`）。
    它们进不了库靠的是 `summarize_arguments` 在轨迹构造点就把含空白的串遮掉，
    而不是「写审计前再判一次这个能不能记」。
    """
    record_tool_traces(
        _identity(db_session, "ledger-leak"),
        (
            _trace(
                1,
                arguments=summarize_arguments(
                    {"query": "机票 1288.55 元是否超标", "note": "市内交通费限额 1000 元"}
                ),
            ),
        ),
    )
    db_session.flush()
    rendered = str(_rows(db_session)[0].detail)

    for marker in ("1288.55", "超标", "限额", "机票"):
        assert marker not in rendered


# ---------------------------------------------------------------- 3. 名字与宽度


def test_an_unshaped_tool_name_lands_as_the_placeholder(db_session: Session) -> None:
    """绕过 `reflow` 直接构造的轨迹，名字再长也只能落成 `<unknown>`。

    两个取值各挡一种坏形状：80 个字符在真库撞 1406（`target_id String(64)`），而带空格的名字
    会成为一个「看板按工具名分组时自成一类」的幽灵条目。`ToolTrace` 只挡空，形状闸在
    `reflow.trace_name`——这一条断的就是本层确实复用了它，而不是只靠类型注解。
    正对照：一个合法名字逐字落库。
    """
    actor = _identity(db_session, "ledger-name")

    assert record_tool_traces(actor, (_trace(1, tool="x" * 80), _trace(2, tool="a b"))) == 2
    assert record_tool_traces(actor, (_trace(1, tool="expense_report"),)) == 1
    db_session.flush()

    assert [row.target_id for row in _rows(db_session)] == [
        UNKNOWN_TOOL_NAME,
        UNKNOWN_TOOL_NAME,
        "expense_report",
    ]


def test_the_action_literals_fit_the_indexed_column() -> None:
    """`action` 是**建了索引的查询维度**，不是一个自由文本标签。

    两个理由合起来才要钉：`String(64)` 超了是 1406；`ix_audit_log_action` 与
    `ix_audit_log_target` 是合规查询的入口，改名等于清空看板的那个维度。列宽与索引名一起
    从模型元数据读——**改 `audit_log` 的人必须连带让这一条红**，而不是让常数悄悄超宽。
    """
    table = AuditLog.__table__

    assert len(AUDIT_ACTION) <= table.c.action.type.length
    assert len(AUDIT_TARGET_TYPE) <= table.c.target_type.type.length
    assert {index.name for index in table.indexes} >= {
        "ix_audit_log_action",
        "ix_audit_log_target",
        "ix_audit_log_actor_id",
        "ix_audit_log_request_id",
    }


# ---------------------------------------------------------------- 4. 外键与事务


def test_the_actor_id_is_a_foreign_key_not_an_employee_number(db_session: Session) -> None:
    """不存在的人写不进去：`FK("user.id")` 在开着 PRAGMA 的 fixture 上是活的。

    这一条挡的是「装配点拿了一个企微 userid / 工号塞进 `actor_user_id`」——那种形状过得了
    `ActorContext` 的正整数闸（它只能判「是不是一个 id」，判不了「这个 id 在不在库里」）。
    若这一列不是 FK，就会有一批对不上任何人的审计行安静躺在表里，而合规查询把它们算成真人。
    """
    with pytest.raises(IntegrityError):
        record_tool_traces(_actor(db_session, user_id=999_999), (_trace(),))
    db_session.rollback()


def test_the_caller_owns_the_transaction(db_session: Session) -> None:
    """只 flush 不 commit：回滚之后一行都不剩。

    「图跑完后调用方回滚，审计行一起回滚」是 docstring 里认下的取舍（宁可查不到这次工具调用，
    也不要一条「答案没发出去但审计说发出去了」的孤儿行）。这一条是它的实证——若有人在
    `record_tool_traces` 里「顺手补一句 commit」，这里就会红。
    """
    record_tool_traces(_identity(db_session, "ledger-tx"), (_trace(),))
    assert db_session.scalar(select(func.count()).select_from(AuditLog)) == 1

    db_session.rollback()
    assert db_session.scalar(select(func.count()).select_from(AuditLog)) == 0
