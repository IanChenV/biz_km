"""生成通路：客户端拼装、重试保护区的边界、交接之后那一次结算。

五类「看起来成功、其实错」的形状，每类都有对应用例：

1. **客户端参数**。`request_timeout` 不给就是完全无超时；`max_retries` 不关就是与执行器叠成
   3x3 捶上游；`stream_usage` 在自定义 base_url 下不自动开；`enable_thinking` 走 `model_kwargs`
   会静默不进 body；输出上限的线上字段名是 `max_completion_tokens`。这一组断**三层**——传进
   构造函数的参数、真构造出来的 `ChatOpenAI` 实例上留下的值、最后一跳 body 里的键名。只断
   kwargs 会放过「langchain 改名或吞字段」，只断实例看不出我们到底传了什么。
2. **重试保护区的边界**。`ChatOpenAI.stream()` 是惰性的（实测调用行不发请求），所以状态码错误
   在**首拉**时抛出。本文件用「开流计数」证明首拉确实发生在 `run_call` 里面：保护区外的首拉
   会让一次 429 直接逃成 502，而 `stream_started` 的语义同时变假。
3. **交接之后只有一个 catch、一次结算、零次重试**。异常原样上抛（同实例），`StreamSettled` 里的
   model / attempt 必须来自账本而不是链首——按链首猜，「降级到 B 之后断流」会在库里留下一个
   从不坏过的模型名。
4. **块语义**。只有合成块（空 content / usage 块）的流必须报成失败，而不是存成一条空答案；
   首字之前的块要**补交**回去，否则「答案有、计费数没有」。
5. **收尾**。每个开过的流关一次且只关一次：重试三次就是三条连接，漏在任何一条出口上都是
   连接泄漏，而单机看不出来。

替身分两层：`_Client` 是假 `ChatClient`（编排用例用，能精确数开流 / 关流 / 拉取），
`_Completions` 是假 SDK completions（真 `ChatOpenAI` 的拼装用例用）。**注入 client 仍要给非空
api_key**：langchain 还会构造 async 那一侧，空串报 `openai.OpenAIError: Missing credentials`
——那句话指向凭据，不像「测试替身给错了」，所以本文件把这条也钉了一枚。
"""

from __future__ import annotations

import dataclasses
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

import httpx
import openai
import pytest
from langchain_openai import ChatOpenAI
from openai.types.chat.chat_completion_chunk import (
    ChatCompletionChunk,
    Choice,
    ChoiceDelta,
    CompletionUsage,
)

from kb.llm import chat as chat_module
from kb.llm.breaker import FAILURE_GROUP_TRANSPORT, BreakerPolicy, BreakerState, CircuitBreaker
from kb.llm.call import CallChain, CallReport, ModelCallError
from kb.llm.chat import (
    BailianChatClient,
    ChatMessage,
    ChatRole,
    ChatSpec,
    StreamSettled,
    TokenUsage,
    chunk_has_text,
    chunk_text,
    chunk_usage,
    stream_chat,
)
from kb.llm.policy import (
    Action,
    FailureKind,
    FirstTokenTimeoutError,
    RetryPolicy,
    StreamStalledError,
    TimeoutPolicy,
)

_KEY = "sk-not-a-real-key-7f3a"
_BASE_URL = "https://dashscope.invalid/compatible-mode/v1"
#: 任何一条错误文本都不该带上用户正文（`message` 会进 HTTP 响应体与 `qa_message`）
_BODY_MARKER = "机密正文-marker"
#: 泵在**另一个线程**里收尾上游，关流计数只能等必要条件出现（见 `_wait_until`）
WAIT_SECONDS = 2.0
_CONNECT, _FIRST, _GAP, _TOTAL = 5.0, 15.0, 10.0, 45.0
_USAGE = CompletionUsage(prompt_tokens=11, completion_tokens=7, total_tokens=18)


def _response(status_code: int) -> httpx.Response:
    return httpx.Response(
        status_code,
        request=httpx.Request("POST", f"{_BASE_URL}/chat/completions"),
        json={"error": {"message": "server said"}},
    )


def _rate_limited() -> openai.RateLimitError:
    return openai.RateLimitError("slow down", response=_response(429), body=None)


def _spec(**overrides: object) -> ChatSpec:
    values: dict[str, object] = {
        "temperature": 0.2,
        "max_output_tokens": 2048,
        "enable_thinking": False,
    }
    values.update(overrides)
    return ChatSpec(**values)  # type: ignore[arg-type]


def _policy(**overrides: float) -> TimeoutPolicy:
    values: dict[str, float] = {
        "connect_seconds": _CONNECT,
        "first_token_seconds": _FIRST,
        "inter_chunk_seconds": _GAP,
        "total_budget_seconds": _TOTAL,
    }
    values.update(overrides)
    return TimeoutPolicy(**values)  # type: ignore[arg-type]


def _retry(max_attempts: int = 3) -> RetryPolicy:
    """退避取极小值：本文件断的是「睡了几次」，不是睡了多久。"""
    return RetryPolicy(max_attempts=max_attempts, backoff_base_ms=1, backoff_cap_ms=2)


def _chain(*models: str) -> CallChain:
    return CallChain(models=tuple(models))


