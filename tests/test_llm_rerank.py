"""重排通路的四种「看起来成功」：假空判决、SDK 自带重试、被环境变量顶掉的 base、裸 ValueError。

这个模块几乎全部价值在于最后那一条**看起来是成功**的形状，所以用例按「错了会不会静默」排：

1. **200 + 空 results**。实测三种漂移形状（无 `output`、`output` 是标量、
   `output.results` 缺省）都被 SDK 解析成 `results=[]` 且 `is_error=False`——它**不抛**。
   顺着 `rerank_visible` 下去就是「零条重排结果 + `RERANK_TRIMMED`」，生成层据此拒答：
   一次上游故障伪装成「知识库里没有问题答案」。这一层是唯一探测器。
2. **SDK 自己会重试**（`max_retries=2`）。它与 `run_call` 叠成 3x3，且重试发生在环内 ⇒
   熔断只看见最后一跳。
3. **`DASHSCOPE_BASE_URL` 泄漏**。Settings 无 env_prefix，它读的就是 SDK 读的那个变量；
   不显式传 base，部署侧一导出它，compatible-mode 的地址就会拼在 rerank 的路径前面。
4. **触网前的形状错**必须是裸 `ValueError`，不能被 `run_call` 折成 `ModelCallError`——
   那是调用方的 bug，不是上游故障，两者进的是不同的账。

网络只假**最后一跳**：注入 `http_client=` 后 SDK 仍然真跑（URL 拼装、body 构造、
`Bearer` 头、重试环、状态码 → 异常映射、pydantic 解析），与 `chat.py` / `embeddings.py`
同一 doctrine，且这里比那两个模块**多跑一层**（那两个注入的是 SDK 客户端本身）。
"""

from __future__ import annotations

import ast
import inspect
import json
from typing import Any

import httpx
import pytest

from kb.llm.breaker import BreakerPolicy, CircuitBreaker
from kb.llm.call import CallReport, ModelCallError
from kb.llm.policy import FailureKind, RetryPolicy
from kb.llm.rerank import (
    BailianReranker,
    RerankHit,
    RerankResponseError,
    RerankSpec,
)
from kb.services.retrieval.query import RankSource, RetrievedChunk
from kb.services.retrieval.rerank import RerankHit as RetrievalRerankHit
from kb.services.retrieval.rerank import rerank_visible

_KEY = "sk-not-a-real-key-7f3a"
#: 与 `Settings.dashscope_rerank_base_url` 同形（`/api/v1`，不是 `/compatible-mode/v1`）
_BASE_PATH = "/api/v1"
_BASE_URL = "https://rerank.invalid" + _BASE_PATH
_PATH_TAIL = "/services/rerank/text-rerank/text-rerank"
_MODEL = "qwen3.7-text-rerank"
#: 正文与凭据都不该出现在错误文本里，这条串同时充当两者的探针
_MARKER = "机密正文-marker"


def _verdict(*pairs: tuple[int, float]) -> dict[str, Any]:
    return {"output": {"results": [{"index": i, "relevance_score": s} for i, s in pairs]}}


def _failure(code: str, message: str = _MARKER) -> dict[str, Any]:
    return {"code": code, "message": message}


