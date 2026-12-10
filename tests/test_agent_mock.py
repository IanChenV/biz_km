"""演示网关的用例：**身份破口靠数据挡住，而不是靠 docstring 挡住**。

定案 10 把 mock 从「测试替身」升格成第一版的事实数据源（用户的话是「差旅系统到时候 mock 数据
即可」），于是它不再只服务用例——P6 的装配点会 import 它。本文件因此钉的是两件不同的事：

1. **身份（用例 1/2/3/11）**。`tests/stubs.py` 的替身只记录参数、不裁决归属；归属若只写在
   `OrderGateway.fetch` 的协议 docstring 里，「mock 按 period 全量返回」与「对任意订单号有求必应」
   两种破口都能跑通整条演示链，验收时反被当成「归属由真系统保证」（R12 / R11）。所以这里用
   **三个 seeded 坐标**把它挡成断言：两个不同用户（结果集不相交）、一对**同 user_id 分属两租户**
   （`tenant_id` 被无视在假系统里零报错，接真系统后就是跨租户越权模板）、一条「有订单号但不属于
   自己」的记录（本人查得到、他人查不到，同一用例内配正对照）。
2. **数据集形状（用例 5/6/7/13）**。定案 9 补充要求演示数据里必须同时存在「恰等 / +1 / 无标准 /
   求和跨限 / 标准有而没花钱」五类。最后那条守卫（用例 13）挡的是**未来**：换演示数据时把某一类
   换没了，`evaluate_overruns` 的对应分支就变成死代码，而所有分支用例照绿——因为用例吃的是同一批
   常量。守卫按「五类各自出现在该在的那一栏」写，不按「条数够不够」写。

`simulated=True`（用例 4）也在这里钉，但**过一遍真工具**：快照带标记而工具不发码，等于运行时读数
住在没人读的那个字段里。反方向（`simulated=False` 不发码）住在 `test_agent_expense.py` /
`test_agent_order.py`，本文件不重复。
"""

from __future__ import annotations

from typing import Any

import pytest

from kb.services.agent.context import ActorContext
from kb.services.agent.tool import ToolRegistry
from kb.services.agent.tools.expense import (
    ExpenseLimits,
    ExpenseTool,
    evaluate_overruns,
)
from kb.services.agent.tools.mock import (
    MOCK_SEEDED_MONTH,
    MockExpenseGateway,
    MockOrderGateway,
)
from kb.services.agent.tools.order import OrderQuery, OrderTool
from kb.services.agent.tools.period import Period
from kb.services.retrieval.principals import PrincipalView

#: 演示数据所在的月份。写死在网关里（不是「本月」），所以本文件的断言不随日历漂（R13 的另一半：
#: 主链路用钉死的 `YYYY-MM`，哨件路径由 `test_agent_period.py` 单独钉）。
_OTHER_MONTH = Period(2025, 11)


def _actor(tenant: int = 1, user: int = 7) -> ActorContext:
    return ActorContext(
        tenant_id=tenant,
        actor_user_id=user,
        principal_view=PrincipalView(
            user_id=user, refs=(f"user:{user}",), dept_ids=(), label_ids=()
        ),
        request_id="req-1",
        session=object(),
    )


def _clock() -> Any:
    def tick() -> Any:  # pragma: no cover - 演示网关的用例不读钟
        msg = "演示数据的用例不该读钟：月份是钉死的"
        raise AssertionError(msg)

    return tick


def _expense(actor: ActorContext) -> Any:
    snapshot = MockExpenseGateway().fetch(MOCK_SEEDED_MONTH, actor)
    return snapshot


def _verdict(actor: ActorContext) -> Any:
    snapshot = _expense(actor)
    return evaluate_overruns(snapshot.lines, snapshot.limits)


# ---------------------------------------------------------------- 身份（破口 A）


def test_two_seeded_users_get_disjoint_ledgers() -> None:
    """用例 1：两个 seeded 用户的类别集**不相交**。

    「按 period 全量返回」在这个数据集上的表现就是两个人读到同一份台账，而那份台账里既有超标的
    差旅又有没标准的通讯费——用户 8 会读到自己从没打过的一笔钱。类别集相交即红。
    """
    seven = {row.category for row in _expense(_actor(1, 7)).lines}
    eight = {row.category for row in _expense(_actor(1, 8)).lines}

    assert seven and eight
    assert seven & eight == set()


