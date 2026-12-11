"""Embedding 通路：切批、按批重试、以及「上游回了对不上」的唯一探测器。

放这里而不是放进 `services/indexing`：`llm/` 是供应商语义的家（`policy` / `breaker` /
`call` / `classify` 都在这一层），而入库层只该问「这批正文的向量是什么」，不该知道
compatible-mode 的批是按 `chunk_size` 切的。同样，`workers/` 也不该自己拼 `OpenAIEmbeddings`
——那会把凭据口径散到 worker 进程里。

四条会写错的口径：

1. **切批口径只有一份。** `OpenAIEmbeddings` 自己按 `chunk_size` 切（默认 1000），
   本模块按 `spec.batch_size` 切。两者不对齐的话，一次 `run_call` 就罩住五次 HTTP：
   「一批失败只重一批」变成「一批失败重跑整版」，费用与耗时同时翻倍。因此构造时
   `chunk_size=spec.batch_size`，而 `embed_batches` 每批恰好对应一次请求。
2. **`max_retries=0`、`check_embedding_ctx_length=False` 是硬要求。** 前者不关就与
   `call.py` 的执行器叠成 3x3 次捶上游；后者默认那条走 `_get_len_safe_embeddings`——
   它按 token 再切一遍（第二套切分口径）、依赖 tiktoken 的模型表（compatible-mode 的
   模型名不在表里），并且把「我们请求的批」与「实际发出的请求」脱钩。
3. **返回形状在这里校验，且校验在重试环之外。** compatible-mode 在配置错误时可能回
   200 + 空向量（CLAUDE.md 已记），那是**这一层唯一的探测器**。校验放进 `run_call` 里
   会被 `classify_exception` 判成 `UNKNOWN` 再包成 `model_call_failed`，错误码就追不回
   「上游说的对不上」这个含义；放在环外则原样上抛。
4. **没有降级链。** 换 embedding 模型等于换语义空间，旧向量不会报错、只会静默失效，
   所以 `ModelProfile` 刻意不含 embedding（CLAUDE.md「模型接入」）。本层把它变成结构：
   传进来的链必须恰好是 `spec.model` 一个模型，否则**构造不出来**。理由还有一层——
   `run_call` 把当前模型名传给 `call(model)`，而 embedder 只会打自己那一个模型，
   允许多模型链等于允许「日志说降级到了 B，实际请求的是 A」。

公开入口有两个，**循环体只有一个**：`embed_batches` 是「整串正文」的形状（检索/离线批量），
`embed_batch` 是「一批」的形状（入库编排要算完一批就写一批）。前者逐批调后者，所以第 1 条与
第 3 条只有一处落地；要是写成两份循环，「校验在环外」与「错误文本带批号」就会分叉，
表现是同一种上游故障从两个入口报出两种码。`embed_batch` 另带一条自己的守卫：
入参超过 `spec.batch_size` 直接拒（`ValueError`）——超限不会在别处炸，只会让一次 `run_call`
罩住好几跳 HTTP，把第 1 条想避免的「一批失败重跑整版」换个写法重新请回来。

`EmbeddingSpec` 里**没有** `max_attempts`：重试预算已经住在 `RetryPolicy` 里，抄一份进来
就有两个数会漂移（`wiring.py` 是两个字段各自的唯一生产者）。

错误文本按 `call.py` 第 7 条写：`message` 会进 HTTP 响应体与 `ingest_job.last_error`，
所以只有计数、维度与批次编号，不带正文、不带向量、不带凭据。
"""

from __future__ import annotations

import math
import numbers
import random
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from langchain_openai import OpenAIEmbeddings

from ..core.errors import UpstreamError
from .breaker import CircuitBreaker
from .call import CallChain, CallReport, ModelCallError, run_call
from .policy import RetryPolicy

#: 一条向量的不可变形状。用 tuple 是为了让「写进索引的那份」与「校验过的那份」是同一个对象。
Vector = tuple[float, ...]