class _Transport(httpx.Client):
    """只假最后一跳：记录 `build_request` 收到的 timeout 与真发出去的 request。

    脚本用尽后**重复最后一条**而不是报错——替身里抛 `AssertionError` 会被 `run_call`
    分类成 `UNKNOWN` 再包成 `ModelCallError`，「发多了」这件事就被洗成一次普通的上游故障。
    次数由用例断 `len(sent)`，那才是它本来该红的位置。
    """

    def __init__(self, *responses: tuple[int, dict[str, Any]]) -> None:
        super().__init__()
        self._responses = list(responses) or [(200, _verdict((0, 0.9)))]
        self.built: list[dict[str, Any]] = []
        self.sent: list[httpx.Request] = []
        self.raised: BaseException | None = None

    def build_request(self, method: str, url: Any, **kwargs: Any) -> httpx.Request:
        self.built.append({"timeout": kwargs.get("timeout"), "json": kwargs.get("json")})
        return super().build_request(method, url, **kwargs)

    def send(self, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        del kwargs  # 替身不转发：`stream` / `auth` 这些参数对脚本报答没有意义
        self.sent.append(request)
        if self.raised is not None:
            raise self.raised
        status, payload = self._responses[min(len(self._responses) - 1, len(self.sent) - 1)]
        return httpx.Response(
            status,
            content=json.dumps(payload).encode(),
            headers={"content-type": "application/json"},
            request=request,
        )


def _spec(**overrides: Any) -> RerankSpec:
    base: dict[str, Any] = {"model": _MODEL, "timeout_seconds": 8.0}
    base.update(overrides)
    return RerankSpec(**base)


def _retry(attempts: int = 3) -> RetryPolicy:
    return RetryPolicy(max_attempts=attempts, backoff_base_ms=200, backoff_cap_ms=4000)


def _make(
    *responses: tuple[int, dict[str, Any]],
    spec: RerankSpec | None = None,
    retry: RetryPolicy | None = None,
    base_url: str = _BASE_URL,
    api_key: str = _KEY,
    breaker: CircuitBreaker | None = None,
) -> tuple[BailianReranker, _Transport, list[CallReport], list[float]]:
    transport = _Transport(*responses)
    waits: list[float] = []
    reports: list[CallReport] = []
    reranker = BailianReranker(
        api_key=api_key,
        base_url=base_url,
        spec=spec or _spec(),
        retry=retry or _retry(),
        breaker=breaker,
        http_client=transport,
        sleeper=waits.append,
        rng=lambda: 0.5,
        on_report=reports.append,
    )
    return reranker, transport, reports, waits


def _ask(
    reranker: BailianReranker, count: int = 3, *, top_n: int | None = None
) -> tuple[RerankHit, ...]:
    documents = tuple(f"候选{index} {_MARKER}" for index in range(1, count + 1))
    return reranker.rerank(
        query="问题", documents=documents, top_n=count if top_n is None else top_n
    )


# ---------------------------------------------------------------- 构造与凭据


def test_a_blank_key_is_refused_before_the_client_exists() -> None:
    """SDK 不校验空 key：实测它只是**不发 `Authorization` 头**，请求照发。

    少这一句守卫，缺凭据的部署不会是「起不来」，而是每次重排都打一发匿名请求、被服务端
    401，看起来像凭据被吊销。正对照（给了 key 之后头真的上线）挡住「守卫写成永远拒」。
    """
    for blank in ("", "   "):
        with pytest.raises(RuntimeError, match="DASHSCOPE_API_KEY"):
            BailianReranker(api_key=blank, base_url=_BASE_URL, spec=_spec(), retry=_retry())
        # 与 `BailianEmbedder(client=...)` 的区别：那里注入的替身整条凭据链都被换掉，所以
        # 允许空 key；这里注入的只是传输层，`Authorization` 仍然由我们拼，守卫不该被豁免。
        with pytest.raises(RuntimeError, match="DASHSCOPE_API_KEY"):
            BailianReranker(
                api_key=blank,
                base_url=_BASE_URL,
                spec=_spec(),
                retry=_retry(),
                http_client=_Transport(),
            )

    reranker, transport, _, _ = _make()
    _ask(reranker)
    header = transport.sent[0].headers["authorization"]
    assert header == f"Bearer {_KEY}"
    assert _KEY not in json.dumps(transport.built[0]["json"])


def test_a_blank_base_url_is_refused() -> None:
    """空 base 会让 SDK 拼出一个相对路径，那一路要等到发请求才炸，且报错不像配置问题。"""
    with pytest.raises(ValueError, match="base_url"):
        BailianReranker(api_key=_KEY, base_url="  ", spec=_spec(), retry=_retry())


def test_the_spec_refuses_a_blank_or_padded_model_name() -> None:
    with pytest.raises(ValueError, match="模型名不能为空"):
        _spec(model="   ")
    with pytest.raises(ValueError, match="含空白"):
        _spec(model="qwen3.7 text-rerank")


def test_the_spec_refuses_a_nonpositive_timeout() -> None:
    """0 不是「不限」也不是「立刻超时」，它是一个没人能读出意图的值。"""
    for bad in (0, -1.0):
        with pytest.raises(ValueError, match="超时"):
            _spec(timeout_seconds=bad)


# ---------------------------------------------------------------- 上线的请求形状


def test_the_request_is_the_native_rerank_path_on_our_base_url() -> None:
    """实测 `_abs_url` **保留 base 的路径段**，不是只取 origin。

    所以「两个 base 不可互换」这件事同时落在两处：host 换成 compatible-mode 域名会 404，
    路径前缀从 `/api/v1` 变成 `/compatible-mode/v1` 也一样 404。断整串而不是 endswith——
    后者对「base 的路径段被丢掉」这个方向是瞎的，而那正是拼 URL 最容易犯的一半。
    """
    reranker, transport, _, _ = _make()

    _ask(reranker)

    assert transport.sent[0].method == "POST"
    assert transport.sent[0].url.path == _BASE_PATH + _PATH_TAIL
    assert str(transport.sent[0].url).startswith(_BASE_URL)


def test_the_deployment_dashscope_base_url_cannot_bleed_onto_rerank(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """实测：SDK 在 `base_url=None` 时读 `DASHSCOPE_BASE_URL`。

    而 `Settings.dashscope_base_url`（compatible-mode）读的正是同一个变量名——部署侧导出它
    是正常操作，于是重排会打到 `.../compatible-mode/v1/services/rerank/...`，一个 404。
    本实现恒显式传 base，所以这条环境变量**不该**出现在 URL 里。
    """
    monkeypatch.setenv("DASHSCOPE_BASE_URL", "https://bleed.invalid/compatible-mode/v1")
    reranker, transport, _, _ = _make()

    _ask(reranker)

    assert "bleed.invalid" not in str(transport.sent[0].url)
    assert str(transport.sent[0].url).startswith("https://rerank.invalid/api/v1")


def test_the_body_carries_query_documents_and_top_n_in_candidate_order() -> None:
    """下标语义的唯一前提：送出去的顺序就是我们手里的候选顺序。"""
    reranker, transport, _, _ = _make()
    documents = ("第三", "第一", "第二")

    reranker.rerank(query="问题", documents=documents, top_n=3)

    assert transport.built[0]["json"] == {
        "model": _MODEL,
        "input": {"query": "问题", "documents": ["第三", "第一", "第二"]},
        "parameters": {"top_n": 3},
    }


def test_the_timeout_on_the_wire_is_ours_not_the_sdks_three_hundred_seconds() -> None:
    """实测 SDK 的默认读预算是 300 秒，而 per-call float **原样透传**、不展开。

    重排排在检索里，等它 300 秒等于让一次问答挂死在「可选增强」上。
    另一条是本轮改过来的：`_resolve_timeout` 那层 `connect=5.0` 只作用于**客户端级**入参，
    per-call 走 `resolve_timeout` 后直接进 `build_request`（实测替身收到的是裸 float）。
    所以本实现自己拼 `httpx.Timeout(read, connect=5.0)`——否则改读预算会顺带把 connect
    从 5 秒放宽到 8 秒，一次端点不可达要等满读预算才失败。断的是真到达 `build_request`
    的那个对象，不是构造参数。
    """
    reranker, transport, _, _ = _make()
    _ask(reranker)
    timeout = transport.built[0]["timeout"]
    assert isinstance(timeout, httpx.Timeout)
    assert (timeout.connect, timeout.read) == (5.0, 8.0)

    shorter, short_transport, _, _ = _make(spec=_spec(timeout_seconds=1.5))
    _ask(shorter)
    assert short_transport.built[0]["timeout"].read == 1.5
    assert short_transport.built[0]["timeout"].connect == 5.0


# ---------------------------------------------------------------- 失败分派与重试环


def test_the_sdk_does_not_retry_underneath_us() -> None:
    """实测 SDK 默认 `max_retries=2`：三个 500 会变成 3x3=9 发，而熔断只看得见最后一跳。

    断的是「发几次」而不是「等了多久」——`run_call` 的重试预算是 3，所以 3 发就是
    SDK 那一层被关干净的唯一可观察形状。

    **本条只在两处 `max_retries=0` 同时被删时才红**（2026-12-09 变异复验实测：只删 per-call
    或只删客户端级那处都仍然 110 passed，因为另一处独立就够）。这不是测试失效，是实现刻意
    留的双保险——SDK 的两层入参谁覆盖谁没有公开契约，钉一层就等于赌那个优先级不变。
    看到「删掉一处照样绿」时**不要**把它当冗余清理掉。
    """
    reranker, transport, reports, waits = _make((500, _failure("InternalError")))

    with pytest.raises(ModelCallError):
        _ask(reranker)

    assert len(transport.sent) == 3
    assert [report.attempt for report in reports] == [1, 2, 3]
    assert len(waits) == 2  # 睡在尝试之间，不是尝试之内


def test_a_rate_limited_attempt_is_retried_and_the_second_wins() -> None:
    reranker, transport, reports, _ = _make(
        (429, _failure("Throttling.RateQuota")), (200, _verdict((1, 0.8)))
    )

    hits = _ask(reranker)

    assert len(transport.sent) == 2
    assert [report.is_success for report in reports] == [False, True]
    assert reports[0].kind is FailureKind.RATE_LIMITED
    assert [(hit.index, hit.score) for hit in hits] == [(1, 0.8)]


def test_an_authentication_failure_stops_at_the_first_attempt() -> None:
    """凭据错重跑一百次也不会变对。实测 200 + `InvalidApiKey` 仍被 SDK 抛成异常，
    且 `status_code` 被硬编码成 200——所以判据只能是类，不是状态码。
    """
    reranker, transport, reports, waits = _make((200, _failure("InvalidApiKey")))

    with pytest.raises(ModelCallError) as caught:
        _ask(reranker)

    assert len(transport.sent) == 1
    assert waits == []
    assert caught.value.kind is FailureKind.AUTH
    assert reports[-1].kind is FailureKind.AUTH


def test_a_transport_failure_is_classified_not_re_raised_bare() -> None:
    """连接类失败由 SDK 包成 `APIConnectionError`（`__cause__` 是原始 httpx 异常）。

    分类表若追不到 `__cause__`，一次真故障会被洗成 `UNKNOWN`——既不进熔断桶也不重试。
    """
    reranker, transport, reports, waits = _make()
    transport.raised = httpx.ConnectError("connection refused")

    with pytest.raises(ModelCallError) as caught:
        _ask(reranker)

    assert caught.value.kind is FailureKind.NETWORK
    assert len(transport.sent) == 3
    assert len(waits) == 2
    assert {report.kind for report in reports} == {FailureKind.NETWORK}


def test_the_breaker_hears_about_the_failure() -> None:
    """漏传 `breaker=` 不会让任何用例失败，只会让重排模型永远不进熔断——上游 500 时
    每个问题都重新捶三发。
    """
    breaker = CircuitBreaker(BreakerPolicy(failure_threshold=1, min_calls=1, open_seconds=30.0))
    reranker, _, _, _ = _make(
        (500, _failure("InternalError")), retry=_retry(attempts=1), breaker=breaker
    )

    with pytest.raises(ModelCallError):
        _ask(reranker)

    assert breaker.allow(_MODEL) is False
    # 正对照：没失败过的另一个模型不该被牵连
    assert breaker.allow("other-model") is True


def test_the_error_text_never_quotes_the_documents() -> None:
    """正文经重排器进上游，也进 SDK 的错误 message。`ModelCallError` 的对外文本必须自己筛。"""
    reranker, _, _, _ = _make((500, _failure("InternalError", message=f"upstream saw {_MARKER}")))

    with pytest.raises(ModelCallError) as caught:
        _ask(reranker)

    assert _MARKER not in str(caught.value)
    assert _MARKER not in str(caught.value.detail)


# ---------------------------------------------------------------- 环外校验：唯一的静默探测器


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"output": {}},
        {"output": {"results": []}},
        {"output": "模型没回答"},
        {"output": {"results": None}},
    ],
    ids=["no-output", "empty-output", "empty-list", "scalar-output", "null-results"],
)
def test_a_200_with_no_verdicts_is_not_an_empty_answer(payload: dict[str, Any]) -> None:
    """实测这五种形状都解析成 `results=[]` 且 `is_error=False`，SDK 一句错都不报。

    顺着 `rerank_visible` 下去就是「零条 + `RERANK_TRIMMED`」，生成层据此拒答。
    宁可抛错让检索退回融合序（`RERANK_FAILED`）：**少一次重排只是排序差一点**。
    抛在环外，所以只发一次——重试它只会再拿一次同样的空判决。
    """
    reranker, transport, reports, _ = _make((200, payload))

    with pytest.raises(RerankResponseError):
        _ask(reranker)

    assert len(transport.sent) == 1
    assert len(reports) == 1
    assert reports[0].is_success  # 执行器那一层确实「成功」了


