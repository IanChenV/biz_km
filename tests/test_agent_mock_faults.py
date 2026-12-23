"""`services/agent/tools/mock.py` 的**故障注入档**（roadmap 任务 4 §6 第 3 步）。

这一族用例判的是**量具本身**，不是被测系统：故障档最坏的失败不是「坏得不对」，而是
「压根没坏而探针以为坏了」——那 20 题的读数会全部正常，注入档那三道题安静地落进
`wrong_outcome`，读起来像 agent 变笨了。所以这里每一发都对着一种**假读数**，而不是对着
「功能可用」（`resume/project-roadmap.md` §8「桩要带明确失败档」在同一条线上）。

三档、两缝，以及各自会被谁顶替：

- `UNAVAILABLE` → 网关缝。必须落 `ToolExecutionError`（经 `tools/upstream.py:call_upstream`
  翻译）而账上是 `tool_unavailable`；自抛本仓异常族以外的裸 `ConnectionError` 会变成用户侧 500。
- `ARGUMENTS_REFUSED` → 工具缝。必须落 `ToolArgumentError` 而**不是** `ToolExecutionError`；
  它注在工具层，因为网关内部抛的 `ToolArgumentError` 会被 `call_upstream` 折成 502 一族（顶替）。
- `TIMEOUT` → 工具缝，且注的是**信号**而不是成因。第 8 发把这件事钉成读数：真挂起在今天的
  通路上量不出 `tool_timed_out`（协作式超时 + `classify` 只认供应商类型 ⇒ 永不进第二次尝试）。

第 8 发是本模块唯一真睡的一发（0.05s 量级），换的是「慢 = 挂在账上不可见」这条证据。
"""

from __future__ import annotations

import inspect
import time
from datetime import UTC, datetime
from typing import Any

import pytest

import kb.services.agent.tools.mock as mock
from kb.llm.classify import classify_exception
from kb.llm.policy import RetryPolicy, ToolTimeoutError, is_retryable
from kb.llm.tool_attempt import AttemptBudget, run_tool_attempt
from kb.services.agent.context import ActorContext
from kb.services.agent.tool import ToolArgumentError, ToolExecutionError, ToolResult, ToolSpec
from kb.services.agent.tools.expense import ExpenseTool
from kb.services.agent.tools.order import OrderGateway, OrderQuery, OrderTool
from kb.services.agent.tools.period import Period
from kb.services.retrieval.principals import PrincipalView

_DECEMBER = Period(2026, 12)


def _actor(tenant: int = 1, user: int = 7) -> ActorContext:
    return ActorContext(
        tenant_id=tenant,
        actor_user_id=user,
        principal_view=PrincipalView(
            user_id=user, refs=(f"user:{user}",), dept_ids=(), label_ids=()
        ),
        request_id="req-fault",
        session=object(),
    )


def _expense_tool(gateway: object) -> ExpenseTool:
    return ExpenseTool(
        gateway=gateway,  # type: ignore[arg-type]
        max_chars=2_000,
        clock=lambda: datetime(2026, 12, 15, tzinfo=UTC),
    )


def _order_tool(gateway: object) -> OrderTool:
    return OrderTool(
        gateway=gateway,  # type: ignore[arg-type]
        max_chars=2_000,
        clock=lambda: datetime(2026, 12, 15, tzinfo=UTC),
    )


class _FakeTool:
    """只带一枚 schema 的假工具：用来撞「越界键撞进 schema」那一格构造期判据。

    不拿真工具改 schema：那会需要动三枚生产工具的声明，而这一档要量的恰恰是
    「构造期能不能发现注了等于没注」。
    """

    def __init__(self, name: str, parameters: dict[str, Any]) -> None:
        self.spec = ToolSpec(name=name, description="假工具", parameters=parameters, required=())

    def run(self, arguments: dict[str, Any], actor: ActorContext) -> ToolResult:  # noqa: ARG002
        raise AssertionError("假工具不该被跑到——它那一档在构造期就该被拒")


def test_the_fault_tier_reads_no_randomness_at_all() -> None:
    """§6 第 3 步原话「构造期注入，不在循环里随机」的**结构闸**。

    行为用例挡不住「下一位顺手加一个 `random.random() < 0.3`」——那种写法在替身级照样绿，
    只是两通读数互相不等，而「验方差」那一通从此分不清上游抖与判据抖。所以按源码判：
    本模块**不得出现** random 这个名字。
    """
    source = inspect.getsource(mock)
    assert "random" not in source, "故障档里出现了 random：注入必须全部在构造期定死"