@dataclass(frozen=True, slots=True)
class EmbeddingSpec:
    """一次向量作业的传输形状。字段全是必填：这里没有「Defaults 与实际不一致」的位置。

    `dim` 是**声明值**，不是探测值——探针脚本量到的实际维度要写回 `Settings`，
    而本层的职责是「回来的每条向量长度必须等于它」，所以它同时是校验谓词。
    """

    model: str
    dim: int
    batch_size: int
    timeout_seconds: float

    def __post_init__(self) -> None:
        if not self.model.strip():
            raise ValueError("Embedding 模型名不能为空")
        if any(character.isspace() for character in self.model):
            # 带空白的模型名会一路打到供应商才 400，白烧一次往返与一整份重试预算
            raise ValueError("Embedding 模型名含空白，通常是配置里多打了空格")
        if self.dim < 1:
            raise ValueError(f"向量维度必须为正整数，收到 {self.dim}")
        if self.batch_size < 1:
            raise ValueError(f"批大小必须为正整数，收到 {self.batch_size}")
        if self.timeout_seconds <= 0:
            raise ValueError(f"单次请求超时必须为正数，收到 {self.timeout_seconds}")


class Embedder(Protocol):
    """「给一批正文，回一批向量」，并且知道自己打的是哪个模型、多少维。

    返回类型刻意宽松（`Sequence[object]`）：这一层要能容纳假实现与第三方 SDK 的原始返回，
    而形状由 `embed_batches` / `embed_batch` 校验。协议收紧成 `tuple[Vector, ...]` 只会让
    桩件在构造期就编译不过，而**坏形状正是需要被抓住的那个错误**。

    `spec` 是**必填成员**，不是可选装饰：编排层要用它对账——写进索引的 `embedding_model`
    列说的是一个模型、`dense` 却是另一个模型算的，这种行不报错，只会让召回静默变差
    （CLAUDE.md「模型接入」：全系统只有一套向量口径）。对账点不在本层：这里的 `spec` 是
    调用方声明的**期望**，`embedder.spec` 是被调方的**自述**，两个只有编排层同时拿得到
    （`services/indexing/vectorize.py`）。本层直接读它、不用 `getattr` 试探——探一下就把
    「没声明」降级成了「跳过检查」。
    """

    @property
    def spec(self) -> EmbeddingSpec: ...

    def embed(self, texts: Sequence[str]) -> Sequence[object]: ...


class BailianEmbedder:
    """百炼 compatible-mode 的 Embedding 客户端（本轮改判后的唯一通路）。

    `client=` 是测试接缝：`OpenAIEmbeddings.validate_environment` 见到已存在的 client
    就原样保留，于是真切批与真参数拼装都在跑，只有最后一跳 HTTP 是假的。
    """

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        spec: EmbeddingSpec,
        client: Any | None = None,
    ) -> None:
        if not base_url.strip():
            raise ValueError("base_url 不能为空（要带上 compatible-mode 的 /v1 前缀）")
        if client is None and not api_key.strip():
            # 与 `Settings.require_dashscope_key()` 同一形状。不这样挡的话
            # `OpenAIEmbeddings` 会把 client 留成 None，到第一跳才报
            # "Sync client is not available"——那句话把「没配凭据」说成「SDK 坏了」。
            raise RuntimeError("DASHSCOPE_API_KEY is not configured")
        self._spec = spec
        self._embeddings = OpenAIEmbeddings(
            model=spec.model,
            dimensions=spec.dim,
            openai_api_base=base_url,
            openai_api_key=api_key,
            request_timeout=spec.timeout_seconds,
            chunk_size=spec.batch_size,
            max_retries=0,
            check_embedding_ctx_length=False,
            client=client,
        )

    @property
    def spec(self) -> EmbeddingSpec:
        return self._spec

    def embed(self, texts: Sequence[str]) -> Sequence[object]:
        # 这里只做「变成不可变形状」，不做校验：校验要在重试环之外（模块 docstring 第 3 条）
        return tuple(tuple(vector) for vector in self._embeddings.embed_documents(list(texts)))