def test_a_populated_verdict_set_still_passes_the_empty_check() -> None:
    reranker, _, _, _ = _make((200, _verdict((0, 0.5))))

    assert [hit.index for hit in _ask(reranker, count=1)] == [0]


def test_the_empty_verdict_error_names_the_model_and_counts_only() -> None:
    reranker, _, _, _ = _make((200, {"output": {}}))

    with pytest.raises(RerankResponseError) as caught:
        _ask(reranker)

    assert _MODEL in str(caught.value)
    assert _MARKER not in str(caught.value)


# ---------------------------------------------------------------- 触网前的形状守卫


def test_no_documents_means_no_request_and_a_plain_value_error() -> None:
    """实测 `documents=[]` 让 SDK 抛**裸 `ValueError`**（零跳）。

    它不属 `DashScopeError` 家族，被 `run_call` 收进去就是 `UNKNOWN` → `ModelCallError`
    （502「模型没跑成」）。那是调用方的形状 bug，必须原样是 `ValueError`。
    """
    reranker, transport, _, _ = _make()

    with pytest.raises(ValueError) as caught:
        reranker.rerank(query="问题", documents=(), top_n=1)

    assert not isinstance(caught.value, ModelCallError)
    assert transport.sent == []


def test_a_blank_query_means_no_request() -> None:
    reranker, transport, _, _ = _make()

    with pytest.raises(ValueError, match="query"):
        reranker.rerank(query="   ", documents=("甲",), top_n=1)

    assert transport.sent == []