def _messages(*pairs: tuple[ChatRole, str]) -> tuple[ChatMessage, ...]:
    if pairs:
        return tuple(ChatMessage(role=role, content=text) for role, text in pairs)
    return (
        ChatMessage(role=ChatRole.SYSTEM, content="只依据资料回答"),
        ChatMessage(role=ChatRole.USER, content=_BODY_MARKER),
    )


def _frozen_clock() -> float:
    """时钟钉住不动：预算永远不会「自己走到」，用例里的失败必须由剧本里的异常造成。"""
    return 0.0


def _no_sleep(_seconds: float) -> None:
    """默认 sleeper：不睡也不记数。要断「睡了几次」的用例自己传 `waits`。"""


class _ScriptedClock:
    """按剧本走的注入时钟，脚本用完停在最后一个值。

    停在末值而不是继续递增：用例要的是「下一步判据必然成立」，递增多少不由它决定——
    `judge_deadline` 用的是 `>=`，所以只要越过去就一直越着。
    """

    def __init__(self, values: Sequence[float]) -> None:
        self._values = list(values)

    def __call__(self) -> float:
        return self._values.pop(0) if len(self._values) > 1 else self._values[0]


def _wait_until(predicate: Callable[[], bool], message: str) -> None:
    """等一个**必要条件**成立，不是等某个耗时上限。

    泵线程关上游与消费者读到末块没有先后保证，所以关流计数只能等。到点不成立是带话的红，
    不是 flaky 的绿——与 `test_llm_streaming.py` 同一口径。
    """
    deadline = time.monotonic() + WAIT_SECONDS
    while not predicate():
        if time.monotonic() >= deadline:
            pytest.fail(message)
        time.sleep(0.005)


@dataclass(frozen=True, slots=True)
class _Chunk:
    """替身块：只暴露 `chunk_text` / `chunk_usage` 会读的那两个属性。"""

    content: object = ""
    usage_metadata: object = None


def _successes(reports: Sequence[CallReport]) -> list[CallReport]:
    """账本里的成功条目。`run_call` 不回传「哪个模型、第几次」，这是唯一的取法。"""
    return [report for report in reports if report.is_success]


def _collected(stream: Iterator[object]) -> list[str]:
    """按顺序读到流结束（或异常原样上抛），只留正文。

    异常照样抛出：调用它要么在 `pytest.raises` 里面，要么用例本就期望它跑完。
    """
    return [chunk_text(chunk) for chunk in stream]


# --------------------------------------------------------------------- 假 ChatClient


class _Upstream:
    """可数「拉了几次 / 关了几次」的上游迭代器；剧本里的异常实例表示「拉到这里就抛」。"""

    def __init__(self, script: Sequence[object]) -> None:
        self._script = list(script)
        self._cursor = 0
        self.pulls = 0
        self.closes = 0

    def __iter__(self) -> Iterator[object]:
        return self

    def __next__(self) -> object:
        self.pulls += 1
        if self._cursor >= len(self._script):
            raise StopIteration
        item = self._script[self._cursor]
        self._cursor += 1
        if isinstance(item, BaseException):
            raise item
        return item

    def close(self) -> None:
        self.closes += 1


class _Client:
    """假 `ChatClient`：按模型名给剧本，记录每一次开流。

    刻意不用生成器当上游：`ThreadPump._close_source` 关的是交给它的那个对象，而生成器在别的
    线程正 `next()` 它时 `close()` 会 `RuntimeError`（被 suppress 掉）——那样关流计数就成了
    竞态，正好毁掉本文件最想钉的那条「每条出口关一次」。
    """

    def __init__(self, scripts: dict[str, list[list[object]]]) -> None:
        self.calls: list[tuple[str, tuple[ChatMessage, ...]]] = []
        self.upstreams: list[_Upstream] = []
        self._scripts = scripts
        self._seen: dict[str, int] = {}

    def stream(self, model: str, messages: tuple[ChatMessage, ...]) -> Iterator[object]:
        self.calls.append((model, messages))
        pages = self._scripts[model]
        index = self._seen.get(model, 0)
        self._seen[model] = index + 1
        upstream = _Upstream(pages[min(index, len(pages) - 1)])
        self.upstreams.append(upstream)
        return upstream

    @property
    def opens(self) -> int:
        return len(self.upstreams)

    @property
    def closes(self) -> int:
        return sum(upstream.closes for upstream in self.upstreams)


def _driven(
    client: _Client,
    *models: str,
    messages: Sequence[Any] | None = None,
    retry: RetryPolicy | None = None,
    clock: Callable[[], float] = _frozen_clock,
    waits: list[float] | None = None,
    reports: list[CallReport] | None = None,
    settled: list[StreamSettled] | None = None,
    breaker: CircuitBreaker | None = None,
    policy: TimeoutPolicy | None = None,
) -> Iterator[object]:
    """把 `stream_chat` 的参数噪声收在一处，好让每条用例只写它要偏离的那一项。"""
    return stream_chat(
        _messages() if messages is None else messages,  # type: ignore[arg-type]
        client=client,
        chain=_chain(*(models or ("m",))),
        retry=retry or _retry(),
        policy=policy or _policy(),
        clock=clock,
        breaker=breaker,
        sleeper=waits.append if waits is not None else _no_sleep,
        on_report=reports.append if reports is not None else None,
        on_settled=settled.append if settled is not None else None,
    )


