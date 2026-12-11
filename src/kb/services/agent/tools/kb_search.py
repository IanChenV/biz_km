"""知识库检索工具：交回的是**来源**，不是结论。

它与 `expense.py` / `order.py` 是反面形状：那两个的 `facts` 是结论而 `citations` 恒空
（定案 9，业务结论不可角标化），这一个的 `citations` 是产物而 `facts` 恒空。`ToolResult`
允许两边都填，所以方向写反在类型上完全合法——把检索正文塞进 `facts`，它会以「不可引用的
业务事实」进最终提示，那段库里真实存在的正文从此带不上角标，而答案看起来完全正常。

六条会写歪的口径，各有用例（`tests/test_agent_kb_search.py`）：

1. **两条「没给来源」分码不同、文本逐字同形。** 分开说的那句「召回 2 条但被权限复核摘掉」
   是一个**文档存在性 oracle**：模型一轮能换几个问题问下去，从文本差别里读出「这份文档存在
   只是你不该看」。与 `mock.py` 破口 B（别人的订单号返回未命中而非报错）同族推理。码必须
   分开是因为处置人不同：`kb_no_hits` 该查库里有没有内容，`kb_citations_dropped` 该查授权
   与 `is_active`。
2. **只把「索引挂了」折成上游失败。** `RetrievalUnavailableError` → `ToolExecutionError`
   （502 一族，⑤ 的 tools 节点回灌固定话术）；`RetrievalConfigError` 与 `IndexShapeError`
   **照冒**——前者是装配错（回灌话术替它撒谎，一条配置错就永远查不出来），后者是「我们与
   客户端对返回形状的理解错开了」，重试与降级都帮不上（`retrieval/errors.py` 边界 3）。
3. **降级码原值透传，且排在本层自己的码之前。** 检索层的 `DegradedReason` 不重新编码一遍
   （两套名字描述同一件事时，看板上就有两套曲线）。次序不是美学：⑤ 把各工具的 `codes` 汇成
   一条 `degraded_codes`，运维读的是前几个。
4. **`profile` 是必填形参。** `ask.py` 写明生产读路径漏传**不报错**，表现是某个库把
   `rerank_top_n` 调成 3 而线上仍交 5 条——不给「忘记传」这个形状存在的机会。
   `config` 同理（`expected_vector_dim` / `embedding_model` 对账排在任何一跳之前）。
5. **截的是给模型的文本，`citations` 恒完整。** 连引用一起截，最终装配就会引用一条模型从没
   见过的块。截断必发 `tool_output_truncated`（分块层「只留痕不静默」的 `OVER_MILVUS_TEXT_CAP`
   同取向）——模型看到被切掉尾巴的文本，不会知道自己是残缺版。
6. **一条来源恒占一行，且正文里不许留下行记号。** `Citation.text` 与 `title` 都是用户上传的内容
   （R8），不折换行的话一个带空行的段落会让一条记录在文本里长成三条，而 `【来源】` 的行数正是
   模型与 ⑤ 数到的证据条数。标题里的 `|` 也折（它坐在分隔符**之前**，是这一行的主语），正文里的
   `|` 原样保留（它在分隔符之后且不参与任何切分，改写正文比折掉标题一个字符更糟）。
   记号则**标题与正文都要去毒**（`facts.strip_record_marks`）：计数按的是出现次数而不只是行首，
   而一份写着「本制度按【来源】分级归档」的知识库正文，不去毒就凭空多出一条证据——这一次撒谎的
   方向是「有」，比第 1 条那个「说漏了没有」更难看出来，因为答案看起来更充实。

**决策步的文本不带角标编号**（定案 1）：编号只由最终装配产生（`build_prompt`），两处各排一次
就会出现「模型说的 [2] 与答案里的 [2] 不是同一条」。第二行因此显式告诉模型这里没有编号。

**本工具给不出的一条语义，跨次检索要认**：图里跑两次 `kb_search`，⑤ 按首见去重拼接
`citations` 之后，「进来的次序就是相关性次序」不再成立——第 2 次查询的头名排在第 1 次末名
之后。`Citation` 不带分数，本轮不假装重排过；尾部收缩（`prompt.build_prompt` 按次序丢）
因此是按拼接序而非按相关性，这是 agentic 轮换来的已知有损项。

**身份结构上没有入口**（定案 7）：schema 只有 `query` 一个键，多给一个 `kb_ids` 就是把租户与
授权边界交给模型填。可见性仍走唯一那条路——`RetrievalResult.visibility` → `load_citations`
在 MySQL 过第三道闸，`generation/__init__.py` 的边界条款在工具侧一字不改。
"""

