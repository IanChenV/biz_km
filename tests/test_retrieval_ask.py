"""文本检索入口：查询向量的产生、对账守卫与 embed 失败降级。

四条被测口径（`ask.py` 的模块 docstring）：

1. 对账排在**任何** RPC 之前——包括 embed 那一跳。装配错误不该先烧一次模型调用。
2. embed 打不通 → 退关键词一路并让 `degraded` 说话；上游回了对不上的形状 → 上抛，不降级。
3. 交出去的 `visibility` 是下游回查引用的唯一凭据，它必须钉住 embedder 实际打的那个模型。
4. 主体集合只能来自 `principals_for_user` 的产出（`PrincipalView`），入参里的脏值一律在
   触网之前以 403 / 422 挡下——走到表达式处就是 500「服务内部错误」，排查方向被指到 Milvus。

search 面的替身取自 `stubs.SearchStub`（与 `test_retrieval_pipeline.py` 同一份），理由写在那
个类的 docstring 里：同一份 RPC 契约不该有两个版本。
"""

from __future__ import annotations

from typing import Any

import httpx
import openai
import pytest

from kb.core.errors import PermissionDeniedError, ValidationError
from kb.domain.model_profile import ModelProfile
from kb.llm.call import ModelCallError
from kb.llm.embeddings import EmbeddingResponseError
from kb.llm.policy import RetryPolicy
from kb.services.retrieval import ask
from kb.services.retrieval.config import RetrievalConfig
from kb.services.retrieval.errors import RetrievalConfigError, RetrievalUnavailableError
from kb.services.retrieval.principals import PrincipalView
from kb.services.retrieval.query import DegradedReason
from kb.services.retrieval.rerank import RerankHit
from kb.vectorstore import schema as vs
from stubs import DIM, MODEL, SearchStub, StubEmbedder, embedding_spec, search_hit

TEXT = "差旅报销"
REFS = ("department:3", "everyone:*")


def _view(refs: tuple[str, ...] = REFS) -> PrincipalView:
    """主体展开的产出形状。`user_id` / `dept_ids` / `label_ids` 是伴生列，入口只读 `refs`。"""
    return PrincipalView(user_id=9, refs=refs, dept_ids=(3,), label_ids=())


def _embedder(**kwargs: Any) -> StubEmbedder:
    return StubEmbedder(spec=embedding_spec(), log=[], **kwargs)


def _ask(
    client: SearchStub,
    *,
    embedder: Any = None,
    config: RetrievalConfig | None = None,
    text: str = TEXT,
    tenant_id: int = 7,
    refs: tuple[str, ...] = REFS,
    retry: RetryPolicy | None = None,
    **kwargs: Any,
) -> Any:
    """默认配置与被测 embedder 同源（`MODEL` / `DIM`）：对账不过就没有一条用例能跑到 RPC。"""
    return ask.retrieve_by_text(
        client,
        embedder=embedder if embedder is not None else _embedder(),
        retry=retry or RetryPolicy(),
        text=text,
        tenant_id=tenant_id,
        principal_view=_view(refs),
        config=config
        if config is not None
        else RetrievalConfig(expected_vector_dim=DIM, embedding_model=MODEL),
        sleeper=lambda _: None,
        **kwargs,
    )


# -- 口径 1：对账排在任何 RPC 之前 ------------------------------------------


def test_a_dimension_conflict_is_refused_before_the_embedder_runs() -> None:
    """维度不符不报错、只静默给出无意义的排序，所以必须在触网之前拒。"""
    client = SearchStub()
    embedder = _embedder()

    with pytest.raises(RetrievalConfigError, match="维度"):
        _ask(client, embedder=embedder, config=RetrievalConfig(expected_vector_dim=DIM + 4))

    assert embedder.calls == []
    assert client.calls == []


def test_the_text_entry_refuses_an_unpinned_dimension() -> None:
    """`expected_vector_dim=0` 是手工构造 RetrievalQuery 的逃生口，文本入口不收。"""
    client = SearchStub()
    embedder = _embedder()

    with pytest.raises(RetrievalConfigError, match="钉住向量维度"):
        _ask(client, embedder=embedder, config=RetrievalConfig(expected_vector_dim=0))

    assert embedder.calls == []
    assert client.calls == []