def test_a_bare_string_is_not_a_document_list() -> None:
    """`tuple("甲乙")` 会得到两条「字符」，下标照样合法，于是每条评分都安在错的那段正文上。"""
    reranker, transport, _, _ = _make()

    with pytest.raises(TypeError, match="documents"):
        reranker.rerank(query="问题", documents="甲乙丙", top_n=3)  # type: ignore[arg-type]

    assert transport.sent == []
    # 正对照：同样的内容写成元组就正常发
    assert [hit.index for hit in reranker.rerank(query="问题", documents=("甲乙丙",), top_n=1)] == [
        0
    ]


def test_a_non_string_query_or_candidate_is_refused_as_a_type_error() -> None:
    """形状错必须是 `TypeError` 而不是让 SDK 把它 JSON 成一串数字发出去。

    `documents=(1, 2)` 的实测下场取决于 SDK 的序列化：要么 400（一次 `UPSTREAM_ERROR` 降级，
    没人会去查调用方），要么服务端宽容地收下并给出按「1」「2」排的序——两种都比当场拒更糟。
    与 `embeddings._as_texts` 同一族守卫，正对照是同一批调用里字符串照样过。
    """
    reranker, transport, _, _ = _make()

    with pytest.raises(TypeError, match="query"):
        reranker.rerank(query=7, documents=("甲",), top_n=1)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="第 2 条"):
        reranker.rerank(query="问题", documents=("甲", 7), top_n=2)  # type: ignore[arg-type]

    assert transport.sent == []
    assert [
        hit.index for hit in reranker.rerank(query="问题", documents=("甲", "乙"), top_n=2)
    ] == [0]