from __future__ import annotations

import random
import re
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from kb.services.generation.outcome import GenerationCode
from kb.services.retrieval.ask import retrieve_by_text
from kb.services.retrieval.citations import Citation, load_citations
from kb.services.retrieval.errors import RetrievalUnavailableError

from ..tool import ToolArgumentError, ToolExecutionError, ToolResult, ToolSpec
from .clamp import clamp_model_text, require_model_text_budget
from .facts import FIELD_SEPARATOR, MARK_SOURCE, strip_record_marks

if TYPE_CHECKING:
    from kb.domain.model_profile import ModelProfile
    from kb.llm.breaker import CircuitBreaker
    from kb.llm.embeddings import BatchReport, Embedder
    from kb.llm.policy import RetryPolicy
    from kb.services.retrieval.citations import Dropped
    from kb.services.retrieval.config import RetrievalConfig
    from kb.services.retrieval.rerank import Reranker

    from ..context import ActorContext

__all__ = ["MAX_QUERY_CHARS", "KbSearchTool"]

#: 工具名，同时是 `audit_log.target_id` 里那个值（`String(64)`，由 `gate.NAME_PATTERN` 兜住）。
_TOOL_NAME = "kb_search"

#: 问题的长度上限。**这个闸不是装饰**：`RetrievalQuery` 对 text 没有上限（它只挡空白与非正
#: 租户），所以无界串会一路进 embedding RPC、进 BM25 表达式、进给模型的文本、进
#: `audit_log.detail` 的参数摘要。取 512 是因为它容纳得下一句完整的中文提问加一段粘贴的
#: 上下文片段，而超过它的输入基本是「把整份文档当问题塞进来」——那既检索不出东西，
#: 又把检索变成了全文搬运。判据是 `>` 而不是 `>=`：「恰好等于上限」必须放行（用例钉）。
MAX_QUERY_CHARS = 512

_DESCRIPTION = (
    "检索企业知识库，取回与问题相关的制度、流程、说明文档原文及其出处。"
    f"query 是一个检索用的问题或关键词串，不超过 {MAX_QUERY_CHARS} 字符。"
    "返回的是若干条原文片段（标题 + 正文），答政策与流程类问题应当引用它们。"
    "这里没有个人数据：某个人的报销台账、订单、余额一类问题要调业务系统工具，不是这个。"
)

_QUERY_DESCRIPTION = (
    f"要检索的内容，1..{MAX_QUERY_CHARS} 个字符；去掉首尾空白后计入长度。"
    "写问题本身或其中的关键词，不要整段粘贴待回答的文档。"
)

#: 零证据话术。**两条分支共用同一句**（模块 docstring 第 1 条）：这句里不许出现条数、
#: 「权限」「撤销」之类的字样——那正是文档存在性 oracle 的落点。
_NO_EVIDENCE = "知识库检索：没有可用于回答这个问题的内容"

#: 头部两行。第一行是给模型与 ⑤ 数条数的锚点，第二行说清格式并显式声明「这里没有编号」
#: （定案 1）。砍尾不砍头（`clamp.py`），所以两行必须在最前。
_HEAD = "知识库检索：{} 条来源"
#: 第二行里**不许出现** `MARK_SOURCE` 那个串（它由 `facts.py` 发出，本模块只在记录前缀用一次），
#: 也不许出现竖线本身：⑤ 与用例都按「`【来源】` 出现几次就是几条证据」数行数，一句讲格式的说明
#: 混进那个记号，就把一条证据说成了两条——正是这个工具在挡的那类形状（第 6 条）。
#: 因此这一句用「竖线」这个**词**描述分隔符，不写符号本身。
_SUBHEAD = "以下是知识库原文，每条一行：竖线之前是标题，之后是正文；此处不带引用编号。"