def test_a_model_name_conflict_is_refused_before_the_embedder_runs() -> None:
    client = SearchStub()
    embedder = _embedder()

    with pytest.raises(RetrievalConfigError, match="模型"):
        _ask(
            client,
            embedder=embedder,
            config=RetrievalConfig(expected_vector_dim=DIM, embedding_model="another-model"),
        )

    assert embedder.calls == []
    assert client.calls == []


def test_the_model_clause_is_pinned_or_left_out_as_configured() -> None:
    """钉了就必须出现在表达式里，不钉就必须不出现——两个方向写在**同一条**用例里。

    负断言离开正对照就什么都不是：只断「不钉时表达式里没有 embedding_model」，
    判据被写反（永远不加子句）时它照样绿。
    """
    pinned = SearchStub(dense=[search_hit(1)])
    loose = SearchStub(dense=[search_hit(1)])

    first = _ask(loose, config=RetrievalConfig(expected_vector_dim=DIM, embedding_model=""))
    second = _ask(pinned, config=RetrievalConfig(expected_vector_dim=DIM, embedding_model=MODEL))

    assert f'embedding_model == "{MODEL}"' not in str(loose.kwargs[0]["filter"])
    assert first.visibility.embedding_model is None
    assert f'embedding_model == "{MODEL}"' in str(pinned.kwargs[0]["filter"])
    assert second.visibility.embedding_model == MODEL


# -- 口径 2：降级与不降级 ----------------------------------------------------


def test_the_computed_vector_is_what_the_dense_path_searches() -> None:
    """`StubEmbedder` 的第 0 维是正文长度：向量没算错、也没拿错那条，只能这样验。"""
    client = SearchStub(dense=[search_hit(1)], sparse=[search_hit(2)])

    _ask(client)

    assert client.calls == [vs.DENSE_FIELD, vs.SPARSE_FIELD]
    assert client.kwargs[0]["data"] == [[float(len(TEXT)), 0.0, 0.0, 0.0]]


def test_an_unreachable_embedder_degrades_to_bm25_and_says_so() -> None:
    client = SearchStub(sparse=[search_hit(4)])
    embedder = _embedder(fail_on_call=0)

    result = _ask(client, embedder=embedder)

    assert client.calls == [vs.SPARSE_FIELD]
    assert DegradedReason.DENSE_UNAVAILABLE in result.degraded
    assert [chunk.chunk_id for chunk in result.chunks] == [4]


def test_the_embed_failure_is_reported_instead_of_swallowed() -> None:
    """降级不等于静默：报告的 kind / action 是唯一能说清「为什么退成稀疏」的东西。"""
    reports: list[Any] = []
    client = SearchStub(sparse=[search_hit(4)])
    embedder = _embedder(fail_on_call=0)

    _ask(client, embedder=embedder, on_report=reports.append)

    assert reports, "一次都没报告，等于把失败静默掉了"
    assert any(not report.call.is_success for report in reports)


def test_a_retryable_embed_failure_burns_the_whole_budget_before_degrading() -> None:
    """读侧真正会等的那条路径：可重试的失败先烧满 `max_attempts` 跳，**然后**才降级。

    上一条用例注入的是裸 `RuntimeError`，它分类成 `UNKNOWN` 而 `UNKNOWN` 不可重试，
    首跳就终态——所以它测不到「抖动型故障要几跳才落到 BM25」。本入口没有入口级 deadline
    （`ask.py` 末尾那段），等待上界就是 `spec.timeout_seconds * max_attempts + 退避`；
    这条用例把这个**跳数**钉住，将来谁把读侧重试预算配宽，这里先红而不是用户先等。
    """
    client = SearchStub(sparse=[search_hit(4)])
    attempts = 2
    embedder = _embedder(
        error=openai.APIConnectionError(request=httpx.Request("POST", "https://example.invalid/e"))
    )

    result = _ask(client, embedder=embedder, retry=RetryPolicy(max_attempts=attempts))

    assert len(embedder.calls) == attempts, "跳数与 retry 预算不符：要么多捶了上游，要么提前放弃"
    assert DegradedReason.DENSE_UNAVAILABLE in result.degraded
    assert [chunk.chunk_id for chunk in result.chunks] == [4]