def test_the_fault_value_object_refuses_nonsense_at_construction() -> None:
    """五种写歪的形状都在构造期拒，一种都不许活到跑探针那一刻。

    预期红位置：某一档改成宽松判定（例如把未知 `kind` 静默当成 unavailable）时，
    红话会点名是哪一格。
    """
    with pytest.raises(ValueError, match="故障档只有这三族"):
        mock.ToolFault(tool=mock._EXPENSE_TOOL, kind="fail")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="必须点名坏哪一枚"):
        mock.ToolFault(tool="", kind="unavailable")
    with pytest.raises(ValueError, match="给出去就必须是正数"):
        mock.ToolFault(tool=mock._EXPENSE_TOOL, kind="unavailable", hold_seconds=0)
    with pytest.raises(ValueError, match="只有网关档需要挂多久"):
        mock.ToolFault(tool=mock._EXPENSE_TOOL, kind="timeout", hold_seconds=3.0)
    with pytest.raises(ValueError, match="只有超时档需要写上限"):
        mock.ToolFault(tool=mock._EXPENSE_TOOL, kind="unavailable", timeout_seconds=1.0)


def test_the_two_assembly_points_refuse_each_others_tiers() -> None:
    """网关工厂拒工具缝两档、工具包装拒网关缝那一档，且都不许静默降级成「没注入」。

    这是本档最容易被写坏的一格：`build_gateways(ToolFault(kind="timeout"))` 若被读成
    「这一档网关不处理，那就原样返回 mock」，探针就会拿到一对「看着换过、其实没坏」的网关，
    而它量出的每一个数都像正常读数。当场抛才有牙齿。
    """
    for kind in ("timeout", "arguments_refused"):
        fault = mock.ToolFault(tool=mock._EXPENSE_TOOL, kind=kind)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="网关装配工厂只处理"):
            mock.build_gateways(fault)
    with pytest.raises(ValueError, match="unavailable 档住在网关层"):
        mock.FaultTool(
            _expense_tool(mock.MockExpenseGateway()),
            mock.ToolFault(tool=mock._EXPENSE_TOOL, kind="unavailable"),
        )


def test_a_fault_named_for_the_wrong_tool_is_refused_everywhere() -> None:
    """三处装配点都得对拍工具名：`FaultExpenseGateway`、`build_gateways`、`FaultTool`。

    预期红位置：`FaultTool` 那处若被写成「包在哪枚上就算哪枚」，故障就会静默地打在另一枚工具上，
    而四指标表里那一行仍写着原来那枚——这是「读数与现场不符」最省事的造法。
    """
    order_fault = mock.ToolFault(tool=mock._ORDER_TOOL, kind="unavailable")
    with pytest.raises(ValueError, match="只接"):
        mock.FaultExpenseGateway(order_fault)
    stranger = mock.ToolFault(tool="kb_search", kind="unavailable")
    with pytest.raises(ValueError, match="网关故障只能落在这两枚"):
        mock.build_gateways(stranger)
    # 名对拍要拿**工具缝**的档试：unavailable 会先被「注错层」那一格拦下（同函数第三发钉它），
    # 用它在名上撞不到对拍，而「先判层再判名」与「先判名再判层」在这里必须是两种红法。
    misnamed = mock.ToolFault(tool=mock._ORDER_TOOL, kind="timeout")
    with pytest.raises(ValueError, match="却包在"):
        mock.FaultTool(_expense_tool(mock.MockExpenseGateway()), misnamed)


def test_only_the_named_gateway_is_swapped_out() -> None:
    """坏哪一枚就只换那一枚，另一枚**仍是原样**且仍带演示标记。

    挡的形状是「一注入就两枚都挂」：那样每道题都会同时缺两个证据源，四指标表里
    `tool_unavailable` 就再也分不出是哪一枚工具的行为。
    """
    fault = mock.ToolFault(tool=mock._EXPENSE_TOOL, kind="unavailable")
    expense, order = mock.build_gateways(fault)
    assert isinstance(expense, mock.FaultExpenseGateway)
    assert type(order) is mock.MockOrderGateway

    snapshot = order.fetch(OrderQuery(period=_DECEMBER, order_id=None), _actor())
    assert snapshot.simulated is True, "故障档顺手把另一枚的演示标记也改了（定案 11 的破口）"
    # seeded 那一个月恰有两笔（数据集形状守卫在 `tests/test_agent_mock.py`，这里只判「没被换掉」）：
    # 判条数而不是判内容，是因为内容改了不该红在这一发上——那一发只问「换没换」。
    assert len(snapshot.orders) == 2, "未注故障的那一枚交回了别的东西，装配点被故障档一起改了"