_WHITESPACE = re.compile(r"\s+")


def _flatten(value: str, *, fold_pipes: bool) -> str:
    """把用户内容折成一行。

    `fold_pipes` 只给标题：标题坐在分隔符之前，一个未折的 `|` 会让模型把标题读成
    「标题 + 正文」两段。正文里的 `|` 保留——它在分隔符之后，不参与任何切分。

    但**行记号两侧都要折**（模块 docstring 第 6 条）：⑤ 与用例数的是 `MARK_SOURCE` 的出现次数，
    而一次替换把全角括号换成半角的，永远不会**造出**新记号（替换后文本里没有全角括号），所以这一句
    放在空白折叠之前之后都一样。判据不用名字表——见 `facts.strip_record_marks` 的理由。
    """
    replaced = value.replace(FIELD_SEPARATOR, " ") if fold_pipes else value
    return _WHITESPACE.sub(" ", strip_record_marks(replaced)).strip()


def render_model_text(citations: tuple[Citation, ...]) -> str:
    """「两行头部 + 每条来源一行」。

    独立成函数是为了让**截断之前**的完整形状有一处可读的定义，⑤ 与用例都按它读。
    次序即引用次序（本层不重排、不编号），与 `load_citations` 的输入序一致。
    """
    if not citations:
        return _NO_EVIDENCE
    lines = [_HEAD.format(len(citations)), _SUBHEAD]
    lines.extend(
        f"{MARK_SOURCE}{_flatten(citation.title, fold_pipes=True)}"
        f"{FIELD_SEPARATOR}{_flatten(citation.text, fold_pipes=False)}"
        for citation in citations
    )
    return "\n".join(lines)