def test_a_nonsensical_embedding_answer_propagates_instead_of_degrading() -> None:
    """上游「跑成了但说的不是真话」不是「这一跳没打通」：降级只会把故障藏得更深。"""
    client = SearchStub(sparse=[search_hit(4)])

    class _ShortDim:
        def __init__(self) -> None:
            self.spec = embedding_spec()

        def embed(self, texts: Any) -> tuple[tuple[float, ...], ...]:
            return tuple(tuple(0.0 for _ in range(self.spec.dim - 1)) for _ in texts)

    with pytest.raises(EmbeddingResponseError, match="维度"):
        _ask(client, embedder=_ShortDim())

    assert client.calls == []


def test_an_index_failure_stays_a_failure_and_not_an_empty_answer() -> None:
    """502 不该被折成「库里没有答案」：那条边界在 pipeline 里，入口不许重定义。"""
    client = SearchStub(
        dense=RetrievalUnavailableError("索引未就绪"),
        sparse=RetrievalUnavailableError("也挂了"),
    )

    with pytest.raises(RetrievalUnavailableError):
        _ask(client)


def test_embed_query_hands_the_failure_shape_to_the_caller() -> None:
    """要不要降级是调用点的决定：本函数只负责把 `ModelCallError` 原样交出去。"""
    with pytest.raises(ModelCallError):
        ask.embed_query(
            TEXT,
            embedder=_embedder(fail_on_call=0),
            retry=RetryPolicy(),
            sleeper=lambda _: None,
        )


def test_embed_query_returns_exactly_one_vector() -> None:
    log: list[str] = []

    vector = ask.embed_query(
        TEXT,
        embedder=StubEmbedder(spec=embedding_spec(), log=log),
        retry=RetryPolicy(),
        sleeper=lambda _: None,
    )

    assert vector == (float(len(TEXT)), 0.0, 0.0, 0.0)
    assert log == ["embed:1"]


# -- 口径 3：交出的可见性约束 ------------------------------------------------


def test_the_handed_back_visibility_is_the_one_that_ran() -> None:
    client = SearchStub(dense=[search_hit(1)], sparse=[search_hit(2)])

    result = _ask(client)

    assert result.visibility.tenant_id == 7
    assert result.visibility.principal_refs == REFS
    assert result.visibility.embedding_model == MODEL
    for call in client.kwargs:
        for ref in result.visibility.principal_refs:
            assert ref in str(call["filter"])


def test_the_degraded_path_keeps_the_same_visibility() -> None:
    """退成关键词一路不许顺带放宽过滤：分叉的方向是「查到了不该看的」且不报错。"""
    client = SearchStub(sparse=[search_hit(4)])
    embedder = _embedder(fail_on_call=0)

    result = _ask(client, embedder=embedder)

    assert result.visibility.embedding_model == MODEL
    assert f'embedding_model == "{MODEL}"' in str(client.kwargs[0]["filter"])
    for ref in REFS:
        assert ref in str(client.kwargs[0]["filter"])


# -- 口径 4：入参形状，脏值一律在触网之前挡 ----------------------------------


def test_a_blank_question_never_burns_an_embedding_call() -> None:
    """校验排在 embed 之前：查询值先规整成 `base.text`，空问题连模型都不该碰。"""
    client = SearchStub()
    embedder = _embedder()

    with pytest.raises(ValidationError):
        _ask(client, embedder=embedder, text="   ")

    assert embedder.calls == []
    assert client.calls == []


def test_a_non_positive_tenant_never_burns_an_embedding_call() -> None:
    """排序契约对**非文本类**入参同样成立：租户是正整数这一条也在 embed 之前判。"""
    client = SearchStub()
    embedder = _embedder()

    with pytest.raises(ValidationError, match="tenant_id"):
        _ask(client, embedder=embedder, tenant_id=0)

    assert embedder.calls == []
    assert client.calls == []


