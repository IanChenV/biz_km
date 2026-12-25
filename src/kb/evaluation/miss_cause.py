"""漏调的**成因分档**：一次 `MISSING_TOOL` 该拧哪个旋钮，只由结构量算，不读任何正文。

roadmap 任务 4 第五次改口那条 ① 挂着「漏调 11~12 的三档成因未分离」，三档是
**提示与工具描述** / **模型档位** / **题集本身**。本模块把那句话从「未分离」推进成
「四档当场可分、第五档是残差且它欠的那一发有名有姓」，而**不**新增任何一处印正文的通路
（`kb-upstream-probe` 第 4 条：只打类型、状态码与计数，不打上游原文）。

三个设计判断，都是被现量逼出来的而不是美学：

1. **输入全是计数**。`DeclarationFacts` 只有三枚 int，`classify_miss` 只有两枚 int。
    这不是洁癖：一旦值对象里躺着描述原文，表上就会长出「顺手把描述印出来看看」的那一步，
    而那一格在真上游档读的是别人的账号信息。反向闸在
    `tests/test_agent_miss_cause.py::test_declaration_facts_carries_no_text_from_the_payload`。
2. **「判不了」自成一档而不是并进残差**。20 题里 11 题压根没有锚点侧表（格 47 的 `na` 半），
    于是「题集本身」那一档对它们**结构性不可判**。把它写成 `MODEL_TIER_RESIDUAL` 就是把
    「我方没有载体」念成「是模型那一档」——与 格 28 那次把 `ask_missing_param` 的
    「零生产者」读成 `wrong_outcome` 是同一种顶码（CLAUDE.md 规矩 10）。
3. **优先级写在语句序上**，改序就是改判据。先判我方那两档（声明缺席 / 描述空洞），
    再判量具侧（无锚不可判），最后才是题集与模型。理由：一次装配失效会让后面每一档
    的读数都失去含义，而它不会让表上任何一格变红。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

__all__ = [
    "MISS_CAUSE_READING",
    "DeclarationFacts",
    "MissCause",
    "classify_miss",
    "declaration_facts",
]


class MissCause(StrEnum):
    """一次漏调的成因档。五值，**每值都有唯一的输入形状**（可达性由用例钉）。"""

    TOOLS_NOT_DECLARED = "tools_not_declared"
    """请求里一条工具声明都没发。装配那一跳的失效，与模型无关。"""

    TOOL_DESCRIPTION_HOLLOW = "tool_description_hollow"
    """声明在场而名字或描述是空白：模型读到的是「一个没有说明的工具」。

    注意这一档只覆盖「提示与工具描述」那三档成因的**第一半**（结构上空洞）。
    第二半——描述合格却与题面不匹配——不是结构量能判的，它今天仍未收口，
    两半不许互相顶替（规矩 10）。
    """

    ANCHORLESS_UNSEPARABLE = "anchorless_unseparable"
    """该题没有锚点侧表，于是「题集本身」那一档对它不可判。**这是载体缺口，不是结论。**"""

    QUESTION_LEAKS_ANSWER = "question_leaks_answer"
    """该题至少有一组锚点已在**题面**里在场：不调工具也答得出来，题集自己泄了答案。"""

    MODEL_TIER_RESIDUAL = "model_tier_residual"
    """前三档都不在场，于是只剩「模型选择不发工具」。

    名字叫 **residual** 是刻意的：它是排除法剩下的，不是被哪一发实验**证出来**的。
    要把它从残差升成结论，欠的是同一棵树换 `LLM_MODEL` 复跑（`core/config.py` 的
    `llm_model` 是唯一档位旋钮），而那一跑需要凭据。
    """


#: 每档「该拧哪个旋钮」的一句话，给报表与交接件用（**不含任何运行期数据**）。
MISS_CAUSE_READING: Mapping[MissCause, str] = MappingProxyType(
    {
        MissCause.TOOLS_NOT_DECLARED: "装配点没把 tools 递出去",
        MissCause.TOOL_DESCRIPTION_HOLLOW: "工具名/描述空白，模型无从选择",
        MissCause.ANCHORLESS_UNSEPARABLE: "该题无锚点侧表，题集那一档不可判",
        MissCause.QUESTION_LEAKS_ANSWER: "题面已含答案值，换题集或换锚",
        MissCause.MODEL_TIER_RESIDUAL: "排除法残差，分离它要换 LLM_MODEL 复跑",
    }
)


def _require_count(label: str, value: object) -> int:
    """非负整数且**不是 bool**——与 `TaskRecord.__post_init__` 同一口径。

    bool 那一半不是装饰：`described=True` 在 `==` 上等于 1，会把「三枚声明里有一枚有描述」
    写成一枚看起来完全合法的计数。
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} 须是非负整数，收到 {value!r}")
    return value