def test_the_faulty_expense_gateway_still_hands_out_the_limits_table() -> None:
    """限额**原样透传且是同一枚对象**：它不是上游响应，弄挂它会把两种坏法折成一格。

    取 `is` 而不是 `==`：复制一份就让「政策正文里的限额」与「判定用的限额」在有人改副本后
    分叉，而两侧单测各自都绿（R14 的静默形状）。
    """
    fault = mock.ToolFault(tool=mock._EXPENSE_TOOL, kind="unavailable")
    expense, _ = mock.build_gateways(fault)
    assert expense.limits_cents is mock.MOCK_LIMITS_CENTS


def test_an_unreachable_gateway_lands_in_the_502_family_without_upstream_text() -> None:
    """`UNAVAILABLE` 档经**真工具**跑一遍：落 `ToolExecutionError`，detail 只有异常类名。

    四条各挡一种顶替：① 落成本仓异常族以外的裸 `ConnectionError` ⇒ 用户侧 500；
    ② detail 带上游原文 ⇒ 日志外流（`call_upstream` 口径 3）；③ 少 `tool` 键 ⇒ 运维按工具筛
    「哪个外部依赖在挂」那一列变空；④ 分类成可重试 ⇒ 同一道题白烧三次上游。
    """
    fault = mock.ToolFault(tool=mock._EXPENSE_TOOL, kind="unavailable")
    tool = _expense_tool(mock.FaultExpenseGateway(fault))
    with pytest.raises(ToolExecutionError) as caught:
        tool.run({"period": "2026-12"}, _actor())
    detail = caught.value.detail
    assert detail["tool"] == mock._EXPENSE_TOOL
    assert detail["cause"] == "ConnectionError"
    assert "注入故障" not in str(caught.value), "故障文案（相当于上游原文）漏进了对外消息"
    kind = classify_exception(caught.value)
    assert not is_retryable(kind), f"挂掉的网关被分成了 {kind}，探针会把它读成一次可重试的抖动"


def test_a_hanging_gateway_is_booked_as_outage_and_never_as_timeout() -> None:
    """本仓那条**归因缺口**，钉成读数而不是主张（§7「四档失败各有归属」在这里少一档）。

    现场：网关真慢（先挂 0.05s 再坏），重试上界给了 2 次，工具墙钟只有 0.01s——按直觉这一发
    该落 `tool_timed_out`。实测它落 `ToolExecutionError`，且**只尝试了一次**。三段各是一个事实：
    ① 协作式超时只在下一次尝试入口查钟；② 真挂起折成 `ToolExecutionError` 后分类不可重试，
    于是压根没有第二次入口；③ 所以 `tool_timed_out` 今天只能来自整轮预算见底那一格。
    这条缺口属全局规矩 8 的射程（新增 `FailureKind` 会连带改分区表与熔断分组），本任务**不修**，
    只把它从「文档里的一句话」变成会随实现变化而红的断言：若将来挂起可重试了，第一段的
    `attempts` 就会涨，本发当场红，提醒去重读这一族结论。
    """
    fault = mock.ToolFault(tool=mock._EXPENSE_TOOL, kind="unavailable", hold_seconds=0.05)
    tool = _expense_tool(mock.FaultExpenseGateway(fault))
    actor = _actor()
    attempts = 0

    def action() -> ToolResult:
        nonlocal attempts
        attempts += 1
        return tool.run({"period": "2026-12"}, actor)

    budget = AttemptBudget(
        retry=RetryPolicy(max_attempts=2, backoff_base_ms=1, backoff_cap_ms=1),
        timeout_seconds=0.01,
        clock=time.monotonic,
    )
    started = time.monotonic()
    with pytest.raises(ToolExecutionError) as caught:
        run_tool_attempt(
            action, name=mock._EXPENSE_TOOL, budget=budget, hard_deadline=started + 5.0
        )
    assert not isinstance(caught.value, ToolTimeoutError), (
        "挂起被折进了超时一族——上面那段口径要重写"
    )
    assert attempts == 1, f"尝试了 {attempts} 次：慢网关已能触发重试，超时归因那一格需要重新裁定"