class EmbeddingResponseError(UpstreamError):
    """上游回的东西对不上：条数、维度，或值不是有限数字。

    与 `ModelCallError` 分开是有意的：后者是「这个模型这次没跑成」，进熔断与降级语义；
    这一类是「跑成了但说的不是真话」，重试它只会再拿一次同样的假答案。
    `detail` 只放计数与维度——正文与向量值不进，它们可能进日志。
    """

    code = "embedding_response_invalid"


@dataclass(frozen=True, slots=True)
class BatchReport:
    """一批的账目。`call` 是执行器发的原始报告，批号由本层补上。

    执行器不知道「这是第几批」——它的单位是一次调用。少了 `batch_index`，一条
    「第 3 批限流两次」与「第 1 批限流两次」在日志里长得一模一样。
    """

    batch_index: int
    batch_size: int
    call: CallReport

    def as_event(self) -> Mapping[str, object]:
        """`embed_batch` 事件的投影：**摊平**批号与那一跳的调用账。

        不嵌 `call` 子对象——`emit` 只吃标量，一个 dict 值会让整条事件被拒发
        （`non_scalar_field`），那批 embedding 的账就永远不在日志里。
        也不追加一条 `model_call`：一次批内调用发两行，「跑了几次上游」就有了两个数，
        而这两个数在采集端对不上任何一方的口径。**每批恰好一条**。
        """
        return {
            "batch_index": self.batch_index,
            "batch_size": self.batch_size,
            **self.call.as_event(),
        }


def batch_of(texts: Sequence[str], size: int) -> tuple[tuple[str, ...], ...]:
    """按 `size` 切批，保持顺序，空输入给零批。

    「空输入给零批」而不是「一批空」：后者会让下游真发一次 `input=[]` 的请求，
    而供应商对空输入的回包形状本机未测——拿一个没测过的形状当事实不值。
    """
    if size < 1:
        raise ValueError(f"批大小必须为正整数，收到 {size}")
    items = _as_texts(texts)
    return tuple(items[start : start + size] for start in range(0, len(items), size))


def embed_batches(
    texts: Sequence[str],
    *,
    spec: EmbeddingSpec,
    embedder: Embedder,
    retry: RetryPolicy,
    chain: CallChain | None = None,
    breaker: CircuitBreaker | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    rng: Callable[[], float] = random.random,
    on_report: Callable[[BatchReport], None] | None = None,
) -> tuple[Vector, ...]:
    """逐批算向量，返回顺序与入参严格一致。

    「顺序一致」是硬约束：返回值按位置配回 `chunk` 行，错位比失败更坏——它会安静地把
    A 块的向量写进 B 块。因此长度不等直接抛，而不是补零。

    空输入不发任何请求（连 `embedder.embed` 都不调），与 `batch_of` 的零批口径一致。
    """
    items = _as_texts(texts)
    if not items:
        return ()
    resolved = _chain_of(spec, chain)
    vectors: list[Vector] = []
    for batch_index, batch in enumerate(batch_of(items, spec.batch_size)):
        vectors.extend(
            embed_batch(
                batch,
                spec=spec,
                embedder=embedder,
                retry=retry,
                batch_index=batch_index,
                chain=resolved,
                breaker=breaker,
                sleeper=sleeper,
                rng=rng,
                on_report=on_report,
            )
        )
    return tuple(vectors)


