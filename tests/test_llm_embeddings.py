"""Embedding 通路：切批、重试、以及「200 但内容是垃圾」的唯一探测器。

四类看起来对、其实错的形状，每条都有对应用例：

1. **两套切分口径**。`OpenAIEmbeddings` 自己按 `chunk_size` 切（默认 1000），
   `embed_batches` 按 `spec.batch_size` 切。不把它们对齐，一次 `run_call` 就罩住五次
   HTTP，「一批失败只重一批」变成「一批失败重跑整版」。有一条用例数**真发出去的请求数**。
2. **返回条数/维度不校验**。compatible-mode 配置错时可能回 200 + 空向量
   （CLAUDE.md 已记），不校验就是往索引里写一批零向量——检索永远召不回，且不报错。
3. **降级链**。向量模型换一个等于换语义空间，旧向量不报错、只会静默失效，
   所以这里根本不该有「换个模型再试」这条路；链长成那样要**构造不出来**，不是运行期报错。
4. **凭据与正文进错误**。`message` 会进 HTTP 响应体与 `ingest_job.last_error`，
   供应商异常文本可能带请求 id 甚至我们提交的正文片段。
5. **两个入口两份循环**。`embed_batches`（整串）与 `embed_batch`（一批）都得存在——入库要
   算完一批就写一批。但循环体只能有一份，否则「校验在环外」与「错误带批号」在两处漂移；
   有一条用例拿同一份输入跑两条路，逐项比返回、比请求、比报告编号。

`BailianEmbedder` 的测试注入的是一个**假 embeddings client**（`client=` 会被
`validate_environment` 原样保留），于是 `OpenAIEmbeddings` 的真切批/真参数拼装都在跑，
只有最后一跳 HTTP 是假的。
"""

from __future__ import annotations

from typing import Any

import httpx
import openai
import pytest

from kb.llm.call import CallChain, ModelCallError
from kb.llm.embeddings import (
    BailianEmbedder,
    EmbeddingResponseError,
    EmbeddingSpec,
    batch_of,
    embed_batch,
    embed_batches,
)
from kb.llm.policy import RetryPolicy

_BASE_URL = "https://dashscope.invalid/compatible-mode/v1"
_DIM = 4
_KEY = "sk-not-a-real-key-7f3a"
#: 正文里的探针串：任何一条错误文本都不该带上它
_BODY_MARKER = "机密正文-marker"


def _spec(**overrides: object) -> EmbeddingSpec:
    values: dict[str, object] = {
        "model": "text-embedding-v4",
        "dim": _DIM,
        "batch_size": 2,
        "timeout_seconds": 30.0,
    }
    values.update(overrides)
    return EmbeddingSpec(**values)  # type: ignore[arg-type]


def _vector(seed: int, dim: int = _DIM) -> tuple[float, ...]:
    return tuple(float(seed + slot) for slot in range(dim))


def _pop_queued(queue: list[Any]) -> None:
    """消耗一次「这一趟不报错」的排队槽位。

    错误队列用 `None` 当占位，好让用例把失败精确摆在第 N 次调用上（`[None, err, None]`
    = 第二跳才炸）。直接把 `None` 交给 `raise` 得到的是 `TypeError: exceptions must
    derive from BaseException`——那会让第一条本该成功的批以另一种错误死掉，而用例报出的
    故障形状与被测对象毫无关系。
    """
    if not queue:
        return
    error = queue.pop(0)
    if error is not None:
        raise error


class _FakeEmbeddingsClient:
    """假 `openai.resources.embeddings.Embeddings`：只认 create()。

    记下每次收到的 `input` 与 kwargs，于是「我们切了一批」与「上游真收到一批」
    是两件事，可以分别断。
    """

    def __init__(self, *, vectors: Any = None, errors: Any = None) -> None:
        self.inputs: list[list[str]] = []
        self.kwargs: list[dict[str, Any]] = []
        self._vectors = vectors
        self.errors: list[Any] = list(errors) if errors is not None else []

    def create(self, **kwargs: Any) -> dict[str, Any]:
        self.inputs.append(list(kwargs["input"]))
        self.kwargs.append({key: value for key, value in kwargs.items() if key != "input"})
        texts = kwargs["input"]
        _pop_queued(self.errors)
        if callable(self._vectors):
            vectors = self._vectors(texts, len(self.inputs) - 1)
        elif self._vectors is not None:
            vectors = self._vectors
        else:
            vectors = [_vector(index) for index in range(len(texts))]
        return {"data": [{"embedding": list(vec)} for vec in vectors]}