@pytest.mark.parametrize(
    "dirty",
    [
        "department:3 or 1=1",
        "dept:3",
        "department:\uff11",  # 全角数字 1
        "department:\u0663",  # 阿拉伯-印度数字 3
        "department:\u00b2",  # 上标 2
    ],
    ids=["injection", "unknown-prefix", "fullwidth", "arabic-indic", "superscript"],
)
def test_a_dirty_principal_ref_is_refused_before_the_embedder_runs(dirty: str) -> None:
    """脏主体串过不了 `filters` 的白名单，但那道闸抛裸 ValueError → 500。

    全角与上标数字是这里真正的靶子：`str.isdigit()` 对它们返回 True，而表达式白名单只认
    ASCII `[0-9*]`。放过去的话报错形状就成了「服务内部错误」，把排查指向 Milvus 而不是
    「这个身份串不合法」——与 `acl/principals.py` 弃用 `isdigit()` 是同一条教训。

    三个非 ASCII 数字写成 `\\uXXXX` 转义而不是原字符：ruff 的 RUF001 看的是**源码里**的字符，
    而它恰恰是在提醒「这个串与 ASCII 易混」——那正是本用例的靶子，所以不能把它们改成 ASCII，
    也不能为此放宽全局 `allowed-confusables`（那会同时关掉别的行上的真守卫）。转义让源文件
    保持纯 ASCII、运行时仍是那个码位，两件事都保住。`ids` 与值**逐位对齐**：写反的名字会让一次
    失败去查错误的字符类，比没有名字更坏。
    """
    client = SearchStub()
    embedder = _embedder()

    with pytest.raises(PermissionDeniedError, match="主体"):
        _ask(client, embedder=embedder, refs=("department:3", dirty))

    assert embedder.calls == []
    assert client.calls == []


def test_an_empty_principal_view_is_refused_as_403_not_a_bare_error() -> None:
    """「谁都看不见」与「没传主体」必须区分，且形状是 403 不是 `ValueError`。"""
    client = SearchStub()
    embedder = _embedder()

    with pytest.raises(PermissionDeniedError, match="主体"):
        _ask(client, embedder=embedder, refs=())

    assert embedder.calls == []
    assert client.calls == []


def test_the_embedded_text_and_the_bm25_query_are_the_same_string() -> None:
    """带空白的问题若「embed 用原文、BM25 用规整后」，两路口径就分叉了且没人看得见。"""
    client = SearchStub(dense=[search_hit(1)], sparse=[search_hit(2)])
    embedder = _embedder()

    _ask(client, embedder=embedder, text=f"  {TEXT}  ")

    assert embedder.calls == [(TEXT,)]
    assert client.kwargs[1]["data"] == [TEXT]


def test_request_supplied_id_scopes_are_ordered_and_deduped() -> None:
    """请求体里的 id 顺序不由我们定，而 `RetrievalQuery` 只校验不规整。"""
    client = SearchStub(dense=[search_hit(1)], sparse=[search_hit(2)])

    _ask(client, kb_ids=(5, 4, 5), exclude_document_ids=(9, 3))

    expression = str(client.kwargs[0]["filter"])
    assert "kb_id in [4, 5]" in expression
    assert "document_id not in [3, 9]" in expression


def test_a_repeated_id_still_collapses_to_one_clause() -> None:
    """纯重复（`(5, 5)`）与混合去重（`(5, 4, 5)`）是两条路径：后者漏掉了前者照样绿。"""
    client = SearchStub(dense=[search_hit(1)])

    _ask(client, kb_ids=(5, 5))

    assert "kb_id in [5]" in str(client.kwargs[0]["filter"])


@pytest.mark.parametrize(
    "ids",
    [
        [True],
        [0],
        [-5],
        [3.7],
        ["7"],
    ],
    ids=["bool", "zero", "negative", "float", "string"],
)
def test_a_malformed_id_scope_is_a_422_not_a_silently_wrong_query(ids: list[Any]) -> None:
    """`int()` 把 `True` 变成 1、把 3.7 截成 3、把 `"7"` 收下——每一种都是静默改用户的意图。

    报错文本不回显提交值（`core/errors.py` 那条同适用于 422），所以断的是类型而不是内容。
    """
    client = SearchStub()
    embedder = _embedder()

    with pytest.raises(ValidationError, match="正整数"):
        _ask(client, embedder=embedder, kb_ids=ids)

    assert embedder.calls == []
    assert client.calls == []


def test_the_reranker_and_candidate_width_pass_straight_through() -> None:
    class _Reranker:
        def __init__(self) -> None:
            self.top_n: int | None = None
            self.documents: tuple[str, ...] = ()

        def rerank(self, *, query: str, documents: tuple[str, ...], top_n: int) -> Any:
            del query
            self.top_n = top_n
            self.documents = documents
            return tuple(
                RerankHit(index=index, score=1.0 - index / 100) for index in range(len(documents))
            )

    client = SearchStub(dense=[search_hit(1), search_hit(2)], sparse=[search_hit(3)])
    reranker = _Reranker()

    result = _ask(
        client,
        reranker=reranker,
        config=RetrievalConfig(expected_vector_dim=DIM, embedding_model=MODEL, candidate_width=6),
    )

    assert client.kwargs[0]["limit"] == 6
    assert reranker.top_n == 3
    assert set(reranker.documents) == {"正文1", "正文2", "正文3"}
    assert result.fused_candidates == 3


