"""对外的两个产物：一次工具调用的留痕，与一次问答的完整账目。

**`AgentOutcome` 是组合而不是扩字段**。`generation.outcome.AnswerOutcome` 的落库列由
`tests/test_generation_outcome.py` 按字面量集合钉住（`PRODUCED_COLUMNS`），而 agent 多出来的
`trace` / `tool_calls_used` / `steps` **今天没有对应的列**——把它们摊平成 `AnswerOutcome` 的
兄弟字段会有两个下场：那份对齐用例立刻失去意义（它守的是「本层产出的键 == `qa_message` 里
本层负责的那几列」，键集一变它就不再是同一份契约），而 P6 装配时有人会把 `trace` 顺手
`str()` 进一个 JSON 列（`AnswerOutcome.column_values` 的 docstring 已经在挡 `tuple` 进
pymysql 的同族形状）。所以这里只嵌一个 `answer`，落库口径原样转发，账目另簿。

`ToolTrace` 住这个模块而不是 `state.py`，理由是一条脱敏不变式：**轨迹的构造点就是 sanitise
点**。`arguments` 字段里存的**已经是** `summarize_arguments` 处理过的形状，因此任何读到它的
人（`AgentOutcome.trace`、`ledger.py` 的审计行、日志）拿到的都是可外发值，不需要各自再判一次
「这个能不能记」。若类型定义住在状态层，`ledger.py` 与返回值就要各自决定一次，而「一处忘了
脱敏」在类型上完全合法。

刻意**不**带的三样：`model_text`（含报销金额明细与知识库正文，会把泄漏面从审计表扩到返回值）、
`citations`（引用集已在状态里，重复携带就有两个真值来源）、原始 `arguments`（见下）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from kb.services.generation.outcome import AnswerOutcome

__all__ = [
    "SUMMARIZE_MAX_CHARS",
    "AgentOutcome",
    "ToolTrace",
    "summarize_arguments",
]

#: 原值入档的字符串形状：**只有** ASCII 字母数字下划线短横、且不超过这个长度的值才逐字记下。
#: 这个字符类不是「保守起见挑了一串」，它是三条口径的交点：
#:
#: - 定案 12 要 `period` 解析后的 `2026-12` 逐字进审计——两个月后没人能从一条记着 `current`
#:   的行反推出查的是哪个月，所以这类**坐标值**必须原样在场。`order_id` 同判（它是被查对象的
#:   标识，不是内容）。
#: - `kb_search` 的 `query` 是**用户问题的变体**：它会含空白、标点和汉字，因此整族落在类外而被
#:   遮掉。这不是巧合而是判据的选择——「含空白」正是「这是一句话而不是一个 id」的可执行读法，
#:   比按参数名建一张豁免名单稳（名字表会随新工具漂移，而 `ledger.py` 与 `summarize_arguments`
#:   分处两层，改一处漏一处）。
#: - 全匹配（不是 `search`）+ 长度上限，挡的是「一个 500 字的串塞进 detail」与「一个换行把
#:   审计行的形状改掉」。因为逐字记下的值不可能含 `【…】` 这类行记号，`facts.py` 的
#:   `strip_record_marks` 在这里**不需要**再跑一遍——字符类本身就是那道闸，这一点写在用例里。
SUMMARIZE_MAX_CHARS = 32

#: `fullmatch` 而不是 `search`：后者会让 `甲\nORD-1` 这种「开头干净、里面夹脏」的串整个放行，
#: 而换行进 JSON 列就是把审计行的形状改掉（`gate.echo` 转义的是同一类字节，位置不同）。
_SAFE_VALUE = re.compile(rf"[A-Za-z0-9_-]{{1,{SUMMARIZE_MAX_CHARS}}}")


def _is_safely_recordable(value: str) -> bool:
    """这个串能不能逐字进 `audit_log.detail`。"""
    return bool(_SAFE_VALUE.fullmatch(value))


def summarize_arguments(arguments: Mapping[str, object]) -> dict[str, object]:
    """把已解析的工具入参折成「可外发」的一份。

    规则三档，缺一档都会出错：

    - `int` 原样留（`bool` 顺带一起，因为它是 `int` 的子类）。存的是**对象本身**而不是
      `int(value)`，所以 `True` 进 JSON 列仍是 `true`，不会被读成一个数量。今天三个工具的
      已解析入参里没有布尔（`kb_search` 只有 `query`，另两个只有 `period` / `order_id`），
      这一档是为「加一个计数或旗标类参数」留的，不是为某个现有形状留的。
    - `str` 只在过 `_is_safely_recordable` 时原样留，其余折成 `<masked:N chars>`。计数取
      **字符数**而不是字节数：这张表给人读，而「多长」的直觉是字符；它也不是精确披露——
      一个 base64 片段与一句中文问题会撞成同一长度量级，这方向是对的（要漏也只能漏位数）。
    - 容器、`None`、`float` 一律折成 `<masked:opaque>`。理由不是它们可能含内容（`select`
      的白名单只交付标量，走到这里的容器已是意外），而是**渲染本身要稳定**：把 `None` 记成
      `None` 会让「没传这个键」与「传了空值」在 detail 里同形，而那正是 `order.py` 特意只回写
      实际用到的那个键要挡的形状。`float` 走同一支：定案 9 把金额钉成整数分，一个浮点出现在
      这里说明有人绕过了 `money.require_cents`，遮掉它是让它进不了账目而不是进得了还带噪声。

    返回值是普通 `dict`（不是 `MappingProxyType`）：它要进 JSON 列，而 SQLAlchemy 的 JSON
    编码器对 proxy 的处理不归本层担保。构造它的那一刻就已经脱完敏。
    """
    summarized: dict[str, object] = {}
    for key, value in arguments.items():
        name = str(key)
        if isinstance(value, int):
            summarized[name] = value
        elif isinstance(value, str):
            summarized[name] = value if _is_safely_recordable(value) else _mask(value)
        else:
            summarized[name] = "<masked:opaque>"
    return summarized


def _mask(value: str) -> str:
    return f"<masked:{len(value)} chars>"


@dataclass(frozen=True, slots=True)
class ToolTrace:
    """一次工具调用的留痕：步序、身份、形状、结果、耗时。

    `arguments` 的约定见模块 docstring——**存进来的就必须是脱敏后的**，所以构造点收的是
    `summarize_arguments` 的输出而不是工具的原始入参。用例
    （`tests/test_agent_outcome.py`）钉的是「把一句中文问题当 query 塞进来，轨迹里没有它」。

    `step` 是**轨迹内的 1 基序号**，不是节点执行次数（`AgentState.steps` 是后者）。
    `ledger.py` 把它原样带进 `detail`，因为 `audit_log.created_at` 是 `server_default=now()`
    而实测 `now()` 无 fsp 参数 ⇒ **默认值只有秒精度**，两次工具调用落在同一秒是常态；
    照 `created_at` 排序读轨迹会得到随机序，那一列里的这个整数是唯一的定序依据。
    """

    step: int
    call_id: str
    tool: str
    arguments: Mapping[str, object] = field(default_factory=dict)
    ok: bool = True
    codes: tuple[str, ...] = ()
    elapsed_ms: int = 0

    def __post_init__(self) -> None:
        if isinstance(self.step, bool) or not isinstance(self.step, int) or self.step < 1:
            raise ValueError(f"轨迹步序须是 1 起的整数，收到 {self.step!r}")
        if not isinstance(self.call_id, str) or not self.call_id.strip():
            raise ValueError("轨迹必须带 call id——没有它就无法把一次调用对回模型的那轮声明")
        if not isinstance(self.tool, str) or not self.tool:
            raise ValueError("轨迹必须带工具名")
        if not isinstance(self.ok, bool):
            raise ValueError(f"轨迹的 ok 须是 bool，收到 {self.ok!r}")
        # 冻结映射：`summarize_arguments` 交的是可写 dict，而它会同时进返回值与审计行
        object.__setattr__(self, "arguments", MappingProxyType(dict(self.arguments)))
        object.__setattr__(self, "codes", tuple(self.codes))

    def as_detail(self) -> dict[str, object]:
        """`audit_log.detail` 的那一份载荷。

        键名是稳定的对外形状（P6 的看板与合规查询要按它取），所以这里的键集由用例按字面量
        钉住，而不是「反正进 JSON」。不含金额、不含正文、不含用户问题——见 `ledger.py`。
        """
        return {
            "step": self.step,
            "call_id": self.call_id,
            "ok": self.ok,
            "elapsed_ms": self.elapsed_ms,
            "arguments": dict(self.arguments),
            "codes": list(self.codes),
        }

    def as_event(self) -> Mapping[str, object]:
        """`tool_call` 事件的投影：键名照抄 `as_detail()`，装不进标量的换读数。

        与 `AnswerOutcome.as_event()` 是同一族做法——**同一个对象的两个投影**，都从 `self`
        现算，所以「审计口径」与「日志口径」两个真值在结构上不存在。三处刻意差异：

        - **`arguments` 整个换掉**。它是 `summarize_arguments` 的输出，值虽已脱敏但**是映射**，
          而 `emit` 只吃标量：原样带上就是整条事件被拒发（`non_scalar_field`），
          把它的值 `str()` 出来则是把「参数摘要」这个内部结构写进一行自由文本。
          换成 `arg_count`——「这条调用填了几个参数」是日志侧唯一还能答的问题，
          而「填的是什么」的读者是 `audit_log`，不是采集查询。
        - **`codes` 是逗号串而不是 list**，同 `degraded_codes`；`code_count` 与
          `AnswerOutcome` 的 `degraded_count` 成对，让「一条还是四条」在采集侧可直接筛。
          空元组渲染成空串而不是 `None`，理由与那一处逐字相同。
        - **多了 `tool`**：审计行里这个名字住在 `target_id` 列（`ledger.py`），
          而事件只有一个载荷，不带它就答不出「哪个工具挂了」。它不是正文也不是身份，
          取值过 `reflow.trace_name` 那道 ASCII 名字闸，长度由列宽兜着。
        """
        return {
            "tool": self.tool,
            "step": self.step,
            "call_id": self.call_id,
            "ok": self.ok,
            "elapsed_ms": self.elapsed_ms,
            "arg_count": len(self.arguments),
            "codes": ",".join(self.codes),
            "code_count": len(self.codes),
        }


@dataclass(frozen=True, slots=True)
class AgentOutcome:
    """跑完整张图之后的产物。

    出口形状与 P4 第二轮同一取舍：**跑完才返回**，逐块外吐的接缝归 P6
    （加 `on_delta=` 关键字参数向后兼容，改返回类型不是）。

    `steps` 与 `tool_calls_used` 是分开的两个数，且都必须显式在场：前者是节点执行次数
    （`recursion_limit` 的换算对象），后者是**工具调用条数**（`agent_max_tool_calls` 的计量
    对象，一轮并行返回 2 个就烧 2 个）。合并成一个数就等于宣布「一次工具往返 = 一步」，
    而那条并行用例会让同一个数说出两件相反的事。
    """

    answer: AnswerOutcome
    trace: tuple[ToolTrace, ...] = ()
    tool_calls_used: int = 0
    steps: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "trace", tuple(self.trace))
        for label, value in (("tool_calls_used", self.tool_calls_used), ("steps", self.steps)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{label} 须是非负整数，收到 {value!r}")
        # 轨迹步序必须是从 1 起的稠密前缀。这不是美学：`created_at` 只有秒精度（见 `ToolTrace.step`
        # 的注释），一旦允许断档或重号，「按 detail 的步序排轨迹」就没有答案，而那条唯一的定序
        # 依据就废了。断档在装配期是可写出来的（`steps` 自增与轨迹追加是两条独立语句）。
        numbers = tuple(entry.step for entry in self.trace)
        if numbers != tuple(range(1, len(numbers) + 1)):
            raise ValueError(f"轨迹步序必须从 1 稠密，收到 {numbers}")

    def column_values(self) -> dict[str, object]:
        """`qa_message` 的落库列——**原样转发**，`PRODUCED_COLUMNS` 那些键既不增也不减。

        这个方法是「组合而非扩字段」这句设计的验收点：agent 路径与 `answer()` 路径交出的
        列字典必须逐键相同，由 `tests/test_agent_outcome.py` 与 `PRODUCED_COLUMNS` 对账。
        """
        return self.answer.column_values()