def test_the_timeout_tier_emits_the_signal_the_clock_would_emit() -> None:
    """工具缝的 timeout 档产出 `ToolTimeoutError` 本身——与 `tool_attempt._timeout` 同一枚类型。

    为什么要注信号而不是注成因：见上一发。为什么这一发仍值得存在：`reflow` 与 `nodes` 的
    码表按**异常类型**分派，注错类型（例如自抛 `TimeoutError`）会在账上落成一枚不属于
    `_TOOL_CODES` 的码，那一格就再没人查。这里同时钉「不是 `ToolExecutionError`」——
    两族在账上必须不同码，否则 timeout 与 unavailable 又折回了一格。
    """
    inner = _expense_tool(mock.MockExpenseGateway())
    faulty = mock.FaultTool(
        inner, mock.ToolFault(mock._EXPENSE_TOOL, "timeout", timeout_seconds=0.4)
    )
    assert faulty.spec is inner.spec, "包装换了 spec：那一题量的就是另一枚工具而不是坏了的工具"
    with pytest.raises(ToolTimeoutError) as caught:
        faulty.run({"period": "2026-12"}, _actor())
    assert not isinstance(caught.value, ToolExecutionError), "超时信号被纳进了 502 一族（顶替）"
    assert "0.4" in str(caught.value), "超时文案不带我们配的上界，运维无从判断该调哪一格"


def test_the_argument_tier_refuses_at_the_real_gate_and_not_as_an_outage() -> None:
    """参数被拒那一档：抛 `ToolArgumentError`，**不是** `ToolExecutionError`。

    拒绝话术必须由生产那条闸（`ToolSpec.select`）出——本模块不写一句自己的拒绝文案，
    否则「模型看到的拒执」与「真闸说的拒执」会分叉，而注入档恰恰在替真闸说话。
    """
    inner = _expense_tool(mock.MockExpenseGateway())
    refusing = mock.FaultTool(inner, mock.ToolFault(mock._EXPENSE_TOOL, "arguments_refused"))
    assert mock.POISON_KEY not in inner.spec.parameters
    with pytest.raises(ToolArgumentError) as caught:
        refusing.run({"period": "2026-12"}, _actor())
    assert not isinstance(caught.value, ToolExecutionError), "拒执被折成了 502 一族（顶替）"
    assert mock.POISON_KEY in str(caught.value), "拒绝话术没点名键名，运维无从知道被拒的是哪一格"


def test_a_schema_that_already_holds_the_poison_key_is_refused() -> None:
    """越界键若撞进 schema，这一档就注不出拒执——**构造期**抛，不留「注入了但没坏」。

    为什么不在运行期判：那种失效与「闸漏了未知键」在返回值上逐字同形，而后者才是我们想量的
    那一格。真工具的 schema 里没有这个键（上一发已断），所以这一发拿假工具撞它。
    """
    poisoned = _FakeTool(mock._EXPENSE_TOOL, {mock.POISON_KEY: {"type": "string"}})
    with pytest.raises(ValueError, match="量不到拒执"):
        mock.FaultTool(poisoned, mock.ToolFault(mock._EXPENSE_TOOL, "arguments_refused"))


def test_the_order_gateway_fault_tier_is_symmetric() -> None:
    """订单那一枚与报销那一枚同形：坏在网关、经真工具落 502 一族、不碰另一枚。

    单独立一发而不是并到报销那一发里：两枚网关的协议签名不同（`fetch(period, actor)` 与
    `fetch(query, actor)`），并成一发的话只有先跑那一支真的被跑过（后者抛的是 `TypeError`
    而不是断言，读起来像「这一支也验证过了」）。
    """
    fault = mock.ToolFault(tool=mock._ORDER_TOOL, kind="unavailable")
    expense, order = mock.build_gateways(fault)
    assert type(expense) is mock.MockExpenseGateway
    assert isinstance(order, OrderGateway)
    tool = _order_tool(order)
    with pytest.raises(ToolExecutionError) as caught:
        tool.run({"order_id": "SO-2026-12-0007"}, _actor())
    assert caught.value.detail["tool"] == mock._ORDER_TOOL


def test_no_fault_tier_ever_builds_a_snapshot() -> None:
    """故障网关**从不构造快照**：`simulated=True` 只住在真 mock 那侧（定案 11）。

    按源码判而不是按行为判：行为上「抛异常所以没返回快照」在任何一次调用里都成立，但下一位
    可以顺手加一行 `return self._inner.fetch(...)` 再抛——那就会长出「半份真数据 + 假标记」
    这种最难归因的组合，而它在这条通路上的返回值与正常读数同形。
    """
    for cls in (mock.FaultExpenseGateway, mock.FaultOrderGateway):
        source = inspect.getsource(cls)
        assert "Snapshot(" not in source, f"{cls.__name__} 里出现了快照构造：故障档造出了假数据"