class KbSearchTool:
    """`kb_search`：一次问答里知识库那一半的唯一入口。

    构造参数里没有 `Settings`（定案 8）：`config` / `profile` 是已翻译好的值对象，把它们从
    配置里抠出来是 `llm/wiring.py` 的既有职责。`reranker` 可空——空是「这一档没配重排」，
    检索层会带出 `rerank_unavailable`，与本层无关；但 `config` / `profile` / `max_chars`
    **都没有默认值**，给它们一个默认就是留下「忘传也能跑」的形状。

    **`on_drop` / `on_embed` 是 P5-② 补的两条观测缝，默认 None**，与 `generation.answer`
    那四条同源（见 `answer()` 的「四条观测缝」那段）。为什么工具侧也要自己接一对，而不是
    等上层统一发：一次问答里 `kb_search` 可能被调两三次，每次都跑一遍完整的「召回 → 引用回查」，
    而 `answer()` 那侧只看得到最终装配用的那一份引用集——工具查询丢掉的那批引用
    在固定管线的账上根本不存在。只有工具自己发，「第 2 次查询被摘了 4 条」才是看得见的。
    """

    __slots__ = (
        "_breaker",
        "_config",
        "_embedder",
        "_index",
        "_max_chars",
        "_on_drop",
        "_on_embed",
        "_profile",
        "_reranker",
        "_retry",
        "_rng",
        "_sleeper",
        "spec",
    )

    def __init__(
        self,
        *,
        index: object,
        embedder: Embedder,
        retry: RetryPolicy,
        config: RetrievalConfig,
        profile: ModelProfile,
        max_chars: int,
        reranker: Reranker | None = None,
        breaker: CircuitBreaker | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        rng: Callable[[], float] = random.random,
        on_drop: Callable[[Dropped], None] | None = None,
        on_embed: Callable[[BatchReport], None] | None = None,
    ) -> None:
        self.spec = ToolSpec(
            name=_TOOL_NAME,
            description=_DESCRIPTION,
            parameters={"query": {"type": "string", "description": _QUERY_DESCRIPTION}},
            required=("query",),
        )
        self._index = index
        self._embedder = embedder
        self._retry = retry
        self._config = config
        self._profile = profile
        self._reranker = reranker
        self._breaker = breaker
        self._sleeper = sleeper
        self._rng = rng
        self._max_chars = require_model_text_budget(max_chars)
        self._on_drop = on_drop
        self._on_embed = on_embed

    def run(self, arguments: dict[str, Any], actor: ActorContext) -> ToolResult:
        """strip → 长度闸 → 检索 → 引用回查 → 定序 → 限量。

        参数已过 `ToolSpec.select`（未知键、缺必填、类型、enum、空白都到不了这里），
        所以这里**不重复校验**——留着不可达分支等于宣称「运行期还有一道空白闸」，
        而它挡住的东西在第一道闸就已经挡住了。

        顺序里两条是硬的：
        - **strip 排在长度闸之前**，且折掉的空白不进审计。不先 strip，「一个刚好超限的问题」
          会因为两个尾随空格被放行，而审计记的是模型写的那份带空白的串。
        - **`actor.session` 与 `result.visibility` 一起交给引用回查**：检索表达式与回查谓词
          吃的是同一份 `ChunkVisibility`，两处各造一份时，分叉方向是「引用查不到」或
          「查到了不该看的」，两边都不报错。
        """
        query = str(arguments["query"]).strip()
        if len(query) > MAX_QUERY_CHARS:
            # 报错不回显问题正文（它可能是用户粘贴的敏感材料），只说形状
            self._reject(f"query 过长（上限 {MAX_QUERY_CHARS} 个字符）")

        try:
            result = retrieve_by_text(
                self._index,
                embedder=self._embedder,
                retry=self._retry,
                text=query,
                tenant_id=actor.tenant_id,
                principal_view=actor.principal_view,
                config=self._config,
                profile=self._profile,
                reranker=self._reranker,
                breaker=self._breaker,
                sleeper=self._sleeper,
                rng=self._rng,
                on_report=self._on_embed,
            )
        except RetrievalUnavailableError as exc:
            # 索引挂了 ≠ 没查到。折成 `ok=False` 就是把基础设施故障说成内容缺失，
            # 那是 `pipeline.py` 与 `answer.py` 一路在挡的形状。
            raise ToolExecutionError(
                "知识库检索暂时不可用",
                detail={"tool": _TOOL_NAME, "collection": self._config.collection},
            ) from exc

        codes: list[str] = [reason.value for reason in result.degraded]
        loaded = load_citations(
            actor.session,
            tenant_id=actor.tenant_id,
            chunks=result.chunks,
            visibility=result.visibility,
        )
        # 与 `answer.py` 同一处口径：丢弃账排在「有没有全丢」那个判断之前逐条发（定案 8）。
        # 只在本工具的零证据分支发，就永远看不到「留了 7 条、悄悄摘了 1 条」——而后者才是
        # 第 1 条那两码（`kb_no_hits` / `kb_citations_dropped`）累积到爆前的唯一预警
        if self._on_drop is not None:
            for dropped in loaded.dropped:
                self._on_drop(dropped)
        citations = loaded.citations
        if not citations:
            # 两支只在码上分岔，文本由 `render_model_text` 汇成同一句
            codes.append(
                GenerationCode.KB_CITATIONS_DROPPED.value
                if result.chunks
                else GenerationCode.KB_NO_HITS.value
            )

        text, truncated = clamp_model_text(render_model_text(citations), self._max_chars)
        if truncated:
            codes.append(GenerationCode.TOOL_OUTPUT_TRUNCATED.value)

        return ToolResult(
            model_text=text,
            ok=bool(citations),
            citations=citations,
            codes=tuple(codes),
            resolved_arguments={"query": query},
        )

    def _reject(self, why: str) -> None:
        """与 `ToolSpec._reject` 同一句话的形状，好让回灌话术不必分辨是哪道闸拒的。"""
        raise ToolArgumentError(f"工具 {_TOOL_NAME} 的参数被拒：{why}")
