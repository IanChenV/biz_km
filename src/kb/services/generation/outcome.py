"""答案的出口形状：与 `qa_message` 的列一一对应，且「口径变了」只有一个真值来源。

本轮**不落库**（落库属 P6），交付的是 1:1 映射到那些列的值对象 + 一条对齐用例
（`tests/test_generation_outcome.py`）。之所以现在就照列形状造，是因为
`db/models/qa.py:QaMessage` 早在 P1 就建好了整套列——**输出契约先于产出它的代码存在**，
本轮的活是把缺口补上，而不是再发明一套形状让 P6 去翻译。

三条会写错的口径：

1. **`is_degraded` 是派生的，不是入参。** 「走了降级模型」与「带任何降级码」说的是同一件事
   （答案口径与正常路径不同），写成两个布尔字段迟早出现「codes 非空而 is_degraded=False」。
   因此本层只有一个真值来源：`degraded_codes`，`is_degraded` 由它加 `refusal_reason` 算出。
2. **`tokens_*` 与 `latency_ms` 用 `None` 表示「没记到」，不是 0。** 流断在半截时写 0 是把
   「上游没回 usage」伪装成「这次调用免费」——而账单对不上时最先被排除的假设正是这个。
3. **`refusal_reason` 非空不等于「没有正文」。** `stream_aborted` 那一档带的是模型**真吐出来
   的半截正文**（`SPOKEN_REFUSALS` 因此只覆盖话术那几条，见 `prompt.refusal_text`）。把两者
   混成一个布尔值，前端就只有「整条丢掉」或「整条当真答案」两个选项。

生成层**不产出** `role / session_id / ordinal / tenant_id / created_at`——那是会话与落库层的
职责，本层不知道会话存在（`refusal_reason` 的列宽 `String(64)` 由用例守卫，超了是 MySQL 1406
而不是报错提示；见 `tests/test_generation_outcome.py`）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from kb.services.retrieval.citations import Citation

#: `qa_message` 里本层负责填的列，逐字对齐 `db/models/qa.py:QaMessage`。
#: 写成字面量集合而不是从模型反射：反射会让「模型加了新列」静默扩大本层的责任面，
#: 而这条集合变化应当是一次显式的、要被用例审的动作。
PRODUCED_COLUMNS: frozenset[str] = frozenset(
    {
        "content",
        "model",
        "requested_model",
        "is_degraded",
        "refusal_reason",
        "citations",
        "tokens_input",
        "tokens_output",
        "latency_ms",
    }
)


class RefusalReason(StrEnum):
    """答案没能正常跑完的原因码，落 `qa_message.refusal_reason`。

    值集与 `retrieval.query.DegradedReason`、`retrieval.citations.DropReason` **互斥**——
    三套码会一起进同一个响应的不同字段，撞名会让「同一个字符串在两个字段里指两件事」。
    该同一性由 `tests/test_generation_outcome.py` 按值集核对，不是靠这段注释。
    """

    #: 检索没召回任何东西（**不是**「检索挂了」——那是 `RetrievalUnavailableError`，上抛 502）
    NO_RELEVANT_SOURCES = "no_relevant_sources"
    #: 召回了，但每一条都在引用回查那一道闸被丢掉。处置人是权限/索引，不是知识库内容
    ALL_CITATIONS_DROPPED = "all_citations_dropped"
    #: 引用裁到零条仍装不下脚手架（问题本身超预算）。收缩的是引用，不是问题
    CONTEXT_OVERFLOW = "context_overflow"
    #: 整条链都没跑成且没有退路（`Action.REFUSE_WITH_SOURCES`），给来源让用户自己判断
    MODEL_EXHAUSTED = "model_exhausted"
    #: 已经吐过字之后流断了。`content` 是**真半截正文**，不是话术
    STREAM_ABORTED = "stream_aborted"


#: 这些码下 `content` 是我们写的**话术**；`stream_aborted` 刻意不在其中。
#: 分开的理由是渲染责任不同：话术可以直接整条展示，半截正文必须同时给出「已中断」的标记，
#: 否则用户会以为那就是完整答案。
SPOKEN_REFUSALS: frozenset[RefusalReason] = frozenset(
    {
        RefusalReason.NO_RELEVANT_SOURCES,
        RefusalReason.ALL_CITATIONS_DROPPED,
        RefusalReason.CONTEXT_OVERFLOW,
        RefusalReason.MODEL_EXHAUSTED,
    }
)


class GenerationCode(StrEnum):
    """生成层自己追加的降级证据。

    检索层的 `DegradedReason` 原值**直接透传**进 `degraded_codes`（本层不重新编码一遍——
    两套名字描述同一件事时，看板上就会有两套口径的曲线）。这里只放检索层不可能知道的
    事实：模型换了、上下文被裁了、正文里有指向不存在来源的角标。
    """

    #: 实际跑通的模型不是链首。`QaMessage.model != requested_model` 是同一事实的另一面，
    #: 但那一面对下游不可见（两列都可能为 None），所以降级证据必须另有一条码
    MODEL_FALLBACK = "model_fallback"
    #: 至少一条来源被预算挤掉。与 `context_overflow` 的区别是「还有来源」
    CONTEXT_SHRUNK = "context_shrunk"
    #: 正文里出现了 `1..来源数` 之外的角标。见模块 docstring 第 3 条下方那段
    CITATION_MARKER_DANGLING = "citation_marker_dangling"


@dataclass(frozen=True)
class AnswerCitation:
    """一条进了答案的来源，带它在提示词里的**编号**。

    编号是这一层的产物，不是检索层的：检索只给次序，「第 3 条来源」这个说法只在拼完
    提示词之后才存在。所以 `number` 与 `prompt` 里的 `[n]` 必须来自同一次装配——
    两处各排一次就会出现「角标 3 指向库里第 4 块」这种两边都自洽的错。

    展示列（`title / heading / section_path / page_*`）一并带上：引用要能回答「跳到第几页」，
    而 P6 不该为一条角标再发一次查询。`text_sha256` **不带**——它是引用闸的判据，
    不是给用户看的东西，进了 JSON 就等于把内部身份暴露在响应体里。
    """

    number: int
    chunk_id: int
    document_id: int
    version_id: int
    ordinal: int
    title: str
    kind: str
    heading: str | None = None
    section_path: str | None = None
    page_start: int | None = None
    page_end: int | None = None

    @classmethod
    def numbered(cls, citation: Citation, number: int) -> AnswerCitation:
        """从引用装配的结果取列。身份列照抄，不带 `text` 与 `text_sha256`（见类 docstring）。"""
        return cls(
            number=number,
            chunk_id=citation.chunk_id,
            document_id=citation.document_id,
            version_id=citation.version_id,
            ordinal=citation.ordinal,
            title=citation.title,
            kind=citation.kind,
            heading=citation.heading,
            section_path=citation.section_path,
            page_start=citation.page_start,
            page_end=citation.page_end,
        )

    def as_row(self) -> dict[str, object]:
        """`qa_message.citations` 里那一项的形状。"""
        return {
            "number": self.number,
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "version_id": self.version_id,
            "ordinal": self.ordinal,
            "title": self.title,
            "kind": self.kind,
            "heading": self.heading,
            "section_path": self.section_path,
            "page_start": self.page_start,
            "page_end": self.page_end,
        }


@dataclass(frozen=True)
class AnswerOutcome:
    """一次问答的完整账目。frozen，跑完整条流才交出去（已定的出口形状）。

    逐块外吐的接缝不在这里，在 `llm/chat.py:stream_chat`：`answer` 是它的第一个消费者。
    P6 要接 SSE 时给 `answer` 加一个 `on_delta=` 关键字参数即可——加参数向后兼容，
    改返回类型不是，而 `is_degraded / refusal_reason / latency_ms` 这套账必须由本层
    结算完才成立。
    """

    content: str
    citations: tuple[AnswerCitation, ...] = ()
    #: 链首，即「用户以为在用的模型」
    requested_model: str = ""
    #: 实际跑通的那个；整条链没跑成时为 `None`（列可空，别拿链首顶替——那正是两列要分开的理由）
    model: str | None = None
    refusal_reason: RefusalReason | None = None
    degraded_codes: tuple[str, ...] = ()
    tokens_input: int | None = None
    tokens_output: int | None = None
    latency_ms: int | None = None
    #: 装配期内部用：预算账。不落列
    estimated_prompt_tokens: int = field(default=0, compare=False)

    def __post_init__(self) -> None:
        # 编号必须是从 1 起的稠密前缀。这是「角标不指向空位」的**唯一**结构保障，
        # 而它由循环装配产出（`prompt.build_prompt`），正是最容易在下一次改动里破掉的那类不变式。
        numbers = tuple(citation.number for citation in self.citations)
        if numbers != tuple(range(1, len(numbers) + 1)):
            raise ValueError(f"引用编号必须从 1 稠密，收到 {numbers}")

    @property
    def is_refusal(self) -> bool:
        """这条答案该不该按「拒答」渲染（而不是按「带中断标记的部分正文」渲染）。"""
        return self.refusal_reason in SPOKEN_REFUSALS

    @property
    def is_degraded(self) -> bool:
        """口径与正常路径不同的唯一读法（模块 docstring 第 1 条）。"""
        return bool(self.degraded_codes) or self.refusal_reason is not None

    def column_values(self) -> dict[str, object]:
        """`QaMessage` 的本层负责列。**只 flush 不 commit**，提交仍归调用方的 unit of work。

        返回的键集必须等于 `PRODUCED_COLUMNS`（用例按字面量集合钉住）。`citations` 转成
        `list[dict]` 而不是留元组：那一列是 JSON，而 `tuple` 在 pymysql 的 JSON 编码器里
        不是合法输入形状——现在就按列的实际形状交，P6 才不会顺手把整个对象 `str()` 进去。
        """
        return {
            "content": self.content,
            "model": self.model,
            "requested_model": self.requested_model or None,
            "is_degraded": self.is_degraded,
            "refusal_reason": self.refusal_reason.value if self.refusal_reason else None,
            "citations": [citation.as_row() for citation in self.citations],
            "tokens_input": self.tokens_input,
            "tokens_output": self.tokens_output,
            "latency_ms": self.latency_ms,
        }


__all__ = [
    "PRODUCED_COLUMNS",
    "SPOKEN_REFUSALS",
    "AnswerCitation",
    "AnswerOutcome",
    "GenerationCode",
    "RefusalReason",
]