def test_two_seeded_users_get_disjoint_orders() -> None:
    """订单侧同一件事：两个用户的订单号互不可见。"""
    gateway = MockOrderGateway()

    mine = gateway.fetch(OrderQuery(period=MOCK_SEEDED_MONTH, order_id=None), _actor(1, 7))
    theirs = gateway.fetch(OrderQuery(period=MOCK_SEEDED_MONTH, order_id=None), _actor(1, 8))

    assert {row.order_id for row in mine.orders} & {row.order_id for row in theirs.orders} == set()


def test_an_unseeded_actor_gets_nothing_rather_than_a_default_ledger() -> None:
    """用例 2：未 seeded 的 actor 返回**空**，而同用例内 seeded 的 actor 返回数据。

    缺正对照时「全空」与「兜底返回默认台账」是同一个颜色——后一种更坏：它会替一个从没用过报销的
    人编出一整份超标结论。
    """
    stranger = _actor(1, 999)

    assert _expense(stranger).lines == ()
    assert (
        MockOrderGateway()
        .fetch(OrderQuery(period=MOCK_SEEDED_MONTH, order_id=None), stranger)
        .orders
        == ()
    )

    assert _expense(_actor(1, 7)).lines  # 正对照


def test_the_same_user_id_in_two_tenants_sees_two_different_people() -> None:
    """用例 3：同 `user_id` 跨租户互不可见。

    断的是**结论相反**而不是「内容不同」：租户 1 的用户 7 差旅超标，租户 2 的用户 7 同一类别没超。
    `tenant_id` 被无视在这里不是「查错了一个人」，是「跨租户读到别人的钱」，而它零报错。
    """
    tenant_one = _verdict(_actor(1, 7))
    tenant_two = _verdict(_actor(2, 7))

    assert "差旅" in {row.category for row in tenant_one.overruns}
    assert "差旅" in {row.category for row in tenant_two.in_limit}
    assert tenant_two.overruns == ()


def test_a_month_outside_the_seed_reads_empty_not_stale() -> None:
    """月份是键的一部分：换一个月份得到**空台账**，不是同一份演示数据。

    这一条与「mock 忽略 period」是对立的取舍。选前者有两个具体理由：⑥ 的主链路把月份钉死，
    若演示数据不分区月份，一个写错月份的剧本会照样跑出正确结论（用例失去判别力）；而「这个月
    没有报销记录」是 `expense.py` 的一条真分支，需要一个真形状喂它。
    """
    assert _expense(_actor(1, 7)).lines
    assert MockExpenseGateway().fetch(_OTHER_MONTH, _actor(1, 7)).lines == ()


# ---------------------------------------------------------------- 身份（破口 B / IDOR）


def test_an_order_id_owned_by_someone_else_is_a_miss_not_an_error() -> None:
    """用例 11：本人的订单号查得到，他人的**未命中**（同用例内正对照）。

    报错就是「这个号存在，只是不是你的」的探测 oracle——模型一轮能枚举一批。因此 mock 对非本人
    的 id 返回空快照，与「这个号根本不存在」完全同形。
    """
    gateway = MockOrderGateway()
    theirs = "SO-2026-12-0008"

    stranger = gateway.fetch(OrderQuery(period=None, order_id=theirs), _actor(1, 7))
    owner = gateway.fetch(OrderQuery(period=None, order_id=theirs), _actor(1, 8))

    assert stranger.orders == ()
    assert [row.order_id for row in owner.orders] == [theirs]  # 号确实存在


def test_an_order_id_across_tenants_is_also_a_miss() -> None:
    """租户 2 的用户 7 拿租户 1 的用户 7 的订单号：未命中。

    「同 user_id」这一对在报销侧挡住全量返回，在订单侧挡住「按 user_id 建索引、不看租户」——
    两个破口形状不同，都要各自的断言。
    """
    gateway = MockOrderGateway()

    result = gateway.fetch(OrderQuery(period=None, order_id="SO-2026-12-0007"), _actor(2, 7))

    assert result.orders == ()