# ------------------------------------------------------------------ 1. 值对象形状


def test_the_spec_carries_no_model_name() -> None:
    """模型名只有一个真值来源（`CallChain`）。spec 里再留一份就有「spec 说 A、链是 (A,B)」。"""
    assert {field.name for field in dataclasses.fields(ChatSpec)} == {
        "temperature",
        "max_output_tokens",
        "enable_thinking",
    }


def test_the_spec_refuses_a_shape_that_cannot_be_honoured() -> None:
    """字段全必填 + 构造期守卫：留默认值就是允许「Defaults 与 Settings 实际值不一致」存在。"""
    with pytest.raises(ValueError, match="temperature"):
        _spec(temperature=-0.1)
    with pytest.raises(ValueError, match="输出上限"):
        _spec(max_output_tokens=0)
    # 正对照：0 度与 1 token 都是合法边界（贪心解码、极短答案）
    assert _spec(temperature=0.0, max_output_tokens=1) == _spec(
        temperature=0.0, max_output_tokens=1
    )


def test_every_chat_role_has_a_translation() -> None:
    """新增一个角色而漏登记翻译表，会在**请求时**撞 KeyError——那已经是最晚的位置了。"""
    assert {role.value for role in ChatRole} == set(chat_module._LANGCHAIN_ROLE)

    message = ChatMessage(role=ChatRole.USER, content="甲")
    with pytest.raises(dataclasses.FrozenInstanceError):
        message.role = ChatRole.SYSTEM  # type: ignore[misc]


# ------------------------------------------------------------ 2. 客户端拼装（三层断言）


class _RawResponse:
    """假 SDK 流式响应：`__exit__` 的计数就是「上游关了几次」。"""

    def __init__(self, items: Sequence[Any]) -> None:
        self._items = list(items)
        self.enters = 0
        self.exits = 0

    def __enter__(self) -> _RawResponse:
        self.enters += 1
        return self

    def __exit__(self, *exc: object) -> bool:
        self.exits += 1
        return False

    def __iter__(self) -> Iterator[Any]:
        return iter(self._items)


class _Completions:
    """假 `client.chat.completions`。

    实测注入 `client=` 后 langchain 直接把 `self.client` 当 completions 资源用（调
    `self.client.create(**payload)`），所以这里**不**需要 `.chat.completions` 那两层。
    返回必须是上下文管理器，块必须是 openai 的 pydantic 模型（`model_dump()` 要过得去）。
    """

    def __init__(self, pages: Sequence[Sequence[Any]]) -> None:
        self.payloads: list[dict[str, Any]] = []
        self.responses: list[_RawResponse] = []
        # `ChatOpenAI.stream` 收到的消息原样留一份：wire 层看不到 langchain 的词表翻译这件事
        # （实测两种写法都收，见 `test_roles_are_translated_in_order_and_only_once`），
        # 于是「翻译只有一处」只能在它的输入这一侧观测
        self.sent: list[tuple[Any, ...]] = []
        self._pages = [list(page) for page in pages]

    def create(self, **payload: Any) -> _RawResponse:
        self.payloads.append(payload)
        index = min(len(self.responses), len(self._pages) - 1)
        response = _RawResponse(self._pages[index])
        self.responses.append(response)
        return response


def _raw(
    content: str | None,
    *,
    finish: str | None = None,
    usage: CompletionUsage | None = None,
) -> ChatCompletionChunk:
    """一块 wire 形状的 chunk。usage 块没有 choices（实测服务端就是这样）。"""
    choices = (
        []
        if content is None and usage is not None
        else [
            Choice(
                index=0,
                finish_reason=finish,
                delta=ChoiceDelta(role="assistant", content=content),
            )
        ]
    )
    return ChatCompletionChunk(
        id="chunk-1",
        object="chat.completion.chunk",
        created=1,
        model="qwen3.7-plus",
        choices=choices,
        usage=usage,
    )


class _ChatProxy:
    """把 langchain 收到的消息形状记进 `completions.sent`，其余一律转给真客户端。

    不能直接往实例上挂属性：`ChatOpenAI` 是 pydantic 模型，未声明的属性会被拒。
    """

    def __init__(self, real: ChatOpenAI, sink: list[tuple[Any, ...]]) -> None:
        self._real = real
        self._sink = sink

    def stream(self, messages: Any, **kwargs: Any) -> Iterator[Any]:
        self._sink.append(tuple(messages))
        return self._real.stream(messages, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch) -> Callable[..., tuple[_Completions, list[ChatOpenAI]]]:
    """把 `chat.py` 的构造点换成「真 `ChatOpenAI` + 假最后一跳」。

    保留真构造是本组用例的全部价值：字段改名、吞参数、`extra_body` 合并、凭据校验都发生在
    langchain 那一侧，整个替身换掉就什么都验不到了。
    """

    def build(pages: Sequence[Sequence[Any]]) -> tuple[_Completions, list[ChatOpenAI]]:
        completions = _Completions(pages)
        built: list[ChatOpenAI] = []

        def spy(**kwargs: Any) -> _ChatProxy:
            kwargs["client"] = completions
            client = ChatOpenAI(**kwargs)
            built.append(client)
            return _ChatProxy(client, completions.sent)

        monkeypatch.setattr(chat_module, "ChatOpenAI", spy)
        return completions, built

    return build


