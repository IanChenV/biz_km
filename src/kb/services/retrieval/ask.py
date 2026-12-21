"""文本进、命中出的公开入口：算查询向量，再交给 `pipeline.retrieve`。

为什么单独一个文件而不是并进 `pipeline.py`：`retrieve(client, query)` 吃的是**已经算好的**
向量，那是「只要检索不要答案」的调用方（P6 的 `/search`）与压测/评测（P5）能直接复用的形状。
把 embed 塞进它会逼每个调用方先准备一个 embedder；反过来把 embed 留在生成层，就等于让
「embed 失败要不要降级」这套口径在检索与生成两处各写一遍——而它只能有一处。

四条会静默出错的口径：

1. **对账排在任何 RPC 之前，且只对 `embedder.spec` 的自述。** 维度与模型名来自被调方，
   不是来自 `Settings`：`config.expected_vector_dim == 0` 在 `pipeline` 那一侧是合法的
   逃生口（本层没有读 Settings 的义务），但在**文本入口**不合法——没有期望维度就无法判断
   「这条向量配这个索引」，接错模型时 dense 路不报错，只给出一段看起来完全正常的乱序。
   与 `services/indexing/vectorize.py:_reconcile_spec` 同一语义，但异常类型不同：那一层抛
   `ValidationError`（422，写路径的入参不合法），本层抛 `RetrievalConfigError`（500，
   运维把检索配置与 embedder 装配错了）。方向不同不是疏忽——入库是「调用方给的数据坏了」，
   检索是「进程起的时候就配错了」，把它们混成一个码会让排查先去翻用户请求。
2. **embed 失败降级为稀疏-only，不是报错。** 融合序本身就是可用结果，与
   `rerank_visible` 的「重排失败退回融合序」同一口径；但必须进 `degraded`
   （`vector=()` 走 `RetrievalQuery.is_sparse_only`，`_recall_codes` 自然给出
   `DENSE_UNAVAILABLE`），否则用户拿到一段只有关键词命中的答案会以为是正常答案。
   只捕 `ModelCallError`：那是「这一跳没打通」的形状。`EmbeddingResponseError`（上游回了
   对不上的形状）**照原样上抛**，与 `pipeline._recall_dense` 不放行 `IndexShapeError`
   是同一条理由——返回形状看不懂时降级只会把故障藏得更深。
3. **交出去的可见性约束只有 `RetrievalResult.visibility` 这一份。** 本模块不得自己再拼
   一个 `ChunkVisibility`：下游 `load_citations` 的谓词与索引侧 search 必须是同一个对象，
   两处各造时「主体集一样但 embedding_model 不一样」不会报错，只会让引用回查整批查不到。
4. **`principal_view` 只能是 `principals_for_user(...)` 的产出，绝不来自请求体。** 入参里
   `kb_ids` / `exclude_document_ids` 与它长得一样（都是调用方摊进来的列表），语义却差几个
   数量级：前者是「在哪些知识库里找」，后者是「这个人是谁」。参数类型取 `PrincipalView`
   而不是 `Iterable[str]` 就是为了把这件事写进签名——伪造一个 `PrincipalView` 需要同时编出
   `user_id` / `dept_ids` / `label_ids`，而「把 body 里的主体列表直接传进来」在类型上就走不通。
   本入口只消费 `.refs`；`_validate_principal_refs` 判的是形状，**不判这个人是否真属于该主体**，
   那是 `principals_for_user` 的活。绕过它等于把可见性交给请求体，且全程零报错。

**`build_text_query` 是公开的，而它只是 `retrieve_by_text` 的前四步**（2026-12-21 P8 第三轮）：
检索消融要「一条查询向量、同一条链跑四段」，而 `retrieve_by_text` 是「一条向量、一次完整链路」。
把装配那四步留在私有里，消融就只能重抄一遍（套档位、对账、校验入参、embed 失败退稀疏-only）——
那等于给同一条链造第二个实现，之后改一处漏一处，而漏的那处**不报错**，表现是消融表里
「dense 段有收益」实际是两处降级判据漂移。公开它而不是给 `retrieve_by_text` 加一个
「只装配不检索」的旗标：旗标会把两个返回形状塞进一个函数，调用方仍要判 `if`。

`kb_ids` / `exclude_document_ids` 在本入口规整成升序去重的正整数元组，`RetrievalQuery`
那边只校验不规整——这里收的是请求体里的 id，提交顺序不由我们定，不排就会让「同一批库、
不同顺序」变成一个 422，而那句「必须严格升序」对用户是无法执行的话。

**本入口没有读侧时延预算**（已知的口子，不是疏忽）：`embed_batch` 与 `run_call` 这条链上
今天没有 `TimeoutPolicy` 参数（`llm/policy.py` 的 `total_budget_seconds` 全仓零消费者），
所以上游挂起时的等待上界是 `spec.timeout_seconds * retry.max_attempts + 退避`——按
`Settings` 现值（60.0 * 3）约 180 秒才落到 BM25。对交互式问答这比拒答更糟。收紧的手段在
**装配点**：P6 给读侧配一条比入库侧更小的 `RetryPolicy` 与更短的 `embedding_timeout_seconds`，
不要复用 `embedding_retry_policy_from_settings` 的默认值。真要一个入口级的 deadline，
得先给 `run_call` 加总预算（属 P5/P6 的可观测与结算改动）。
"""