def embed_batch(
    texts: Sequence[str],
    *,
    spec: EmbeddingSpec,
    embedder: Embedder,
    retry: RetryPolicy,
    batch_index: int = 0,
    chain: CallChain | None = None,
    breaker: CircuitBreaker | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    rng: Callable[[], float] = random.random,
    on_report: Callable[[BatchReport], None] | None = None,
) -> tuple[Vector, ...]:
    """一批正文 → 一批向量。`embed_batches` 的循环体单独开一个公开入口。

    开的理由不是「多一个 API 面」，而是**批之间还有活要干**：入库编排必须算完一批就上
    索引一批（`services/indexing/vectorize.py`），否则一次中途失败会把整版已算好的向量
    全部丢掉，而重试粒度是整版——省下的每一次都是钱。编排层自己写循环就得抄一遍
    「切批 + 重试环 + 环外校验」，而那三处正是最容易分叉的地方。

    `texts` 不得超过 `spec.batch_size`：超了不在别处报错，而是**安静地**让一次 `run_call`
    罩住好几跳 HTTP（`OpenAIEmbeddings` 自己按 `chunk_size` 再切一层），于是
    「一批失败只重一批」退化成「一批失败重跑整版」，且没人看得见。那是调用方的形状 bug，
    所以抛 `ValueError` 而不是 `AppError`，且在触网之前抛。

    `batch_index` 只进日志与错误文本：同一版里第 3 批与第 1 批的限流在 `last_error` 里
    必须长得不一样，否则排查只能整版重跑一遍。它由调用方给（编排在数自己发到第几批），
    默认 0 让「只有一批」的调用点不必多写一个参数。

    空批零跳：不发 `input=[]`（供应商对空输入的回包形状本机未测），也不做任何校验——
    0 条对 0 条在 `_verified` 里恒等成立，所以这一条没有别的探测器可依赖。
    """
    items = _as_texts(texts)
    if len(items) > spec.batch_size:
        raise ValueError(
            f"一次调用超过批大小 {spec.batch_size}（收到 {len(items)} 条）；要先切批请用 `batch_of`"
        )
    if not items:
        return ()
    raw = _run_batch(
        items,
        batch_index=batch_index,
        embedder=embedder,
        chain=_chain_of(spec, chain),
        retry=retry,
        breaker=breaker,
        sleeper=sleeper,
        rng=rng,
        on_report=on_report,
    )
    return _verified(raw, spec, batch_index=batch_index, expected=len(items))


def _run_batch(
    batch: tuple[str, ...],
    *,
    batch_index: int,
    embedder: Embedder,
    chain: CallChain,
    retry: RetryPolicy,
    breaker: CircuitBreaker | None,
    sleeper: Callable[[float], None],
    rng: Callable[[], float],
    on_report: Callable[[BatchReport], None] | None,
) -> Sequence[object]:
    """一批的重试环。失败时把批号补进 `detail` 再上抛——执行器看不到批这个概念。"""
    try:
        return run_call(
            lambda _model: embedder.embed(batch),
            chain=chain,
            retry=retry,
            breaker=breaker,
            sleeper=sleeper,
            rng=rng,
            on_report=_reporter(on_report, batch_index=batch_index, batch_size=len(batch)),
        )
    except ModelCallError as exc:
        raise ModelCallError(
            f"Embedding 第 {batch_index} 批（{len(batch)} 条）未跑成",
            model=exc.model,
            attempt=exc.attempt,
            kind=exc.kind,
            action=exc.action,
            detail={**exc.detail, "batch_index": batch_index, "batch_size": len(batch)},
        ) from exc


def _chain_of(spec: EmbeddingSpec, chain: CallChain | None) -> CallChain:
    if chain is None:
        return CallChain((spec.model,))
    if chain.models != (spec.model,):
        raise ValueError(
            f"Embedding 不接受降级链：换向量模型等于换语义空间，旧向量不报错、只会静默失效。"
            f"当前模型 {spec.model}，链却是 {chain.models}"
        )
    return chain


def _reporter(
    on_report: Callable[[BatchReport], None] | None,
    *,
    batch_index: int,
    batch_size: int,
) -> Callable[[CallReport], None] | None:
    if on_report is None:
        return None

    def _emit(call: CallReport) -> None:
        on_report(BatchReport(batch_index=batch_index, batch_size=batch_size, call=call))

    return _emit