def _bailian(**overrides: object) -> BailianChatClient:
    values: dict[str, object] = {
        "api_key": _KEY,
        "base_url": _BASE_URL,
        "spec": _spec(),
        "policy": _policy(),
    }
    values.update(overrides)
    return BailianChatClient(**values)  # type: ignore[arg-type]


def test_the_client_is_never_built_without_an_explicit_transport_timeout(wire) -> None:
    """默认值 `None` 会一路带到 httpx，绕过 SDK 自带的 600s/connect=5s，落到**完全无超时**。

    一条迟迟不发字的流因此能无限期占住调用方；`streaming.py` 的语义判据又只在被回调时才说话，
    没人回调就没人判。这一条是「必须显式给」的全部理由。
    """
    baseline = ChatOpenAI(model="m", openai_api_base=_BASE_URL, openai_api_key=_KEY)
    assert baseline.request_timeout is None

    _completions, built = wire([[_raw("甲")]])
    list(_bailian().stream("m", _messages()))
    assert built[0].request_timeout == (_CONNECT, _TOTAL)


def test_the_read_leg_is_the_whole_budget_not_the_chunk_gap(wire) -> None:
    """read 是**字节之间**的超时，本层不拿它判首字与块间隔。

    把它设成 `inter_chunk_seconds` 的话，一次卡住会随机报成 `CONNECT_TIMEOUT`（可重试）或
    `STREAM_STALLED`（不可重试）——同一故障两种重试语义比多等三十秒糟得多。取整段预算让
    语义判据先说话。
    """
    _completions, built = wire([[_raw("甲")]])
    list(_bailian(policy=_policy(inter_chunk_seconds=10.0)).stream("m", _messages()))

    timeout = built[0].request_timeout
    assert timeout == (_CONNECT, _TOTAL)
    assert timeout[1] > _policy().inter_chunk_seconds


def test_no_layer_stacks_a_retry_on_top_of_the_executor(wire) -> None:
    """SDK 自带重试不关，就与 `run_call` 叠成 3x3 次捶上游（`embeddings.py` 第 2 条同一口径）。

    更要紧的是那几次重试**在我们看不见的地方**：不进账本、不喂熔断、不受 `max_attempts` 管。
    """
    baseline = ChatOpenAI(model="m", openai_api_base=_BASE_URL, openai_api_key=_KEY)
    assert baseline.max_retries is None

    _completions, built = wire([[_raw("甲")]])
    list(_bailian().stream("m", _messages()))
    assert built[0].max_retries == 0


def test_the_usage_block_only_exists_when_the_flag_is_on(wire) -> None:
    """`stream_usage` 在自定义 base_url 下**不会自动开**。

    不开就没有 usage 块，`qa_message.tokens_input / tokens_output` 永远为空——答案照常，
    账目静默缺失，而计费排查时「没有数」与「没花」看起来一模一样。
    """
    completions, built = wire([[_raw("甲"), _raw(None, usage=_USAGE)]])
    chunks = list(_bailian().stream("m", _messages()))

    assert built[0].stream_usage is True
    assert completions.payloads[0]["stream_options"] == {"include_usage": True}
    assert any(usage == TokenUsage(11, 7) for usage in map(chunk_usage, chunks))


def test_thinking_mode_travels_in_extra_body_and_nowhere_else(wire) -> None:
    """`enable_thinking` 不是 `ChatOpenAI` 的参数。

    平铺进 kwargs 会被 pydantic 当场拒（loud，不算风险）；写进 `model_kwargs` 则**不进 body**
    ——档位里勾了「思考模式」而模型根本没思考，两处都不报错。关掉时也要发出去：不发就等于
    让服务端按自己的默认猜，档位说了不算。
    """
    completions, _built = wire([[_raw("甲")], [_raw("甲")]])

    list(_bailian(spec=_spec(enable_thinking=True)).stream("m", _messages()))
    assert completions.payloads[0]["extra_body"] == {"enable_thinking": True}
    assert "enable_thinking" not in completions.payloads[0]

    list(_bailian(spec=_spec(enable_thinking=False)).stream("m", _messages()))
    assert completions.payloads[1]["extra_body"] == {"enable_thinking": False}


def test_the_output_cap_reaches_the_wire_under_its_renamed_field(wire) -> None:
    """线上字段叫 `max_completion_tokens`，不是 `max_tokens`。

    照 SDK 文档的旧名断言会一路绿到线上「其实没传」，表现是答案比档位允许的更长且零报错。
    """
    completions, built = wire([[_raw("甲")]])
    list(_bailian(spec=_spec(max_output_tokens=64)).stream("m", _messages()))

    assert built[0].max_tokens == 64
    assert completions.payloads[0]["max_completion_tokens"] == 64
    assert "max_tokens" not in completions.payloads[0]