from __future__ import annotations

import random
import time
from dataclasses import replace
from typing import TYPE_CHECKING

from kb.core.errors import ValidationError
from kb.llm.call import ModelCallError
from kb.llm.embeddings import embed_batch

from .config import RetrievalConfig
from .errors import config_conflict
from .pipeline import RetrievalResult, retrieve
from .query import RetrievalQuery

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from kb.domain.model_profile import ModelProfile
    from kb.llm.breaker import CircuitBreaker
    from kb.llm.embeddings import BatchReport, Embedder
    from kb.llm.policy import RetryPolicy

    from .principals import PrincipalView
    from .rerank import Reranker


def embed_query(
    text: str,
    *,
    embedder: Embedder,
    retry: RetryPolicy,
    breaker: CircuitBreaker | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    rng: Callable[[], float] = random.random,
    on_report: Callable[[BatchReport], None] | None = None,
) -> tuple[float, ...]:
    """一条查询文本 → 一个向量。

    走 `embed_batch` 而不是 `embedder.embed`：重试、退避、熔断、每批形状校验都只在
    `embed_batch` 里接通过一次，绕过它就是把「唯一的失败控制入口」拆成两处。
    单条不会越过 `spec.batch_size`（那条守卫在触网之前抛 `ValueError`，且
    `EmbeddingSpec` 构造期就要求批大小为正整数）。

    失败原样上抛 `ModelCallError` / `EmbeddingResponseError`——**要不要降级是调用点的决定**，
    本函数替 `retrieve_by_text` 降级，替将来的 `/search` 端点保留报错的能力。
    """
    vectors = embed_batch(
        (text,),
        spec=embedder.spec,
        embedder=embedder,
        retry=retry,
        breaker=breaker,
        sleeper=sleeper,
        rng=rng,
        on_report=on_report,
    )
    # embed_batch 的条数校验已经保证「一进一出」，这一句只是把类型收窄给下游
    return vectors[0]


def _reconcile(config: RetrievalConfig, embedder: Embedder) -> None:
    """配置的期望与被调方自述必须对得上，否则一次 RPC 都不该发。

    维度是**必填**的（不钉就无法判「这条向量配这个索引」）；模型名是「钉了就必须相同」——
    空串是迁移期不钉语义空间的显式选择（口径在 `pipeline._visibility_of`），此时本层
    不对账模型，只由表达式少一个子句来体现。
    """
    spec = embedder.spec
    if config.expected_vector_dim <= 0:
        raise config_conflict(
            "文本检索必须钉住向量维度，0 只在手工构造 RetrievalQuery 时合法",
            {"expected_vector_dim": config.expected_vector_dim, "embedder_dim": spec.dim},
        )
    if config.expected_vector_dim != spec.dim:
        raise config_conflict(
            "配置的期望维度与 embedder 自述不符，dense 会静默给出无意义的排序",
            {"expected_vector_dim": config.expected_vector_dim, "embedder_dim": spec.dim},
        )
    if config.embedding_model and config.embedding_model != spec.model:
        raise config_conflict(
            "配置钉住的向量模型与 embedder 实际打的不是同一个",
            {"embedding_model": config.embedding_model, "embedder_model": spec.model},
        )


def build_text_query(
    *,
    embedder: Embedder,
    retry: RetryPolicy,
    text: str,
    tenant_id: int,
    principal_view: PrincipalView,
    config: RetrievalConfig | None = None,
    profile: ModelProfile | None = None,
    kb_ids: Iterable[int] = (),
    exclude_document_ids: Iterable[int] = (),
    breaker: CircuitBreaker | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    rng: Callable[[], float] = random.random,
    on_report: Callable[[BatchReport], None] | None = None,
) -> tuple[RetrievalQuery, RetrievalConfig]:
    """一句话 →（带向量的查询，**套完档位后**的配置）。不碰索引。

    为什么把这一半单独交出去：`retrieve_by_text` 是「embed 一次 + 检索一次」，而检索消融要
    「embed 一次 + 同一条链跑四段」。在调用方重抄一遍装配（套档位、对账、校验入参、降级成
    稀疏-only）就是给那条链造第二个实现——量到的差会先被读成链路的差。所以这里放的是
    **同一个**装配，`retrieve_by_text` 也只是它的用户。

    交回 `cfg` 而不是让调用方自己再 `from_settings` 一次：`profile` 是在本函数里套上去的，
    调用方手里那份还没有 `rerank_top_n`。少这一个返回值，消融四列就会拿两套截断跑。
    """
    cfg = config or RetrievalConfig()
    if profile is not None:
        # 硬约束是**排在 embed 之前**（那是本入口的第一个 RPC）：档位把最终条数顶到候选宽度之上
        # 时是一次配置冲突，该在烧掉一次 embedding 之前报出来，而不是等召回回来发现 top_n
        # 拿不满（口径：`config.py` 的 `applied_profile` 走 `replace` 因而重跑 `__post_init__`）。
        # 与 `_reconcile` 的先后不重要——两条查的是不相干的两件事（维度/模型 vs 宽度/条数），
        # 只在两者同时坏时决定先看见哪条报错，这里摆在前面是为了「配置账先于入参账」的读感
        cfg = cfg.applied_profile(profile)
    _reconcile(cfg, embedder)

    # 先用空向量建一次：值对象是用户输入的唯一校验点，重建走 dataclasses.replace
    # （`replace` 走 `__init__` 因而重跑 `__post_init__`，不会绕过向量校验）
    base = RetrievalQuery.create(
        text=text,
        tenant_id=tenant_id,
        principal_refs=principal_view.refs,
        kb_ids=_positive_ids(kb_ids, "知识库"),
        exclude_document_ids=_positive_ids(exclude_document_ids, "文档"),
    )

    try:
        vector: Sequence[float] = embed_query(
            base.text,
            embedder=embedder,
            retry=retry,
            breaker=breaker,
            sleeper=sleeper,
            rng=rng,
            on_report=on_report,
        )
    except ModelCallError:
        # 口径 2：打不通就退关键词一路，degraded 由 pipeline 带出 DENSE_UNAVAILABLE
        vector = ()

    query = replace(base, vector=tuple(vector)) if vector else base
    return query, cfg


