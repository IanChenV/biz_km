"""答案的出口形状：与 `qa_message` 的列一一对应，且「口径变了」只有一个真值来源。

本轮**不落库**（落库属 P6），交付的是 1:1 映射到那些列的值对象 + 一条对齐用例
（`tests/test_generation_outcome.py`）。之所以现在就照列形状造，是因为
`db/models/qa.py:QaMessage` 早在 P1 就建好了整套列——**输出契约先于产出它的代码存在**，
本轮的活是把缺口补上，而不是再发明一套形状让 P6 去翻译。

四条会写错的口径：

1. **`is_degraded` 是派生的，不是入参。** 「走了降级模型」与「带任何降级码」说的是同一件事
   （答案口径与正常路径不同），写成两个布尔字段迟早出现「codes 非空而 is_degraded=False」。
   因此本层只有一个真值来源：`degraded_codes`，`is_degraded` 由它加 `refusal_reason` 算出。
2. **`tokens_*` 与 `latency_ms` 用 `None` 表示「没记到」，不是 0。** 流断在半截时写 0 是把
   「上游没回 usage」伪装成「这次调用免费」——而账单对不上时最先被排除的假设正是这个。
3. **`refusal_reason` 非空不等于「没有正文」。** `stream_aborted` 那一档带的是模型**真吐出来
   的半截正文**（`SPOKEN_REFUSALS` 因此只覆盖话术那几条，见 `prompt.refusal_text`）。把两者
   混成一个布尔值，前端就只有「整条丢掉」或「整条当真答案」两个选项。
4. **`trace` 随账交出而不落本层的任何出口。** 它是**派生数据**：不在 `column_values()` 里
   （`qa_message` 没有那一列，归因行住自己的表），也不在 `as_event()` 里（非标量会把整条答案账
   从采集侧顶掉，见 `core/observability.py` 那句「非标量整条拒发」）。它同样**不参与相等判定**——
   一次问答的身份由答案账决定，而榜是逐次检索的读数。「整表清空后问答链一字不变」那条判据
   靠的就是这三句同时成立。

生成层**不产出** `role / session_id / ordinal / tenant_id / created_at`——那是会话与落库层的
职责，本层不知道会话存在（`refusal_reason` 的列宽 `String(64)` 由用例守卫，超了是 MySQL 1406
而不是报错提示；见 `tests/test_generation_outcome.py`）。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from kb.services.retrieval.citations import Citation
    from kb.services.retrieval.trace import RetrievalTrace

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
        "degraded_codes",
        "citations",
        "tokens_input",
        "tokens_output",
        "latency_ms",
    }
)

#: 答案账事件（`observability.EventName.ANSWER`）里**替掉正文列**的读数。
#:
#: 事件键集 = `(PRODUCED_COLUMNS - {content, citations}) | 这个集合`，
#: 由 `tests/test_observability_wiring.py` 双向等值钉住。
#: 两条口径要分开记：
#:
#: - **为什么换掉**：`content` 是答案正文、`citations` 每项带标题——原样进日志就是未脱敏
#:   输出（定案 7）。换成字符数与条数，「这条答案有没有正文」仍可答，正文本身不可答。
#: - **为什么名字不按列名设计**：定案 6 说「事件字段名等于未来列名」，指的正是这一条——
#:   `qa_message` 将来加 `content_chars` / `citations_count` 的读数列时，名字**已经在这里
#:   定过了**，不必再改事件名（改事件名 = 清空采集侧那个查询维度）。
#:   反过来 `degraded_codes` 用的是**列名本身**（`0004_qa_degraded_codes` 之前它没有列，
#:   P4 记的那条「已认的有损项」到此销账），不是我们另起的一个日志口径。
#: - **不含 `estimated_prompt_tokens`**：它明写「不落列」，进事件就等于给一个不打算持久化的
#:   数留下历史查询面。
EVENT_READOUT_COLUMNS: frozenset[str] = frozenset(
    {
        "content_chars",
        "citations_count",
        "degraded_codes",
        "degraded_count",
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
    #: 业务工具到配额/预算用尽仍没答上来，而**知识库那半边是好用的**。与 `MODEL_EXHAUSTED`
    #: 同一族：交出已收集的来源，只说这一部分确认不了。反面是把它折进
    #: `NO_RELEVANT_SOURCES`——那是把「内部系统没回」说成「知识库里没有」，处置人完全不同
    #: （前者查工具与网关，后者查知识库内容）
    TOOL_QUERIES_UNRESOLVED = "tool_queries_unresolved"


#: 这些码下 `content` 是我们写的**话术**；`stream_aborted` 刻意不在其中。
#: 分开的理由是渲染责任不同：话术可以直接整条展示，半截正文必须同时给出「已中断」的标记，
#: 否则用户会以为那就是完整答案。
SPOKEN_REFUSALS: frozenset[RefusalReason] = frozenset(
    {
        RefusalReason.NO_RELEVANT_SOURCES,
        RefusalReason.ALL_CITATIONS_DROPPED,
        RefusalReason.CONTEXT_OVERFLOW,
        RefusalReason.MODEL_EXHAUSTED,
        RefusalReason.TOOL_QUERIES_UNRESOLVED,
    }
)


class GenerationCode(StrEnum):
    """生成层自己追加的降级证据。

    检索层的 `DegradedReason` 原值**直接透传**进 `degraded_codes`（本层不重新编码一遍——
    两套名字描述同一件事时，看板上就会有两套口径的曲线）。这里只放检索层不可能知道的事实：
    模型换了、上下文被裁了、正文里有指向不存在来源的角标，以及 Agentic 轮的工具与业务事实
    （被拒的参数、被截的输出、假数据、丢掉的结论）。
    """

    #: 实际跑通的模型不是链首。`QaMessage.model != requested_model` 是同一事实的另一面，
    #: 但那一面对下游不可见（两列都可能为 None），所以降级证据必须另有一条码
    MODEL_FALLBACK = "model_fallback"
    #: 至少一条来源被预算挤掉。与 `context_overflow` 的区别是「还有来源」
    CONTEXT_SHRUNK = "context_shrunk"
    #: 正文里出现了 `1..来源数` 之外的角标。见模块 docstring 第 3 条下方那段
    CITATION_MARKER_DANGLING = "citation_marker_dangling"

    # ---- Agentic 轮：工具与业务事实的证据（`tests/test_generation_outcome.py` 按字面量钉清单）
    # 计划正文在 ③ 段写「加 6 条」、定案 14 写「由 6 条增到 8 条」，两处都不与逐字名单相符
    # （逐字并集是 3 + 8 = 11）。这里以**名单**为准：计数是笔误，名单才是被用例钉住的责任面。
    # ④ 又补了两条知识库侧的（3 + 8 + 2 = 13），理由写在下面那两条的注释里。

    #: 工具没跑成（网关报错 / 熔断 / 被拒执行）。与 `MODEL_EXHAUSTED` 不同侧：模型是好的，
    #: 缺的是证据；答案照出，但要标明这一部分没被内部系统确认
    TOOL_UNAVAILABLE = "tool_unavailable"
    #: 工具那一跳的**墙钟到点**（`llm/tool_attempt.py` 的协作式超时）。与上面那条、以及下面的
    #: `STEPS_EXHAUSTED` **三码分立，不可互顶**（规矩 10）：`tool_unavailable` 说「上游回了个错」
    #: （处置人查网关日志），`tool_timed_out` 说「上游没回，我们不等了」（处置人调
    #: `agent_tool_timeout_seconds` 或查那条 RPC 的传输超时），`steps_exhausted` 说「我们自己
    #: 收尾的」（处置人调 `agent_max_tool_calls`）。顶替成任何一个都会把人支到错的旋钮前。
    #: 它也是「一次挂起的工具是否真被打断」的唯一对外读数——协作式超时抢不动线程，
    #: 但到点后这一格在账上，不在账上就是一次静默的挂起
    TOOL_TIMED_OUT = "tool_timed_out"
    #: 模型给的参数没过闸（未知键、格式不对）。回灌的是固定话术，不是上游原文
    TOOL_ARGUMENTS_REJECTED = "tool_arguments_rejected"
    #: 工具**给模型的文本**被截断（`agent_tool_result_max_chars`）。模型没看全
    TOOL_OUTPUT_TRUNCATED = "tool_output_truncated"
    #: 同一轮里出现了 `(tool, args)` 相同的调用。不拦就是白烧一次配额与一次上游
    DUPLICATE_TOOL_CALL = "duplicate_tool_call"
    #: 走到配额/墙钟上限仍未凑够证据，用已收到的东西作答
    STEPS_EXHAUSTED = "steps_exhausted"
    #: 业务数据来自 mock 网关（定案 11）。**误接演示数据的唯一运行时读数**：真网关不产这个码
    BUSINESS_DATA_SIMULATED = "business_data_simulated"
    #: 事实段在**工具侧**就被 `agent_facts_max_chars` 截过——是我们自己丢了结论的行
    FACTS_TRUNCATED = "facts_truncated"
    #: 事实段在 **prompt 预算**下被挤掉（`build_prompt` 的 `dropped_facts`）。与上一条是两个闸、
    #: 两个旋钮，合成一个码就等于告诉运维「有个地方被截了，你自己猜哪个」
    FACTS_DROPPED = "facts_dropped"

    # ---- 知识库工具的两条「这条路没给证据」。为什么不复用 `RefusalReason` 的两条同义值：
    # 那两个是**整条答案的裁决**（落 `qa_message.refusal_reason`），这两条只是**一个工具的产出**
    # ——图还要继续跑，另外两个工具可能正好给得出答案。同串进两列就是同一个字符串指两件事。
    # 两条也**不合并**：零命中该查库里有没有内容，命中全被摘该查授权与 `is_active`，处置人不同。

    #: `kb_search` 一次查询零命中。与 `TOOL_UNAVAILABLE` 相反：索引好好的，是内容对不上
    KB_NO_HITS = "kb_no_hits"
    #: `kb_search` 召回了，但引用回查把每一条都摘掉（MySQL 说这些行不该被看见）。
    #: 索引与库不一致的形状，见 `retrieval/citations.py` 的第三道闸
    KB_CITATIONS_DROPPED = "kb_citations_dropped"

    # ---- 记忆甲 L0（会话历史回灌）的两条。为什么单起而不复用上面任何一条：`context_shrunk`
    # 说的是**来源**被挤（旋钮 `rerank_top_n`），`facts_dropped` 说的是**结论行**被挤
    # （旋钮 `agent_facts_max_chars`），这两条说的是**旧轮次**。三种「被挤掉」的处置人看的
    # 是三个不同的数，顶替成任何一个都会把人支到错的旋钮前（规矩 10）。

    #: 至少一轮会话历史一条都没进提示（`build_prompt` 的 `dropped_history`）。
    #: 这一格在场而 `history_truncated` 不在场时，本轮的上下文形状**等于没有记忆**
    #: ——「关联性为 0」在库里留下痕迹的唯一去处
    HISTORY_DROPPED = "history_dropped"
    #: 兜底进场的那一轮被我们截过尾（`clipped_history`）。模型看到的是半截旧答案 +
    #: 一枚省略标记；与上一条**两回事**：那条是没给，这条是给了一半
    HISTORY_TRUNCATED = "history_truncated"

    # ---- MCP 那一跳的「没发生」（P8 第三轮 任务 6）。它与上面三枚工具码**不同轴**，因此不并入
    # 任何一枚：那三枚说的是「某一跳有结果」（报错 / 到点 / 我们自己收尾），这一枚说的是
    # 「那一跳根本没发生」——配置里声明了这台 server 而它没连上，于是
    # `AGENT_MCP_ALLOWED_TOOLS` 里以它开头的那 N 行**全部空转**，模型连「有这枚工具」都不知道。
    # 处置人也换一个：`tool_unavailable` 查网关日志，这一枚查 `AGENT_MCP_SERVERS` 与那台进程。
    # 顶替的代价正是规矩 10 反对的形状——把「压根没接上」画进「接上了但上游报错」那条曲线，
    # 而后者是运维唯一还能从工具账里翻页核对的码（`rules/agent.md`「两闸两码」同族）。

    #: 本轮有一台声明的 MCP server 没交回工具（`verdict` 是 `unreachable` 或 `gate_rejected`，
    #: 见 `services/mcp/ledger.py`）。**不按「非 connected」判**：`connected` 而一枚工具都没被
    #: allowlist 放行是一台**正常**的 server 照运维那行配置办事，不是降级——那一格的答案在
    #: `unused`。它也不说「答案错了」，只说「这一轮的工具集比配置里声明的少」
    MCP_SERVER_UNAVAILABLE = "mcp_server_unavailable"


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
    #: 这一次检索的四档名次快照（在线归因的输入，`services/retrieval/trace.py`）。
    #: 可空：agent 那条链的证据来自工具调用而不是 `retrieve`，它压根没有榜可交。
    #: 三件事一起成立才构成本层的口径——**不落列、不进事件、不参与相等**（模块口径 4），
    #: 所以它带 `compare=False` 而不是随手抄一个默认值。
    trace: RetrievalTrace | None = field(default=None, compare=False)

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
            # 与 `citations` 同一形状纪律：列是 JSON，元组在 pymysql 的编码器里不是合法输入。
            # 空时落 `[]` 不是 `None`——`as_row` 侧的口径见 `db/models/qa.py` 的列注释。
            "degraded_codes": list(self.degraded_codes),
            "citations": [citation.as_row() for citation in self.citations],
            "tokens_input": self.tokens_input,
            "tokens_output": self.tokens_output,
            "latency_ms": self.latency_ms,
        }

    def as_event(self) -> Mapping[str, object]:
        """`answer` 事件的投影：标量列同名，正文列换读数（见 `EVENT_READOUT_COLUMNS`）。

        与 `column_values()` 是**同一个对象的两个投影**，不是一个抄另一个——两者都从
        `self` 现算，所以「日志口径与库口径两个真值」那种分叉在结构上不存在。
        两处仍有刻意的差异，别当成 bug 去统一：

        - `requested_model` 这里**不做 `or None`**。列里把空串收成 NULL 是「这列没值」，
          而事件里空串说的是「没走降级链」这个事实本身；更重要的是 P6 落库要读的是
          `column_values()`，不是日志行。
        - `degraded_codes` 是逗号串而不是 list：`emit` 只吃标量，list 会让整条答案账被拒发。
          逐码成行属定案 8 的「分布」，而降级码**不是一份分布**，是一条答案的属性集合。

        `degraded_codes` 空时是空串而不是 `None`：这一列永远知道答案（不像 `tokens_*`
        有「上游没回」那种真未知），空串说的是「确实一个都没有」，与 `is_degraded=False`
        自洽；`None` 在采集侧与「这列没写」同形。
        """
        return {
            "content_chars": len(self.content),
            "model": self.model,
            "requested_model": self.requested_model,
            "is_degraded": self.is_degraded,
            "refusal_reason": self.refusal_reason.value if self.refusal_reason else None,
            "citations_count": len(self.citations),
            "tokens_input": self.tokens_input,
            "tokens_output": self.tokens_output,
            "latency_ms": self.latency_ms,
            "degraded_codes": ",".join(self.degraded_codes),
            "degraded_count": len(self.degraded_codes),
        }


__all__ = [
    "EVENT_READOUT_COLUMNS",
    "PRODUCED_COLUMNS",
    "SPOKEN_REFUSALS",
    "AnswerCitation",
    "AnswerOutcome",
    "GenerationCode",
    "RefusalReason",
]