def test_roles_are_translated_in_order_and_only_once(wire) -> None:
    """`human` / `ai` 是 langchain 的词表，`user` / `assistant` 是我们的，翻译点只有一处。

    顺序必须保持：system 排到后面，模型就不再把它当规则而是当材料。

    两条断言分别在**两侧**取，是因为这一层只有一侧可观测：实测 langchain 对我们的词表
    （`user` / `assistant`）也照收，wire 出来的 role 完全一样——「不翻就发错请求」并不成立，
    成立的是「我们的词表不外泄」。后者只能在它的输入这一侧钉。
    """
    completions, _built = wire([[_raw("甲")]])
    messages = _messages(
        (ChatRole.SYSTEM, "规则"),
        (ChatRole.ASSISTANT, "上一问"),
        (ChatRole.USER, _BODY_MARKER),
    )
    list(_bailian().stream("m", messages))

    assert completions.sent[0] == (
        ("system", "规则"),
        ("ai", "上一问"),
        ("human", _BODY_MARKER),
    )
    assert len(completions.sent) == 1
    assert completions.payloads[0]["messages"] == [
        {"content": "规则", "role": "system"},
        {"content": "上一问", "role": "assistant"},
        {"content": _BODY_MARKER, "role": "user"},
    ]


def test_a_missing_credential_says_so_instead_of_blaming_the_sdk() -> None:
    """空凭据要报成「没配 DASHSCOPE_API_KEY」，而不是 SDK 那句 `Sync client is not available`。

    后者看起来像编排或网络问题，会让人先去查 base_url。空 base_url 同理：漏了 /v1 前缀的
    错法在 compatible-mode 上表现为 404，而不是配置错误。
    """
    with pytest.raises(RuntimeError, match="DASHSCOPE_API_KEY"):
        _bailian(api_key="   ")
    with pytest.raises(ValueError, match="base_url"):
        _bailian(base_url="   ")

    assert _bailian().spec == _spec()


def test_the_injected_seam_still_needs_a_non_blank_key(wire) -> None:
    """写下一条用例的人第一个踩的坑：注入 client 也**不能**省 api_key。

    langchain 仍会构造 async 那一侧，空串报 `Missing credentials`——本用例把那句话的**类型**
    钉住，好让它在未来变成别的报错时被发现，而不是被当成替身写错了。
    """
    completions, _built = wire([[]])
    client = _bailian(api_key="", client=completions)

    with pytest.raises(openai.OpenAIError, match="Missing credentials"):
        client.stream("m", _messages())


def test_a_client_is_built_per_call_for_the_model_on_the_chain(wire) -> None:
    """本轮**不建客户端缓存**：按模型名缓存会让「档位改了参数、客户端还是旧的」静默失效，
    而构造本身不建连接（惰性），代价只有一次 pydantic 校验。

    顺带钉住模型名的 strip：链上写脏一个空格照脏的名字发出去还是先拒？取「strip 后发送、
    全空则拒」——空白模型名会让上游报一个与配置无关的 400。
    """
    completions, built = wire([[_raw("甲")], [_raw("乙")]])
    client = _bailian()

    # 末尾那个空串是 langchain 补的合成末块（实测），不是我们丢了正文——它不该被当首字
    assert _collected(client.stream("qwen-a", _messages())) == ["甲", ""]
    assert _collected(client.stream("  qwen-b  ", _messages())) == ["乙", ""]
    assert [payload["model"] for payload in completions.payloads] == ["qwen-a", "qwen-b"]
    assert len(built) == 2

    with pytest.raises(ValueError, match="模型名"):
        client.stream("   ", _messages())


# ---------------------------------------------------------------------- 3. 块语义


def test_only_a_string_content_counts_as_text() -> None:
    """`chunk_has_text` 与 `chunk_text` 必须同判据。

    分叉的方向是「has_text 说是、chunk_text 取出空串」，那会让首字判定与正文累积互相矛盾：
    一条空正文的答案配上正确的首字时刻，比整条链报错更难查。空格**算**首字——量的就是
    「模型开始作答」，strip 掉会把真实的首字往后推。
    """
    shapes: list[object] = [
        _Chunk("甲"),
        _Chunk(" "),
        _Chunk(""),
        _Chunk(None),
        _Chunk(["分", "段"]),
        _Chunk(content=12),
        object(),
    ]
    for shape in shapes:
        assert chunk_has_text(shape) is bool(chunk_text(shape))

    assert chunk_has_text(_Chunk(" ")) is True
    assert chunk_text(_Chunk(" ")) == " "
    assert chunk_text(_Chunk(["分", "段"])) == ""


def test_usage_is_read_from_the_normalized_field_not_the_wire_name() -> None:
    """读 `usage_metadata`，不是 `prompt_tokens` / `completion_tokens`。

    按 wire 名读会得到一个「键不存在 ⇒ 两个 None」的正常形状，计费数永久为空且不报错——
    与「上游没回 usage」完全同形，分不清是解析写错还是真没回。
    """
    assert chunk_usage(_Chunk(usage_metadata={"input_tokens": 11, "output_tokens": 7})) == (
        TokenUsage(input_tokens=11, output_tokens=7)
    )
    assert (
        chunk_usage(_Chunk(usage_metadata={"prompt_tokens": 11, "completion_tokens": 7}))
        == TokenUsage()
    )
    assert chunk_usage(_Chunk()) is None
    assert chunk_usage(_Chunk(usage_metadata=(1, 2))) is None
    assert chunk_usage(object()) is None


