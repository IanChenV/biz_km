"""决策通路的**最后一跳**：真 `ChatOpenAI` + 假 completions，断三层。

三层分开是有理由的（P4 靠它抓出 `enable_thinking` 写进 `model_kwargs` 就静默不进 body）：

1. 传进 `_construct` / `bind_tools` 的参数——只断这层会放过「langchain 改名或吞字段」；
2. 真构造出来的 `ChatOpenAI` 实例上留下的值——只断实例看不出我们到底传了什么；
3. **最后一跳 body 的键名与形状**——前两层的正确并不保证 body 里有那个键。

本文件只 fake 最后一跳 HTTP：参数装配、消息转换、chunk 解析、异常映射、重试环全部真跑。
值对象与账目的语义在 `tests/test_llm_toolcall.py`，那里用协议替身而不是 SDK 对象——
`AIMessage` 同时出现在图用例与传输用例里的话，改一个要动一片。

三个键的存在与否是本轮真查的结论，不是假设：

- 非流式 payload 里 **`stream: False` 显式在场**，而**没有** `stream_options`
  （`stream_usage=True` 只在流式那一跳生效）。⇒ 「客户端级参数不影响非流式」这句
  `_construct` 的 docstring 说法，断的就是这里。
- **`extra_body` 作为一个键递下去**，`enable_thinking` 在里面，不在顶层。
- `parallel_tool_calls` 只在 `bind_tools` 那条路上在场；**`tools` 为空时整键缺席**——
  这正是 `invoke` 选择跳过 `bind_tools` 而不是发 `tools: []` 的可观测结果。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import httpx
import openai
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from openai.types.chat import ChatCompletion, ChatCompletionMessage, ChatCompletionMessageToolCall
from openai.types.chat.chat_completion import Choice
from openai.types.completion_usage import CompletionUsage

from kb.llm import chat as chat_module
from kb.llm.call import CallChain, CallReport
from kb.llm.chat import BailianChatClient, ChatSpec
from kb.llm.policy import RetryPolicy, TimeoutPolicy
from kb.llm.toolcall import ToolCall, ToolTurn, assistant_message, decide_turn, tool_message

_KEY = "sk-not-a-real-key-7f3a"
_BASE_URL = "https://dashscope.invalid/compatible-mode/v1"
#: 任何一条错误文本都不该带上用户正文（`message` 会进 HTTP 响应体与 `qa_message`）
_BODY_MARKER = "机密正文-marker"
_CONNECT, _TOTAL = 5.0, 45.0
#: 决策步的取向：关掉思考、温度 0、输出上限固定，全部要在三层里各现形一次
_THINKING = False
_TEMPERATURE = 0.0
_MAX_OUTPUT = 512

TOOL_PAYLOAD: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "kb_search",
        "description": "检索知识库",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
}


# ------------------------------------------------------------ 假最后一跳（非流式）


class _ParsedResponse:
    """`with_raw_response.create()` 的返回物。

    实测 langchain 非流式走 `client.with_raw_response.create(**payload)` 再 `.parse()`
    （`langchain_openai/chat_models/base.py:2067-2068`）。`status_code` / `headers` 一并给：
    `_add_gateway_metadata` 会摸这两个名字，缺了就是把一次正常的响应用例测成替身缺陷。
    """

    def __init__(self, completion: ChatCompletion) -> None:
        self._completion = completion
        self.status_code = 200
        self.headers: dict[str, str] = {"x-request-id": "req-1"}

    def parse(self) -> ChatCompletion:
        return self._completion


class _Completions:
    """假 `client.chat.completions` 的非流式那一半。

    `payloads` 是**请求数**的唯一真相：R3 那条「SDK 自己那层重试必须关成 0」只有在
    「跳数 == 请求数」这一对上才观测得到——`max_retries` 传对了但被 langchain 覆盖，
    在 kwargs 层看不出来，在这里会多出发请求。
    """

    def __init__(self, bodies: Sequence[Any]) -> None:
        self.payloads: list[dict[str, Any]] = []
        self.responses: list[_ParsedResponse] = []
        # 一项要么是响应体（`ChatCompletion`），要么是「这一跳上游这样失败」
        self._bodies = list(bodies)

    @property
    def with_raw_response(self) -> _RawFactory:
        return _RawFactory(self)

    def _next(self, payload: dict[str, Any]) -> _ParsedResponse:
        # 先记账再抛：失败的一跳**也是一发请求**，「请求数 == 跳数」要把它们算进去
        self.payloads.append(payload)
        index = min(len(self.payloads) - 1, len(self._bodies) - 1)
        body = self._bodies[index]
        if isinstance(body, BaseException):
            raise body
        parsed = _ParsedResponse(body)
        self.responses.append(parsed)
        return parsed


class _RawFactory:
    def __init__(self, owner: _Completions) -> None:
        self._owner = owner

    def create(self, **payload: Any) -> _ParsedResponse:
        return self._owner._next(payload)


def completion(
    *,
    content: str | None = None,
    calls: Sequence[ChatCompletionMessageToolCall] = (),
    finish: str = "stop",
    usage: CompletionUsage | None = None,
) -> ChatCompletion:
    return ChatCompletion(
        id="chatcmpl-1",
        object="chat.completion",
        created=1,
        model="qwen3.7-plus",
        choices=[
            Choice(
                index=0,
                finish_reason=finish,
                message=ChatCompletionMessage(
                    role="assistant", content=content, tool_calls=list(calls) or None
                ),
            )
        ],
        usage=usage,
    )


def wire_call(name: str, arguments: str, call_id: str) -> ChatCompletionMessageToolCall:
    """上游原文形状的调用——`arguments` 在这里仍是 **JSON 字符串**。"""
    return ChatCompletionMessageToolCall(
        id=call_id,
        type="function",
        function={"name": name, "arguments": arguments},
    )


class _Spy:
    """记下构造 kwargs 与真实例，同时把 client 换成假最后一跳。"""

    def __init__(self, completions: _Completions) -> None:
        self.completions = completions
        self.kwargs: list[dict[str, Any]] = []
        self.built: list[ChatOpenAI] = []

    def __call__(self, **kwargs: Any) -> ChatOpenAI:
        self.kwargs.append(dict(kwargs))
        kwargs["client"] = self.completions
        client = ChatOpenAI(**kwargs)
        self.built.append(client)
        return client


@pytest.fixture
def wire() -> Any:
    """把 `chat.py` 的构造点换成「真 `ChatOpenAI` + 假最后一跳」。

    保留真构造是本组用例的全部价值：字段改名、吞参数、`extra_body` 合并、词表翻译
    都发生在 langchain 那一侧，整个替身换掉就什么都验不到了。
    """
    return _Spy(_Completions([completion(content="甲")]))


def build_client(
    wire: _Spy,
    bodies: Sequence[Any],
    monkeypatch: pytest.MonkeyPatch,
) -> BailianChatClient:
    """装一个把构造点换掉的 `BailianChatClient`（`client=` 接缝由 `_Spy` 注入）。"""

    wire.completions = _Completions(list(bodies))
    monkeypatch.setattr(chat_module, "ChatOpenAI", wire)
    return BailianChatClient(
        api_key=_KEY,
        base_url=_BASE_URL,
        spec=ChatSpec(
            temperature=_TEMPERATURE,
            max_output_tokens=_MAX_OUTPUT,
            enable_thinking=_THINKING,
        ),
        policy=TimeoutPolicy(
            connect_seconds=_CONNECT,
            first_token_seconds=10.0,
            inter_chunk_seconds=10.0,
            total_budget_seconds=_TOTAL,
        ),
    )


# ---------------------------------------------------------- 第 1 层：传进构造的参数


def test_the_decision_hop_constructs_through_the_single_point(
    monkeypatch: pytest.MonkeyPatch, wire: _Spy
) -> None:
    """决策与流式共用 `_construct`：一条 `ChatOpenAI` 都没多构造，参数一份都没漏。

    这条是 R3 的结构面：`invoke` 若自己再 `ChatOpenAI(...)`，就会有一份绕过
    「`max_retries=0` / `request_timeout` 成对 / `extra_body`」的装配，而两边各自读代码
    都挑不出错。
    """
    client = build_client(wire, [completion(content="甲")], monkeypatch)
    client.invoke("qwen3.7-plus", (HumanMessage(content="q"),))

    assert len(wire.kwargs) == 1
    kwargs = wire.kwargs[0]
    assert kwargs["model"] == "qwen3.7-plus"
    assert kwargs["max_retries"] == 0
    assert kwargs["request_timeout"] == (_CONNECT, _TOTAL)
    assert kwargs["extra_body"] == {"enable_thinking": _THINKING}
    assert kwargs["openai_api_base"] == _BASE_URL
    assert kwargs["stream_usage"] is True


# ---------------------------------------------------------- 第 2 层：真实例上留下的值


def test_the_constructed_client_keeps_the_hard_requirements(
    monkeypatch: pytest.MonkeyPatch, wire: _Spy
) -> None:
    """`max_retries` 与 `request_timeout` 在实例上仍是我们给的那个值。

    langchain 有权在这层改写（`streaming` / `n` 之类字段它就是会动），所以第 1 层过了
    不代表 SDK 收到的时候还是它。`request_timeout` 落成**元组**是刻意的：传 float 会被
    展开成四段同值，而我们要的是「连接 + 总预算」两段。
    """
    client = build_client(wire, [completion(content="甲")], monkeypatch)
    client.invoke("qwen3.7-plus", (HumanMessage(content="q"),))

    built = wire.built[0]
    assert built.max_retries == 0
    assert built.request_timeout == (_CONNECT, _TOTAL)
    assert built.temperature == _TEMPERATURE
    assert built.max_tokens == _MAX_OUTPUT
    assert built.extra_body == {"enable_thinking": _THINKING}
    assert built.streaming is False


# ------------------------------------------------- 第 3 层：最后一跳 body 的键名与形状


def test_the_non_streaming_body_carries_the_decision_shape(
    monkeypatch: pytest.MonkeyPatch, wire: _Spy
) -> None:
    """三个键各挡一种静默形状：`stream`、`stream_options`、`max_completion_tokens`。

    - `stream: False` 必须**显式**在场——缺席时上游按自己的默认走，而我们以为在拿完整响应。
    - `stream_options` 必须**缺席**：它是 `stream_usage=True` 在流式那一跳的产物，
      非流式带上它是一些网关 400 的直接原因。这一条正是 `_construct` 那句
      「客户端级参数不影响非流式」的可观测形式。
    - 输出上限的线上字段名是 `max_completion_tokens`，不是 `max_tokens`——按后者断言
      等于断一个 SDK 改名之前成立的性质。
    """
    client = build_client(wire, [completion(content="甲")], monkeypatch)
    client.invoke("qwen3.7-plus", (HumanMessage(content="q"),))

    payload = wire.completions.payloads[0]
    assert payload["stream"] is False
    assert "stream_options" not in payload
    assert payload["max_completion_tokens"] == _MAX_OUTPUT
    assert "max_tokens" not in payload
    assert payload["temperature"] == _TEMPERATURE
    assert payload["model"] == "qwen3.7-plus"


def test_enable_thinking_reaches_the_body_under_its_own_key(
    monkeypatch: pytest.MonkeyPatch, wire: _Spy
) -> None:
    """`enable_thinking` 在 `extra_body` 里上线，而不是平铺在顶层、也不是被吞掉。

    P4 实测过它的形状：langchain 把 `extra_body` 整份递下去。决策步**恒**要求
    `enable_thinking=False`（R2 的那一问），所以这一条不是装饰——它消失了，
    我们就在带着思考模式做非流式工具调用，而那是据称直接 400 的组合。
    """
    client = build_client(wire, [completion(content="甲")], monkeypatch)
    client.invoke("qwen3.7-plus", (HumanMessage(content="q"),))

    extra = wire.completions.payloads[0]["extra_body"]
    assert extra == {"enable_thinking": False}
    assert "enable_thinking" not in wire.completions.payloads[0]


def test_tool_declarations_reach_the_wire_unchanged(
    monkeypatch: pytest.MonkeyPatch, wire: _Spy
) -> None:
    """SDK 不改写我们审过的 schema：`convert_to_openai_tool` 逐字段原样透传。

    断的是**同一对象**（`is`）而不是相等：相等只能说明内容巧合，同一对象才说明
    「`ToolSpec.payload()` 到 body 这一段没有第二份加工」。白名单键、身份字段那三闸在
    `agent/gate.py`，一旦这里有人重写，闸门审的就不是上线的那份了。
    """
    client = build_client(wire, [completion(content="甲")], monkeypatch)
    client.invoke("qwen3.7-plus", (HumanMessage(content="q"),), tools=(TOOL_PAYLOAD,))

    payload = wire.completions.payloads[0]
    assert payload["tools"] is not None
    assert payload["tools"][0] is TOOL_PAYLOAD


def test_parallel_tool_calls_is_sent_explicitly_when_tools_are_bound(
    monkeypatch: pytest.MonkeyPatch, wire: _Spy
) -> None:
    """`parallel_tool_calls=False` 是配额形状的执行处，必须**显式**在 body 里。

    靠上游默认值兜，等于让上游决定「一轮能不能返回两个 tool_calls」——而 ⑤ 的预算单位
    正是调用条数。默认值那一侧（不给这个参数时 body 里有没有键）由下一条用例反向钉住：
    两向都断，才看得出比较符与默认值写反。
    """
    client = build_client(wire, [completion(content="甲")], monkeypatch)
    client.invoke(
        "qwen3.7-plus",
        (HumanMessage(content="q"),),
        tools=(TOOL_PAYLOAD,),
        parallel_tool_calls=False,
    )
    off = wire.completions.payloads[0]
    assert off.get("parallel_tool_calls") is False, sorted(off)

    client.invoke(
        "qwen3.7-plus",
        (HumanMessage(content="q"),),
        tools=(TOOL_PAYLOAD,),
        parallel_tool_calls=True,
    )
    on = wire.completions.payloads[1]
    assert on.get("parallel_tool_calls") is True, sorted(on)


def test_an_empty_tool_list_skips_the_key_entirely(
    monkeypatch: pytest.MonkeyPatch, wire: _Spy
) -> None:
    """一个工具都没注册时，发出去的是**根本没有 tools 键**，不是 `tools: []`。

    `tools: []` 这个形状本机没量过（待凭据，见 `tools/probe_tool_calling.py`），
    而「跳过 bind_tools」是唯一确定不引入新形状的写法。
    """
    client = build_client(wire, [completion(content="甲")], monkeypatch)
    client.invoke("qwen3.7-plus", (HumanMessage(content="q"),), tools=())

    payload = wire.completions.payloads[0]
    assert "tools" not in payload
    assert "parallel_tool_calls" not in payload


def test_the_client_refuses_an_empty_history_at_its_own_boundary(
    monkeypatch: pytest.MonkeyPatch, wire: _Spy
) -> None:
    """`decide_turn` 的 `_as_history` 已经挡过一次，这一条挡的是**绕过它直调客户端**的人。

    空历史上线是一发「没有问题、只有工具声明」的请求：上游照回一段像模像样的 tool_calls，而我们的
    配额与预算都是按「有一个问题」算的。客户端自己不挡，就等于把这条边界的存在交给调用方的自觉。
    """
    client = build_client(wire, [completion(content="甲")], monkeypatch)

    with pytest.raises(ValueError, match="至少需要一条消息"):
        client.invoke("qwen3.7-plus", ())

    assert wire.completions.payloads == []


# ---------------------------------------------------------- 回灌方向的 wire 形状


def test_the_round_trip_back_into_the_request_keeps_ids_aligned(
    monkeypatch: pytest.MonkeyPatch, wire: _Spy
) -> None:
    """R6 的传输面：assistant 的 `tool_calls` 与 tool 消息的 `tool_call_id` 逐条对得上。

    wire 的键形状也是这条要钉的：实测 langchain 自己补 `type: "tool_call"` 再翻成
    `{"type": "function", "id": ..., "function": {"name", "arguments"}}`，
    `arguments` 是 **JSON 字符串**。而 `ToolMessage` 只有 `content / role / tool_call_id`
    三个键上线——`name` 与 `status` 都不在，所以 `tool_message` 干脆不传 `name`。
    """
    turn = _turn_with_two_calls()
    back = assistant_message(turn)
    replies = [
        tool_message(ToolTurn(call_id=item.call_id, name=item.name, content="结果"))
        for item in turn.calls
    ]
    history = (SystemMessage(content="s"), HumanMessage(content="q"), back, *replies)

    client = build_client(
        wire,
        [completion(content="标准是每晚上限 500 元")],
        monkeypatch,
    )
    assert isinstance(client.invoke("qwen3.7-plus", history, tools=(TOOL_PAYLOAD,)), AIMessage)

    sent = wire.completions.payloads[0]["messages"]
    assert [item["role"] for item in sent] == ["system", "user", "assistant", "tool", "tool"]
    assistant = sent[2]
    assert sorted(assistant["tool_calls"][0]) == ["function", "id", "type"]
    assert [item["id"] for item in assistant["tool_calls"]] == ["call-1", "call-2"]
    parsed = json.loads(assistant["tool_calls"][0]["function"]["arguments"])
    assert parsed == {"query": "差旅标准"}
    # 被拒的那条参数落成 `{}`：原文不在 wire 上，模型只能靠话术纠形
    assert json.loads(assistant["tool_calls"][1]["function"]["arguments"]) == {}
    assert sorted(sent[3]) == ["content", "role", "tool_call_id"]
    assert [item["tool_call_id"] for item in sent[3:]] == ["call-1", "call-2"]


def _turn_with_two_calls() -> Any:
    from kb.llm.toolcall import AssistantTurn

    return AssistantTurn(
        text="",
        calls=(
            ToolCall(call_id="call-1", name="kb_search", arguments={"query": "差旅标准"}),
            ToolCall(call_id="call-2", name="expense", rejected=True),
        ),
        model="qwen3.7-plus",
        attempt=1,
        finish_reason="tool_calls",
        usage=None,
    )


# ------------------------------------------- 整链：请求数 == 跳数（R3 的传输面）


def test_request_count_equals_hop_count_across_the_retry_ring(
    monkeypatch: pytest.MonkeyPatch, wire: _Spy
) -> None:
    """三次重试 + 一次成功 = **恰好四发请求**，且四跳都在 `CallReport` 账上。

    这是 R3 那条「SDK 自己那层重试必须关成 0」在本层的形状：`max_retries=0` 写进了
    kwargs、也留在了实例上，都不保证发请求时真被尊重（`llm/rerank.py` 就实测过注入
    `http_client` 绕不开 SDK 的 retry 环）。只有「请求数 == 跳数」能证明我们没有叠出
    3x3 次捶上游，而熔断只看得见最后一跳。
    """
    bodies = [
        _status(429),
        _status(500),
        _status(500),
        completion(content="答案", finish="stop", usage=_usage(12, 5)),
    ]
    client = build_client(wire, bodies, monkeypatch)
    reports: list[CallReport] = []
    turn = decide_turn(
        (HumanMessage(content="q"),),
        client=client,
        chain=CallChain(models=("qwen3.7-plus",)),
        retry=RetryPolicy(max_attempts=4, backoff_base_ms=1, backoff_cap_ms=1),
        tools=(TOOL_PAYLOAD,),
        sleeper=lambda _ms: None,
        rng=lambda: 0.0,
        on_report=reports.append,
    )
    assert len(wire.completions.payloads) == 4
    assert len(reports) == 4
    assert [report.attempt for report in reports] == [1, 2, 3, 4]
    assert turn.model == "qwen3.7-plus"
    assert turn.attempt == 4


def test_a_response_body_is_parsed_into_our_value_objects(
    monkeypatch: pytest.MonkeyPatch, wire: _Spy
) -> None:
    """端到端一次：wire 上的 `arguments` 字符串 → 我们的 `ToolCall.arguments` 映射。

    断的是**转换确实发生在被测链路上**，而不是只在 `tests/test_llm_toolcall.py` 的
    假消息上成立。用量上的 `usage` 一并验：那一列 `None` 与 0 是两件事。
    """
    client = build_client(
        wire,
        [
            completion(
                content=None,
                calls=[wire_call("kb_search", '{"query": "差旅标准"}', "call-1")],
                finish="tool_calls",
                usage=_usage(30, 4),
            )
        ],
        monkeypatch,
    )
    turn = decide_turn(
        (HumanMessage(content="q"),),
        client=client,
        chain=CallChain(models=("qwen3.7-plus",)),
        retry=RetryPolicy(max_attempts=1, backoff_base_ms=1, backoff_cap_ms=1),
        tools=(TOOL_PAYLOAD,),
        sleeper=lambda _ms: None,
        rng=lambda: 0.0,
    )
    assert turn.calls[0].name == "kb_search"
    assert dict(turn.calls[0].arguments) == {"query": "差旅标准"}
    assert turn.finish_reason == "tool_calls"
    assert turn.usage is not None
    assert (turn.usage.input_tokens, turn.usage.output_tokens) == (30, 4)


def _usage(input_tokens: int, output_tokens: int) -> CompletionUsage:
    return CompletionUsage(
        prompt_tokens=input_tokens,
        completion_tokens=output_tokens,
        total_tokens=input_tokens + output_tokens,
    )


def _status(code: int) -> BaseException:
    """一条真实的上游状态码异常——`classify` 认类型与状态码，不认文案。

    **没有 `request=`**：`APIStatusError.__init__(message, *, response, body)` 里那条请求是
    从 `response.request` 取的（实测硬塞报 `TypeError: unexpected keyword argument 'request'`）。
    `json=` 同理不是装饰——那一层 `__init__` 会读 `response.json()`。
    """
    response = httpx.Response(
        code,
        request=httpx.Request("POST", f"{_BASE_URL}/chat/completions"),
        json={"error": {"message": "upstream text"}},
    )
    mapping = {429: openai.RateLimitError, 500: openai.InternalServerError}
    return mapping[code]("upstream", response=response, body=None)
