"""带凭据手工跑的 compatible-mode **工具调用**探针。

计划里 R2 那一格至今空着：外部文档称「思考模式要求增量流式」「部分模型不能关
`enable_thinking`」「思考模式下把 `tool_choice` 取 `required` 直接 400」。这三条若同时成立，
② 交付的非流式决策步（`llm/toolcall.py:decide_turn`）就要改判成「流式攒完」——而那个改法
会连带丢掉一条已实测的性质：流式下非法 `arguments` **不产生** `invalid_tool_calls`
（`toolcall.py` 口径 2），`tool_arguments_rejected` 这个码就失去依据。本机
`DASHSCOPE_API_KEY` 为空，任何写在测试或文档里的结论都是从外部印象抄的，所以这个脚本不进
`make test`（无网络、无凭据），要人带真 key 跑一次，再把 `VERDICT` 抄回计划。

它探的是**生产通路的行为**，不是 OpenAI SDK 的行为：`decide_turn` → `run_call` →
`BailianChatClient.invoke` → 真 `ChatOpenAI`（含 `bind_tools` 与 `max_retries=0`），与 ⑤ 的
`decide` 节点一模一样。裸 HTTP 量出来的结论回到我们自己的消息装配与链路口径下可能不成立
——`probe_embeddings.py` 的同一句理由。

**`tool_choice` 刻意不探**（计划「仍待凭据」第 4 条因此被有意缩窄，不是漏掉）：生产
`BailianChatClient.invoke` 从不发这个键，要探它就得先给 `invoke` 加一个没人用的参数，
那正违反「探针打的是生产那条链」。真需要它时先改设计再改探针。

四条会写错的口径：

1. **凭据只从进程环境读，且不读 `.env`**（`Settings(_env_file=None)`）。混用的坏形状是安静的：
   文件里躺着一把旧 key，环境变量里是新 key，探测结论看起来完全正常。
2. **「跑通了」不等于「tools 被认」**。这一层最坏的失效是 `200 + 零调用`：每一环都成功、
   没有任何报错，而模型永远不调工具，表现为「问什么都直接编」。所以判据不是 HTTP 状态码，
   是**有没有产出一条名字在我们声明集内的调用**。`finish_reason=tool_calls` 而零调用
   （`AssistantTurn.tools_promised`）是它最可能的现形形状，单独占一档，不与「模型选择直接
   作答」混成一档——前者要改设计，后者只要换问法重跑。
3. **「第一次失败」不等于「这一发请求形状不行」**。401 / 429 / 连接错误 / 5xx 说的是凭据或
   上游坏了。因此每个失败点后面**立刻补一发对照**：同一问题、同一思考模式、**去掉 tools**。
   对照活着 → 本发的读数可归因给 tools 段；对照也失败 → 要重读，不能写成 tools 的证据。
   对照的 `SILENT` 算活着（没声明 tools 就不该有调用）。
4. **只打类型、`FailureKind`、状态码与计数，不打上游原文与工具返回**。上游 4xx 的 body 可能
   回显请求内容，而 `ChatOpenAI` 的 repr 带 key。与 `llm/embeddings.py`「错误文本不回显凭据」
   同一口径。

`print` 在这里是允许的：这是 CLI 脚本，不是可测内核（`workers/loop.py` 那条限制不适用于
`tools/`）。但脚本**不写文件、不改配置**——回填文档是人的决定，不是探针的输出副作用。
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any

import httpx
import openai
from langchain_core.messages import HumanMessage

from ..core.config import Settings
from ..llm.call import CallChain, ModelCallError
from ..llm.chat import BailianChatClient
from ..llm.classify import MAX_CAUSE_DEPTH
from ..llm.policy import FailureKind, RetryPolicy
from ..llm.toolcall import AssistantTurn, ToolResponseError, decide_turn
from ..llm.wiring import (
    chat_spec_from_profile,
    default_profile_from_settings,
    timeout_policy_from_settings,
)
from ..services.agent.tool import ToolSpec

#: 探针不带重试预算：一次失败就是「一次失败」，不掺退避的时间噪声。也**不给降级链**
#: （单模型 `CallChain`）——降级会把「A 不行」量成「上游行」，`probe_embeddings` 第 2 条同陷阱。
_NO_RETRY = RetryPolicy(max_attempts=1, backoff_base_ms=1, backoff_cap_ms=1)

#: 只有这一类失败说明「上游对这个请求形状说了不行」。其余一律让结论作废。
#: 刻意**不含** `CONTEXT_TOO_LONG`：探针的提示只有两行，把它算成拒绝会让一次真的
#: 上下文问题被写成「tools 被拒」，而 `classify.py` 本就写明推不出这一类。
_REJECTING_KINDS: frozenset[FailureKind] = frozenset({FailureKind.BAD_REQUEST})

#: 点名工具且信息不全的问法。不点名模型就直接作答，那一发什么也证明不了（第 2 条）。
_SINGLE_QUESTION = "请用 probe_kb_query 查一下公司差旅住宿标准的原文数字。"
_BOTH_QUESTION = "请同时调用 probe_kb_query 与 probe_expense，分别查住宿标准与本月报销台账。"

#: 三个问题。措辞就是报告里 `VERDICT` 的行首，与计划「仍待凭据」的编号逐条对得上。
_ACCEPTANCE_QUESTION = "tools 是否被 compatible-mode 接受"
_THINKING_QUESTION = "思考模式与非流式工具调用的关系（R2）"
_MULTIPLICITY_QUESTION = "parallel_tool_calls 是否真串行，以及一次响应的调用条数与次序"

_KB_TOOL = ToolSpec(
    name="probe_kb_query",
    description="按检索词查知识库里的政策原文。查标准与制度时必须用它，不要凭记忆回答。",
    parameters={"query": {"type": "string", "description": "检索词"}},
    required=("query",),
)
_EXPENSE_TOOL = ToolSpec(
    name="probe_expense",
    description="按年月查本人报销台账与限额。查花了多少钱时必须用它，不要凭记忆回答。",
    parameters={"period": {"type": "string", "description": "形如 2026-11 的年月"}},
    required=("period",),
)


class Outcome(StrEnum):
    """一个探测点的结果。**四态是必须的**——「被拒」「静默」「没跑成」是三件事。

    只记成功/失败的话，一次 401 会被读成「tools 不被接受」，而 `200 + 零调用` 会被读成
    「跑通了」——两个假结论都会进文档，且第二个正是这一层最难发现的失效形状。
    """

    OK = "ok"
    """跑通，且至少产出一条**名字在声明集内**的调用（可回灌、可执行）。"""

    REJECTED = "rejected"
    """上游拒了这个请求形状，或跑通了但产出的调用我们消费不了（回灌不了 / 名字是凭空的）。"""

    SILENT = "silent"
    """跑通了，一条调用都没给。`note` 里分开写「自称 tool_calls 却没给」与「直接作答」。"""

    INCONCLUSIVE = "inconclusive"
    """这一发压根没跑成（凭据 / 限流 / 连接 / 5xx / 未分类），它对接口形状零信息量。"""


@dataclass(frozen=True, slots=True)
class ProbeCase:
    """一发请求的完整形状。两件事一起变就分不清是谁的功劳（第 2 条同款陷阱），逐轴单列。"""

    label: str
    question: str
    tools: tuple[dict[str, Any], ...]
    parallel_tool_calls: bool
    enable_thinking: bool

    @property
    def declared(self) -> tuple[str, ...]:
        """声明序。次序那一问判的就是它（键名来自 `ToolSpec.payload()`）。"""
        return tuple(str(item["function"]["name"]) for item in self.tools)

    def without_tools(self) -> ProbeCase:
        """对照那一发：只摘 tools，其余形状逐字照抄（第 3 条）。"""
        return replace(self, label=f"{self.label}（对照：无 tools）", tools=())


@dataclass(frozen=True, slots=True)
class ProbePoint:
    """一次探测的账目。`note` 里只有计数、类型与状态码（第 4 条），没有正文。"""

    label: str
    outcome: Outcome
    note: str

    @property
    def alive(self) -> bool:
        """上游对这一发**说了话**（无论说什么）。对照点用它判「凭据还活着」。"""
        return self.outcome in (Outcome.OK, Outcome.SILENT)


@dataclass(frozen=True, slots=True)
class Verdict:
    """一个问题的结论。`conclusive is False` 时 `statement` 必以「**未实测**」开头。"""

    question: str
    points: tuple[ProbePoint, ...]
    conclusive: bool
    statement: str

    def __post_init__(self) -> None:
        if not self.points:
            raise ValueError("结论必须带着它依据的探测点，空账不能叫结论")
        if not self.conclusive and not self.statement.startswith("**未实测**"):
            raise ValueError("没测出来的结论要按『未实测』的口径写，否则会被当成实测过")


Prober = Callable[[ProbeCase], ProbePoint]
"""网络只发生在这里，于是上面那套判定可以离线跑、可有测试（`make_prober` 是唯一触网点）。"""


#: 四个探测点，逐轴只动一个变量：tools 有无 / 思考开关 / parallel 开关。
ACCEPTANCE_CASE = ProbeCase(
    "tools 是否被接受（关思考、非流式）",
    _SINGLE_QUESTION,
    (_KB_TOOL.payload(),),
    False,
    False,
)
THINKING_CASE = ProbeCase(
    "同一发但开思考模式",
    _SINGLE_QUESTION,
    (_KB_TOOL.payload(),),
    False,
    True,
)
_PARALLEL_TOOLS = (_KB_TOOL.payload(), _EXPENSE_TOOL.payload())
PARALLEL_OFF_CASE = ProbeCase(
    "两份声明 + parallel=False", _BOTH_QUESTION, _PARALLEL_TOOLS, False, False
)
PARALLEL_ON_CASE = ProbeCase(
    "两份声明 + parallel=True", _BOTH_QUESTION, _PARALLEL_TOOLS, True, False
)


def build_context(**overrides: object) -> Settings:
    """探针的配置口径：进程环境变量优先，且**不读 `.env`**（第 1 条）。

    `_env_file=None` 是这条边界的唯一落点：pydantic-settings 里它只压掉 env 文件那一个源，
    进程环境变量照旧生效（与 `tools/probe_embeddings.py:build_context` 同一个口径）。
    """
    values: dict[str, Any] = {"_env_file": None, **overrides}
    return Settings(**values)


def make_prober(settings: Settings, *, client: Any | None = None) -> Prober:
    """造真触网的探测函数。每个点重建客户端：`enable_thinking` 是 `ChatSpec` 级字段。

    只认两类失败：`ModelCallError`（没跑成，由 `kind` 决定算不算 tools 证据）与
    `ToolResponseError`（跑成了但回灌不了，这本身就是关于接口的事实）。其余异常**照抛**：
    那是探针自己的形状 bug，把它记成一个数据点等于用一次假测量污染结论
    （`decide_turn` 触网前的 `TypeError` / `ValueError` 全在这一类里）。

    `client=` 是测试接缝：注入后 `BailianChatClient` 与 `decide_turn` 全在真跑，只有最后一跳
    HTTP 是假的。没有这个口子，「真异常 → kind → 算不算 tools 证据」这条链只能靠手造的
    `ModelCallError` 测，而那正是它的全部风险所在。
    """
    key = settings.require_dashscope_key()

    def probe(case: ProbeCase) -> ProbePoint:
        spec = replace(
            chat_spec_from_profile(default_profile_from_settings(settings)),
            enable_thinking=case.enable_thinking,
        )
        chat_client = BailianChatClient(
            api_key=key,
            base_url=settings.dashscope_base_url,
            spec=spec,
            policy=timeout_policy_from_settings(settings),
            client=client,
        )
        try:
            turn = decide_turn(
                # 历史只有两行：探针不问业务，只要上游对 tools 段的反应
                (HumanMessage(content=case.question),),
                client=chat_client,
                chain=CallChain(models=(settings.llm_model,)),
                retry=_NO_RETRY,
                tools=case.tools,
                parallel_tool_calls=case.parallel_tool_calls,
            )
        except ModelCallError as exc:
            return _failure(case, exc)
        except ToolResponseError as exc:
            return ProbePoint(case.label, Outcome.REJECTED, f"跑通但回灌不了：{exc}")
        return _reading(case, turn)

    return probe


def _reading(case: ProbeCase, turn: AssistantTurn) -> ProbePoint:
    names = tuple(item.name for item in turn.calls)
    detail = (
        f"调用 {len(names)} 条（可执行 {len(turn.executable)}，被拒 {len(turn.rejected)}）"
        f" finish={turn.finish_reason} 正文 {len(turn.text)} 字"
    )
    if not names:
        # 第 2 条点名的那一档：两种「零调用」必须在文案里就分开，否则报告读起来是同一件事
        promised = "自称 tool_calls 却零调用" if turn.tools_promised else "直接作答未调用"
        return ProbePoint(case.label, Outcome.SILENT, f"{detail}——{promised}")
    ghostly = [name for name in names if name not in case.declared]
    if ghostly:
        # 名字不在声明集：要么上游没把我们给的 tools 当声明，要么模型凭空编。两种都否掉
        # 「tools 段生效」这句话，所以算拒绝而不是算成功。
        return ProbePoint(case.label, Outcome.REJECTED, f"{detail} 调了未声明的 {ghostly}")
    return ProbePoint(case.label, Outcome.OK, f"{detail} 命中声明 {'/'.join(names)}")


def _failure(case: ProbeCase, exc: BaseException) -> ProbePoint:
    kind = getattr(exc, "kind", None)
    outcome = Outcome.REJECTED if kind in _REJECTING_KINDS else Outcome.INCONCLUSIVE
    status = _status_of(exc)
    note = f"{type(exc).__name__} kind={kind}"
    return ProbePoint(case.label, outcome, note if status is None else f"{note} status={status}")


def _status_of(exc: BaseException) -> int | None:
    """沿 `__cause__` 找状态码。层数复用 `classify.MAX_CAUSE_DEPTH`，不另起一个数。

    为什么自己走而不 import `classify._cause_chain`：本仓 src 内没有跨模块取私有名的先例
    （实测零命中），为省一个循环开这条边，等于让 classify 的内部形状变成探针的依赖。
    两侧真分叉时的守卫是 `test_a_cause_chain_deeper_than_the_limit_yields_no_status`——
    层数一改，那条用例就红，而不是让探针静默少认一层。

    走到最后一层仍没命中回 `None`——**不是** 0，也不是「没有状态码所以不算被拒」。
    `classify` 追因果是因为 openai 的包装把真失败藏在 `__cause__` 里（`httpx2` 的
    `HTTPError` 与 `httpx` 的同名类没有继承关系），层数上限是防一条自引用的因果链把探针挂死。
    """
    current: BaseException | None = exc
    for _ in range(MAX_CAUSE_DEPTH):
        if current is None:
            return None
        if isinstance(current, openai.APIStatusError):
            return current.status_code
        if isinstance(current, httpx.HTTPStatusError):
            return current.response.status_code
        current = current.__cause__
    return None


def run_case(prober: Prober, case: ProbeCase) -> tuple[ProbePoint, ...]:
    """一发 + 必要时一发对照。对照只在**被拒或没跑成**后追加（第 3 条）。

    `OK` 与 `SILENT` 不发对照：后者的 HTTP 本身是成功的，对照能不能产出调用都不改变
    「上游给了 200 却没有调用」这条观测。
    """
    point = prober(case)
    if point.outcome in (Outcome.OK, Outcome.SILENT):
        return (point,)
    return (point, prober(case.without_tools()))


def settle_acceptance(prober: Prober, case: ProbeCase = ACCEPTANCE_CASE) -> Verdict:
    """问题一：`tools` 是被接受、被忽略，还是被拒。"""
    points = run_case(prober, case)
    head = points[0]
    if head.outcome is Outcome.INCONCLUSIVE:
        return _void(
            _ACCEPTANCE_QUESTION, points, f"这一发没跑成（{head.note}），它说的不是 tools 段"
        )
    if head.outcome is Outcome.REJECTED:
        control = points[1]
        if not control.alive:
            return _void(
                _ACCEPTANCE_QUESTION,
                points,
                f"本发被拒（{head.note}），去掉 tools 的对照同样失败（{control.note}）"
                "——凭据或上游在探测期间坏了，不能归因给 tools 段",
            )
        return Verdict(
            _ACCEPTANCE_QUESTION,
            points,
            True,
            f"本机带凭据实测：**不接受或不可用**——{head.note}（去掉 tools 的对照正常，"
            "所以是 tools 段本身的问题）",
        )
    if head.outcome is Outcome.SILENT:
        if "自称 tool_calls" in head.note:
            return Verdict(
                _ACCEPTANCE_QUESTION,
                points,
                True,
                f"本机带凭据实测：**接受但不遵守**——{head.note}。表现为『问什么都直接编』"
                "且不报错，决策步不能只靠 HTTP 成功判定通路可用",
            )
        return _void(
            _ACCEPTANCE_QUESTION,
            points,
            f"上游 200 但直接作答未调用（{head.note}）——分不清『tools 被忽略』与"
            "『模型选择不调用』，换更点名工具的问法重跑",
        )
    return Verdict(
        _ACCEPTANCE_QUESTION,
        points,
        True,
        f"本机带凭据实测：**接受且生效**——非流式一次决策拿回 {head.note}",
    )


def settle_thinking(
    prober: Prober, acceptance: Verdict, case: ProbeCase = THINKING_CASE
) -> Verdict:
    """问题二（R2）：思考模式下非流式 + tools 还行不行。

    判据必须**成对读**：只看开思考那一发失败，可能是上游坏了；只看它成功，也证明不了
    「必须关掉」。关思考那一路的读数由 `settle_acceptance` 提供，这里不重复敲网络。
    """
    points = run_case(prober, case)
    head = points[0]
    control = points[1] if len(points) > 1 else None
    baseline = acceptance.points[0]
    if head.outcome is Outcome.OK:
        return Verdict(
            _THINKING_QUESTION,
            points,
            True,
            f"本机带凭据实测：开思考仍拿得到调用（{head.note}）——外部文档那条"
            "「思考模式要求增量流式」在默认模型上**不成立**，决策步不必改成流式攒完",
        )
    if baseline.outcome is not Outcome.OK:
        return _void(
            _THINKING_QUESTION,
            points,
            f"关思考那一路本身没有可用读数（{baseline.outcome}），两档差异无法归因给思考模式",
        )
    if head.outcome is Outcome.INCONCLUSIVE:
        return _void(_THINKING_QUESTION, points, f"开思考这一发没跑成（{head.note}）")
    if head.outcome is Outcome.REJECTED and control is not None and not control.alive:
        # 这一档不是「量不出」：连去掉 tools 都跑不成，断的是思考模式本身，不是 tools 段
        return Verdict(
            _THINKING_QUESTION,
            points,
            True,
            f"本机带凭据实测：开思考连**不带 tools** 的最小请求都失败（对照 {control.note}），"
            f"而关思考可跑——非流式决策步必须 `enable_thinking=False`（{head.note}）",
        )
    if head.outcome is Outcome.REJECTED:
        return Verdict(
            _THINKING_QUESTION,
            points,
            True,
            f"本机带凭据实测：开思考 + tools 就被拒（{head.note}），去掉 tools 的对照活着而"
            "关思考可跑——决策步必须关思考；`wiring` 恒关它不是保守，是必需",
        )
    return Verdict(
        _THINKING_QUESTION,
        points,
        True,
        f"本机带凭据实测：开思考拿不到调用而关思考可以（{head.note}）——思考模式下的 tools 段"
        "不产出调用，决策步必须关思考",
    )


def settle_multiplicity(
    prober: Prober,
    off_case: ProbeCase = PARALLEL_OFF_CASE,
    on_case: ProbeCase = PARALLEL_ON_CASE,
) -> Verdict:
    """问题三 + 四：`parallel_tool_calls` 是否真串行，一次响应可否带多条及其次序。

    两档只差那一个布尔，其余形状逐字相同——否则「一次只回一条」到底是参数生效还是模型自己的
    选择就分不开。判据是**条数**，不是「有没有报错」：上游认不认这个参数，我们的配额闸都得
    自己数（`agent_max_tool_calls` 按调用条数计，不是按轮数）。
    """
    off_points = run_case(prober, off_case)
    on_points = run_case(prober, on_case)
    points = off_points + on_points
    off, on = off_points[0], on_points[0]
    for label, group in ((off_case.label, off_points), (on_case.label, on_points)):
        if len(group) > 1 and not group[1].alive:
            return _void(
                _MULTIPLICITY_QUESTION,
                points,
                f"{label} 失败（{group[0].note}）而对照也失败（{group[1].note}）"
                "——凭据或上游在探测期间坏了，量不出参数差异",
            )
    if not off.alive or not on.alive:
        return _void(
            _MULTIPLICITY_QUESTION,
            points,
            f"两档里至少有一发没有可用读数（{off.outcome} / {on.outcome}）",
        )

    off_count, on_count = _call_count(off), _call_count(on)
    if off_count >= 2:
        return Verdict(
            _MULTIPLICITY_QUESTION,
            points,
            True,
            f"本机带凭据实测：**参数不遵守**——`parallel_tool_calls=False` 仍回 {off_count} 条"
            f"（{off.note}）。配额闸必须由我们按条数计，不能指望上游替我们串行",
        )
    if on_count >= 2:
        return Verdict(
            _MULTIPLICITY_QUESTION,
            points,
            True,
            f"本机带凭据实测：**参数生效**——`parallel=False` 回 {off_count} 条，"
            f"`parallel=True` 回 {on_count} 条；{_order_note(on, on_case)}",
        )
    return _void(
        _MULTIPLICITY_QUESTION,
        points,
        f"两档都只回 {off_count} / {on_count} 条，差异量不出来（{off.note} / {on.note}）"
        "——换一个明确要求两件事都查的问法重跑",
    )


def _call_count(point: ProbePoint) -> int:
    """从 `note` 里取条数。

    为什么不开新字段：条数已经逐字写在 `_reading` 拼的文案里，而那串文案就是人要抄进文档的
    东西；再开一列就多出「计数与文案不一致」这个新的可错点。这里只认我们自己写出的形状
    （`调用 N 条`），认不出来就报错，**不兜成 0**——兜 0 会把一次文案改动变成「上游一条都没给」
    这个正好相反的结论。
    """
    marker = "调用 "
    head = point.note.split("（", 1)[0]
    if marker not in head:
        raise ValueError(f"探测点的文案不是本模块拼出的形状：{point.note!r}")
    digits = head.split(marker, 1)[1].split(" ", 1)[0]
    if not digits.isdigit():
        raise ValueError(f"探测点里的条数不是整数：{point.note!r}")
    return int(digits)


def _order_note(point: ProbePoint, case: ProbeCase) -> str:
    """`parallel=True` 那一发的调用次序 vs 我们的声明序。"""
    if "命中声明 " not in point.note:
        return "次序无从判定（这一发没有命中声明的调用）"
    got = [name.strip() for name in point.note.split("命中声明 ", 1)[1].split("/")]
    declared = list(case.declared)
    if len(got) < 2:
        return f"条数不足，次序无从判定（{'/'.join(got)}）"
    if got == declared[: len(got)]:
        return f"次序与 `tools` 数组的声明序一致（{' → '.join(got)}）"
    return f"次序**不**按声明序（{' → '.join(got)}，声明是 {' → '.join(declared)}）"


def _void(question: str, points: Sequence[ProbePoint], why: str) -> Verdict:
    return Verdict(question, tuple(points), False, f"**未实测**——{why}")


def render_report(verdicts: Sequence[Verdict], settings: Settings) -> str:
    """人读的报告 + `VERDICT` 小节。「实测」的措辞只留给真跑出来的结论。"""
    lines = [
        "# compatible-mode 工具调用探针",
        f"模型 {settings.llm_model}，base_url {settings.dashscope_base_url}，"
        "非流式单次决策，不带重试也不带降级链",
        "",
        "## 明细",
        *(
            f"- [{point.outcome}] {point.label} :: {point.note}"
            for verdict in verdicts
            for point in verdict.points
        ),
        "",
        "## VERDICT",
        *(f"- {verdict.question}：{verdict.statement}" for verdict in verdicts),
        "- 这几条只覆盖本机这一次观测：不是容量结论，也不替代生产凭据与服务端变更后的复验。",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """退出码：**0** 三个问题都有结论；**1** 至少一个未测出；**2** 没凭据或旗标敲错。"""
    parser = argparse.ArgumentParser(
        description="量 compatible-mode 的 tools / 思考模式 / 并行行为"
    )
    parser.add_argument("--model", default=None, help="覆盖 LLM_MODEL（探针只用它，不走降级链）")
    parser.add_argument("--question", default=None, help="覆盖单工具探测的问题文案")
    args = parser.parse_args(list(argv) if argv is not None else None)

    overrides: dict[str, object] = {}
    if args.model:
        overrides["llm_model"] = args.model
    try:
        settings = build_context(**overrides)
    except Exception as exc:  # 配置矛盾要说清，不抛裸栈：这是手工脚本唯一的坏配置出口
        sys.stderr.write(f"配置无效：{type(exc).__name__}: {exc}\n")
        return 2

    try:
        prober = make_prober(settings)
    except RuntimeError as exc:
        sys.stderr.write(
            f"{exc}\n探针不读 .env，请显式导出后重跑：DASHSCOPE_API_KEY=... python -m {__name__}\n"
        )
        return 2

    cases: tuple[ProbeCase, ...] = (ACCEPTANCE_CASE, THINKING_CASE)
    if args.question:
        cases = tuple(replace(item, question=args.question) for item in cases)
    acceptance = settle_acceptance(prober, cases[0])
    verdicts = (
        acceptance,
        settle_thinking(prober, acceptance, cases[1]),
        settle_multiplicity(prober),
    )
    sys.stdout.write(render_report(verdicts, settings) + "\n")
    return 0 if all(verdict.conclusive for verdict in verdicts) else 1


if __name__ == "__main__":
    raise SystemExit(main())