def test_a_bogus_token_count_is_none_and_never_zero() -> None:
    """`bool` 是 `int` 的子类：不挡就会把 `True` 记成「这次花了 1 个 token」。

    0 与 None 也不同——0 是上游明说「没花」，None 是「没记到」。把后者写成 0 会把「没测到」
    伪装成「这次免费」，而那正是账单对不上时最先被排除的假设。
    """
    for bogus in (True, False, -1, 1.5, "7", None, {}):
        usage = chunk_usage(_Chunk(usage_metadata={"input_tokens": bogus}))
        assert usage is not None and usage.input_tokens is None

    real = chunk_usage(_Chunk(usage_metadata={"input_tokens": 0}))
    assert real is not None and real.input_tokens == 0


def test_merged_keeps_whichever_leg_arrived() -> None:
    """输入数常在早一块、输出数在末一块；整块覆盖会把先到的那个洗掉。"""
    early = TokenUsage(input_tokens=11, output_tokens=None)
    late = TokenUsage(input_tokens=None, output_tokens=7)

    assert early.merged(late) == TokenUsage(input_tokens=11, output_tokens=7)
    assert late.merged(early) == TokenUsage(input_tokens=11, output_tokens=7)
    assert TokenUsage(1, 2).merged(TokenUsage(3, 4)) == TokenUsage(3, 4)
    assert TokenUsage(1, 2).merged(TokenUsage()) == TokenUsage(1, 2)


# ------------------------------------------------------------ 4. 编排与重试保护区


def test_the_upstream_is_not_touched_until_someone_reads_the_answer() -> None:
    """`stream_chat` 是生成器：没人读就不开流。

    否则一个「构造出来就被丢弃」的答案会白烧一次上游调用与一次计费。
    """
    client = _Client({"m": [[_Chunk("甲"), _Chunk("乙")]]})
    pending = _driven(client, "m")

    assert client.calls == []
    assert chunk_text(next(pending)) == "甲"
    assert len(client.calls) == 1
    pending.close()


def test_the_first_pull_happens_inside_the_retry_guard() -> None:
    """首拉在 `call(model)` 里面，所以「还没吐过字」的失败仍能换模型重来。

    把首拉挪到 `run_call` 之外（`.stream()` 那一行就返回），一次上游 503 会直接逃成 502，
    而 `stream_started` 的语义同时变假——消费者会以为自己已经拿到过内容。
    """
    boom = RuntimeError("上游 503")
    client = _Client({"a": [[boom]], "b": [[_Chunk("乙案")]]})
    reports: list[CallReport] = []

    seen = _collected(_driven(client, "a", "b", reports=reports))

    assert [model for model, _ in client.calls] == ["a", "b"]
    assert seen == ["乙案"]
    assert [(report.model, report.action) for report in reports] == [
        ("a", Action.FALLBACK_MODEL),
        ("b", None),
    ]


def test_the_model_that_answered_is_taken_from_the_ledger_not_the_chain_head() -> None:
    """降级到 B 的第 2 次尝试之后断流：账上要写 B / 2，不是 A / 1。

    这一条同时钉住四件事——唯一 catch（只结算一次）、不重试（B 的第 2 次之后不再打）、
    只睡交接前那一次、异常原样上抛（同实例）。少了 ledger 取值，排查时唯一的线索
    「哪个模型断的流」就是错的。
    """
    stall = StreamStalledError("块间隔超了")
    client = _Client(
        {
            # 首字超时不可重试 → 立刻换 B；B 第一次只发了非内容块 → 同模型再试一次才通
            "a": [[FirstTokenTimeoutError("首字没来")]],
            "b": [[_Chunk("")], [_Chunk("乙"), stall]],
        }
    )
    reports: list[CallReport] = []
    settled: list[StreamSettled] = []
    waits: list[float] = []
    seen: list[str] = []

    stream = _driven(
        client,
        "a",
        "b",
        retry=_retry(max_attempts=2),
        reports=reports,
        settled=settled,
        waits=waits,
    )
    with pytest.raises(StreamStalledError) as excinfo:
        for chunk in stream:
            seen.append(chunk_text(chunk))

    assert excinfo.value is stall
    assert seen == ["乙"]
    assert [(report.model, report.attempt) for report in _successes(reports)] == [("b", 2)]
    assert settled == [
        StreamSettled(
            model="b", attempt=2, kind=FailureKind.STREAM_STALLED, action=Action.FALLBACK_MODEL
        )
    ]
    assert len(client.calls) == 3  # a 一次、b 两次，交接之后不再打
    assert len(waits) == 1  # 只有 b 第 1 次的退避；交接之后一次都不睡


@pytest.mark.parametrize(
    "fault",
    [StreamStalledError("卡住"), _rate_limited(), RuntimeError("半路断了")],
    ids=["stalled", "rate_limited", "unknown"],
)
def test_nothing_is_called_again_once_the_answer_has_started(fault: BaseException) -> None:
    """交接后的整张重试表关掉，与异常**像不像**传输故障无关。

    判据是「有没有吐出过内容」。放一条「看起来可以安全重试」的支路过去，表现就是用户先看到
    半截答案、随后又收到一整段。
    """
    client = _Client({"m": [[_Chunk("甲"), fault]]})
    settled: list[StreamSettled] = []

    with pytest.raises(type(fault)) as excinfo:
        _collected(_driven(client, "m", settled=settled))

    # 原样上抛：包成 ModelCallError 就把「半截答案」这个信息丢给上层了
    assert excinfo.value is fault
    assert len(client.calls) == 1
    assert settled[0].action is not Action.RETRY_SAME_MODEL


