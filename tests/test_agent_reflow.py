"""一次工具调用的裁决与回灌：四道闸的顺序、id 逐条对应、失败不回灌原文。

这一层是计划点名的两条硬口径的落点，而**两条都只会静默出错**：

- **拒执行也要回灌**（R6）：模型声明几条就交回几条 tool 消息。少一条就是一条孤儿
  `tool_calls`，下一发请求上游 400，被 classify 成 `BAD_REQUEST → FAIL_FAST`，
  看起来像「模型抽风」而不是「我们没回灌」。
- **失败的话术里没有上游原文**（R8 的第二条通道）：工具报错常带连接串、表名、参数回显，
  把它写进 `ToolMessage.content` 就是让提示注入换一个权威角色回来。而
  `ToolMessage(status=...)` 不进 body（② 的实测第 4 节），话术是唯一能传到模型那边的通道。

`CallOutcome.dispatched` 与 `trace.ok` 是两个读数，本文件把四种组合分别钉住
（跑通 / 跑挂 / 被闸拒 / 跑通但没产出）：它们决定额度怎么自增，而「已用 4 / 上限 3」
那种自相矛盾的账正是混用两者换来的。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from kb.llm.toolcall import ToolCall, ToolTurn
from kb.services.agent.context import ActorContext
from kb.services.agent.outcome import ToolTrace
from kb.services.agent.reflow import (
    NO_TOOL_TAIL,
    PHRASE_BAD_ARGUMENTS,
    PHRASE_DUPLICATE,
    PHRASE_FAILED,
    PHRASE_QUOTA,
    PHRASE_UNKNOWN_TOOL,
    UNKNOWN_TOOL_NAME,
    CallOutcome,
    available_names,
    json_shape,
    run_one,
    trace_name,
)
from kb.services.agent.state import call_key
from kb.services.agent.tool import (
    ToolArgumentError,
    ToolExecutionError,
    ToolRegistry,
    ToolResult,
    ToolSpec,
)
from kb.services.generation.outcome import GenerationCode
from kb.services.retrieval.citations import Citation
from kb.services.retrieval.principals import PrincipalView

TOOL_UNAVAILABLE = GenerationCode.TOOL_UNAVAILABLE.value
TOOL_ARGUMENTS_REJECTED = GenerationCode.TOOL_ARGUMENTS_REJECTED.value
TOOL_OUTPUT_TRUNCATED = GenerationCode.TOOL_OUTPUT_TRUNCATED.value
DUPLICATE_TOOL_CALL = GenerationCode.DUPLICATE_TOOL_CALL.value
STEPS_EXHAUSTED = GenerationCode.STEPS_EXHAUSTED.value
BUSINESS_DATA_SIMULATED = GenerationCode.BUSINESS_DATA_SIMULATED.value

_QUERY = {"query": "差旅标准"}


class _Session:
    """只占位：`run_one` 把 `actor` 原样递给工具，自己从不碰它。"""


def _actor() -> ActorContext:
    return ActorContext(
        tenant_id=1,
        actor_user_id=7,
        principal_view=PrincipalView(user_id=7, refs=("user:7",), dept_ids=(), label_ids=()),
        request_id="req-reflow",
        session=_Session(),
    )


class _Clock:
    """按下标发值，读越界就重复末值。

    不用 `time.sleep`：那既慢又 flaky，而这里要断的是「跑挂那次计了时间、被闸拒那次没计」。
    """

    def __init__(self, *values: float) -> None:
        self.values = values or (0.0, 0.25)
        self.reads = 0

    def __call__(self) -> float:
        value = self.values[min(self.reads, len(self.values) - 1)]
        self.reads += 1
        return value


class _Tool:
    """按脚本返回或抛出的工具，并记下每次收到的参数与身份。

    `raises` 收异常**实例**而不是类型：`ToolExecutionError` 得带上游原文，才验得出「原文不回灌」。
    """

    def __init__(
        self,
        name: str = "kb_search",
        *,
        parameters: dict[str, Any] | None = None,
        result: ToolResult | None = None,
        raises: Exception | None = None,
    ) -> None:
        declared = {"query": {"type": "string", "description": "检索用的问题"}}
        if parameters is not None:
            declared = parameters
        self.spec = ToolSpec(
            name=name,
            description="按声明的参数查一次内部系统",
            parameters=declared,
            required=tuple(sorted(declared)),
        )
        self._result = result
        self._raises = raises
        self.calls: list[dict[str, Any]] = []

    def run(self, arguments: dict[str, Any], actor: ActorContext) -> ToolResult:
        self.calls.append({"arguments": dict(arguments), "actor": actor})
        if self._raises is not None:
            raise self._raises
        return self._result or ToolResult(model_text="命中一段", facts=("标准是 500 元",))


def _call(
    name: str = "kb_search",
    arguments: dict[str, Any] | None = None,
    call_id: str = "call-1",
    *,
    rejected: bool = False,
) -> ToolCall:
    """被标成 rejected 的那条恒给空 args：`ToolCall` 构造期就挡「有参数但被拒」（两个真值来源）。"""
    return ToolCall(
        call_id=call_id,
        name=name,
        arguments={} if rejected else (arguments if arguments is not None else dict(_QUERY)),
        rejected=rejected,
    )


def _run(
    call: ToolCall,
    registry: ToolRegistry,
    *,
    step: int = 1,
    used: int = 0,
    max_tool_calls: int = 3,
    seen: frozenset[str] = frozenset(),
    clock: _Clock | None = None,
) -> CallOutcome:
    return run_one(
        call,
        step=step,
        used=used,
        max_tool_calls=max_tool_calls,
        seen=seen,
        registry=registry,
        actor=_actor(),
        clock=clock or _Clock(),
    )


# ---------------------------------------------------------------- 1. 四道闸的顺序


def test_malformed_arguments_are_named_before_the_tool_name() -> None:
    """畸形 args 排第一：那条调用**连要查哪个工具都没法定**，报「名字不认得」会把人指错方向。

    取值刻意是「既被标成 rejected、名字又没注册」的双重坏形状——两种顺序在这**同一个**输入上
    给出不同的码，所以这条既是顺序探针也是取值探针。
    """
    outcome = _run(_call("nope", rejected=True), ToolRegistry([]))

    assert outcome.codes == (TOOL_ARGUMENTS_REJECTED,)
    assert outcome.trace.codes == (TOOL_ARGUMENTS_REJECTED,)


def test_an_unknown_name_is_named_before_the_duplicate_gate() -> None:
    """名字认不得排在去重前：未注册的工具**没有声明可查的参数**，谈不上「这个查询跑过」。

    `seen` 里塞的正是这条调用会算出的键，所以「先查重复」的顺序会给出 `duplicate_tool_call`——
    那个码在账上的意思是「省了一次钱」，而实际是模型编了一个不存在的工具，两种处置完全不同。
    """
    call = _call("nope", {})
    registry = ToolRegistry([_Tool()])

    outcome = _run(call, registry, seen=frozenset({call_key(call.name, call.arguments)}))

    assert outcome.codes == (TOOL_UNAVAILABLE,)


def test_a_repeat_call_is_named_before_the_quota_gate() -> None:
    """重复排在额度前：一条**本来不花钱**的重复调用被报成「额度用尽」是假账。

    后果不止是码不对——运维会去调 `agent_max_tool_calls`，而真正该修的是「模型在原地打转」。
    额度这里刻意给成已经见底，否则两条分支同码，测不出顺序。
    """
    call = _call()
    registry = ToolRegistry([_Tool()])

    outcome = _run(
        call,
        registry,
        used=3,
        max_tool_calls=3,
        seen=frozenset({call_key(call.name, call.arguments)}),
    )

    assert outcome.codes == (DUPLICATE_TOOL_CALL,)
    assert outcome.turn.content == PHRASE_DUPLICATE


def test_the_quota_gate_is_the_last_one() -> None:
    """前三道都放行而额度见底 → `steps_exhausted` + 额度话术；差一条就照常执行。

    两半都要：只有前者时，「把额度闸整个删掉」与「把它挪到第一位」都是绿的。
    """
    registry = ToolRegistry([_Tool()])

    spent = _run(_call(), registry, used=3, max_tool_calls=3)
    one_left = _run(_call(), registry, used=2, max_tool_calls=3)

    assert spent.codes == (STEPS_EXHAUSTED,)
    assert spent.turn.content == PHRASE_QUOTA
    assert one_left.dispatched is True


def test_a_zero_credit_closes_the_feature_rather_than_opening_it() -> None:
    """`agent_max_tool_calls=0` 是「关掉这个功能」，不是「无上限」。

    这条盯的是 `run_one` 第 4 道闸走 `evaluate.quota_exhausted` 而不是就地写 `used + 1 > max`：
    两者今天等价，但 `evaluate.py` 判据 3 要的是「配额满了」在全图**只有一种读法**。
    写成字面比较的话，改比较符的人只会动一处，另一处静默跟着变宽，而没有任何一条用例同时看见两侧。
    """
    registry = ToolRegistry([_Tool()])
    tool = registry.resolve("kb_search")

    assert tool is not None
    assert _run(_call(), registry, used=0, max_tool_calls=0).codes == (STEPS_EXHAUSTED,)


# ---------------------------------------------------------------- 2. 回灌的文本


def test_an_unregistered_name_gets_our_own_tool_list_back() -> None:
    """未知工具的回灌里只有**我们自己注册过的**名字，没有模型写的那串。

    模型给的名字是外部可控字节（知识库正文里的一段引号就够），把它回灌等于再喂一次；
    清单里的名字过了注册期的 `check_identifier`，才可回显。这也是注册表顺序唯一对外可见的地方。
    """
    registry = ToolRegistry([_Tool("kb_search"), _Tool("expense_report")])

    content = _run(_call("nope"), registry).turn.content

    assert content == PHRASE_UNKNOWN_TOOL + "kb_search, expense_report"
    assert "nope" not in content


def test_an_empty_registry_says_so_instead_of_trailing_a_colon() -> None:
    """「可用的工具有：」后面跟空白，模型读起来像我们的渲染坏了。

    这一档在真链路里是**注册点漏传 tools**（装配 bug，今天没有 REST 层能挡），而零工具的问答
    会让每一条调用都走这一支——所以这句话术有真读者，不是防御性装饰。
    """
    content = _run(_call("nope"), ToolRegistry([])).turn.content

    assert content == PHRASE_UNKNOWN_TOOL + NO_TOOL_TAIL


def test_a_broken_gateway_returns_the_phrase_and_not_its_own_text() -> None:
    """网关挂了：回灌只有固定话术加一个码，异常原文一个字都不过去。

    `ToolExecutionError` 的 message 与 detail 里刻意放了连接串、内网地址与表名——那正是上游报错
    的常见形状。改成 `str(exc)` 的下场是它们进模型上下文，而工具消息的角色是 `tool`，
    提示词挡不住它被当事实引用（R8）。
    """
    tool = _Tool(
        raises=ToolExecutionError(
            "报销系统连接失败",
            detail="postgres://kb_rw:pw@10.0.0.4:5432/km table reimbursement_line",
        )
    )
    registry = ToolRegistry([tool])

    outcome = _run(_call(), registry)

    assert outcome.turn.content == PHRASE_FAILED
    assert outcome.codes == (TOOL_UNAVAILABLE,)
    for leak in ("postgres", "10.0.0.4", "reimbursement_line", "连接失败"):
        assert leak not in outcome.turn.content
    assert len(tool.calls) == 1


def test_the_argument_gate_refuses_an_identity_key_the_model_invented() -> None:
    """定案 7 的运行期那一半：注册期挡的是**声明里**的身份字段，这里挡的是**args 里**的。

    漏了这一道，模型写 `{"query": "...", "user_id": 8}` 而工具签名收 dict——越权就成了一次
    完全正常的调用，且零降级码。断的是 `run` **一次都没被调到**：只看「回了话术」证不了
    没执行（工具可能先跑再被别处拦）。轨迹的 arguments 是空映射，所以那个 `user_id`
    也进不了 `audit_log.detail`——「模型说了」与「我们执行了」不能混在同一列里。
    """
    tool = _Tool()
    registry = ToolRegistry([tool])

    outcome = _run(_call(arguments={"query": "差旅标准", "user_id": 8}), registry)

    assert outcome.codes == (TOOL_ARGUMENTS_REJECTED,)
    assert outcome.turn.content == PHRASE_BAD_ARGUMENTS
    assert tool.calls == []
    assert dict(outcome.trace.arguments) == {}


@pytest.mark.parametrize(
    ("call", "used", "duplicate"),
    [
        (_call("nope", rejected=True), 0, False),
        (_call("nope"), 0, False),
        (_call(), 0, True),
        (_call(), 3, False),
        (_call(arguments={"query": "差旅标准", "user_id": 8}), 0, False),
    ],
    ids=["坏参数", "没注册", "跑过", "没额度", "塞身份"],
)
def test_every_refusal_still_answers_under_its_own_call_id(
    call: ToolCall, used: int, duplicate: bool
) -> None:
    """R6 的字面要求：**五种**拒执形状（四道闸 + 参数闸）每条都回灌，且 id 逐条对上。

    断 `turn.call_id` 与 `trace.call_id` 两个读数而不是一个：前者决定上游会不会 400，
    后者决定审计能不能把这次拒执对回模型的那轮声明。少一处对上都是静默的。
    """
    seen = frozenset({call_key(call.name, call.arguments)}) if duplicate else frozenset()

    outcome = _run(call, ToolRegistry([_Tool()]), used=used, seen=seen)

    assert outcome.trace.ok is False
    assert outcome.turn.call_id == call.call_id
    assert outcome.trace.call_id == call.call_id
    assert outcome.turn.content.strip()


def test_a_refused_call_carries_no_elapsed_time() -> None:
    """拒执的 `elapsed_ms` 恒 0：一条都没发出去的调用记上耗时，会把排队算成上游慢。

    `evaluate.tool_seconds` 拿它把生成起点往后推（`latency_ms` 的口径修正），所以这里的 0
    直接决定「模型变慢了」这个结论是真是假。时钟故意走得很慢。
    """
    outcome = _run(_call("nope"), ToolRegistry([_Tool()]), clock=_Clock(0.0, 9.0))

    assert outcome.trace.elapsed_ms == 0


# ---------------------------------------------------------------- 3. 额度只数真发出去的


def test_two_calls_with_one_credit_left_still_produce_two_replies() -> None:
    """计划用例 3：一轮并行返回 2 条而额度只剩 1 → 两条都回灌，只有第一条算 dispatched。

    这是 R6 与「配额按条数计」的交点。`used` 由调用点在 `dispatched` 为真时自增，所以第二条
    看到的是 1——把两条都算进额度会让出口报「已用 2 / 上限 1」，把一条都没发的也算成烧掉了
    则是相反方向的错。步序由调用点给（1、2），所以轨迹仍然稠密，被拒那条也占一号。
    """
    tool = _Tool()
    registry = ToolRegistry([tool])

    first = _run(_call(call_id="call-1"), registry, step=1, used=0, max_tool_calls=1)
    second = _run(_call(call_id="call-2"), registry, step=2, used=1, max_tool_calls=1)

    assert (first.dispatched, second.dispatched) == (True, False)
    assert first.key == call_key("kb_search", _QUERY)
    assert second.key is None
    assert second.codes == (STEPS_EXHAUSTED,)
    assert second.turn.call_id == "call-2"
    assert (first.trace.step, second.trace.step) == (1, 2)
    assert len(tool.calls) == 1


def test_a_failed_rpc_still_costs_a_credit() -> None:
    """跑挂算 dispatched：上游真被捶了一次。

    不算就等于给「反复撞同一个挂掉的网关」开了一个没有上限的循环——模型会一直重试而额度不动。
    与下一条**方向刻意相反**，而两者都是 `trace.ok is False`：只看 ok 分不开它们，
    这正是 `dispatched` 必须独立存在的原因（合并进 ok 的话，两条用例里必有一条是错的）。
    """
    tool = _Tool(raises=ToolExecutionError("挂了"))

    outcome = _run(_call(), ToolRegistry([tool]), clock=_Clock(0.0, 2.0))

    assert outcome.dispatched is True
    assert outcome.trace.ok is False
    assert outcome.trace.elapsed_ms == 2_000
    assert len(tool.calls) == 1


def test_an_argument_error_before_the_rpc_costs_nothing() -> None:
    """工具自己抛的 `ToolArgumentError` 也是「没发出去」：它与参数闸同族，不烧额度不计时。

    这条与上一条只差异常类型，所以它钉的是 `_executed` 那两个**刻意相反**的 except 分支——
    把两支合成一支（`except (ToolArgumentError, ToolExecutionError)`）就会红在这里。
    """
    tool = _Tool(raises=ToolArgumentError("形状不对"))

    outcome = _run(_call(), ToolRegistry([tool]), clock=_Clock(0.0, 2.0))

    assert outcome.dispatched is False
    assert outcome.trace.elapsed_ms == 0
    assert outcome.codes == (TOOL_ARGUMENTS_REJECTED,)
    assert len(tool.calls) == 1


# ---------------------------------------------------------------- 4. 跑通的那一支


def _citation() -> Citation:
    return Citation(
        chunk_id=11,
        document_id=3,
        version_id=5,
        ordinal=0,
        title="差旅报销制度",
        text="市内交通费限额 100000 分",
        kind="text",
        text_sha256="a" * 64,
    )


def test_a_successful_call_hands_over_all_four_reads() -> None:
    """四份产出各有各的读者，少一份就有一层拿不到东西：turn 给模型、trace 给审计与返回值、
    citations / facts 给最终装配、codes 给降级账。

    `codes` 要**透传**工具自己发的码（这里是一条截断加一条假数据标记）——它们在 `ToolResult`
    上产生，若在回灌层丢掉，`degraded_codes` 就永远看不到截断，而用户拿到的是基于半截正文的答案。
    """
    citation = _citation()
    tool = _Tool(
        result=ToolResult(
            model_text="命中一段",
            facts=("市内交通费限额 1000.00 元",),
            citations=(citation,),
            codes=(TOOL_OUTPUT_TRUNCATED, BUSINESS_DATA_SIMULATED),
        )
    )

    outcome = _run(_call(), ToolRegistry([tool]), clock=_Clock(0.0, 0.5))

    assert (outcome.trace.ok, outcome.dispatched) == (True, True)
    assert outcome.citations == (citation,)
    assert outcome.facts == ("市内交通费限额 1000.00 元",)
    assert outcome.codes == (TOOL_OUTPUT_TRUNCATED, BUSINESS_DATA_SIMULATED)
    assert outcome.trace.codes == outcome.codes
    assert outcome.key == call_key("kb_search", _QUERY)
    assert outcome.trace.elapsed_ms == 500
    assert outcome.turn.content == "命中一段"
    assert outcome.turn.name == "kb_search"


def test_the_trace_records_the_translated_period_not_the_sentinel() -> None:
    """轨迹收的是 `invocation.arguments`——select 筛过、且被工具**翻译过**的那份（定案 12）。

    两侧都断：工具确实收到哨件 `current`（否则翻译发生在别处，审计与执行不同源），
    而轨迹里只有 `2026-12`。哨件进审计等于没记——两个月后没人能从那条行反推查的是哪个月。
    """
    period = {"period": {"type": "string", "description": "查询哪个月，形如 2026-12"}}
    tool = _Tool(
        "expense_report",
        parameters=period,
        result=ToolResult(
            model_text="本月台账已取回",
            facts=("已用 128855 分",),
            resolved_arguments={"period": "2026-12"},
        ),
    )
    registry = ToolRegistry([tool])

    outcome = _run(_call("expense_report", {"period": "current"}), registry)

    assert tool.calls[0]["arguments"] == {"period": "current"}
    assert dict(outcome.trace.arguments) == {"period": "2026-12"}


def test_a_question_in_the_arguments_never_survives_into_the_trace() -> None:
    """`kb_search` 的 `query` 是用户问题的变体，轨迹里只剩被遮掉的长度记号。

    这是 `ledger.py`「detail 不放用户问题正文」的**上游**保证：漏了它，审计行就带着一句原文，
    而 `audit_log` 的读取面比答案的读取面宽得多。
    """
    outcome = _run(_call(), ToolRegistry([_Tool()]))

    assert dict(outcome.trace.arguments) == {"query": "<masked:4 chars>"}
    assert "差旅标准" not in str(dict(outcome.trace.arguments))


def test_a_run_that_returned_nothing_is_not_marked_seen() -> None:
    """`result.ok is False` 时不带去重键：失败重试是正当行为，去重闸省的是**重复的成功查询**。

    把失败也记进 `seen` 的形状是「网关抖了一下，之后整轮都查不到这个工具」——而模型收到的
    是一条它从没拿到过结果的「刚才已经执行过」，那是比漏判更坏的误导。
    这**不是**「跑通了但 key 为 None」：那一种在构造期就拒，见第 6 节。
    """
    tool = _Tool(
        result=ToolResult(
            model_text="这一时段的台账没能取回",
            ok=False,
            codes=(TOOL_UNAVAILABLE,),
        )
    )

    outcome = _run(_call(), ToolRegistry([tool]))

    assert outcome.key is None
    assert outcome.trace.ok is False
    assert outcome.dispatched is True
    assert outcome.codes == (TOOL_UNAVAILABLE,)
    assert outcome.turn.content == "这一时段的台账没能取回"


def test_the_actor_hands_straight_through_to_the_tool() -> None:
    """身份只有一个入口，且它**原样**送到：同一个对象，不是副本也不是重拼。

    这是 ⑤ 侧的那一半（`test_agent_tool.py` 在 `ResolvedTool.call` 那层断过）：`run_one` 收的
    actor 就是工具收到的 actor。若节点在中间重造一个 ActorContext，`request_id` 就会与审计行
    脱钩，而 `ledger.py` 正靠它把一次问答的若干工具行串起来。
    """
    tool = _Tool()
    actor = _actor()

    run_one(
        _call(),
        step=1,
        used=0,
        max_tool_calls=3,
        seen=frozenset(),
        registry=ToolRegistry([tool]),
        actor=actor,
        clock=_Clock(),
    )

    assert tool.calls[0]["actor"] is actor


# ---------------------------------------------------------------- 5. 名字与清单


@pytest.mark.parametrize(
    "name",
    ["a" * 65, "KB_Search", "no\npe", "", "1leading", "报销系统"],
)
def test_an_ill_formed_name_never_reaches_the_audit_row(name: str) -> None:
    """`audit_log.target_id` 是 `String(64)`，而模型写的「工具名」可以是任意长度任意字节。

    六个取值各挡一种放宽：超宽、大写、带换行（会改审计行的形状）、空、不以字母起、非 ASCII。
    复用的是**注册期那一个正则**（`gate.NAME_PATTERN`）——两处各写一份迟早漂移，
    而漂移的方向永远是更宽的那一侧。
    """
    assert trace_name(name) == UNKNOWN_TOOL_NAME


@pytest.mark.parametrize("name", ["nope", "kb_search", "a" * 64])
def test_a_well_formed_name_survives_even_when_it_is_unregistered(name: str) -> None:
    """正对照：形状过关的名字**原样进轨迹**，替身只挡形状不过的。

    与上一条成对——只测拒会放过「判据恒返回替身」那种实现。而未注册但形状合法的名字照样进审计，
    是因为「模型点了 kb_searck 这个拼错的名字」是一条**要查得出来**的事实；统一压成 `<unknown>`
    等于把注入尝试与拼写错误合并成同一行。64 是上边界，少一个字符就多一条被误遮的合法名字。
    """
    assert trace_name(name) == name


def test_the_tool_list_is_rendered_in_declaration_order() -> None:
    """回灌里的清单与发给模型的 `tools` 数组同序（注册表 `names` 是声明序，不是字典序）。

    两处不同序的话，模型看到的清单与它自己刚点名的工具对不上，会重挑一个排在前面却**不是**
    它想要的那个——那是一次静默的选择偏好改变，而不是一次报错。
    """
    registry = ToolRegistry([_Tool("expense_report"), _Tool("kb_search")])

    assert available_names(registry) == "expense_report, kb_search"
    assert [payload["function"]["name"] for payload in registry.payloads()] == [
        "expense_report",
        "kb_search",
    ]


def test_the_shape_text_is_key_order_stable_and_keeps_the_chinese() -> None:
    """预算估算吃的是这个串，两条性质都会让预检判错方向。

    键序不稳 ⇒ 同一份参数两次问答估出不同长度，摘不摘历史就成了随机；中文被转义 ⇒ 一句中文问题
    被估成六倍长，于是摘历史发生在**该摘之前**，白丢可用的上下文。与 `state.call_key` 同一口径：
    两个串都要稳，只是一个进去重键、一个进 token 估算。
    """
    first = json_shape({"query": "差旅报销标准", "top_n": 5})
    second = json_shape({"top_n": 5, "query": "差旅报销标准"})

    assert first == second
    assert "差旅报销标准" in first
    assert "\\u" not in first


# ---------------------------------------------------------------- 6. CallOutcome 的构造期闸门


def _trace(**overrides: Any) -> ToolTrace:
    values: dict[str, Any] = {
        "step": 1,
        "call_id": "call-1",
        "tool": "kb_search",
        "ok": False,
        "codes": (STEPS_EXHAUSTED,),
    }
    values.update(overrides)
    return ToolTrace(**values)


def _turn(content: str = PHRASE_QUOTA) -> ToolTurn:
    return ToolTurn(call_id="call-1", name="kb_search", content=content)


def _outcome(**overrides: Any) -> CallOutcome:
    values: dict[str, Any] = {
        "turn": _turn(),
        "trace": _trace(),
        "codes": (STEPS_EXHAUSTED,),
        "key": None,
        "dispatched": False,
    }
    values.update(overrides)
    return CallOutcome(**values)


def test_a_successful_trace_without_a_dedupe_key_is_refused() -> None:
    """「跑通了但没有去重键」= 宣布这一条永远不可能被判成重复，而成功调用最需要它。

    这一支挡的是**新加产出分支**的人：加一条「成功但不进 seen」的路径在节点侧写得出也跑得通，
    只有构造期看得见。正对照是同一次成功带上键。
    """
    with pytest.raises(ValueError, match="去重键"):
        _outcome(trace=_trace(ok=True), key=None, dispatched=True)

    assert _outcome(trace=_trace(ok=True), key="kb_search\n{}", dispatched=True).key == (
        "kb_search\n{}"
    )


@dataclass(frozen=True, slots=True)
class _BlankTurn:
    """只带 `content` 的鸭子替身：`ToolTurn` 自己就挡空串，构造不出「空内容的真 turn」。

    所以这一支在 `run_one` 的五个产出点上都不可达（五句话术都非空），它挡的是**别处攒产出**的
    形状——`CallOutcome` 是这一层的出口契约，读者不止 `tools` 节点一个。
    """

    content: str


@pytest.mark.parametrize("blank", ["", "   ", "\n\t"])
def test_a_refusal_with_blank_content_is_refused(blank: str) -> None:
    """空内容让模型白烧一次配额：它看到一条没有信息的工具消息，只能原样重发同一条调用。

    三个取值钉的是 `strip()` 而不是 `if not content`——只判真假的话换行与空白照样过关。
    """
    with pytest.raises(ValueError, match="非空话术"):
        _outcome(turn=_BlankTurn(content=blank))


def test_dispatched_must_be_a_bool() -> None:
    """它是配额的计量口径，`1` 与 `None` 都会被 `if outcome.dispatched:` 读成「没发出去」。

    一个假读数意味着「真发了一次 RPC」不计额度，正是上面那条「反复撞挂掉的网关」的循环。
    """
    with pytest.raises(ValueError, match="dispatched 须是 bool"):
        _outcome(dispatched=1)


def test_the_three_sequences_fold_into_tuples() -> None:
    """传 list 也存成 tuple：frozen dataclass 挡不住「列表字段被外面改」。

    `tools` 节点在同一轮里把同一个 `codes` 既并进状态又交给审计，可变副本会让两处读到不同长度。
    """
    given = [STEPS_EXHAUSTED]
    outcome = _outcome(codes=given, facts=["x"])
    given.append(DUPLICATE_TOOL_CALL)

    assert outcome.codes == (STEPS_EXHAUSTED,)
    assert outcome.facts == ("x",)