@dataclass(frozen=True, slots=True)
class DeclarationFacts:
    """随请求发出的工具声明里有几枚是**像样**的。只有计数，没有正文。"""

    declared: int
    named: int
    described: int

    def __post_init__(self) -> None:
        for label in ("declared", "named", "described"):
            _require_count(label, getattr(self, label))
        if self.named > self.declared or self.described > self.declared:
            raise ValueError(
                f"名字数与描述数不可能超过声明数：declared={self.declared} "
                f"named={self.named} described={self.described}"
            )

    @property
    def is_hollow(self) -> bool:
        """有声明却没全配上名字或描述。**没声明不算空洞**——那是另一档、另一个旋钮。"""
        return self.declared > 0 and (self.named < self.declared or self.described < self.declared)


def _field(payload: Mapping[str, object], key: str) -> object:
    """取 `payload["function"][key]`，任一层缺键或非字典都交 `None`。

    不抛的理由与 `ToolRegistry.resolve` 同一句：「上游/装配交回的形状不对」是一条要记账的
    事实而不是异常——它应当表现为**少了一枚合格声明**，而不是让整张表炸掉。
    """
    section = payload.get("function")
    if not isinstance(section, Mapping):
        return None
    return section.get(key)


def _present_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def declaration_facts(payloads: Sequence[Mapping[str, object]]) -> DeclarationFacts:
    """把 `ToolRegistry.payloads()` 的产物摊成三枚计数。纯函数，不读参数表。

    `declared` 数的是**条目枚数**而不是合格条目：分母必须是「模型看见了几个格子」，
    否则一枚名字为空的声明会被同时从分子与分母里抹掉，于是「3 枚里有 1 枚空」与
    「只有 2 枚」在表上逐字同形（规矩 12 那一族：两个不同的事实交回同一个数）。
    """
    return DeclarationFacts(
        declared=len(payloads),
        named=sum(1 for payload in payloads if _present_text(_field(payload, "name"))),
        described=sum(1 for payload in payloads if _present_text(_field(payload, "description"))),
    )


def classify_miss(
    facts: DeclarationFacts,
    *,
    anchors_total: int,
    anchors_in_question: int,
) -> MissCause:
    """一道漏调题的成因档。**优先级即语句序**（改序就是改判据）。

    `anchors_total` / `anchors_in_question` 来自
    `kb.evaluation.agent_tasks.anchors_present_in_question`——那对数必须同源于内容轴，
    否则「题面已把值交出去」这句会同时为真又为假。
    """
    _require_count("anchors_total", anchors_total)
    _require_count("anchors_in_question", anchors_in_question)
    if anchors_in_question > anchors_total:
        raise ValueError(f"题面命中组数不可能超过在册组数：{anchors_in_question} > {anchors_total}")
    if facts.declared == 0:
        return MissCause.TOOLS_NOT_DECLARED
    if facts.is_hollow:
        return MissCause.TOOL_DESCRIPTION_HOLLOW
    if anchors_total == 0:
        return MissCause.ANCHORLESS_UNSEPARABLE
    if anchors_in_question > 0:
        return MissCause.QUESTION_LEAKS_ANSWER
    return MissCause.MODEL_TIER_RESIDUAL