def test_the_same_policy_governs_the_first_char_and_the_chunk_gap() -> None:
    """首字超时可以换模型重来（还没吐字），块间隔超时不行（已经吐过）。

    两条预算都来自同一个 `TimeoutPolicy`，所以本用例同时钉住两处传参：把 drain 的 policy 写成
    别的值、或 open 那侧漏传，都会红其中一半。全程走注入时钟，零墙钟。

    块间隔那一半刻意停在 20 秒（整段预算 45 秒之内）：两个分支都抛 `StreamStalledError`，
    让总预算先说话就等于没钉住块间隔。
    """
    stalled_open = _Client({"a": [[]], "b": [[_Chunk("乙案")]]})
    assert _collected(_driven(stalled_open, "a", "b", clock=_ScriptedClock([0.0, 60.0]))) == [
        "乙案"
    ]

    stalled_mid = _Client({"m": [[_Chunk("甲"), _Chunk("乙")]]})
    settled: list[StreamSettled] = []
    seen: list[str] = []
    stream = _driven(
        stalled_mid,
        "m",
        retry=_retry(max_attempts=1),
        settled=settled,
        # 20 秒只超了块间隔（10 秒），没超整段预算（45 秒）——必须落在这个缝里，
        # 否则「总预算先到」那条分支会替块间隔说话，drain 拿到别的 policy 也照样红不出来
        clock=_ScriptedClock([0.0, 0.0, 1.0, 20.0]),
    )
    with pytest.raises(StreamStalledError):
        for chunk in stream:
            seen.append(chunk_text(chunk))

    assert seen == ["甲"]
    assert settled == [
        StreamSettled(
            model="m",
            attempt=1,
            kind=FailureKind.STREAM_STALLED,
            action=Action.REFUSE_WITH_SOURCES,
        )
    ]


def test_the_blocks_before_the_first_char_are_handed_back_in_order() -> None:
    """`open_stream` 会把首字**之前**的非内容块收进 `skipped`，这里必须补交回去。

    丢掉它们是「答案有、计费数没有」，而那两个字段没有别的来源。顺序也得是上游顺序——
    生成层靠块的先后关系决定 usage 落在答案之前还是之后。
    """
    usage_block = _Chunk(usage_metadata={"input_tokens": 11, "output_tokens": 7})
    client = _Client({"m": [[usage_block, _Chunk("甲"), _Chunk("乙")]]})

    seen = list(_driven(client, "m"))

    assert [chunk_text(chunk) for chunk in seen] == ["", "甲", "乙"]
    assert chunk_usage(seen[0]) == TokenUsage(input_tokens=11, output_tokens=7)


def test_the_post_handoff_failure_still_opens_the_breaker() -> None:
    """不重试不等于不记账：漏传 `breaker=` 不报错，只会让那个桶永远空着。

    一个每次都断流的模型因此会被无限次选中——熔断的存在意义正好被绕过去。
    """
    breaker = CircuitBreaker(BreakerPolicy(failure_threshold=1, min_calls=1, open_seconds=60.0))
    client = _Client({"m": [[_Chunk("甲"), StreamStalledError("卡住")]]})
    stream = _driven(client, "m", breaker=breaker, retry=_retry(max_attempts=1))

    assert breaker.state("m", FAILURE_GROUP_TRANSPORT) is BreakerState.CLOSED
    with pytest.raises(StreamStalledError):
        _collected(stream)
    assert breaker.state("m", FAILURE_GROUP_TRANSPORT) is BreakerState.OPEN


# ---------------------------------------------------------------- 5. 收尾与入参守卫


def test_a_stream_of_only_synthetic_blocks_is_refused_not_answered(wire) -> None:
    """只有 usage 块与末位合成空块的流，一个字都没吐。

    把它当答案存下来 = 库里多一条空回答而模型健康度一切正常；把它当首字 =
    `first_token_seconds` 形同虚设（上游一个字没发，本层却已开始计块间隔）。
    走真 `ChatOpenAI`：合成块确实存在，而本层照旧判成失败。
    """
    completions, _built = wire([[_raw(None, usage=_USAGE)]])
    seen: list[str] = []

    with pytest.raises(ModelCallError) as excinfo:
        for chunk in _driven(_bailian(), "m", retry=_retry(max_attempts=1)):  # type: ignore[arg-type]
            seen.append(chunk_text(chunk))

    assert seen == []
    assert excinfo.value.kind is FailureKind.UPSTREAM_ERROR
    # 每条出口都关一次上游 response（这里是「首字没等到」那条出口）
    assert [(each.enters, each.exits) for each in completions.responses] == [(1, 1)]