def test_an_id_query_reaches_back_into_a_seeded_earlier_month() -> None:
    """按号查**不看月份**：`by_id` 的键里没有月份，否则查历史单要先把月份猜对。

    这条钉的是 `_ORDER_BOOK` 的键形状与台账不同形的理由（月份挂在行上而不是键上）。
    """
    gateway = MockOrderGateway()

    result = gateway.fetch(OrderQuery(period=None, order_id="SO-2025-11-0007"), _actor(1, 7))

    assert [row.order_id for row in result.orders] == ["SO-2025-11-0007"]


# ---------------------------------------------------------------- 数据集形状


def test_the_demo_dataset_still_holds_every_shape_a_verdict_needs() -> None:
    """用例 13：五类形状必须**同时在场**，且各在其栏。

    守卫写成「哪一类落在哪一栏」而不是「有几行」：换演示数据把「恰等」改成「差一块钱」时行数不变，
    而 `evaluate_overruns` 的 `>` 分支从此没有反例可挡（用例 5 的同一条判据在这里变成数据集级的）。

    **每栏都断到分而不是只断类别名**——这一条是变异复验炸出来的：只类别名时把「招待」的 50000
    改成 49900 全绿，而那一改就抹掉了数据集里唯一的 `used == limit`，「恰等」这一类从此只在
    `test_agent_expense.py` 自带的那份字面数据上成立；本守卫声称挡的是**日后换演示数据**，
    而换数据的人动的正是这些数。断 `used == limit` 字面相等才是那条形状本身。
    """
    snapshot = _expense(_actor(1, 7))
    verdict = evaluate_overruns(snapshot.lines, snapshot.limits)

    assert [
        (row.category, row.used_cents, row.limit_cents, row.exceeded_by_cents)
        for row in verdict.overruns
    ] == [
        ("差旅", 120_000, 100_000, 20_000),  # 两条 60000 求和跨限（同类多行是常态，不是例外）
        ("市内交通", 20_001, 20_000, 1),  # used == limit + 1：整数分能说的边界，float 在这失真
    ]
    # used 与 limit 逐字相等：钉的是「恰等」这一类，比「落在 in_limit 栏」强一档（见 docstring）
    assert [(row.category, row.used_cents, row.limit_cents) for row in verdict.in_limit] == [
        ("招待", 50_000, 50_000)
    ]
    assert [(row.category, row.used_cents) for row in verdict.unrated] == [
        ("通讯费", 8_000)  # 台账有、标准无
    ]
    assert "培训" in snapshot.limits.limits_cents
    assert "培训" not in verdict.categories  # 标准有、没花钱：不产出行


def test_a_category_with_a_limit_and_no_spending_produces_no_line() -> None:
    """反方向的那一类：`limits` 有而台账无，**不该**冒出一条「未超标」。

    它一旦产出行，「有标准没花钱」与「有标准没超标」就挤在同一个形状里，而 ⑤ 的截断是按行计数的
    ——多出一类零消费的行的代价是把真结论挤到截断线以下。
    """
    verdict = _verdict(_actor(1, 7))

    assert "培训" not in verdict.categories
    assert all("培训" not in row.category for row in (*verdict.overruns, *verdict.in_limit))


def test_an_unseeded_actor_reads_an_empty_ledger_not_a_clean_one() -> None:
    """空台账与「都在限额内」是两个答案（`expense.py` 模块 docstring 第 4 条）。

    数据集守卫若只看 seeded 用户，这一支在演示里就是死的：未 seeded 的 actor 走的是
    `is_empty_ledger`，必须与「有台账且全部合规」的租户 2 用户 7 说不同的话。
    """
    stranger = _verdict(_actor(1, 999))
    solvent = _verdict(_actor(2, 7))

    assert stranger.is_empty_ledger
    assert not solvent.is_empty_ledger
    assert solvent.categories == ("差旅",)


# ---------------------------------------------------------------- simulated 过一遍真工具