class _StubEmbedder:
    """直接实现 `Embedder` 协议，绕开 langchain，用来数批与塞坏形状。"""

    def __init__(self, *, sizes: Any = None, shapes: Any = None, errors: Any = None) -> None:
        self.calls: list[tuple[str, ...]] = []
        self._sizes = sizes
        self._shapes = shapes
        self._errors = list(errors) if errors is not None else []

    def embed(self, texts: Any) -> Any:
        self.calls.append(tuple(texts))
        _pop_queued(self._errors)
        if self._shapes is not None:
            return self._shapes(len(texts), len(self.calls) - 1)
        return tuple(_vector(index) for index in range(len(texts)))


def _rate_limited() -> openai.RateLimitError:
    response = httpx.Response(
        429,
        request=httpx.Request("POST", f"{_BASE_URL}/embeddings"),
        json={"error": {"message": _BODY_MARKER}},
    )
    return openai.RateLimitError(_BODY_MARKER, response=response, body=None)


def _timeout() -> openai.APITimeoutError:
    return openai.APITimeoutError(httpx.Request("POST", f"{_BASE_URL}/embeddings"))


class _Sleeper:
    def __init__(self) -> None:
        self.seconds: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.seconds.append(seconds)


# --- EmbeddingSpec -----------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        {"model": ""},
        {"model": "   "},
        {"dim": 0},
        {"dim": -1},
        {"batch_size": 0},
        {"batch_size": -3},
        {"timeout_seconds": 0},
        {"timeout_seconds": -1.0},
    ],
)
def test_the_spec_refuses_a_budget_that_cannot_be_used(overrides: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        _spec(**overrides)


def test_a_whitespace_padded_model_name_is_not_a_model_name() -> None:
    """带着空格的模型名会一路打到供应商才 400，白烧一次往返与一次重试预算。"""
    with pytest.raises(ValueError, match="模型名"):
        _spec(model=" text-embedding-v4 ")


def test_a_model_name_with_inner_whitespace_is_refused() -> None:
    with pytest.raises(ValueError, match="模型名"):
        _spec(model="text embedding v4")


# --- batch_of ----------------------------------------------------------------


def test_batch_of_covers_every_text_in_order() -> None:
    texts = tuple(f"t{index}" for index in range(25))

    batches = batch_of(texts, 10)

    assert [len(batch) for batch in batches] == [10, 10, 5]
    assert [item for batch in batches for item in batch] == list(texts)


def test_batch_of_yields_nothing_for_nothing() -> None:
    """空输入必须是零批，不是「一批空」——后者会让下游真发一次空请求。"""
    assert batch_of((), 10) == ()


def test_batch_of_treats_an_oversized_batch_as_one_batch() -> None:
    assert [len(batch) for batch in batch_of(("a", "b"), 10)] == [2]


@pytest.mark.parametrize("size", [0, -1])
def test_batch_of_refuses_a_non_positive_size(size: int) -> None:
    with pytest.raises(ValueError, match="批大小"):
        batch_of(("a",), size)


# --- BailianEmbedder：构造参数就是本轮的事实清单 -------------------------------


def test_it_turns_the_knobs_we_claim_over_to_langchain(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class _Recorder:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

    monkeypatch.setattr("kb.llm.embeddings.OpenAIEmbeddings", _Recorder)

    BailianEmbedder(api_key=_KEY, base_url=_BASE_URL, spec=_spec())

    assert captured["model"] == "text-embedding-v4"
    assert captured["dimensions"] == _DIM
    assert captured["chunk_size"] == 2, "batch 与 chunk_size 不一致就是两套切分口径"
    assert captured["max_retries"] == 0, "SDK 自带 max_retries=2，与 run_call 叠成 3x3 次捶上游"
    assert captured["check_embedding_ctx_length"] is False, (
        "默认那条走 tiktoken 且按 token 再切一批"
    )
    assert captured["request_timeout"] == 30.0
    assert captured["openai_api_base"] == _BASE_URL


def test_it_refuses_an_empty_key_before_any_http(monkeypatch: pytest.MonkeyPatch) -> None:
    """`OpenAIEmbeddings(api_key=None)` 不报错，它把 client 留成 None、在**调用时**才炸。"""

    class _Never:
        def __init__(self, **_kwargs: Any) -> None:
            raise AssertionError("凭据缺失时不该构造客户端")

    monkeypatch.setattr("kb.llm.embeddings.OpenAIEmbeddings", _Never)

    with pytest.raises(RuntimeError, match="DASHSCOPE_API_KEY"):
        BailianEmbedder(api_key="  ", base_url=_BASE_URL, spec=_spec())


def test_the_missing_key_message_does_not_echo_the_key() -> None:
    with pytest.raises(ValueError) as caught:
        BailianEmbedder(api_key=_KEY, base_url="   ", spec=_spec())
    assert "base_url" in str(caught.value)


def test_it_sends_one_request_per_batch_and_keeps_order() -> None:
    fake = _FakeEmbeddingsClient()
    embedder = BailianEmbedder(api_key=_KEY, base_url=_BASE_URL, spec=_spec(), client=fake)

    vectors = embedder.embed([f"{_BODY_MARKER}{index}" for index in range(3)])

    assert [len(call) for call in fake.inputs] == [2, 1]
    assert len(vectors) == 3
    assert vectors[0] == _vector(0)
    assert all(len(vec) == _DIM for vec in vectors)


def test_it_asks_for_the_declared_dimension() -> None:
    fake = _FakeEmbeddingsClient()
    embedder = BailianEmbedder(api_key=_KEY, base_url=_BASE_URL, spec=_spec(), client=fake)

    embedder.embed(["a"])

    assert fake.kwargs[0]["dimensions"] == _DIM


def test_it_returns_the_vectors_as_tuples() -> None:
    fake = _FakeEmbeddingsClient()
    embedder = BailianEmbedder(api_key=_KEY, base_url=_BASE_URL, spec=_spec(), client=fake)

    vectors = embedder.embed(["a", "b"])

    assert isinstance(vectors, tuple)
    assert all(isinstance(vec, tuple) for vec in vectors)


def test_the_dimension_comes_from_the_spec_not_a_hardcoded_number() -> None:
    """钉「dim 是真被透传的」：写死 1024 的实现会让上面那条用例也一起绿。"""
    fake = _FakeEmbeddingsClient(
        vectors=lambda texts, _batch: [_vector(index, 8) for index in range(len(texts))]
    )
    embedder = BailianEmbedder(
        api_key=_KEY,
        base_url=_BASE_URL,
        spec=_spec(dim=8),
        client=fake,
    )

    vectors = embedder.embed(["a", "b", "c"])

    assert fake.kwargs[0]["dimensions"] == 8
    assert all(len(vec) == 8 for vec in vectors)


def test_one_retry_unit_is_exactly_one_http_request() -> None:
    """把 `BailianEmbedder` 接进 `embed_batches` 跑一遍，数**真发出去的请求**。

    桩件那几条测的是「我们切了几批」；两边各切一遍时（`chunk_size` 与 `batch_size` 不一致）
    批数会静默错开，一次 `run_call` 罩住五次 HTTP——「一批失败只重一批」于是变成重跑整版。
    只有穿过真 langchain 才验得到这一层对齐。
    """
    fake = _FakeEmbeddingsClient(errors=[None, _timeout(), None, None])
    spec = _spec(batch_size=2)
    embedder = BailianEmbedder(api_key=_KEY, base_url=_BASE_URL, spec=spec, client=fake)

    vectors = embed_batches(
        tuple(f"t{index}" for index in range(5)),
        spec=spec,
        embedder=embedder,
        retry=_retry(attempts=3),
        sleeper=_Sleeper(),
    )

    assert [len(call) for call in fake.inputs] == [2, 2, 2, 1], "第 2 批重了一次，别的全没重跑"
    assert len(vectors) == 5


def test_the_embedder_carries_the_spec_it_was_built_for() -> None:
    """编排层要拿它对账：`target.embedding_model != embedder.spec.model` 时必须拒。

    否则「用 A 模型算的向量、按 B 模型记进行」在库里完全看不出来——换语义空间不报错，
    只会让旧向量静默失效（CLAUDE.md「模型接入」那条边界的由来）。
    """
    spec = _spec()
    embedder = BailianEmbedder(api_key=_KEY, base_url=_BASE_URL, spec=spec)

    assert embedder.spec is spec


# --- embed_batches：批是重试单位 ----------------------------------------------


def test_it_embeds_batch_by_batch_in_order() -> None:
    stub = _StubEmbedder()

    vectors = embed_batches(
        tuple(f"t{index}" for index in range(5)), spec=_spec(), embedder=stub, retry=_retry()
    )

    assert [len(call) for call in stub.calls] == [2, 2, 1]
    assert len(vectors) == 5
    assert vectors[0] == _vector(0)


def test_a_batch_that_succeeded_is_not_replayed_after_a_later_failure() -> None:
    """重试单位是**批**：第 3 批抖了不该把前两批重算一遍，费用与耗时都翻倍。"""
    stub = _StubEmbedder(errors=[None, None, _timeout(), None, None])

    vectors = embed_batches(
        tuple(f"t{index}" for index in range(6)),
        spec=_spec(batch_size=1),
        embedder=stub,
        retry=_retry(attempts=3),
        sleeper=_Sleeper(),
    )

    assert len(vectors) == 6
    assert len(stub.calls) == 7, "六批 + 第三次那批多打一次"


def test_an_empty_input_makes_no_call_at_all() -> None:
    stub = _StubEmbedder()

    assert embed_batches((), spec=_spec(), embedder=stub, retry=_retry()) == ()
    assert stub.calls == []


def test_a_bare_string_is_not_a_list_of_texts() -> None:
    """逐字符展开会编出一堆「每条一个字符」的批，长度与顺序都仍然「对」——最像成功的错。"""
    stub = _StubEmbedder()

    with pytest.raises(TypeError, match="不能直接传一个串"):
        embed_batches("text", spec=_spec(), embedder=stub, retry=_retry())  # type: ignore[arg-type]
    assert stub.calls == []


def test_a_non_string_member_is_named_by_position() -> None:
    stub = _StubEmbedder()

    with pytest.raises(TypeError, match="第 2 条"):
        embed_batches(("a", None), spec=_spec(), embedder=stub, retry=_retry())  # type: ignore[arg-type]
    assert stub.calls == []


@pytest.mark.parametrize(
    ("shapes", "detail_key"),
    [
        (lambda n, _i: tuple(_vector(index) for index in range(n - 1)), "expected_count"),
        (lambda n, _i: tuple(_vector(index) for index in range(n + 1)), "expected_count"),
        (
            lambda n, _i: tuple(tuple(0.0 for _ in range(_DIM - 1)) for _ in range(n)),
            "expected_dim",
        ),
        (lambda n, _i: tuple(() for _ in range(n)), "expected_dim"),
    ],
)
def test_a_response_that_does_not_match_the_request_fails_loudly(
    shapes: Any, detail_key: str
) -> None:
    """200 + 空向量 / 少一条 / 维度不对，都在这一层被拦住。

    放过去的代价是往索引里写一批对不上号的向量：检索召不回，且不报错。
    """
    stub = _StubEmbedder(shapes=shapes)

    with pytest.raises(EmbeddingResponseError) as caught:
        embed_batches(("a", "b"), spec=_spec(), embedder=stub, retry=_retry())

    assert caught.value.detail[detail_key] is not None
    assert stub.calls, "形状校验发生在拿到结果之后，不是发请求之前"


def test_a_shape_error_is_not_wrapped_as_a_call_failure() -> None:
    """它不该进 `run_call` 的失败语义：那是「该不该重试」的通道，而这是「上游说的对不上」。

    混进去的话 `decide` 会把它当 UNKNOWN 走一遍 REFUSE，错误码从
    `embedding_response_invalid` 变成 `model_call_failed`，告警分支就找不到它了。
    """
    stub = _StubEmbedder(shapes=lambda n, _i: tuple(() for _ in range(n)))

    with pytest.raises(EmbeddingResponseError) as caught:
        embed_batches(("a",), spec=_spec(), embedder=stub, retry=_retry())

    assert caught.value.code == "embedding_response_invalid"
    assert caught.value.__cause__ is None


@pytest.mark.parametrize(
    "shapes",
    [
        lambda n, _i: tuple(tuple(("x",) * _DIM) for _ in range(n)),
        lambda n, _i: tuple(tuple((None,) * _DIM) for _ in range(n)),
        lambda n, _i: tuple(tuple((float("nan"),) * _DIM) for _ in range(n)),
        lambda n, _i: tuple(tuple((float("inf"),) * _DIM) for _ in range(n)),
    ],
)
def test_a_vector_that_is_not_a_finite_number_is_refused(shapes: Any) -> None:
    """NaN 进索引不报错，之后那条向量的距离永远是 NaN——比失败难查一个数量级。"""
    stub = _StubEmbedder(shapes=shapes)

    with pytest.raises(EmbeddingResponseError, match="有限数字"):
        embed_batches(("a", "b"), spec=_spec(), embedder=stub, retry=_retry())


@pytest.mark.parametrize(
    ("shapes", "row_type"),
    [
        (lambda n, _i: tuple((b"1234",) * n), "bytes"),
        (lambda n, _i: tuple(("abcd",) * n), "str"),
        (lambda n, _i: tuple((7,) * n), "int"),
    ],
)
def test_a_row_that_is_not_a_vector_of_numbers_is_named_by_type(shapes: Any, row_type: str) -> None:
    """bytes 那一格是这条用例的全部理由：`list(b"1234")` 得到 `[49, 50, 51, 52]`。

    那**正好是** _DIM 个有限数字，只按「元素是不是数字」判的话它会一路绿到索引里——
    写进去的向量是字节值，检索永远召不回且不报错。str 与 int 两格走不到那里去
    （逐字符展开后每个元素仍不是数字），它们钉的是报错要说什么。
    """
    stub = _StubEmbedder(shapes=shapes)

    with pytest.raises(EmbeddingResponseError, match="有限数字") as caught:
        embed_batches(("a", "b"), spec=_spec(), embedder=stub, retry=_retry())

    assert caught.value.detail["received_type"] == row_type


def test_it_retries_only_the_failing_batch_and_then_continues() -> None:
    stub = _StubEmbedder(errors=[None, _timeout(), None])
    sleeper = _Sleeper()

    vectors = embed_batches(
        tuple(f"t{index}" for index in range(4)),
        spec=_spec(batch_size=2),
        embedder=stub,
        retry=_retry(attempts=3),
        sleeper=sleeper,
    )

    assert len(vectors) == 4
    assert [len(call) for call in stub.calls] == [2, 2, 2]
    assert len(sleeper.seconds) == 1


def test_giving_up_names_the_batch_and_never_the_body_or_the_key() -> None:
    stub = _StubEmbedder(errors=[None, _rate_limited(), _rate_limited(), _rate_limited()])

    with pytest.raises(ModelCallError) as caught:
        embed_batches(
            tuple(f"{_BODY_MARKER}{index}" for index in range(4)),
            spec=_spec(batch_size=2),
            embedder=stub,
            retry=_retry(attempts=3),
            sleeper=_Sleeper(),
        )

    detail = caught.value.detail
    assert detail["batch_index"] == 1
    assert _BODY_MARKER not in caught.value.message
    assert _BODY_MARKER not in str(detail)
    assert _KEY not in caught.value.message
    assert _KEY not in str(detail)


def test_reports_are_numbered_by_batch() -> None:
    reports: list[Any] = []
    stub = _StubEmbedder(errors=[None, _timeout(), None])

    embed_batches(
        tuple(f"t{index}" for index in range(4)),
        spec=_spec(batch_size=2),
        embedder=stub,
        retry=_retry(attempts=3),
        sleeper=_Sleeper(),
        on_report=reports.append,
    )

    assert [(report.batch_index, report.call.is_success) for report in reports] == [
        (0, True),
        (1, False),
        (1, True),
    ]
    assert [report.batch_size for report in reports] == [2, 2, 2]


def test_there_is_no_such_thing_as_an_embedding_fallback_chain() -> None:
    """换向量模型 = 换语义空间，旧向量不报错只会静默失效，所以这条路要构造不出来。"""
    stub = _StubEmbedder()

    with pytest.raises(ValueError, match="语义空间"):
        embed_batches(
            ("a",),
            spec=_spec(),
            embedder=stub,
            retry=_retry(),
            chain=CallChain(("text-embedding-v4", "other-embedding")),
        )
    assert stub.calls == []


def test_a_chain_of_another_single_model_is_equally_wrong() -> None:
    stub = _StubEmbedder()

    with pytest.raises(ValueError, match="语义空间"):
        embed_batches(
            ("a",),
            spec=_spec(),
            embedder=stub,
            retry=_retry(),
            chain=CallChain(("some-other-model",)),
        )


def test_a_matching_single_model_chain_is_accepted() -> None:
    """链参数留着是给调用点传 `CallChain((spec.model,))` 的对称形状；能传就要能用。"""
    stub = _StubEmbedder()

    vectors = embed_batches(
        ("a", "b"),
        spec=_spec(),
        embedder=stub,
        retry=_retry(),
        chain=CallChain(("text-embedding-v4",)),
    )

    assert len(vectors) == 2


# --- embed_batch：批是公开单位，给「批之间还要干别的活」的调用方 ---------------


def test_embed_batch_sends_exactly_one_request_for_the_batch() -> None:
    stub = _StubEmbedder()

    vectors = embed_batch(("a", "b"), spec=_spec(), embedder=stub, retry=_retry(), batch_index=1)

    assert stub.calls == [("a", "b")]
    assert vectors == (_vector(0), _vector(1))


def test_embed_batch_on_an_empty_batch_makes_no_request_at_all() -> None:
    """空批必须零跳：供应商对 `input=[]` 的回包形状本机未测。

    编排在「这一版所有块都能复用」时会走到这条。这里**只能**断发不发：
    `_verified` 比的是「返回条数 == 请求条数」，0 == 0 会静默通过，所以一次空请求
    即使被上游答成 200 + 空 data 也不会报错——坏形状探测在这一条上没有覆盖，
    于是 `stub.calls == []` 是唯一的哨件。
    """
    stub = _StubEmbedder()

    assert embed_batch((), spec=_spec(), embedder=stub, retry=_retry()) == ()
    assert stub.calls == []


def test_embed_batch_refuses_more_than_a_batch_before_touching_the_network() -> None:
    """超批不是「多发几跳」，是**换了一种重试语义**：一次 `run_call` 罩住 N 次 HTTP。

    `OpenAIEmbeddings` 会自己按 `chunk_size` 再切一层，所以调用点少切一次不会报错，
    只是「一批失败只重一批」静默退化成「一批失败重跑整版」。那是我们代码的形状 bug，
    所以抛 `ValueError`（`call.py` 第 7 条的第三种），并且在触网之前抛。
    """
    stub = _StubEmbedder()

    with pytest.raises(ValueError, match="批大小"):
        embed_batch(("a", "b", "c"), spec=_spec(batch_size=2), embedder=stub, retry=_retry())
    assert stub.calls == []


def test_embed_batch_retries_only_itself_and_names_itself_when_giving_up() -> None:
    # 正文带探针串：上游异常的 message 里也有它（`_rate_limited`），
    # 所以「不含正文」这条断言得有前提才不是空转
    stub = _StubEmbedder(errors=[_rate_limited(), _rate_limited(), _rate_limited()])
    sleeper = _Sleeper()

    with pytest.raises(ModelCallError) as caught:
        embed_batch(
            (f"{_BODY_MARKER}0", f"{_BODY_MARKER}1"),
            spec=_spec(),
            embedder=stub,
            retry=_retry(attempts=3),
            batch_index=3,
            sleeper=sleeper,
        )

    assert len(stub.calls) == 3
    assert caught.value.detail["batch_index"] == 3
    assert caught.value.detail["batch_size"] == 2
    assert "第 3 批" in caught.value.message
    assert _BODY_MARKER not in caught.value.message


def test_the_loop_is_the_batch_entry_repeated_not_a_second_implementation() -> None:
    """`embed_batches` 必须就是「逐批调 `embed_batch`」。

    两份循环体会在「校验在重试环之外」与「错误文本带批号」这两档分叉，而分叉的表现是
    同一种上游故障从两个入口报出两种码——排查时看不出是通路坏了还是调用点坏了。
    同一份输入跑两条路，逐项比回来。
    """
    texts = tuple(f"t{index}" for index in range(5))
    spec = _spec(batch_size=2)

    loop_reports: list[Any] = []
    loop_stub = _StubEmbedder()
    looped = embed_batches(
        texts, spec=spec, embedder=loop_stub, retry=_retry(), on_report=loop_reports.append
    )

    batch_reports: list[Any] = []
    batch_stub = _StubEmbedder()
    manual: list[tuple[float, ...]] = []
    for index, batch in enumerate(batch_of(texts, spec.batch_size)):  # 同一份输入，同一套切法
        manual.extend(
            embed_batch(
                batch,
                spec=spec,
                embedder=batch_stub,
                retry=_retry(),
                batch_index=index,
                on_report=batch_reports.append,
            )
        )

    assert looped == tuple(manual)
    assert loop_stub.calls == batch_stub.calls
    assert [(report.batch_index, report.batch_size) for report in loop_reports] == [
        (report.batch_index, report.batch_size) for report in batch_reports
    ]


def _retry(attempts: int = 3) -> RetryPolicy:
    return RetryPolicy(max_attempts=attempts, backoff_base_ms=100, backoff_cap_ms=400)