def test_a_drained_answer_closes_its_upstream_exactly_once() -> None:
    """正常结束：泵把源跑完就关它，且只关一次。

    绑在变量上等 GC 归还连接，在单机看不出来，在线上是连接池被慢答案吃满。
    """
    client = _Client({"m": [[_Chunk("甲"), _Chunk("乙")]]})

    assert _collected(_driven(client, "m")) == ["甲", "乙"]
    _wait_until(lambda: client.closes == 1, f"上游没被关掉：closes={client.closes}")
    assert client.upstreams[0].pulls == 3  # 两块 + 一次 StopIteration


def test_walking_away_mid_answer_still_closes_the_upstream_once() -> None:
    """消费者弃流：`finally` 里的 `abandon()` 是本层唯一的收尾机会。

    生成器被提前丢掉时 Python 只保证 `GeneratorExit` 送到**下一次**恢复它的地方，而没人恢复
    就什么都不会发生——所以收尾挂在 `finally` 上，不挂在「上游结束」上。同时钉住「弃流不是
    上游故障」：`GeneratorExit` 是 `BaseException`，被那个 catch 当成 Exception 收下去的话，
    一次正常弃流就会给模型记一次熔断失败。
    """
    client = _Client({"m": [[_Chunk(str(index)) for index in range(8)]]})
    settled: list[StreamSettled] = []
    stream = _driven(client, "m", settled=settled)

    assert chunk_text(next(stream)) == "0"
    stream.close()

    _wait_until(
        lambda: client.closes == 1,
        f"弃流之后上游没关：closes={client.closes} pulls={client.upstreams[0].pulls}",
    )
    assert settled == []


def test_a_failed_handoff_closes_every_stream_it_opened() -> None:
    """首字就失败、重试两次：两条连接都要还。

    重试越多的模型漏得越快，而队列里看起来一切正常。这条断的是**终态计数**（每次开流都有一条
    对应的关流），不是「谁调的 close」——泵自己的 `finally` 与开流失败那处的 `abandon()` 都
    被同一个计数覆盖。
    """
    client = _Client({"m": [[_rate_limited()]]})

    with pytest.raises(ModelCallError):
        _collected(_driven(client, "m", retry=_retry(max_attempts=2)))

    assert client.opens == 2
    _wait_until(lambda: client.closes == 2, f"每次开流都要关一次：closes={client.closes}")


def test_the_opening_layer_abandons_a_pump_that_ran_ahead() -> None:
    """开流判死时泵往往已经跑到消费者前面：`_open` 里的 `abandon()` 是它唯一脱身的信号。

    消费者拿到第一块（非内容块）后判死，泵此刻多半正卡在「把第二块投进满队列」上——队列容量 1，
    而再没人来取。少了那一句 abandon，泵线程与它的连接一起漏，且**不报错**：答案照常拒答，
    只有线程数在涨。`stream_chat` 末尾那个 `finally` 兜不住这里，因为 `handoff` 根本没建成。
    """
    client = _Client({"m": [[_Chunk(""), _Chunk("甲"), _Chunk("乙"), _Chunk("丙")]]})
    # 时钟剧本：开流 0 → 第一次判定没超 → 收到空块 1 → 第二次判定整段预算已尽
    stream = _driven(client, "m", clock=_ScriptedClock([0.0, 0.0, 1.0, 900.0]))

    with pytest.raises(ModelCallError) as excinfo:
        _collected(stream)

    assert excinfo.value.kind is FailureKind.STREAM_STALLED
    # 正对照：泵确实跑到了消费者前面（否则本用例根本没走到「阻塞在投递上」这个形状）
    assert client.upstreams[0].pulls >= 2
    _wait_until(
        lambda: client.closes == 1,
        f"开流失败后泵没被弃掉：closes={client.closes} pulls={client.upstreams[0].pulls}",
    )


def test_the_error_does_not_carry_the_prompt_or_the_credential() -> None:
    """`ModelCallError.message` 会进 HTTP 响应体，供应商异常文本可能带正文片段与请求 id。

    本用例把正文与 key 塞进上游异常，再看错误说了什么；分类与模型名只进 `detail`（仅日志）。
    """
    boom = RuntimeError(f"upstream saw {_BODY_MARKER} with {_KEY}")
    client = _Client({"m": [[boom]]})

    with pytest.raises(ModelCallError) as excinfo:
        _collected(_driven(client, "m", retry=_retry(max_attempts=1)))

    assert _BODY_MARKER not in excinfo.value.message
    assert _KEY not in excinfo.value.message


def test_a_plain_string_is_not_a_conversation() -> None:
    """入参守卫在触网**之前**，且发生在第一次被读时（`stream_chat` 是生成器）。

    裸串最阴：`list("你好")` 得到两个「字符」，不拦就会打一次内容完全走样的请求。空序列同样
    必须拦——它会打一次**没有问题**的请求，模型照常作答，而库里落一条与用户无关的答案。
    """
    client = _Client({"m": [[_Chunk("甲")]]})

    for bad in (_BODY_MARKER, b"bytes"):
        with pytest.raises(TypeError, match="串"):
            _collected(_driven(client, "m", messages=bad))
    with pytest.raises(ValueError, match="至少需要一条消息"):
        _collected(_driven(client, "m", messages=()))
    with pytest.raises(TypeError, match="第 2 条"):
        _collected(_driven(client, "m", messages=(_messages()[0], "不是消息")))

    assert client.calls == []
