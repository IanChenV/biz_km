"""超标判定是纯函数，金额是整数分，结论行永远排在明细行前面。

用例 5 / 6 / 7 / 8。这一层挡的静默失败有四种形状，每一种在假系统里都**返回正常数据**：

- 比较符写成 `>=`：`used == limit` 被报成超标，用户看到一条根本不存在的违规（用例 5 的反方向）。
- 「有台账、无标准」那一类从输出里消失：读起来就是「查过了，没超标」，而实际是**没查成**
  （用例 6）。这是本函数最坏的形状，因为它把一次失败渲染成一次成功。
- 逐条比较而不是先按类别求和：两条 60000 分对 100000 分限额，逐条看每条都没超（用例 7）。
  真实单据的常态恰恰是同类多行。
- `/100` 出 float 再格式化：`128855 / 100` 是 `1288.5500000000001`，被污染的是「超标 1 分」
  这一档的呈现（用例 8）。所以这里的断言全是**字面量串**，不是拿同一个表达式复算一遍。

还有一条不在计划清单上但同族：**台账为空不能渲染成「均在限额内」**。「没有报销记录」与
「报销了但都合规」是两个相反的答案，而它们共同的实现失误是「遍历一个空集合然后宣布都没问题」。

`limit` 与台账**同批**由网关返回（定案 9 的补充）：从知识库政策文本里抠数字来判超标，是定案 9
禁止的形状换个入口回来，所以本模块**没有**任何读 KB 或读模型输出的路径，也没有一个参数能让
调用方把限额塞进来。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

from kb.services.agent.context import ActorContext
from kb.services.agent.tool import (
    ToolArgumentError,
    ToolExecutionError,
    ToolRegistry,
)
from kb.services.agent.tools.expense import (
    ExpenseGateway,
    ExpenseLimits,
    ExpenseLine,
    ExpenseSnapshot,
    ExpenseTool,
    build_facts,
    evaluate_overruns,
)
from kb.services.agent.tools.period import Period
from kb.services.retrieval.principals import PrincipalView

_DECEMBER = Period(2026, 12)
_LIMITS = ExpenseLimits({"差旅": 100_000, "招待": 50_000})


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


class _StubGateway:
    """可编程的网关替身：记录收到的坐标，返回预先塞好的快照。

    记 `period` 而不是只记「被调了」——哨件必须已经被翻译成具体月份才走到这里（定案 12），
    这一步在工具与网关之间最容易掉。
    """

    def __init__(self, snapshot: ExpenseSnapshot) -> None:
        self.snapshot = snapshot
        self.seen: list[tuple[Period, int, int]] = []

    def fetch(self, period: Period, actor: ActorContext) -> ExpenseSnapshot:
        self.seen.append((period, actor.tenant_id, actor.actor_user_id))
        return self.snapshot


class _RaisingGateway:
    def fetch(self, _period: Period, _actor: ActorContext) -> ExpenseSnapshot:
        raise ToolExecutionError("报销系统没答", detail="boom")


class _ForeignGateway:
    """真报销系统的失败**不属于我们的异常族**——这才是 `call_upstream` 存在的理由。

    `_RaisingGateway` 抛的是本族异常，走的是透传那一支；这里抛一个裸 `AttributeError`，
    并把一句 SQL 写进原文，好让「不回显」那条断言有事可做。
    """

    def __init__(self) -> None:
        self.seen: list[Period] = []

    def fetch(self, period: Period, _actor: ActorContext) -> ExpenseSnapshot:
        self.seen.append(period)
        raise AttributeError(
            "'NoneType' object has no attribute 'rows' in "
            "SELECT amount FROM expense_line WHERE emp_no=00012345"
        )


def _invoke(tool: ExpenseTool, arguments: dict[str, Any], actor: ActorContext):
    """一律走 `resolve().call()`——① 的口径是「`run` 不是执行入口」。

    直接调 `run` 会跳过 `select`，于是本文件里那几条「越权键被拒 / 空值被拒」用例测的是
    一个生产里不存在的调用形状，而实现只要把 `select` 删掉就能全绿。
    """
    resolved = ToolRegistry([tool]).resolve("expense_report")
    assert resolved is not None
    return resolved.call(arguments, actor)


def _result(tool: ExpenseTool, arguments: dict[str, Any], actor: ActorContext):
    """只要结果的简写——执行仍走 `_invoke`，不抄近路。"""
    return _invoke(tool, arguments, actor).result


def _snapshot(*lines: tuple[str, int], simulated: bool = False) -> ExpenseSnapshot:
    return ExpenseSnapshot(
        lines=tuple(ExpenseLine(category=c, amount_cents=a) for c, a in lines),
        limits=_LIMITS,
        simulated=simulated,
    )


# ---------------------------------------------------------------- 判定（用例 5 / 6 / 7）


def test_spending_exactly_at_the_limit_is_not_an_overrun() -> None:
    """用例 5 的两侧：`used == limit` 合规。

    与下一条**成对**写——只测超限那一侧，比较符从 `>` 写成 `>=` 照样全绿（
    `test_config.py::_CONSTRAINED_PAIRS` 的 doctrine：反方向用例存在的意义就是挡比较符写反）。
    这一档在整数分下是精确可判的；换成 float，`0.1 + 0.2` 那类形状会让「恰好等于」随机落到
    两侧，而用户看不出任何区别。
    """
    verdict = evaluate_overruns((ExpenseLine("差旅", 100_000),), ExpenseLimits({"差旅": 100_000}))

    assert verdict.overruns == ()
    assert [row.category for row in verdict.in_limit] == ["差旅"]


def test_one_cent_over_the_limit_is_reported_as_one_cent() -> None:
    """用例 5 的另一侧：超 1 分就是超 1 分，且额度精确到分。"""
    verdict = evaluate_overruns((ExpenseLine("差旅", 100_001),), ExpenseLimits({"差旅": 100_000}))

    assert len(verdict.overruns) == 1
    line = verdict.overruns[0]
    assert (line.category, line.used_cents, line.limit_cents) == ("差旅", 100_001, 100_000)
    assert line.exceeded_by_cents == 1


def test_two_lines_in_one_category_are_summed_before_the_comparison() -> None:
    """用例 7：同类多行**先求和再比**。

    逐条比较的下场是「两条 60000 都没超 100000」，于是整份台账被判成合规——这是最典型的
    「查过了，没超标」假绿，而真实单据恰恰是同类多行。
    """
    verdict = evaluate_overruns(
        (ExpenseLine("差旅", 60_000), ExpenseLine("差旅", 60_000)),
        ExpenseLimits({"差旅": 100_000}),
    )

    assert len(verdict.overruns) == 1
    assert verdict.overruns[0].used_cents == 120_000
    assert verdict.overruns[0].exceeded_by_cents == 20_000
    assert verdict.in_limit == ()


def test_a_category_without_a_limit_becomes_a_line_instead_of_disappearing() -> None:
    """用例 6：「有台账、无标准」必须显式成一条判定行。

    从输出里消失会被读成「查过了，没超标」。它也不是 `in_limit`——那等于替一个我们不认识的
    类别背书。三类行（超标 / 未超 / 无标准）互斥且并起来覆盖台账里的每个类别，下面那条
    覆盖性断言钉的就是这个。
    """
    verdict = evaluate_overruns((ExpenseLine("通讯", 8_000),), _LIMITS)

    assert [(row.category, row.used_cents) for row in verdict.unrated] == [("通讯", 8_000)]
    assert verdict.overruns == ()
    assert verdict.in_limit == ()
    assert verdict.categories == ("通讯",)


def test_a_limit_with_no_spending_produces_no_line() -> None:
    """反方向刻意不对称：**没花钱不需要解释**。

    与上一条同族但处置相反——无标准要留痕是因为「缺标准」是一次失败，零消费不是。
    给「招待：已用 0.00 元」占一行，判定行就会被合规噪声挤到截断线以下。
    """
    verdict = evaluate_overruns((ExpenseLine("差旅", 1_000),), _LIMITS)

    assert verdict.in_limit[0].category == "差旅"
    assert all(row.category != "招待" for row in (*verdict.overruns, *verdict.unrated))


def test_the_three_row_kinds_partition_every_ledger_category() -> None:
    """覆盖性：台账里出现过的每个类别恰好落进三类之一，且不重复。

    少了这条，「某类别在两处都出现」（求和分支写错时是会发生的）在逐条断言下照样绿。
    """
    lines = (
        # 「招待」刻意排在「差旅」之前：字典序是 (差旅, 招待, 通讯)（差 U+5DEE < 招 U+62DB），
        # 首见序是 (招待, 差旅, 通讯)。同一列写成两条不同期望，才能实现按哪种序都只红一条断言，
        # 而不是两条一起红得看不出判据。
        ExpenseLine("招待", 1_000),
        ExpenseLine("差旅", 120_000),
        ExpenseLine("通讯", 2_000),
        ExpenseLine("差旅", 5_000),
    )
    verdict = evaluate_overruns(lines, _LIMITS)

    reported = [row.category for row in (*verdict.overruns, *verdict.in_limit, *verdict.unrated)]
    assert len(reported) == 3  # 恰好一次：某类别在两处都出现也是「求和分支写错」的形状
    assert set(reported) == {"招待", "差旅", "通讯"}
    assert verdict.categories == ("招待", "差旅", "通讯")  # 首见序，不是字典序


def test_an_empty_ledger_is_not_reported_as_compliant() -> None:
    """「没有报销记录」与「都在限额内」是两个相反的答案。

    共同失误是「遍历空集合然后宣布都没问题」。这里把两句话写死成不同的判定行，
    `build_facts` 必须按 `ledger_empty` 选其中一句。
    """
    empty = evaluate_overruns((), _LIMITS)
    compliant = evaluate_overruns((ExpenseLine("差旅", 1_000),), _LIMITS)

    assert empty.is_empty_ledger is True
    assert compliant.is_empty_ledger is False
    assert build_facts(_DECEMBER, empty).verdict_lines == (
        "【无台账】2026-12：没有报销记录，无法判断是否超标",
    )
    assert build_facts(_DECEMBER, compliant).verdict_lines == (
        "【未超标】2026-12：1 个类别均在限额内",
    )


# ---------------------------------------------------------------- 渲染（用例 8 / 定案 14）


def test_every_amount_is_rendered_from_integer_cents_character_by_character() -> None:
    """用例 8：渲染串逐字符钉住，包含超标额。

    写成 `f"{used / 100:.2f} 元"` 就是自证断言——被测函数与期望值共享同一个错误表达式。
    `1288.55` 这个数挑的是 float 那条路给不出的形状（`128855 / 100 == 1288.5500000000001`）。
    """
    verdict = evaluate_overruns((ExpenseLine("差旅", 128_855),), ExpenseLimits({"差旅": 100_000}))

    assert build_facts(_DECEMBER, verdict).verdict_lines == (
        "【超标】差旅|2026-12：已用 1288.55 元，限额 1000.00 元，超出 288.55 元",
    )


def test_verdict_lines_come_before_detail_lines() -> None:
    """定案 14 的排序前提：`agent_facts_max_chars` 从尾部截，所以尾部只能放明细。

    顺序反过来的话，一次预算收紧会专门吃掉超标结论、留下「已用 12.00 元，限额 1000.00 元」
    这类合规行——用户读到一条**完整但没有结论**的事实段，而这条事实段看起来是自洽的。
    """
    verdict = evaluate_overruns(
        (ExpenseLine("招待", 1_000), ExpenseLine("差旅", 128_855), ExpenseLine("通讯", 900)),
        _LIMITS,
    )
    facts = build_facts(_DECEMBER, verdict)

    assert facts.verdict_lines[0].startswith("【超标】")
    assert facts.verdict_lines[1].startswith("【无标准】")
    assert all(line.startswith("【未超】") for line in facts.detail_lines)
    assert facts.lines == (*facts.verdict_lines, *facts.detail_lines)


def test_an_unrated_category_says_it_cannot_be_judged_rather_than_guessing() -> None:
    """话术里不许出现「未超标」——无标准就是判不了，不能替用户下结论。"""
    verdict = evaluate_overruns((ExpenseLine("通讯", 900),), _LIMITS)

    assert build_facts(_DECEMBER, verdict).verdict_lines == (
        "【无标准】通讯|2026-12：已用 9.00 元，该类别没有报销标准，无法判定是否超标",
    )


# ---------------------------------------------------------------- 值对象的形状闸


def test_a_ledger_line_carrying_a_negative_amount_is_refused() -> None:
    """负数在**构造期**拒，而不是等到渲染。

    渲染层已经拒绝负数（`money.py` 那条「`-150 // 100` 是 `-2`」），但更坏的是判定层：
    一条 `-60000` 会把「已用」抹平，于是真实超标被读成合规——静默给出相反结论，且全程无报错。
    冲抵/退款是真网关接入时才有的语义，本轮不预先设计一个没人消费的形状。
    """
    with pytest.raises(ValueError, match="负"):
        ExpenseLine("差旅", -60_000)
    with pytest.raises(ValueError, match="整"):
        ExpenseLine("差旅", 1288.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="布尔"):
        ExpenseLine("差旅", True)


def test_a_ledger_row_without_a_usable_category_is_refused() -> None:
    """类别是判定的**主语**，空白就等于一行「谁超了？」。

    空类别不会让渲染报错，它会让两条行撞在一起：`evaluate_overruns` 按键求和，两条空白行
    并成一条「已用 X 元」，读者无从知道那是几个不同名目的钱被合并计了。非字符串同理——
    网关回了个 `None` 时这里炸，比渲染出一个 `'None|2026-12'` 的类别名有用。
    """
    for bad in ("", "   ", None, 12):
        with pytest.raises(ValueError, match="类别"):
            ExpenseLine(bad, 1_000)  # type: ignore[arg-type]


def test_an_integral_float_is_folded_back_into_an_int() -> None:
    """`128855.0` 过得了校验，但**存下来必须是 int**。

    只判形状不折类型的话，一行 float 会把同类别的求和拉成浮点——定案 9 选整数分的唯一理由
    就是那条，而 `format_cents` 已经允许整值 float（真网关常这么回），所以折叠必须发生在这里。
    """
    line = ExpenseLine("差旅", 128_855.0)  # type: ignore[arg-type]

    assert line.amount_cents == 128_855
    assert type(line.amount_cents) is int
    assert evaluate_overruns((line,), _LIMITS).overruns[0].used_cents == 128_855


def test_a_declared_limit_is_validated_the_same_way_as_a_ledger_amount() -> None:
    """限额与台账共用一套判据：两处各写一遍校验，迟早只有一处生效。"""
    with pytest.raises(ValueError, match="负"):
        ExpenseLimits({"差旅": -1})
    with pytest.raises(ValueError, match="布尔"):
        ExpenseLimits({"差旅": False})
    assert ExpenseLimits({}).limits_cents == {}


def test_a_snapshot_must_declare_whether_it_is_demonstration_data() -> None:
    """定案 11：`simulated` 是**数据源自声明**的一个真布尔，不是「有值就算真」。

    放过 `"no"` 这种假值串（truthy）会让真网关接上后每条答案继续带 `business_data_simulated`，
    降级看板从此 permanently 脏；放过 `None` 则反过来——mock 忘了填就当不是假数据，
    正是 R11 要挡的那一侧。
    """
    with pytest.raises(ValueError, match="simulated"):
        ExpenseSnapshot(lines=(), limits=_LIMITS, simulated="no")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="simulated"):
        ExpenseSnapshot(lines=(), limits=_LIMITS, simulated=None)  # type: ignore[arg-type]


# ---------------------------------------------------------------- 工具装配


def _tool(gateway: Any, *, max_chars: int = 4_096, clock: Any = None) -> ExpenseTool:
    return ExpenseTool(
        gateway=gateway,
        max_chars=max_chars,
        clock=clock or (lambda: datetime(2026, 12, 10, 23, 59, 59)),
    )


def test_the_declaration_offers_period_only_and_no_way_to_name_a_person() -> None:
    """定案 7 的正面对偶：schema 只有 `period`，身份**结构上**没有入口。

    多给一个 `user_id` 就是把越权交给模型填；这里断的是键集恰好等于 `{"period"}`，
    比断「没有身份字段」更紧——多一个没人解释过的 `employee_no` 也是同一件事。
    """
    tool = _tool(_StubGateway(_snapshot()))

    assert set(tool.spec.parameters) == {"period"}
    assert tool.spec.required == ("period",)
    assert tool.spec.name == "expense_report"


def test_the_sentinel_is_resolved_once_and_the_resolved_month_reaches_the_trace() -> None:
    """用例 9：哨件进工具、具体月份进审计。

    两条断言各挡一种形状：读钟两次会在月末切出一个既不是上月也不是本月的区间（假系统照样
    返回数据）；审计留下 `current` 则等于没记——两个月后没人知道那次查的是哪个月。
    """
    reads = 0

    def clock() -> datetime:
        nonlocal reads
        reads += 1
        return datetime(2026, 12, 10, 23, 59, 59)

    gateway = _StubGateway(_snapshot(("差旅", 128_855)))
    tool = _tool(gateway, clock=clock)

    invocation = _invoke(tool, {"period": "current"}, _actor())

    assert reads == 1
    assert invocation.arguments == {"period": "2026-12"}
    assert gateway.seen == [(Period(2026, 12), 1, 7)]
    assert "2026-12" in invocation.result.model_text


def test_a_literal_month_is_passed_through_without_reading_the_clock() -> None:
    reads = 0

    def clock() -> datetime:
        nonlocal reads
        reads += 1
        return datetime(2027, 1, 1)

    gateway = _StubGateway(_snapshot(("差旅", 1_000)))
    tool = _tool(gateway, clock=clock)

    result = _result(tool, {"period": "2026-11"}, _actor())

    assert reads == 0
    assert gateway.seen[0][0] == Period(2026, 11)
    assert "2026-11" in result.model_text


@pytest.mark.parametrize(
    "value", ["本月", "当月", "this month", "2026-1", "2026-13", "26-12", "2026-12-10"]
)
def test_a_period_the_model_invented_is_rejected_before_any_gateway_call(value: str) -> None:
    """参数闸在执行**之前**：一次没打出去的请求不该出现在网关日志里。

    顺序反了的话，`ToolArgumentError` 与 `ToolExecutionError` 在审计上就分不开了——前者是
    我们的提示词问题，后者是上游故障，两种处置的人不同。

    这一组挑的是**过得了 `select`、过不了 `parse_period`** 的取值：声明类型是 `string`，
    而 `select` 白名单里没有 `pattern`（定案 12），所以形状闸只能住在解析器里。
    空白与 `null` 由 `select` 先挡，见下面那条用例——两个报错文本不同，读者也不同。
    """
    gateway = _StubGateway(_snapshot(("差旅", 1_000)))
    tool = _tool(gateway)

    with pytest.raises(ToolArgumentError, match="YYYY-MM"):
        _result(tool, {"period": value}, _actor())

    assert gateway.seen == []


@pytest.mark.parametrize("value", ["", "   ", None])
def test_a_blank_or_null_period_is_refused_by_the_declaration_gate(value: Any) -> None:
    """`select` 那一层的报错说的是「给了空值」，不是「格式不对」。

    合并成一条消息，运维就得读完整个 payload 才知道模型是**填了个错的**还是**压根没填**。
    """
    gateway = _StubGateway(_snapshot(("差旅", 1_000)))

    with pytest.raises(ToolArgumentError, match="参数"):
        _result(_tool(gateway), {"period": value}, _actor())

    assert gateway.seen == []


def test_an_extra_identity_key_in_the_arguments_is_rejected_at_the_gate() -> None:
    """运行期第二道闸（定案 7）：模型塞 `user_id` 必须被拒，而不是被「不认识就忽略」。

    静默忽略会把一次越权尝试记成一次成功的调用，审计里看不出发生过什么。
    """
    tool = _tool(_StubGateway(_snapshot()))

    with pytest.raises(ToolArgumentError, match="user_id"):
        _result(tool, {"period": "2026-12", "user_id": 99}, _actor())


def test_demonstration_data_is_always_marked_in_the_degraded_codes() -> None:
    """用例 4 的判定面：`simulated=True` 的快照恒带 `business_data_simulated`。

    这条码是「生产还在用假数据」的唯一运行时读数（定案 11）。写成 if 而不是常量追加，
    是为了让真网关（`simulated=False`）接上后该码自然消失——两侧都要有对照。
    """
    simulated = _tool(_StubGateway(_snapshot(("差旅", 128_855), simulated=True)))
    real = _tool(_StubGateway(_snapshot(("差旅", 128_855))))

    assert "business_data_simulated" in _result(simulated, {"period": "2026-12"}, _actor()).codes
    assert "business_data_simulated" not in _result(real, {"period": "2026-12"}, _actor()).codes


def test_a_long_ledger_is_clamped_and_says_so() -> None:
    """`agent_tool_result_max_chars` 的执行点在这里，且截断必发 `tool_output_truncated`。

    截断而不发码的形状是「模型照残缺文本继续推理」——它不会说自己没看全。
    没截时不许发码：假降级会落进 `qa_message.is_degraded`，把降级率曲线整体抬高。
    """
    lines = tuple((f"类别{n}", 1_000) for n in range(40))
    tight = _tool(_StubGateway(_snapshot(*lines)), max_chars=200)
    loose = _tool(_StubGateway(_snapshot(*lines)), max_chars=4_096)

    cut = _result(tight, {"period": "2026-12"}, _actor())
    whole = _result(loose, {"period": "2026-12"}, _actor())

    assert len(cut.model_text) == 200
    assert cut.model_text.endswith("（已截断，完整正文将在作答时提供）")
    assert "tool_output_truncated" in cut.codes
    assert "tool_output_truncated" not in whole.codes
    assert "合计" in whole.model_text  # 明细确实进了未截断那一版


def test_a_budget_too_small_to_carry_the_clamp_note_is_refused_at_construction() -> None:
    """配置错误在构造期炸，而不是运行期每条工具结果都只剩一句「已截断」。

    后者的形状看起来像上游空了，排查方向会被带到网关。
    """
    with pytest.raises(ValueError, match="agent_tool_result_max_chars"):
        _tool(_StubGateway(_snapshot()), max_chars=8)


def test_business_facts_are_never_citable() -> None:
    """定案 9：超标结论**不可角标化**。

    给业务事实一个 `[4]`，就是让引用指向一段库里不存在的文本——用户点开引用会看到一篇无关的
    政策文档，而那句话的真实出处是报销系统。所以 `citations` 恒空。
    """
    gateway = _StubGateway(_snapshot(("差旅", 128_855)))

    result = _result(_tool(gateway), {"period": "2026-12"}, _actor())

    assert result.citations == ()
    assert result.ok is True
    assert any("超标" in line for line in result.facts)


def test_a_gateway_failure_propagates_unchanged_instead_of_becoming_a_silent_answer() -> None:
    """工具不许吞网关异常换一个「看起来能用」的文本。

    `ToolNode.handle_tool_errors=True` 反对的正是这个：错误类别一旦被洗掉，熔断计数、降级码、
    告警全在那一步静默丢失。`ToolExecutionError` 原样冒泡，由⑤的 tools 节点翻成固定话术。
    """
    tool = ExpenseTool(
        gateway=_RaisingGateway(),
        max_chars=4_096,
        clock=lambda: datetime(2026, 12, 10),
    )

    with pytest.raises(ToolExecutionError):
        _result(tool, {"period": "2026-12"}, _actor())


def test_a_failure_outside_our_exception_family_still_becomes_an_upstream_error() -> None:
    """`call_upstream` 的第 2 条：不是本族的异常也要翻成 502，且不带上游原文。

    裸 `AttributeError` 穿过 ⑤ 的节点后由 `core/errors.py`（只映射 `AppError`）变成 500
    「未知异常」，而正确的读数是「这一问的台账没查到，答案照出并带 `tool_unavailable`」。
    不回显原文是仓库的脱敏口径：那句话里带工号与表名，而 `message` 会进响应体、`detail` 只进日志
    ——所以原文里最敏感的部分**只能靠 cause 的类型被认出来**，不能靠把串抄进来。
    """
    gateway = _ForeignGateway()

    with pytest.raises(ToolExecutionError, match="报销系统查询失败") as caught:
        _result(_tool(gateway), {"period": "2026-12"}, _actor())

    assert gateway.seen == [Period(2026, 12)]
    assert "SELECT" not in str(caught.value)
    assert "00012345" not in str(caught.value)
    detail = caught.value.detail
    assert detail["cause"] == "AttributeError"
    assert detail["tool"] == "expense_report"
    assert set(detail) == {"cause", "tool"}
    assert isinstance(caught.value.__cause__, AttributeError)


def test_the_gateway_is_reached_with_the_actor_and_nobody_else() -> None:
    """身份只有一个入口（定案 7 的运行期那一半）：`fetch` 收到的是 actor 的两个坐标。"""
    gateway = _StubGateway(_snapshot(("差旅", 1_000)))

    _result(_tool(gateway), {"period": "2026-12"}, _actor(tenant=42, user=9))

    assert gateway.seen == [(Period(2026, 12), 42, 9)]


def test_the_gateway_protocol_is_structural() -> None:
    """协议是**结构**而不是名字，所以真网关不必 import 本模块就能接。

    这条 `isinstance` 同时是给真网关作者的说明：只要有一个 `fetch(period, actor)`，不多不少。
    反过来它也挡一种漂移——往协议上加第二个方法（比如 `fetch_limits`），mock 会跟着改、
    用例照绿，而定案 9「台账与限额同批返回」这条已经被写坏。
    """

    class _Other:
        def fetch(self, _period: Period, _actor: ActorContext) -> ExpenseSnapshot:
            return ExpenseSnapshot(lines=(), limits=_LIMITS, simulated=False)

    assert isinstance(_Other(), ExpenseGateway)
    assert isinstance(_StubGateway(_snapshot()), ExpenseGateway)
