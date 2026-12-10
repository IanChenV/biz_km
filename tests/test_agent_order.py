"""订单工具：两个互斥目标（月份 / 订单号），以及**归属过滤是网关的契约条款**。

定案 13 的落点。这个工具是本轮第二个业务形状，它的字段形状没有任何真实依据（订单系统还不存在），
所以本文件钉的不是「订单长什么样」，而是三件与形状无关、接真系统时照样成立的口径：

1. **破口 B：`order_id` 的 IDOR。** 网关对不属于提问者的订单号必须回**未命中**而不是报错——
   报错就是「这个号存在，只是不是你的」的探测 oracle，模型可以在一轮里枚举。因此未命中的
   话术是**并集**措辞（「没有这个订单，或它不属于你」），两种成因在文本上不可区分（用例 11）。
   这条住在 `OrderGateway.fetch` 的协议 docstring 里，是契约而非 mock 的好心。
2. **工具自己不判归属**：它手里除了 `actor` 没有任何「谁拥有哪张单」的依据，客户端再过滤一遍
   只是把同一个信任问题挪了个位置。所以本文件断的是「`actor` 确实传到了网关」，
   归属本身由 ④ 的 mock 用例（用例 1/3/11）与真系统接入时的复验承担。
3. **两个都不给 / 两个都给都算参数错误**，而 `{"order_id": ""}` 必须**点名 `order_id`**：
   `ToolSpec.select` 的空白闸只作用于 required 参数（两个参数都是可选的），空串会一路漏到工具里。

金额口径沿用 `expense.py`（定案 9）：整数分、只走 `//` 与 `%`、结论**不可角标化**
（`citations` 恒空）。判定行在前、明细行垫后（定案 14）同样成立——按月份查时，
「共几单、合计多少」是结论，逐单是明细。

**入口与出口的订单号判据刻意不对称**：入口（模型写的）走 `_ORDER_ID_PATTERN`，出口（网关回的）
只走 `facts.py:require_label`。真系统一个 `#123` 形状的合法订单号若被入口正则替出口把关，
工具会在**构造期**炸——我们的格式偏好不是上游的违约。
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
from kb.services.agent.tools.order import (
    Order,
    OrderGateway,
    OrderQuery,
    OrderSnapshot,
    OrderTool,
    build_facts,
    parse_order_query,
    render_model_text,
)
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
        request_id="req-1",
        session=object(),
    )


def _clock(reads: list[datetime] | None = None) -> Any:
    """计数时钟：哨件必须**恰好读一次**（R13），而「读了几次」只有在这里才看得见。"""
    seen: list[datetime] = reads if reads is not None else []

    def tick() -> datetime:
        seen.append(datetime(2026, 12, 10, 9, 30))
        return seen[-1]

    tick.seen = seen  # type: ignore[attr-defined]
    return tick


def _order(
    order_id: str = "SO-2026-12-0007",
    subject: str = "差旅预订",
    status: str = "已完成",
    amount_cents: int = 128_855,
) -> Order:
    return Order(order_id=order_id, subject=subject, status=status, amount_cents=amount_cents)


class _StubGateway:
    """记录收到的查询坐标，返回预先塞好的快照。

    记的是**整个 `OrderQuery`** 而不是 id：按月份查与按号查走的是同一条 `fetch`，替身要能分清
    工具把模型的两个写法翻成了哪一种意图。
    """

    def __init__(self, snapshot: OrderSnapshot) -> None:
        self.snapshot = snapshot
        self.seen: list[tuple[str, int, int]] = []

    def fetch(self, query: OrderQuery, actor: ActorContext) -> OrderSnapshot:
        shape = "by_id" if query.by_order_id else f"by_period:{query.period.as_string()}"
        self.seen.append((shape, actor.tenant_id, actor.actor_user_id))
        return self.snapshot


class _RaisingGateway:
    def fetch(self, _query: OrderQuery, _actor: ActorContext) -> OrderSnapshot:
        raise ToolExecutionError("订单系统没答", detail="boom")


class _ForeignGateway:
    """真订单系统的失败**不属于我们的异常族**——这才是 `call_upstream` 存在的理由。

    `_RaisingGateway` 抛的是本族异常，走的是透传那一支（`upstream.py` 第 1 条）；这里抛一个裸
    `RuntimeError`，并且把一句话里的内部主机名与人名写进原文，好让「不回显」那条断言有事可做。
    """

    def __init__(self) -> None:
        self.seen: list[OrderQuery] = []

    def fetch(self, query: OrderQuery, _actor: ActorContext) -> OrderSnapshot:
        self.seen.append(query)
        raise RuntimeError("erp-7 refused the connection while reading owner_id for 张三")


def _tool(
    snapshot: OrderSnapshot | None = None,
    *,
    clock: Any = None,
    max_chars: int = 4096,
    gateway: OrderGateway | None = None,
) -> OrderTool:
    return OrderTool(
        gateway=gateway or _StubGateway(snapshot or OrderSnapshot(orders=(), simulated=False)),
        max_chars=max_chars,
        clock=clock if clock is not None else _clock(),
    )


def _invoke(tool: OrderTool, arguments: dict[str, Any], actor: ActorContext | None = None):
    """一律走 `resolve().call()`——① 的口径是「`run` 不是执行入口」，绕过它就绕过了参数闸。"""
    resolved = ToolRegistry([tool]).resolve("order_lookup")
    assert resolved is not None
    return resolved.call(arguments, actor or _actor())


def _result(tool: OrderTool, arguments: dict[str, Any], actor: ActorContext | None = None):
    return _invoke(tool, arguments, actor).result


def _snapshot(*orders: Order, simulated: bool = False) -> OrderSnapshot:
    return OrderSnapshot(orders=orders, simulated=simulated)


# ---------------------------------------------------------------- Order 值对象


def test_an_order_keeps_the_amount_as_integer_cents() -> None:
    order = _order(amount_cents=10_001)

    assert order.amount_cents == 10_001
    assert type(order.amount_cents) is int


def test_an_order_is_frozen() -> None:
    order = _order()

    with pytest.raises(Exception, match="cannot assign"):
        order.status = "已取消"  # type: ignore[misc]


@pytest.mark.parametrize("value", ["", "   ", "\t"])
def test_an_order_needs_a_subject_for_its_record(value: str) -> None:
    """主语空白会让两条行撞成一条（`facts.py:require_label` 的理由在订单号上同样成立）。"""
    with pytest.raises(ValueError, match="空白"):
        _order(order_id=value)


def test_an_order_id_with_a_field_separator_is_refused() -> None:
    """`|` 是记录内的**字段分隔符**，主语带着它就一条记录读成两条。

    这条不在原计划清单上，是订单号比报销类别更可能带符号（`A|B` 这类内部编码）才显出来的。
    """
    with pytest.raises(ValueError, match="分隔符"):
        _order(order_id="SO|1")


def test_an_order_subject_may_not_span_two_lines() -> None:
    """含换行的名目把一条记录劈成两行，而两行各自看起来完整——按行截断就成了「丢半条」。"""
    with pytest.raises(ValueError, match="换行"):
        _order(subject="差旅\n预订")


def test_an_order_status_is_required_rather_than_defaulted_to_unknown() -> None:
    """状态缺失是**炸**，不是替它填一个「未知」。

    填「未知」会让一单已取消的订单在答案里读起来像存在；炸则是工具失败 + `tool_unavailable`，
    用户知道这一问没查到。「订单系统到时候 mock 即可」不等于「字段可以缺」。
    """
    with pytest.raises(ValueError, match="空白"):
        _order(status="")


@pytest.mark.parametrize("value", [-1, -150])
def test_a_negative_order_amount_is_refused(value: int) -> None:
    with pytest.raises(ValueError, match="负"):
        _order(amount_cents=value)


def test_a_bool_is_not_an_order_amount() -> None:
    """`isinstance(True, int)` 为真——放过就是一笔 0.01 元的订单凭空出现（定案 9）。"""
    with pytest.raises(ValueError, match="布尔"):
        _order(amount_cents=True)


def test_the_gateway_side_order_id_shape_is_wider_than_the_entry_shape() -> None:
    """**不对称**：出口（网关回的 id）只过 `require_label`，入口（模型写的）过 `_ORDER_ID_PATTERN`。

    真系统一个带 `#` 或中文的合法订单号如果按入口正则把关，工具会在构造期炸——我们的格式偏好
    不是上游的违约。反方向不成立：入口严是因为那是**唯一**能教模型改写的地方，也是防
    「把一段内部路径当 id 塞进来」的第一道闸。
    """
    assert _order(order_id="#123").order_id == "#123"
    with pytest.raises(ToolArgumentError):
        parse_order_query({"order_id": "#123"}, clock=_clock())


# ---------------------------------------------------------------- OrderSnapshot


def test_a_snapshot_folds_the_order_collection_into_a_tuple() -> None:
    snapshot = OrderSnapshot(orders=[_order()], simulated=False)  # type: ignore[arg-type]

    assert type(snapshot.orders) is tuple
    assert len(snapshot.orders) == 1


@pytest.mark.parametrize("value", [None, 1, 0, "no", "yes"])
def test_simulated_must_be_a_real_bool(value: object) -> None:
    """定案 11：判类型而不是判真假。

    放过 `"no"`（truthy 串）会让真网关接上后每条答案继续带 `business_data_simulated`；
    放过 `None` 反过来——mock 忘了填就当不是假数据，正是 R11 要挡的那一侧。
    """
    with pytest.raises(ValueError, match="布尔"):
        OrderSnapshot(orders=(), simulated=value)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", [True, False])
def test_a_snapshot_declares_its_own_lineage(value: bool) -> None:
    """正对照：两个合法取值都收，否则上一条的「全拒」看起来也像通过。"""
    assert OrderSnapshot(orders=(), simulated=value).simulated is value


# ---------------------------------------------------------------- OrderQuery


def test_a_query_by_period_and_a_query_by_id_are_the_two_legal_shapes() -> None:
    assert OrderQuery(period=_DECEMBER, order_id=None).by_order_id is False
    assert OrderQuery(period=None, order_id="SO-1").by_order_id is True


def test_a_query_with_neither_target_is_refused_at_construction() -> None:
    """裸 `ValueError`：这是调用方的形状 bug（模型写不出这个形状，它被参数闸先挡住）。"""
    with pytest.raises(ValueError, match="恰好"):
        OrderQuery(period=None, order_id=None)


def test_a_query_with_both_targets_is_refused_rather_than_choosing_one() -> None:
    """「都给」不选优先级。

    选 id 会让「按月份查」在模型多填一个键时静默变成查单笔，答案少一整月而没有任何线索；
    选 period 则把用户点名要的那单丢掉。两种都是替用户决定他问了什么。
    """
    with pytest.raises(ValueError, match="恰好"):
        OrderQuery(period=_DECEMBER, order_id="SO-1")


def test_a_blank_order_id_is_absent_rather_than_a_target() -> None:
    """空白 id 不是「查这个号」，与「没给」同判——否则它会赢过一次「恰好一个」的检查。"""
    with pytest.raises(ValueError, match="空白"):
        OrderQuery(period=None, order_id="   ")


# ---------------------------------------------------------------- parse_order_query


def test_a_period_target_is_parsed_through_the_shared_period_gate() -> None:
    query = parse_order_query({"period": "2026-12"}, clock=_clock())

    assert query.period == _DECEMBER
    assert query.order_id is None


def test_the_current_sentinel_becomes_a_concrete_month_exactly_once() -> None:
    """用例 9 在订单侧的副本：读一次钟，且解析值进查询对象（定案 12）。"""
    clock = _clock()

    query = parse_order_query({"period": "current"}, clock=clock)

    assert query.period == _DECEMBER
    assert len(clock.seen) == 1


def test_a_literal_month_never_reads_the_clock() -> None:
    """字面月份与「现在几点」无关：读了会让一个纯函数依赖墙上时钟，用例随月份漂。"""
    clock = _clock()

    parse_order_query({"period": "2025-03"}, clock=clock)

    assert clock.seen == []


def test_an_order_id_target_is_kept_verbatim() -> None:
    query = parse_order_query({"order_id": "SO-2026-12-0007"}, clock=_clock())

    assert query.order_id == "SO-2026-12-0007"
    assert query.period is None


def test_surrounding_blank_on_an_order_id_is_noise_and_gets_stripped() -> None:
    """与 `parse_period` 同一取舍：首尾空白是传输噪声，不是形状违约。"""
    assert parse_order_query({"order_id": "  SO-1  "}, clock=_clock()).order_id == "SO-1"


def test_an_empty_order_id_names_the_key_it_rejected() -> None:
    """`{"order_id": ""}` 必须点名 `order_id`，而不是回一句「两个都没给」。

    `ToolSpec.select` 的空白闸只作用于 required 参数，本工具两个都可选，所以空串会漏到这里。
    回「没给」的话术会让模型再写一次同样的空串——报错不指出错在哪个键，回灌就白烧一次配额。
    """
    with pytest.raises(ToolArgumentError, match="order_id"):
        parse_order_query({"order_id": ""}, clock=_clock())


@pytest.mark.parametrize("value", ["SO 1", "SO/1", "订" * 65, "a" * 65, "SO.1"])
def test_an_ill_shaped_order_id_is_rejected_with_a_format_hint(value: str) -> None:
    """入口只认 `[A-Za-z0-9_-]{1,64}`。

    64 不是审美：`audit_log.detail` 从参数渲染，无界串会把一行审计撑成一页。空白与 `/` 被拒的
    直接理由是它们会进记录文本（`|` 与换行另有人挡，见 `_ORDER_ID_PATTERN` 的注释）。
    """
    with pytest.raises(ToolArgumentError, match="order_id"):
        parse_order_query({"order_id": value}, clock=_clock())


@pytest.mark.parametrize("value", [7, None, ["SO-1"], True])
def test_a_non_string_order_id_is_rejected_without_a_type_error(value: object) -> None:
    """`{"order_id": null}` 与 `{"order_id": 7}` 都走参数闸。

    null 是「没给」（与 period 分支同一取舍：可选参数的空值就是缺省），整数是「模型不会填」。
    两者都必须是可回灌的 `ToolArgumentError`，不能是裸 `AttributeError`（节点接不住 → 500）。
    """
    if value is None:
        with pytest.raises(ToolArgumentError, match="period"):
            parse_order_query({"order_id": None}, clock=_clock())
    else:
        with pytest.raises(ToolArgumentError):
            parse_order_query({"order_id": value}, clock=_clock())


def test_giving_both_targets_is_rejected_naming_both_keys() -> None:
    with pytest.raises(ToolArgumentError, match="order_id"):
        parse_order_query({"period": "2026-12", "order_id": "SO-1"}, clock=_clock())


def test_giving_neither_target_is_rejected_with_the_choice_spelled_out() -> None:
    """两个参数都是可选的，所以「都不给」过得了 select——只有这里挡得住。

    放它下去是 `OrderQuery` 的裸 `ValueError`（一次编程错误），或更坏：网关收到一个空查询
    返回全量台账。
    """
    with pytest.raises(ToolArgumentError, match="period"):
        parse_order_query({}, clock=_clock())


def test_a_period_that_is_not_a_month_is_rejected_by_the_period_gate() -> None:
    with pytest.raises(ToolArgumentError, match="YYYY-MM"):
        parse_order_query({"period": "2026-1"}, clock=_clock())


def test_a_blank_target_does_not_compete_with_the_one_that_was_filled_in() -> None:
    """`{"period": "2026-12", "order_id": "   "}` 里模型只表达了一个意图。

    把「键出现了」当成「目标成形」，就会回一句「两者互斥，请只留一个」——而那个键本来就是空的，
    模型把它删掉什么也没变，只能再猜一轮，白烧一次配额。所以是**先归一空白、再判互斥**
    （`parse_order_query` 的次序那条）。
    """
    clock = _clock()

    query = parse_order_query({"period": "2026-12", "order_id": "   "}, clock=clock)

    assert query.period == _DECEMBER
    assert query.order_id is None
    assert clock.seen == []  # 字面月份不读钟


def test_two_blank_targets_are_a_missing_choice_not_a_malformed_id() -> None:
    """两侧都写了空串 ⇒ 回「两者之一」，而不是点名某一侧的格式。

    回 `_ORDER_ID_HINT` 的话，模型会去改订单号的写法，而它实际两个都没填。这一条与下一条
    合起来钉住末尾那个「另一侧连字符串都没给」的判据：单独空白的一侧被点名，双双空白则不点名。
    """
    with pytest.raises(ToolArgumentError, match="两者只能给一个") as caught:
        parse_order_query({"period": "", "order_id": ""}, clock=_clock())

    assert "须是 1..64" not in str(caught.value)


def test_a_blank_period_is_blamed_on_period_when_the_other_key_is_absent() -> None:
    """`{"period": "   "}` 的处置是「把月份填对」——另一侧连字符串都没给，才轮到点名空白那一侧。

    与 `test_an_empty_order_id_names_the_key_it_rejected` 成对：单侧空白时报错指向**写了字符串
    的那一侧**（`period` 与 `order_id` 都出现在 `_NEITHER_HINT` 里，所以只能按格式提示词区分）。
    """
    with pytest.raises(ToolArgumentError, match="YYYY-MM") as caught:
        parse_order_query({"period": "   "}, clock=_clock())

    assert "order_id 须是" not in str(caught.value)


# ---------------------------------------------------------------- 协议本身


def test_the_gateway_protocol_is_structural() -> None:
    """`runtime_checkable`：真网关不必 import 本模块就能接（与 `ExpenseGateway` 同形）。"""

    class _Duck:
        def fetch(self, _query: OrderQuery, _actor: ActorContext) -> OrderSnapshot:
            return OrderSnapshot(orders=(), simulated=False)

    assert isinstance(_Duck(), OrderGateway)


# ---------------------------------------------------------------- build_facts（用例 11 的三条形状）


def test_a_hit_by_id_renders_one_verdict_line_naming_that_order() -> None:
    query = OrderQuery(period=None, order_id="SO-1")

    facts = build_facts(query, _snapshot(_order(order_id="SO-1")))

    assert facts.verdict_lines == ("【订单】SO-1|差旅预订：已完成，金额 1288.55 元",)
    assert facts.detail_lines == ()


def test_a_miss_by_id_says_it_in_union_wording_that_leaks_nothing() -> None:
    """用例 11 的话术半边：「不存在」与「不属于你」在文本上**不可区分**。

    分成两句就是给模型一个 IDOR 探测 oracle（「这个号有，只是不是你的」），一轮能枚举一批。
    """
    query = OrderQuery(period=None, order_id="SO-9999")

    line = build_facts(query, _snapshot()).verdict_lines[0]

    assert "没有找到" in line and "不属于" in line
    assert "SO-9999" in line


def test_an_empty_month_says_there_were_no_orders_rather_than_zero_problems() -> None:
    """「这个月没有订单记录」≠「这个月一切正常」——后者是替用户下的结论。

    与 `expense.py` 的空台账同一族：共同的实现失误是「遍历空集合然后宣布都没问题」。
    """
    facts = build_facts(OrderQuery(period=_DECEMBER, order_id=None), _snapshot())

    assert facts.lines == ("【无订单】2026-12|这个月没有订单记录",)


def test_a_month_with_orders_leads_with_the_tally_and_keeps_rows_as_detail() -> None:
    """定案 14 的定序：结论（共几单、合计多少）在前，逐单明细垫后。

    合计取**整数相加**再渲染：两条 60000 分对一条 120000 分必须给同一个串，且不许出现
    `0.1 + 0.2` 那类浮点尾巴（用例 8 的同一条判据，落在合计这一行）。
    """
    query = OrderQuery(period=_DECEMBER, order_id=None)
    snapshot = _snapshot(
        _order(order_id="SO-1", amount_cents=60_000),
        _order(order_id="SO-2", subject="市内交通", amount_cents=60_000),
    )

    facts = build_facts(query, snapshot)

    assert facts.lines[0] == "【订单数】2026-12|2 单，合计 1200.00 元"
    assert facts.detail_lines == (
        "【明细】SO-1|差旅预订：已完成，金额 600.00 元",
        "【明细】SO-2|市内交通：已完成，金额 600.00 元",
    )
    assert facts.verdict_lines[0] in facts.lines[0]


def test_the_verdict_line_is_the_first_line_of_the_segment() -> None:
    """⑤ 从尾部按行丢，所以「判定在前」就是「超标结论最后被截」。

    顺序写反不是报错，是一条**完整但没有结论**的事实段。
    """
    facts = build_facts(OrderQuery(period=_DECEMBER, order_id=None), _snapshot(_order()))

    assert facts.lines[0].startswith("【订单数】")


def test_each_line_names_the_order_it_carries_not_the_one_we_asked_for() -> None:
    """网关撒谎（按号查回别人的单）时，行里印的必须是**返回值自带的** id。

    把请求的 id 盖在返回的行上，等于我们替网关的错背书：审计、答案、越权面三处都说这个号是
    提问者自己的，而它根本不是。
    """
    query = OrderQuery(period=None, order_id="SO-1")

    line = build_facts(query, _snapshot(_order(order_id="SO-2"))).verdict_lines[0]

    assert line.startswith("【订单】SO-2|")
    assert "SO-1" not in line


def test_a_by_id_query_that_returns_several_rows_keeps_every_one_of_them() -> None:
    """网关未按号唯一返回：逐条在场，条数由 `model_text` 的头部说清。

    取第一条丢掉其余是这里最像「成功」的形状——答案自洽，只是少了几单，而没有任何一侧知道自己
    把用户的账单读窄了。
    """
    query = OrderQuery(period=None, order_id="SO-1")

    facts = build_facts(query, _snapshot(_order(order_id="SO-1"), _order(order_id="SO-2")))

    assert len(facts.verdict_lines) == 2
    assert "合计" in render_model_text(query, _snapshot(_order(), _order(order_id="SO-2")), facts)


# ---------------------------------------------------------------- render_model_text


def test_the_text_leads_with_the_tally_then_the_identity_note() -> None:
    """头部两行的次序是硬的：截断砍尾，头部那两行是唯一保证在场的部分。

    「不是知识库正文，不能作为引用来源」是给模型的约束（定案 9 的不可角标化在提示侧的一半），
    它若排在明细之后，一次截断就会把约束吃掉而留下数字——模型最需要的正是那一句。
    """
    query = OrderQuery(period=_DECEMBER, order_id=None)
    snapshot = _snapshot(_order(amount_cents=10_000), _order(order_id="SO-2", amount_cents=250))

    head = render_model_text(query, snapshot, build_facts(query, snapshot)).split("\n")[:2]

    assert head[0] == "订单查询 2026-12：2 单，合计 102.50 元"
    assert head[1] == "以下是订单系统返回的数据，不是知识库正文，不能作为引用来源。"


def test_a_query_by_id_is_labelled_by_that_id_not_by_a_month() -> None:
    """按号查没有月份（用户可能查的是历史单），头部不许编一个 `2026-12`。"""
    query = OrderQuery(period=None, order_id="SO-1")

    first = render_model_text(
        query,
        _snapshot(_order(order_id="SO-1")),
        build_facts(query, _snapshot(_order(order_id="SO-1"))),
    ).split("\n")[0]

    assert first == "订单查询 SO-1：1 单，合计 1288.55 元"


# ---------------------------------------------------------------- 工具装配


def test_the_spec_declares_two_optional_targets_and_no_identity_field() -> None:
    """定案 7 的 schema 半边：`required` 恒空，两个参数都是可选的，没有身份类字段。"""
    spec = _tool().spec

    assert spec.name == "order_lookup"
    assert set(spec.parameters) == {"period", "order_id"}
    assert spec.required == ()


def test_the_description_teaches_both_formats_and_the_provenance() -> None:
    """描述是模型选工具的唯一依据：格式写在这里能少烧一次回灌，来源写在这里挡住角标化。"""
    text = _tool().spec.description

    assert "YYYY-MM" in text and "order_id" in text and "不能作为引用来源" in text


def test_the_tool_registers_under_the_expected_name() -> None:
    """正对照：注册期身份闸没把它挡了（否则上面的断言全在测一个进不去注册表的工具）。"""
    registry = ToolRegistry([_tool()])

    assert registry.resolve("order_lookup") is not None
    assert "order_lookup" in str(registry.payloads())


@pytest.mark.parametrize("key", ["actor_user_id", "tenant_id", "user_id"])
def test_an_identity_argument_never_reaches_the_gateway(key: str) -> None:
    """用例 2 在订单侧的副本：身份结构上没有入口。

    注册期闸挡的是 schema 里声明身份字段，这一条挡的是模型**在 args 里塞**——`select` 拒未知键，
    工具因此从没有机会读到它。真网关接上后这条照样成立：`actor` 只从 `ActorContext` 来。
    """
    gateway = _StubGateway(_snapshot(_order()))
    tool = _tool(gateway=gateway)

    with pytest.raises(ToolArgumentError, match="不认识的参数"):
        _invoke(tool, {"period": "2026-12", key: 99})

    assert gateway.seen == []


# ---------------------------------------------------------------- ExpenseTool.run 的口径


def test_a_month_query_passes_the_resolved_period_and_the_actor_to_the_gateway() -> None:
    """网关必须收到 `actor`（否则归属过滤无从谈起）与**已解析**的月份。"""
    gateway = _StubGateway(_snapshot())
    tool = _tool(gateway=gateway, clock=_clock())

    _invoke(tool, {"period": "current"})

    assert gateway.seen == [("by_period:2026-12", 1, 7)]


def test_an_id_query_reaches_the_gateway_as_a_target_id() -> None:
    gateway = _StubGateway(_snapshot())
    tool = _tool(gateway=gateway)

    _invoke(tool, {"order_id": "SO-1"})

    assert gateway.seen == [("by_id", 1, 7)]


def test_the_ledger_records_the_concrete_month_not_the_sentinel() -> None:
    """定案 12 的审计半边：`current` 进轨迹等于没记。

    两个月后没人能从一条写着 `current` 的审计行反推出当时查的是哪个月。而且**只有实际用到的那
    一个键**进轨迹：留下 `period: None` 会让「按月查」与「按号查」两种行在同一列里混形状。
    """
    tool = _tool(_snapshot(_order()), clock=_clock())

    invocation = _invoke(tool, {"period": "current"})

    assert invocation.arguments == {"period": "2026-12"}


def test_the_ledger_records_the_order_id_only_for_an_id_query() -> None:
    tool = _tool(_snapshot(_order()))

    invocation = _invoke(tool, {"order_id": "SO-1"})

    assert invocation.arguments == {"order_id": "SO-1"}


def test_business_facts_never_come_back_as_citations() -> None:
    """定案 9：超标/订单结论**不可角标化**。

    给一段库里不存在的文本一个 `[4]`，引用回查会摘掉它（第三道闸在 MySQL），答案是「引用了
    一条不存在的来源」；把它塞进 `citations` 则是让装配层以为它可以被引用。
    """
    result = _result(_tool(_snapshot(_order())), {"order_id": "SO-1"})

    assert result.citations == ()
    assert result.facts


def test_a_simulated_snapshot_always_carries_the_provenance_code() -> None:
    """用例 4 的订单半边：`simulated=True` ⇒ 码恒在场，那是「生产还在用假数据」的运行时读数。"""
    result = _result(_tool(_snapshot(_order(), simulated=True)), {"order_id": "SO-1"})

    assert "business_data_simulated" in result.codes


def test_a_real_snapshot_carries_no_provenance_code() -> None:
    """反方向成对写：只测「假数据带码」挡不住「无条件带码」——那会让看板永久脏。"""
    result = _result(_tool(_snapshot(_order(), simulated=False)), {"order_id": "SO-1"})

    assert "business_data_simulated" not in result.codes


def test_a_clamped_text_reports_the_truncation_it_applied() -> None:
    """`tool_output_truncated` 说的是「模型没看全」，与 ⑤ 的 `facts_truncated` 是两个码（R15）。"""
    orders = tuple(_order(order_id=f"SO-{index}") for index in range(40))
    result = _result(
        _tool(_snapshot(*orders), max_chars=200),
        {"period": "2026-12"},
    )

    assert "tool_output_truncated" in result.codes
    assert result.model_text.endswith("）")


def test_a_text_that_fits_is_returned_verbatim_and_unmarked() -> None:
    result = _result(_tool(_snapshot(_order()), max_chars=4096), {"order_id": "SO-1"})

    assert "tool_output_truncated" not in result.codes
    assert "订单查询 SO-1" in result.model_text


def test_the_structured_facts_survive_a_clamped_model_text() -> None:
    """两个闸各有各的额度：截 `model_text` 不吃 `facts`。

    否则 ⑤ 的 facts 闸拿到的是一份已经被切过的残缺结论，两个闸各吃掉同一批行的不同半截，
    而 `facts_truncated` 永远发不出来（那条不变式是「结论要么完整在场，要么带着码消失」）。
    """
    orders = tuple(_order(order_id=f"SO-{index}") for index in range(40))
    result = _result(_tool(_snapshot(*orders), max_chars=200), {"period": "2026-12"})

    assert len(result.facts) == 41  # 一行合计 + 四十行明细，一行没少


def test_a_gateway_failure_bubbles_up_as_an_upstream_error() -> None:
    """网关挂了要**冒泡**，不能被折成「没查到」。

    「订单系统没答」与「这个月没有订单」是两个相反的答案：后者让用户以为自己没花钱。
    `ToolExecutionError` 是 `UpstreamError` 子类（502 语义），⑤ 的节点接它并回灌固定话术。
    """
    tool = _tool(gateway=_RaisingGateway())

    with pytest.raises(ToolExecutionError):
        _result(tool, {"order_id": "SO-1"})


def test_a_failure_outside_our_exception_family_still_becomes_an_upstream_error() -> None:
    """真系统抛的是 `RuntimeError`，不在我们的异常族里——`call_upstream` 的第 2 条。

    裸 `RuntimeError` 穿过 ⑤ 的节点后由 `core/errors.py`（只映射 `AppError`）变成 500「未知异常」，
    而正确的读数是「这一问的订单没查到，答案照出并带 `tool_unavailable`」。
    三条断言各挡一种写歪：翻成 502 却把上游原文带进 `message`（那是内部主机名与人名，会进响应体）；
    `cause` 没记（运维只剩一句「查询失败」，分不清是连接、鉴权还是网关自己的 bug）；
    以及「透传那一支也顺手包了一遍」导致异常类型被换掉。
    """
    gateway = _ForeignGateway()
    tool = _tool(gateway=gateway)

    with pytest.raises(ToolExecutionError, match="订单系统查询失败") as caught:
        _result(tool, {"order_id": "SO-1"})

    assert len(gateway.seen) == 1  # 守卫包的正是取数那一跳

    assert "erp-7" not in str(caught.value)
    assert "张三" not in str(caught.value)
    detail = caught.value.detail
    assert detail["cause"] == "RuntimeError"
    assert detail["tool"] == "order_lookup"
    assert set(detail) == {"cause", "tool"}  # 上游原文一个字符都不进（`detail` 只进日志也不能变胖）
    assert isinstance(caught.value.__cause__, RuntimeError)


def test_a_bad_period_is_a_refused_argument_even_when_the_gateway_would_crash() -> None:
    """解析参数住在守卫**之外**（`upstream.py` 第 2 条），且它先跑。

    把 `parse_order_query` 也包进 `call_upstream`，`ToolArgumentError` 就会被第 2 支翻成 502——
    那等于替模型撒了谎：用户读到「内部系统暂时没回」，真相是「参数写错了，改一下就能查」。
    用会崩的网关跑这一条才能看出来：换成正常网关，「没走到 fetch」与「走到了但结果被丢」同形。
    """
    gateway = _ForeignGateway()

    with pytest.raises(ToolArgumentError, match="YYYY-MM"):
        _result(_tool(gateway=gateway), {"period": "2026-1"})

    assert gateway.seen == []


def test_a_budget_too_small_to_hold_the_clamp_note_is_refused_at_construction() -> None:
    with pytest.raises(ValueError, match="agent_tool_result_max_chars"):
        _tool(max_chars=8)


def test_the_clock_is_required_and_has_no_default() -> None:
    """R13 的技术半边：给 `clock=utc_now` 也跑得通，但它兑现的是「忘注入也没人发现」。"""
    with pytest.raises(TypeError):
        OrderTool(gateway=_StubGateway(_snapshot()), max_chars=4096)  # type: ignore[call-arg]