def test_a_nonpositive_top_n_means_no_request() -> None:
    """`top_n=0` 在 SDK 侧会被**整个省略**（实测 body 里 `parameters` 为空），
    于是请求打出去、语义变成「模型自己决定回几条」——与本层的截断口径无关却影响返回条数。
    """
    reranker, transport, _, _ = _make()

    for bad in (0, -3):
        with pytest.raises(ValueError, match="top_n"):
            reranker.rerank(query="问题", documents=("甲",), top_n=bad)

    assert transport.sent == []


# ---------------------------------------------------------------- 返回形状与归属


def test_hits_keep_the_candidate_index_and_the_upstream_order() -> None:
    """下标是**候选列表里的位置**，不是名次；次序按上游给的顺序原样交出去。

    重排在这里不做二次排序：`rerank_visible` 的破并列规则依赖「上游顺序」这个输入。
    """
    reranker, _, _, _ = _make((200, _verdict((2, 0.95), (0, 0.4), (1, 0.1))))

    hits = _ask(reranker)

    assert [hit.index for hit in hits] == [2, 0, 1]
    assert all(isinstance(hit, RerankHit) for hit in hits)


def test_the_hit_type_is_shared_with_the_retrieval_layer() -> None:
    """`RerankHit` 的所有权挪到 `llm/` 后，retrieval 侧必须是**同一个类对象**。

    两套同名类在 mypy 之外不会报错（构造参数一模一样），但 `isinstance` 与降级分支的
    类型收窄会各认各的，替身与真实现从此不能互换。
    """
    assert RetrievalRerankHit is RerankHit
    assert isinstance(RerankHit(index=1, score=0.5), RetrievalRerankHit)