def retrieve_by_text(
    client: object,
    *,
    embedder: Embedder,
    retry: RetryPolicy,
    text: str,
    tenant_id: int,
    principal_view: PrincipalView,
    config: RetrievalConfig | None = None,
    profile: ModelProfile | None = None,
    reranker: Reranker | None = None,
    kb_ids: Iterable[int] = (),
    exclude_document_ids: Iterable[int] = (),
    breaker: CircuitBreaker | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    rng: Callable[[], float] = random.random,
    on_report: Callable[[BatchReport], None] | None = None,
) -> RetrievalResult:
    """一句话 → 检索结果。查询向量的产生与降级都收在这里。

    顺序是硬的：**套档位 → 对账 → 构造查询（校验用户输入）→ embed → retrieve**。
    前三步都是「不花一次模型调用就能知道的错」，排在 embed 之前才兑现口径 1 那句
    「装配错误不该先烧一次模型调用」。
    把构造查询摆在 embed 之前，一份空问题、一个非正租户、一条脏主体串就不会先烧掉一次
    embedding 调用再报错；把对账摆在两者之前，装配错误就不会因为「这个问题恰好不合法」
    而被掩盖成入参问题。四步的实现在 `build_text_query` 里，本函数只补最后那一步。

    返回值里的 `visibility` 是下游回查引用的**唯一**凭据（口径 3）。

    `profile` 是「这个知识库要几条」进入检索的**唯一**路径——今天只有 `rerank_top_n`，
    `rerank_model` 不在这里消费（它活在传进来的 `reranker` 里，两处各读一次就有对不上的一天）。
    不传是合法的（P5 评测与压测按全局默认跑），但生产读路径漏传**不报错**，表现是某个库把
    最终条数调成 3 而线上仍交 5 条。因此装配点（P6 的 `/search`、`services/generation`）
    必须显式传，别依赖默认值。
    """
    query, cfg = build_text_query(
        embedder=embedder,
        retry=retry,
        text=text,
        tenant_id=tenant_id,
        principal_view=principal_view,
        config=config,
        profile=profile,
        kb_ids=kb_ids,
        exclude_document_ids=exclude_document_ids,
        breaker=breaker,
        sleeper=sleeper,
        rng=rng,
        on_report=on_report,
    )
    return retrieve(client, query, config=cfg, reranker=reranker)


def _positive_ids(ids: Iterable[int], what: str) -> tuple[int, ...]:
    """升序、去重、只收真正的正整数 id。

    三件事各挡一种静默失败，顺序不能反（先去重会把「两种脏值」并成一个错）：

    - **挡 `bool`**：它是 `int` 的子类，不挡就会让请求体里的 `kb_ids=[true]` 静默变成
      `[0, 1]` 里的 `1`——用户拿到 1 号库的结果而不是一个 422。与
      `acl/principals.py:principal_ref`、`workers/handlers.py:require_job_id` 同一口径。
    - **挡非正数**：`filters.py` 的 id 谓词只 `str(int(value))`，负数与 0 能拼进表达式且永不
      命中，inclusion 侧表现为「这个库没有结果」，exclusion 侧表现为「什么都没排掉」。
    - **挡浮点**：`int(3.7)` 静默截断，`[3.7, 3.2]` 还会互相吞掉——请求体里出现浮点本身就是
      形状错误，不该由我们猜它想查哪个 id。

    报错不回显提交值（`core/errors.py` 那条「校验失败不回显提交值」同样适用于 422 的 message）。
    """
    unique: set[int] = set()
    for item in ids:
        if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
            raise ValidationError(f"{what} id 必须是正整数")
        unique.add(item)
    return tuple(sorted(unique))


__all__ = ["build_text_query", "embed_query", "retrieve_by_text"]
