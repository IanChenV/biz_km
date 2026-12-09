"""重排通路：DashScope 原生 `rerank` 的装配、重试环，以及「200 但什么都没回」的唯一探测器。

放在 `llm/` 而不是 `services/retrieval/`：本模块回答的是「这个供应商怎么问、问失败算什么、
问成了但说的不是真话怎么办」，而 `services/retrieval/rerank.py` 回答的是「这批下标能不能信、
不信怎么退回融合序」。前者是供应商语义（与 `embeddings.py` / `chat.py` 同层），后者是排序口径。
`llm/` 从不 import `services/`（实测只有 `..core.errors` 与 `..domain.model_profile` 两条出边），
所以 `RerankHit` 的**定义**必须在这儿，retrieval 侧 re-export。反过来的那条边已经存在
（`services/retrieval/ask.py` import `kb.llm.*`），因此 `Reranker` 协议留在 retrieval 侧、
**只有一份**——本模块的 `BailianReranker` 靠结构匹配它，由 `rerank_visible` 的用例与 mypy 同时核。

六条会写错的口径：

1. **空判决必须报错，不能当「模型认为没有相关的」。** 实测五种漂移形状（无 `output`、
   `output` 是标量、`results` 缺省或为 `null`、`results` 是空表）都被 SDK 解析成
   `results=[]` 且 `is_error=False`——它**不抛**。顺着 `rerank_visible` 下去是「零条 +
   `RERANK_TRIMMED`」，生成层据此拒答：一次基础设施故障伪装成「知识库里没有问题答案」。
   抛错的代价只是退回融合序（排序差一点），而猜错的代价是把可用内容判成无答案。
2. **校验在环**外**，与 `embeddings.py` 第 3 条同一 doctrine**：重试一次空判决只会再拿一次
   同样的空判决，还会把 `max_attempts` 烧光。所以 `rerank()` 的结构是
   「形状守卫 → 环 → 判决核对」。
3. **SDK 自带 `max_retries=2` 与 `timeout=300.0`**（实测 `transport/http.py:37`、
   `_config.py:79`）都在客户端层，所以**客户端层与每一跳各关一次**：不关就是与 `run_call`
   叠成 3x3 捶上游，且重试发生在环内——熔断只看得见最后一跳，`CallReport` 也在骗人。
   两层谁覆盖谁在 SDK 里没有公开契约（实测 2.1.5 只删任一处仍不发第二发），因此**两处都是
   守卫而不是冗余**：`test_the_sdk_does_not_retry_underneath_us` 只在两处同时被删时才红。
   **timeout 传的是 `httpx.Timeout` 而不是裸 float**：客户端级 float 会被 `_resolve_timeout`
   展开成 `Timeout(value, connect=5.0)`（`transport/http.py:63-71`），但 per-call 那条路径走
   `resolve_timeout` 后**原样透传**（`_options.py:139-146` + `http.py:391`），裸 float 交给我们
   注入的 httpx client 后四段一起变成 read 的值——**connect 被顺带放宽**，一次端点不可达要等满
   整个读预算才失败。所以我们自己拼形状，把 connect 钉住，不指望 SDK 那层展开。
4. **base_url 必须显式传，且不能复用 `Settings.dashscope_base_url`。** Settings 无 env_prefix，
   它读的正是 SDK 也读的 `DASHSCOPE_BASE_URL`（实测 `_config.py:127` + 一条真 URL）；
   部署侧导出它是正常操作，一导出，compatible-mode 的地址就会被拼在 `/services/rerank/...`
   前面（那条路要的是 `/api/v1`）。两个 base 不是一回事，各一个键。
5. **空 key 的守卫是无条件的**，不像 `BailianEmbedder(client=...)` 那样被注入替身豁免：
   那里注入的是 SDK 客户端（整条凭据链一起换掉），这里注入的只是传输层，`Authorization`
   仍然由 SDK 从我们给的 `api_key` 拼。实测空 key 时 SDK **照发请求但不带该头**，
   于是「没配凭据」的下场是每次重排一发匿名请求 + 一个 401，看起来像凭据被吊销。
6. **触网前的形状错抛裸 `ValueError`/`TypeError`，且不进环。** 实测 `query=""` 与
   `documents=[]` 让 SDK 抛的是**裸 `ValueError`**（零跳，不属 `DashScopeError` 家族）——
   它落在 `run_call` 里会被分类成 `UNKNOWN` 再包成 `ModelCallError`（502「模型没跑成」），
   而那是调用方的 bug。本层自己先挡，异常类型与「没发过请求」都保得住。

**不参与降级链**：`ModelProfile` 刻意没有 `fallback_rerank_model`。重排失败已经有融合序兜底
（`RERANK_FAILED`），换模型重来只是把一次排序退化变成两次 RPC。因此链恒为 `(spec.model,)`，
由 `rerank_spec_from_profile` 从档位取模型——档位是它的唯一真值来源。

**分类不在本模块**：`run_call` 内部已经过 `classify.classify_exception`。这里再判一次状态码
就是两套口径，而 rerank 的 `status_code` 在成功时是 `None`、在业务错误时被硬编码成 `200`
（实测），按码判尤其容易写错。由 `tests/test_llm_rerank.py` 按 AST 钉住。
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from ..core.errors import UpstreamError
from .breaker import CircuitBreaker
from .call import CallChain, CallReport, run_call
from .policy import RetryPolicy

#: 连接段的预算，与 `rerank_timeout_seconds` 各管一件事。取 5.0 是为了**跟住 SDK 自己的口径**
#: （实测 `transport.DEFAULT_CONNECT_TIMEOUT`）：改 `rerank_timeout_seconds` 只该动
#: read/write/pool，不该顺带把「端点不可达」的判定推迟到读预算耗尽。不 import 那个常量：
#: 它在 SDK 的私有模块里，随版本漂移时我们要的是「这里有个数、且它被用例钉着」，
#: 不是静默跟着换。
_CONNECT_SECONDS = 5.0


@dataclass(frozen=True)
class RerankHit:
    """重排服务的一条返回：候选列表里的**下标** + 相关性分。

    定义在 `llm/` 是因为它是供应商回来说的东西；`services/retrieval/rerank.py` re-export 它，
    调用点的名字与 import 路径都不变。**两套同名类不会让 mypy 之外的任何测试变红**
    （构造参数一模一样），但 `isinstance` 与替身互换会静默失效——所以那条同一性有用例钉着。

    构造期不校验，且装饰器刻意与挪过来之前**逐字相同**（`frozen=True`，无 `slots`）：
    信任判定（下标越界 / 重复 / 分值非有限）属于检索层，在值对象里就抛的话，
    校验失败会变成 500 而不是一条带 `RERANK_UNTRUSTED` 的可用答案。
    """

    index: int
    score: float


@dataclass(frozen=True, slots=True)
class RerankSpec:
    """一次重排的传输形状。

    只有模型与单次超时两个字段，与 `EmbeddingSpec` 的四个字段不是一回事：批大小对重排没有意义
    （一次 RPC 就带全部候选），最终条数 `top_n` 是**每次调用的参数**而不是部署配置——它由
    `RetrievalConfig.rerank_top_n` 经档位覆盖算出，塞进 spec 就有两个来源。
    """

    model: str
    timeout_seconds: float

    def __post_init__(self) -> None:
        if not self.model.strip():
            raise ValueError("Rerank 模型名不能为空")
        if any(character.isspace() for character in self.model):
            raise ValueError("Rerank 模型名含空白，通常是配置里多打了空格")
        if self.timeout_seconds <= 0:
            raise ValueError(f"单次请求超时必须为正数，收到 {self.timeout_seconds}")


class RerankResponseError(UpstreamError):
    """上游回了一个「成功」的空判决集。

    与 `ModelCallError` 分开是有意的：后者是「这次没跑成」，进熔断与重试语义；这一类是
    「跑成了但说的不是真话」，重试它只会再拿一次同样的空判决。`detail` 只放计数与模型名——
    候选正文不进，它们会跟着日志出去。

    检索侧 `except Exception` 会把它折成 `DegradedReason.RERANK_FAILED`，**不是**
    `RERANK_TRIMMED`：后者意味着「模型只认可这么几条」，前者才是「这次重排没拿到结论」。
    两条的处置人不同（前者查上游健康度，后者查知识库内容），别在调用点合并。
    """

    code = "rerank_response_invalid"


class BailianReranker:
    """百炼原生 rerank 的重排器，满足 `services/retrieval/rerank.py:Reranker`。

    重试环在**内部**：`Reranker.rerank` 的签名由检索层定死（多一个 `chain=` 参数就等于
    要求每个调用点都会拼链），而重排只有一条链——`CallChain((spec.model,))`。
    所以 `retry` / `breaker` / `sleeper` / `rng` / `on_report` 全在构造期给，
    与 `build_embed_handler` 把 Settings 翻成标量再注入同一口径。

    `http_client=` 是测试接缝，注入的是 **httpx 层**（不是 SDK 客户端）：实测这样
    URL 拼装、body 构造、`Bearer` 头、重试环、状态码 → 异常映射、pydantic 解析全在真跑，
    只有最后一跳是假的。它比 `chat.py` 的接缝多验一层，也因此带来一个坑——
    SDK 在「注入了 http_client 且没给 client 级 timeout」时会**完全不传 timeout**，
    让替身自己的超时说话。所以本类每次调用都显式传 `timeout=`，用例断的是
    真到达 `build_request` 的那个值，不是构造参数。

    **不暴露 `spec` 属性**：`Reranker` 协议里没有它，全仓也没有读「这个重排器是哪个模型」的
    调用点（`QaMessage` 不记重排模型）。挂着只会让人以为协议要求它——那正是本协议只留一份
    的理由。装配点手里的本来就是它自己递进来的那个 `RerankSpec`。
    """

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        spec: RerankSpec,
        retry: RetryPolicy,
        breaker: CircuitBreaker | None = None,
        http_client: httpx.Client | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        rng: Callable[[], float] = random.random,
        on_report: Callable[[CallReport], None] | None = None,
    ) -> None:
        if not base_url.strip():
            raise ValueError("base_url 不能为空（重排要的是原生 /api/v1，不是 compatible-mode）")
        if not api_key.strip():
            raise RuntimeError("DASHSCOPE_API_KEY is not configured")
        self._spec = spec
        self._retry = retry
        self._breaker = breaker
        self._sleeper = sleeper
        self._rng = rng
        self._on_report = on_report
        self._chain = CallChain((spec.model,))
        self._client = _native_client(
            api_key=api_key,
            base_url=base_url.strip(),
            http_client=http_client,
        )

    def rerank(
        self, *, query: str, documents: tuple[str, ...], top_n: int
    ) -> tuple[RerankHit, ...]:
        """候选正文进、下标 + 分值出，顺序按上游给的原样交出去。

        不重排、不截断、不补位：`rerank_visible` 的破并列规则（同分按候选位置）依赖
        「上游顺序」这个输入，而补位会让「分数更高的排在后面」成为可能。
        """
        text = _as_query(query)
        items = _as_documents(documents)
        if top_n < 1:
            raise ValueError(f"top_n 必须为正整数，收到 {top_n}")
        hits = run_call(
            lambda _model: self._one_call(text, items, top_n),
            chain=self._chain,
            retry=self._retry,
            breaker=self._breaker,
            sleeper=self._sleeper,
            rng=self._rng,
            on_report=self._on_report,
        )
        return _verified(hits, spec=self._spec, requested=len(items))

    def _one_call(
        self, query: str, documents: tuple[str, ...], top_n: int
    ) -> tuple[RerankHit, ...]:
        """一跳。`max_retries=0` 与 `timeout=` 都是 per-call 的（口径 3）。"""
        response = self._client.rerank.create(
            model=self._spec.model,
            query=query,
            documents=list(documents),
            top_n=top_n,
            timeout=httpx.Timeout(self._spec.timeout_seconds, connect=_CONNECT_SECONDS),
            max_retries=0,
        )
        return tuple(
            RerankHit(index=hit.index, score=hit.relevance_score) for hit in response.results
        )


def _native_client(*, api_key: str, base_url: str, http_client: httpx.Client | None) -> Any:
    """构造 SDK 客户端。`max_retries=0` 在客户端层再关一遍（口径 3 的双保险）。

    不传 workspace：实测缺它只有一条 UserWarning，走的是共享网关。传了反而会把请求改到
    workspace 域上去——那是部署拓扑决定，不是本层该替运维做的决定。
    """
    import dashscope

    return dashscope.Client(
        api_key=api_key,
        base_url=base_url,
        http_client=http_client,
        max_retries=0,
    )


def _as_query(query: str) -> str:
    """空 query 在触网前挡（口径 6）。**不 strip 后外发**：改用户的问题不是本层的职权。"""
    if isinstance(query, str | bytes) and not query.strip():
        raise ValueError("query 不能为空")
    if not isinstance(query, str):
        raise TypeError(f"query 应为字符串，收到 {type(query).__name__}")
    return query


def _as_documents(documents: Sequence[str]) -> tuple[str, ...]:
    """入参归一，与 `embeddings._as_texts` 同一族守卫。

    裸串必须拦：`tuple("甲乙丙")` 得到三条「字符」，下标照样合法、形状照样自洽，
    于是每条评分都安在错的那段正文上，而且**没人看得出来**。
    空集同样必须拦：实测 SDK 抛裸 `ValueError`（零跳），但那已经在环的门上了。
    """
    if isinstance(documents, str | bytes):
        raise TypeError("documents 应为字符串序列，不能直接传一个串")
    items = tuple(documents)
    if not items:
        raise ValueError("documents 至少需要一条候选正文")
    for position, item in enumerate(items, start=1):
        if not isinstance(item, str):
            raise TypeError(f"第 {position} 条候选正文应为字符串，收到 {type(item).__name__}")
    return items


def _verified(
    hits: tuple[RerankHit, ...], *, spec: RerankSpec, requested: int
) -> tuple[RerankHit, ...]:
    """环**外**的判决核对：只问「上游到底答没答」。

    刻意不核对条数与 `top_n` 的关系：服务端会不会少回（以及上限是多少）本机无凭据未实测，
    拿一个没量过的数当闸门，只会把正常响应判成故障。下标的合法性、分值的有限性也不在这儿判
    ——那是「响应的可不可信」，属检索层（`_response_is_trusted`）。
    """
    if not hits:
        raise RerankResponseError(
            f"Rerank 模型 {spec.model} 回了零条判决，请求了 {requested} 条候选",
            detail={
                "reason": "空判决集",
                "model": spec.model,
                "requested_count": requested,
                "received_count": 0,
            },
        )
    return hits


__all__ = [
    "BailianReranker",
    "RerankHit",
    "RerankResponseError",
    "RerankSpec",
]