def test_the_module_never_derives_a_failure_kind_itself() -> None:
    """分类只有一个入口（`llm/call.py` 内部调 `classify_exception`）。

    本模块再判一次状态码，就是同一件事有两套口径——而 rerank 的 `status_code` 在成功时是
    `None`、在业务错误时被硬编码成 `200`（实测），按码判尤其容易写错。

    判据走 AST 不走子串：本模块的 docstring 成段在解释「为什么不自己分类」，按文本数会把
    解释本身数成违规（`workers/` 的事务配额用例就是这么红过一次）。
    """
    source = inspect.getsource(inspect.getmodule(BailianReranker) or "")
    tree = ast.parse(source)

    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert not any(name and name.endswith("classify") for name in imported)
    attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert "status_code" not in attributes


# ---------------------------------------------------------------- 与检索层的接合


def _chunks(count: int = 3) -> tuple[RetrievedChunk, ...]:
    return tuple(
        RetrievedChunk(
            chunk_id=index,
            text=f"候选{index}",
            dense_rank=index,
            rrf_score=1 / (60 + index),
            final_score=1 / (60 + index),
        )
        for index in range(1, count + 1)
    )


def test_the_real_reranker_moves_a_result_off_the_fused_order() -> None:
    """这笔交付的验收项：`Reranker` 协议第一次有真实现，次序真的离开 RRF。

    候选 1/2/3 按融合序进来，模型说 3 最相关，出去就得是 3 在最前且 source 变 `RERANKED`。
    """
    reranker, transport, _, _ = _make((200, _verdict((2, 0.9), (0, 0.5), (1, 0.2))))
    candidates = _chunks()

    outcome = rerank_visible(candidates, query_text="问题", reranker=reranker, top_n=3)

    assert [chunk.chunk_id for chunk in outcome.chunks] == [3, 1, 2]
    assert {chunk.source for chunk in outcome.chunks} == {RankSource.RERANKED}
    assert outcome.degraded == ()
    # 传给模型的是候选数而不是最终条数
    assert json.loads(transport.sent[0].content)["parameters"]["top_n"] == 3


def test_an_upstream_failure_degrades_to_the_fused_order_instead_of_failing() -> None:
    """重排挂了不能拖垮检索：`rerank_visible` 的兜底 + 本模块的 `ModelCallError` 得对上。

    断的两端缺一不可——真实现抛出的是 502 的 `AppError`，若它绕过了 `except Exception`
    （比如变成 `BaseException`），检索就会整条失败而不是降级。
    """
    reranker, _, _, _ = _make((500, _failure("InternalError")), retry=_retry(attempts=1))
    candidates = _chunks()

    outcome = rerank_visible(candidates, query_text="问题", reranker=reranker, top_n=3)

    assert [chunk.chunk_id for chunk in outcome.chunks] == [1, 2, 3]
    assert outcome.degraded and outcome.degraded[0].value == "rerank_failed"


def test_a_200_with_no_verdicts_degrades_instead_of_emptying_the_answer() -> None:
    """本模块存在的理由接到下游的形状：空判决集**不能**变成「零条 + `RERANK_TRIMMED`」。

    那条形状走到生成层就是拒答——一次上游故障伪装成「知识库里没有问题答案」，而处置人会被
    指去查知识库内容。`BailianReranker` 在环外抛 `RerankResponseError`，`rerank_visible` 的
    `except Exception` 把它折成 `RERANK_FAILED`：候选还是三条、还是融合序，答案照出。
    """
    reranker, _, _, _ = _make((200, {"output": {"results": []}}))
    candidates = _chunks()

    outcome = rerank_visible(candidates, query_text="问题", reranker=reranker, top_n=3)

    assert [chunk.chunk_id for chunk in outcome.chunks] == [1, 2, 3]
    assert outcome.degraded and outcome.degraded[0].value == "rerank_failed"