def _as_texts(texts: Sequence[str]) -> tuple[str, ...]:
    """入参归一。`embed_batches` 与 `batch_of` 共用一份判据，别各写一套。

    裸串必须拦：`embed_documents("abc")` 会逐字符展开成一堆「每条一个字符」的批，
    长度与顺序都仍然自洽——它是那种看起来成功的错误。
    """
    if isinstance(texts, str | bytes):
        raise TypeError("texts 应为字符串序列，不能直接传一个串")
    items = tuple(texts)
    for position, item in enumerate(items, start=1):
        if not isinstance(item, str):
            raise TypeError(f"第 {position} 条正文应为字符串，收到 {type(item).__name__}")
    return items


def _verified(
    raw: Sequence[object],
    spec: EmbeddingSpec,
    *,
    batch_index: int,
    expected: int,
) -> tuple[Vector, ...]:
    """条数 → 维度 → 数值，三样逐一核对。

    顺序是有意的：条数不符时后面的行可能根本不存在，先比维度会报出一堆假「维度错」，
    把真正的故障（返回体被截断/分页语义变了）盖掉。
    """
    rows = tuple(raw)
    if len(rows) != expected:
        raise EmbeddingResponseError(
            f"Embedding 第 {batch_index} 批返回 {len(rows)} 条向量，请求了 {expected} 条",
            detail={
                "batch_index": batch_index,
                "reason": "条数不符",
                "expected_count": expected,
                "received_count": len(rows),
            },
        )
    vectors: list[Vector] = []
    for position, row in enumerate(rows, start=1):
        vector = _numbers(row, batch_index=batch_index, position=position)
        if len(vector) != spec.dim:
            raise EmbeddingResponseError(
                f"Embedding 第 {batch_index} 批的第 {position} 条向量长度是 {len(vector)}，"
                f"与声明的维度 {spec.dim} 不符",
                detail={
                    "batch_index": batch_index,
                    "position": position,
                    "reason": "维度不符",
                    "expected_dim": spec.dim,
                    "received_dim": len(vector),
                },
            )
        vectors.append(vector)
    return tuple(vectors)


def _numbers(row: object, *, batch_index: int, position: int) -> Vector:
    """一条向量必须是有限数字序列。

    `bool` 被挡在外面：它是 `int` 的子类，`True` 当 1.0 写进索引不会报错，
    但那意味着上游回的根本不是向量。
    """
    # 裸串先单独挡一层：它是 `Iterable`，`list("abc")` 会得到三个「元素」，
    # 于是三条字符被当成三个坐标，形状自洽、内容全是垃圾
    if isinstance(row, str | bytes) or not isinstance(row, Iterable):
        raise _not_numeric(batch_index, position, type(row).__name__)
    items: list[object] = list(row)
    values: list[float] = []
    for item in items:
        if isinstance(item, bool) or not isinstance(item, numbers.Real):
            raise _not_numeric(batch_index, position, type(item).__name__)
        value = float(item)
        if not math.isfinite(value):
            # NaN/inf 进索引不报错，但那条向量之后的每个距离都是 NaN——比失败难查一个数量级
            raise _not_numeric(batch_index, position, type(item).__name__)
        values.append(value)
    return tuple(values)


def _not_numeric(batch_index: int, position: int, received: str) -> EmbeddingResponseError:
    return EmbeddingResponseError(
        f"Embedding 第 {batch_index} 批的第 {position} 条向量不是有限数字序列（收到 {received}）",
        detail={
            "batch_index": batch_index,
            "position": position,
            "reason": "向量含非有限数字",
            "received_type": received,
        },
    )


__all__ = [
    "BailianEmbedder",
    "BatchReport",
    "Embedder",
    "EmbeddingResponseError",
    "EmbeddingSpec",
    "batch_of",
    "embed_batch",
    "embed_batches",
]
