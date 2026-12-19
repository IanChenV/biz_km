"""一次工具调用的裁决与回灌：`tools` 节点循环体里的那一格（定案 5）。

拆出来住一个文件的理由是两条口径都落在它身上，而它们必须**只有一处**表达：

- **回灌的文本恒为固定话术。** 失败时绝不把异常文本、上游原文、模型自己写的参数名塞进
  `ToolTurn.content`：`call.py` 口径 7 说 `AppError.message` 不带上游原文（原文只进 `detail`，
  而 `detail` 只进日志），本层连日志出口都没有，所以失败那一支交出的只有话术加一个码。回灌原文
  的下场是提示注入换一条通道回来（R8）——工具报错里常带连接串、表名、参数回显。`toolcall.py`
  口径 5 还有一层：`ToolMessage(status=...)` **不进 body**，所以话术是唯一能传到模型那边的通道，
  这条不是风格选择。
- **`tool_call_id` 逐条对应，且拒执行也要回灌。** 模型声明几条，本层就交回几条 tool 消息，
  一条都不能少（R6）：少一条就是一条孤儿 `tool_calls`，下一发请求上游 400，被 classify 成
  `BAD_REQUEST → FAIL_FAST`，看起来像「模型抽风」而不是「我们没回灌」。

五道拒执闸的顺序是裁决，不是巧合：先判**能不能解析**（畸形 args 连要查哪个工具都没法定），
再判**认不认得这个名字**（未注册的工具没有声明可查参数），再判**跑过没有**，然后才判**额度**，
最后才是**墙钟**。把额度提到最前，会让「配额耗尽那一步恰好还有一条畸形参数」只报
`steps_exhausted`，运维看不出真正卡住的是参数格式。反过来把重复放到额度之后，会让一条本不花
上游钱的重复调用被报成超配额。

第五道闸不写在本文件里，这是刻意的（P8 第二轮格 2 的落点偏离，理由记在台账）：判据住在
`llm/tool_attempt.py:AttemptBudget.deadline_of`，本层只在它于**派发之前**到点时记一笔
`dispatched=False` / `elapsed_ms=0` 的账——与前面四道同形。在这里重写一遍 `min(...)` 就会有两处
合流点，而两处漂移的方向是「工具级超时与整轮预算谁先咬人」变得不确定。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from kb.llm.call import ModelCallError
from kb.llm.policy import ToolTimeoutError
from kb.llm.tool_attempt import AttemptBudget, run_tool_attempt
from kb.llm.toolcall import ToolCall, ToolTurn
from kb.services.generation.outcome import GenerationCode
from kb.services.retrieval.citations import Citation

from .context import ActorContext
from .evaluate import quota_exhausted
from .gate import NAME_PATTERN
from .outcome import ToolTrace, summarize_arguments
from .state import call_key
from .tool import (
    ToolArgumentError,
    ToolExecutionError,
    ToolRegistry,
)

if TYPE_CHECKING:
    from .tool import ResolvedTool, ToolInvocation

#: 未注册的工具名在轨迹里的替身。**不是**模型给的那串：`audit_log.target_id` 是 `String(64)`，
#: 而模型写的「工具名」可以是任意长度与任意字节（知识库正文里的一段引号就够）。R16 的附注说
#: 「工具名 ≤64 由 `gate.NAME_PATTERN` 保证」，那条只对**注册期**的名字成立，对模型回传的
#: 名字不成立，所以这里补一次同样的形状判——**复用同一个正则**而不是再写一个，两处形状判据
#: 迟早漂移，而漂移的方向永远是更宽的那一侧。
UNKNOWN_TOOL_NAME = "<unknown>"

#: 六句拒执话术。写成常量而不是内联：⑥ 的主链路用例与「未知工具的上游原文不回灌」那条变异
#: 复验都要按字面认它们。基础句里不带 `{}` 插值——只有「可用工具清单」那一档例外，因为它插的是
#: **我们自己注册的名字**（注册期逐条过 `check_identifier`），不是模型给的字节。
PHRASE_UNKNOWN_TOOL = "这个名字没有对应的工具，这条调用未执行。可用的工具有："
PHRASE_BAD_ARGUMENTS = "这次调用的参数不合规格：只接受该工具声明过的参数名与格式，请重新给出。"
PHRASE_DUPLICATE = "这个查询刚才已经执行过，结果见上一条工具消息，请换一个角度或直接作答。"
PHRASE_QUOTA = "本次问答的工具调用额度已用尽，这条调用未执行。"
PHRASE_FAILED = "内部系统这次没有返回可用结果，这部分信息暂时无法确认。"
#: 工具级墙钟到点。**不说「这条调用未执行」**——重试环里第二次之后的止损，前一次是真打出去过的
#: （`tool_attempt.py` 口径 5），谎报「未执行」会让模型原样重发同一条查询，而那正是这一档要避免的
#: 行为（一次挂起的通路被反复捶）。也没有上游原文，与其余五句同一条纪律（R8）。
PHRASE_TIMED_OUT = "这次内部查询超过了我们愿意等待的时间，结果没有拿到。请不要重复同一条查询。"

#: 空注册表时接在未知工具话术后面的那一句。写成一句完整的话而不是留空：
#: 「可用的工具有：」后面跟空白，模型读起来像我们的渲染坏了。
NO_TOOL_TAIL = "（本档没有可用工具）"


@dataclass(frozen=True, slots=True)
class CallOutcome:
    """一条调用的四份产出。

    分四份而不是攒成一个字符串，是因为它们各有各的读者（与 `ToolResult` 同一取向）：`turn` 给
    模型，`trace` 给返回值与审计行，`citations` / `facts` 给最终装配，`codes` 给降级账。

    `key` 的三种取值各有含义，混起来就会漏放行：

    - **None 且 `trace.ok is False`**：没执行（五道闸之一，含熔断未放行）或执行了但上游没给东西。
      前者不该进 `seen`——把被拒的调用记成「跑过」，日后一次合法的改正重试会被判成重复，
      而模型拿到的是一条它从没得到过结果的「已执行过」。后者也不进，理由不同：
      失败重试是正当行为，而去重闸省的是**重复的成功查询**的钱。
    - **一个串且 `trace.ok is True`**：真跑通了一次，进 `seen`。
    - **None 且 `trace.ok is True`**：构造期就拒。那是「跑通了但没有去重键」，等于宣布
      这一条永远不可能被判成重复，而成功调用恰是最需要它的那一类。

    `dispatched` 说的是「这条有没有真的发到工具那儿去」，与 `trace.ok` 不是一回事：
    跑通与跑挂都算 dispatched，五道拒执闸与参数闸挡下的都不算——第五道（墙钟）只在
    **派发之前**到点时才算没派发，重试环里到点的那一支真打过，照算。它是**配额的计量口径**——
    `tools` 节点按它自增 `tool_calls_used`。若不分开计，一次「模型连发 4 条而配额是 3」会
    让出口报出「已用 4 / 上限 3」这种自相矛盾的账（`AgentOutcome` 与 P6 看板都要读这两个数），
    而拒执行的那几条一分钱没花。反过来把失败也算成不烧额度同样错：上游真被捶了一次，
    不计就等于给「反复撞同一个挂掉的网关」开了一个没有上限的循环。
    """

    turn: ToolTurn
    trace: ToolTrace
    codes: tuple[str, ...] = ()
    citations: tuple[Citation, ...] = ()
    facts: tuple[str, ...] = ()
    key: str | None = None
    dispatched: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "codes", tuple(self.codes))
        object.__setattr__(self, "citations", tuple(self.citations))
        object.__setattr__(self, "facts", tuple(self.facts))
        if not isinstance(self.dispatched, bool):
            raise ValueError(f"dispatched 须是 bool，收到 {self.dispatched!r}")
        if self.trace.ok and self.key is None:
            raise ValueError("跑通的调用必须带去重键，否则它在后续轮次里永远去重不掉")
        if not self.trace.ok and self.turn.content.strip() == "":
            raise ValueError("失败的调用必须回灌一句非空话术，空内容让模型白烧一次配额")


def run_one(
    call: ToolCall,
    *,
    step: int,
    used: int,
    max_tool_calls: int,
    seen: frozenset[str],
    registry: ToolRegistry,
    actor: ActorContext,
    budget: AttemptBudget,
    hard_deadline: float,
) -> CallOutcome:
    """执行（或明确不执行）一条调用。

    `used` 是**这一条之前**已烧掉的条数（调用点在 `dispatched` 为真时自增，所以同一轮内后一条
    看得见前一条）：因此一次并行返回两条而额度只剩一个时，第二条被拒执行但仍拿到回灌
    （R6 的字面要求）。`step` 是轨迹内的 1 基序号，
    由调用点按 `len(state.trace) + 1` 给出——不自己数，否则「拒执也占一个步序」这件事会变成
    两处各自的假设（`AgentOutcome` 要求轨迹步序从 1 稠密，漏一号整条返回值就构造不出来）。

    `budget` 取代了原先单独传进来的 `clock`：工具级超时、退避、熔断桶、`model_call` 账与本层的
    耗时读数**必须共用同一把注入时钟**，散着传就会长出「超时用替身钟而退避睡真觉」这种一半真
    一半假的可执行形状。`hard_deadline` 是整轮那一条（`AgentState.deadline`），生效上界由
    `budget.deadline_of` 在唯一一处合流。
    """
    key = call_key(call.name, call.arguments)
    if call.rejected:
        return _refused(call, step, GenerationCode.TOOL_ARGUMENTS_REJECTED, PHRASE_BAD_ARGUMENTS)
    resolved = registry.resolve(call.name)
    if resolved is None:
        return _refused(
            call,
            step,
            GenerationCode.TOOL_UNAVAILABLE,
            PHRASE_UNKNOWN_TOOL + available_names(registry),
        )
    if key in seen:
        return _refused(call, step, GenerationCode.DUPLICATE_TOOL_CALL, PHRASE_DUPLICATE)
    # 走 `evaluate.quota_exhausted` 而不是就地写 `used + 1 > max`：两者今天等价
    # （`used + 1 > max` ⟺ `used >= max`），但 `evaluate.py` 判据 3 那句话要的是字面成立——
    # 「配额满了」全图只有一种读法。留两条表达式的话，改比较符的人只会动一处，而另一处
    # 静默跟着变宽或变窄，且没有任何一条用例能同时看见两侧。
    if quota_exhausted(used, limit=max_tool_calls):
        return _refused(call, step, GenerationCode.STEPS_EXHAUSTED, PHRASE_QUOTA)
    return _executed(call, resolved, key, step, actor, budget, hard_deadline)


def _executed(
    call: ToolCall,
    resolved: ResolvedTool,
    key: str,
    step: int,
    actor: ActorContext,
    budget: AttemptBudget,
    hard_deadline: float,
) -> CallOutcome:
    """真跑一次，并把三种「可回灌的失败」折成话术。

    真跑那一跳整个包在 `run_tool_attempt` 里（P8 第二轮格 2 接线）：超时、重试、熔断三样都不在
    本层重写，本层只**捕与折码**。规矩 6 要的是「调用点不得自拼 try/except + sleep」，而这里恰好
    留着四个 `except`——它们捕的是**已经被唯一入口判过死刑**的失败（`run_call` 额度烧尽后
    拆壳交回的原异常），不是「我们要不要再试一次」的判断。

    只捕 `ToolArgumentError` 与 `ToolExecutionError`：前者是模型给的形状没过参数闸（运行期身份闸
    的执行处，定案 7），后者是上游挂了。其他异常照实冒泡——`Tool.run` 的 docstring 明说「什么都
    兜」正是本轮否掉 `ToolNode(handle_tool_errors=True)` 的理由：兜住之后熔断不记、降级码不发，
    而模型拿到一段错误文本继续瞎试。

    三条 `except` 分支都**不带上** `key`：跑挂了的那一次不该被永久禁掉重试（见 `CallOutcome`）。
    话术里只有码没有原因文本，因为 `ToolExecutionError.detail` 是上游原文（`core/errors.py` 的
    口径），而这一层没有日志出口——那是本轮记的一条有损项，归 P6 的观测面补。

    `dispatched` 按「有没有真发出去过」分派，四档各不相同，且**不可合并**（规矩 10 在账目上的
    落点）：`ToolArgumentError` 是参数闸在触网前拒的（`select` 都没过）；`ToolTimeoutError` 分两半
    ——`entered` 为假的是第五道闸（一次都没打出去），为真的是重试环里到点的止损（前面真打过）；
    `ToolExecutionError` 是 `Tool.run` 已经打过上游才抛的。把后两类算成「没发出去」会让「反复撞
    同一个挂掉的网关」不计额度，那个循环就没有上界。
    """
    started = budget.clock()
    entered = False

    def _action() -> ToolInvocation:
        # 置旗在**进工具之前**：这一位只服务超时那一支，区分「第五道闸（action 从没被调过）」与
        # 「重试环里到点的止损（至少真打过一次）」。写在 `resolved.call` 返回之后就把前者读成了
        # 后者，于是一条从未派发的调用开始烧额度（`tools` 节点按 `dispatched` 自增）
        nonlocal entered
        entered = True
        return resolved.call(dict(call.arguments), actor)

    try:
        invocation = run_tool_attempt(
            _action,
            name=resolved.spec.name,
            budget=budget,
            hard_deadline=hard_deadline,
        )
    except ToolTimeoutError:
        if not entered:
            # 第五道闸：信封在派发之前就看到墙钟到点，账目与前面四道同形（0 耗时、不计额度）
            return _refused(call, step, GenerationCode.TOOL_TIMED_OUT, PHRASE_TIMED_OUT)
        return _refused(
            call,
            step,
            GenerationCode.TOOL_TIMED_OUT,
            PHRASE_TIMED_OUT,
            dispatched=True,
            elapsed_ms=int((budget.clock() - started) * 1000),
        )
    except ModelCallError as exc:
        # `kind is None` 是 `ModelCallError` 自己定义的「一次上游调用都没发出去」，也就是熔断
        # 未放行（`tool_attempt.py` 口径 6：那是唯一会漏到调用点的外壳）。折 TOOL_UNAVAILABLE 不是
        # 顶替：那个码的注释从立项起就写着「网关报错 / 熔断 / 被拒执行」三事同码，处置人是同一个。
        # 另半（`kind` 有值）今天没有生产触发者——三个工具都过 `tools/upstream.py`，它把非本族的
        # 异常一律翻成 ToolExecutionError——留着是不让一次真发出去过的失败折进「没派发」那一侧。
        blocked = exc.kind is None
        return _refused(
            call,
            step,
            GenerationCode.TOOL_UNAVAILABLE,
            PHRASE_FAILED,
            dispatched=not blocked,
            elapsed_ms=0 if blocked else int((budget.clock() - started) * 1000),
        )
    except ToolArgumentError:
        return _refused(call, step, GenerationCode.TOOL_ARGUMENTS_REJECTED, PHRASE_BAD_ARGUMENTS)
    except ToolExecutionError:
        return _refused(
            call,
            step,
            GenerationCode.TOOL_UNAVAILABLE,
            PHRASE_FAILED,
            dispatched=True,
            elapsed_ms=int((budget.clock() - started) * 1000),
        )
    elapsed_ms = int((budget.clock() - started) * 1000)
    result = invocation.result
    return CallOutcome(
        turn=ToolTurn(call_id=call.call_id, name=call.name, content=result.model_text),
        trace=ToolTrace(
            step=step,
            call_id=call.call_id,
            tool=trace_name(call.name),
            # 轨迹收的是 `invocation.arguments`——**select 筛过、且被工具翻译过**的那份
            # （哨件 `current` 在这里已经是 `2026-12`，定案 12）。原始 args 没有经过身份闸。
            arguments=summarize_arguments(invocation.arguments),
            ok=result.ok,
            codes=tuple(result.codes),
            elapsed_ms=elapsed_ms,
        ),
        codes=tuple(result.codes),
        citations=result.citations,
        facts=result.facts,
        key=key if result.ok else None,
        dispatched=True,
    )


def _refused(
    call: ToolCall,
    step: int,
    code: GenerationCode,
    phrase: str,
    *,
    dispatched: bool = False,
    elapsed_ms: int = 0,
) -> CallOutcome:
    """拒执分支共用一份产出：零证据、一个码、一句话术。

    `elapsed_ms` 默认 0 是有意而不是省略：`evaluate.tool_seconds` 用它把生成起点推后，
    没发出去的那几道闸（参数 / 未知工具 / 重复 / 额度 / 第五道墙钟 / 熔断未放行）记成 0 才对得上
    「这几秒是工具耗时而不是模型耗时」那句话。传非零的三支共同点是**真花过时间**：
    `ToolExecutionError`、重试环里到点的那一发、以及一个带 `kind` 的 `ModelCallError`。
    漏记就等于把那段墙钟算进模型的 `latency_ms`（`generation/complete.py:settle` 的口径）。
    """
    return CallOutcome(
        turn=ToolTurn(call_id=call.call_id, name=call.name, content=phrase),
        trace=ToolTrace(
            step=step,
            call_id=call.call_id,
            tool=trace_name(call.name),
            arguments={},
            ok=False,
            codes=(code.value,),
            elapsed_ms=elapsed_ms,
        ),
        codes=(code.value,),
        dispatched=dispatched,
    )


def trace_name(name: str) -> str:
    """进轨迹与 `audit_log.target_id` 的工具名。"""
    return name if NAME_PATTERN.fullmatch(name) else UNKNOWN_TOOL_NAME


def available_names(registry: ToolRegistry) -> str:
    """把注册表里的工具名渲染成一句可回显的话（声明序，与发给模型的 `tools` 同序）。"""
    return ", ".join(registry.names) or NO_TOOL_TAIL


def json_shape(value: object) -> str:
    """参数集 / 工具声明的稳定文本形，只用于决策历史的 token 估算。

    收 `object` 而不是 `Mapping`：它有两个读者——一条调用的 `args`（字典）与整份 `tools`
    声明（列表）。两处都要估进去，因为**声明本身也占预算**（三份 schema 描述是几百 token 的
    固定开销，只估消息就会在工具多的那一档系统性低估）。

    单独一个函数是因为它要尽量贴近 `assistant_message` 落到 wire 上的那份：估算吃的是序列化后的
    量级，用 `str(dict)` 会带单引号与 Python 的 `True`，与 JSON 的差别在长历史下足够让预算判偏
    方向。`ensure_ascii=False` 让中文按原字符入串（`call_key` 同一条），否则一句中文问题会被
    估成六倍长度，预检就会在**该摘历史之前**就开始摘。

    `default` 那一手是承重的，与 `state.py:call_key` 先 `dict(arguments)` 是同一个坑：
    `ToolCall.arguments` 由 `_freeze` 产出，顶层与每一层嵌套恒为 `MappingProxyType`，而 json 的
    C 编码器不认它（实测 `TypeError: Object of type mappingproxy is not JSON serializable`）。
    今天这条还没有生产触发者——状态里的 `AIMessage.tool_calls` 是 langchain 规范化过的 dict——
    但 `call_parts` 明写「两个读者都同时可能碰到两种形状」，让对象形状在这里炸掉就是一次
    「预算预检把正常调用炸成 500」，恰是这个函数反对的形状。认不出的取值折成 `str` 而不是抛：
    这里要的是量级，不是一份对外契约。
    """
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=_shape_of,
    )


def _shape_of(value: object) -> object:
    """编码器认不出的取值：映射摊平，其余交 `str`。

    递归交给编码器自己完成——`default` 的返回物会被再编一次，所以嵌套的 `MappingProxyType`
    会在它自己那一层撞上这个钩子，不必在此处重写一份核。键仍须是字符串：json 的键判据不归
    本钩子管，而 `ToolSpec` 的规范化早已把键折成 `str`。
    """
    if isinstance(value, Mapping):
        return dict(value)
    return str(value)


__all__ = [
    "NO_TOOL_TAIL",
    "PHRASE_BAD_ARGUMENTS",
    "PHRASE_DUPLICATE",
    "PHRASE_FAILED",
    "PHRASE_QUOTA",
    "PHRASE_TIMED_OUT",
    "PHRASE_UNKNOWN_TOOL",
    "UNKNOWN_TOOL_NAME",
    "CallOutcome",
    "available_names",
    "json_shape",
    "run_one",
    "trace_name",
]