def test_a_bound_profile_narrows_the_final_count_without_touching_the_rerank_input() -> None:
    """档位的 `rerank_top_n` 改的是**最终交几条**，不是发给模型几条。

    两个数在这里必须分开：`Reranker.rerank` 收到的 `top_n` 恒为候选数（先裁后排不可逆），
    而结果只留档位那几条。断两端的意义是——只断结果会漏掉「档位被顺手接到了 RPC 参数上」，
    那会让重排只在最窄的一格里挑，混合检索的收益静默作废。
    """

    class _Counting:
        def __init__(self) -> None:
            self.top_n: int | None = None

        def rerank(self, *, query: str, documents: tuple[str, ...], top_n: int) -> Any:
            del query
            self.top_n = top_n
            return tuple(
                RerankHit(index=index, score=1.0 - index / 100) for index in range(len(documents))
            )

    profile = ModelProfile.create(
        profile_id="p-narrow",
        display_name="窄答案",
        llm_model="qwen3.7-plus",
        rerank_model="rerank-x",
        rerank_top_n=2,
    )
    client = SearchStub(dense=[search_hit(1), search_hit(2)], sparse=[search_hit(3)])
    reranker = _Counting()

    result = _ask(client, reranker=reranker, profile=profile)

    assert len(result.chunks) == 2
    assert reranker.top_n == 3
    assert result.fused_candidates == 3

    # 正向对照：不传档位时同一个检索交三条（默认 `rerank_top_n`），
    # 证明上面那 2 条是档位收窄出来的，而不是候选本来就只有 2 条
    baseline = _ask(
        SearchStub(dense=[search_hit(1), search_hit(2)], sparse=[search_hit(3)]),
        reranker=_Counting(),
    )
    assert len(baseline.chunks) == 3


def _narrow_config() -> RetrievalConfig:
    """候选宽度只有 4 的一套配置，维度照默认钉住。

    维度必须带上：`_ask` 的默认配置钉了 `expected_vector_dim`，手工传 config 时漏掉它，
    这条用例的负断言会被「没钉维度」抢先满足——那测的是顺序的另一半，且方向是假绿。
    """
    return RetrievalConfig(
        expected_vector_dim=DIM,
        embedding_model=MODEL,
        candidate_width=4,
        rerank_top_n=3,
        hnsw_ef_search=8,
    )


def test_a_profile_wider_than_the_candidate_width_fails_before_the_embedder_runs() -> None:
    """档位排在**任何 RPC 之前**应用：顶宽了是一次配置冲突，不该先烧一次 embedding。

    这条与上面三条同一族（口径 1）：装配错误的形状是「起的时候就配错了」，一旦先打了
    embed，它就被一次真金白银的调用包裹起来，排查的人会去查上游而不是后台那张档位表。
    `embedder.calls == []` 是唯一的证据——把 `applied_profile` 挪到 embed 之后，
    异常类型与文案一字未变，只有这一句会红。
    """
    client = SearchStub(dense=[search_hit(1)])
    embedder = _embedder()
    profile = ModelProfile.create(
        profile_id="p-too-wide",
        display_name="装不下",
        llm_model="qwen3.7-plus",
        rerank_model="rerank-x",
        rerank_top_n=9,
    )

    with pytest.raises(RetrievalConfigError, match="candidate_width"):
        _ask(
            client,
            embedder=embedder,
            profile=profile,
            config=_narrow_config(),
        )

    assert embedder.calls == []
    assert client.calls == []
    # 正向对照：同一份配置换成装得下的宽度就必须跑通，否则上面那条 raises 是恒真
    fits = _ask(
        SearchStub(dense=[search_hit(1)]),
        profile=ModelProfile.create(
            profile_id="p-fits",
            display_name="装得下",
            llm_model="qwen3.7-plus",
            rerank_model="rerank-x",
            rerank_top_n=4,
        ),
        config=_narrow_config(),
    )
    assert fits.fused_candidates == 1