def _run(tool: Any, arguments: dict[str, Any], actor: ActorContext) -> Any:
    resolved = ToolRegistry([tool]).resolve(tool.spec.name)
    assert resolved is not None
    return resolved.call(arguments, actor).result


def test_the_mock_expense_gateway_marks_every_answer_it_produced() -> None:
    """用例 4 的报销半边：过一遍真工具，`codes` 恒含 `business_data_simulated`。

    断在快照字段上不算断——`ToolResult.codes` 才是进 `degraded_codes` 与 `is_degraded` 的那一份。
    """
    tool = ExpenseTool(gateway=MockExpenseGateway(), max_chars=4096, clock=_clock())

    result = _run(tool, {"period": MOCK_SEEDED_MONTH.as_string()}, _actor(1, 7))

    assert "business_data_simulated" in result.codes
    assert "【超标】差旅" in "\n".join(result.facts)


def test_the_mock_order_gateway_marks_every_answer_it_produced() -> None:
    tool = OrderTool(gateway=MockOrderGateway(), max_chars=4096, clock=_clock())

    result = _run(tool, {"order_id": "SO-2026-12-0007"}, _actor(1, 7))

    assert "business_data_simulated" in result.codes
    assert result.citations == ()


def test_the_mock_gateways_satisfy_the_protocols_they_are_swapped_for() -> None:
    """装配点拿到的是两个协议，替身必须是**结构兼容**的（真网关同理，不必 import 本模块）。"""
    from kb.services.agent.tools.expense import ExpenseGateway
    from kb.services.agent.tools.order import OrderGateway

    assert isinstance(MockExpenseGateway(), ExpenseGateway)
    assert isinstance(MockOrderGateway(), OrderGateway)


def test_the_limits_the_demo_judges_by_are_the_limits_the_policy_text_quotes() -> None:
    """R14 / 用例 10 的前半：限额只有一个来源，而且那个来源**改不动**。

    ⑥ 的差旅政策文档正文要从网关交出的这份限额渲染，不再手写第二份数字——判据若住在 `tests/` 里，
    ⑥ 就只能在测试内渲染，主链路的正文会退回手抄。而「同一份」必须是同一张表：网关给的是只读映射，
    否则渲染正文的那行代码顺手写一次，判定用的限额就跟着变，两侧各自看都自洽。
    """
    handed = MockExpenseGateway().limits_cents
    limits = ExpenseLimits(limits_cents=handed)

    assert limits.limits_cents == handed
    assert handed["差旅"] == 100_000

    mutable: Any = handed  # 越过类型检查器，专门试一次写：只读性是被断言的行为，不是签名
    with pytest.raises(TypeError):
        mutable["差旅"] = 1


def test_the_same_gateway_answers_two_calls_with_the_same_facts() -> None:
    """演示数据集是常量而不是状态：两次调用（含两个网关实例）必须逐字同结果。

    `simulated=True` 若来自一个每次调用自增的计数器或可变字典，⑥ 主链路的逐字符断言就会变成
    flaky，而红的位置在装配层，看不出成因是数据集被写过。
    """
    actor = _actor(1, 7)
    first = MockExpenseGateway().fetch(MOCK_SEEDED_MONTH, actor)
    second = MockExpenseGateway().fetch(MOCK_SEEDED_MONTH, actor)

    assert [(row.category, row.amount_cents) for row in first.lines] == [
        (row.category, row.amount_cents) for row in second.lines
    ]
    assert first.limits.limits_cents == second.limits.limits_cents


def test_orders_are_seeded_per_month_as_well_as_per_actor() -> None:
    """订单侧月份也是谓词：按 `2026-12` 查不该捞出那张 11 月的历史单。

    与 `test_a_month_outside_the_seed_reads_empty_not_stale` 同一取舍的另一半——**按号**查不看
    月份，**按月**查必须看，否则「这个月有几单」会把历史单一并算进合计。
    """
    gateway = MockOrderGateway()

    december = gateway.fetch(OrderQuery(period=MOCK_SEEDED_MONTH, order_id=None), _actor(1, 7))

    assert {row.order_id for row in december.orders} == {
        "SO-2026-12-0007",
        "SO-2026-12-1307",
    }
