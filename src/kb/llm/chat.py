"""生成通路：全仓**唯一**的 `ChatOpenAI` 构造点，流式作答与非流式决策两条路共用它。

放这里而不是 `services/generation`：`llm/` 是供应商语义的家（`policy` / `breaker` /
`call` / `classify` / `streaming` 都在这一层），而生成层只该问「这些问题给出哪些块」。
反过来也一样——`streaming.py` 刻意不做结算，因为它拿不到 chain / model / attempt，
而那三样正是 `settle_stream_failure` 的必填参数。**本模块就是那个同时拿得到它们的地方。**

七条会写错的口径（前三条是本模块存在的主要理由）：

1. **`call(model)` 里必须包含「开流 + 首拉」。** `BaseChatModel.stream` 是生成器函数，
   实测调用它**不发任何网络请求**（`create` 在第一次 `next()` 里才跑），所以状态码错误
   是在首拉时抛出的，不是在 `.stream()` 那一行。把首拉放到 `run_call` 之外，首字超时与
   一次 429 就一起逃出了重试保护区，而 `stream_started` 的语义（「已经吐过字」）也会变成假的。
2. **实际跑通的 model 与 attempt 只能从 `on_report` 里取。** `run_call` 返回的是调用结果，
   不回传「哪个模型、第几次」——而 `QaMessage.model` / `requested_model` 两列要的就是它们。
   按链首猜会让「降级到了 B」这件事在库里说成 A，且零报错。
3. **交接后的失败只有一个 catch，也只结算一次。** 见模块 docstring 末尾的「结算」一节。
4. **`request_timeout` 必须显式给。** 默认 `None` 时 langchain 显式传 `timeout=None`，
   绕过 openai 自带的 `DEFAULT_TIMEOUT(600s / connect=5s)`，落到**完全无超时**。
   传的是 `(connect_seconds, total_budget_seconds)`：`read` 是**字节之间**的超时（收到任何
   字节就重置，含 SSE keepalive），本层不拿它判首字与块间隔——那两件事由 `streaming.py`
   按注入时钟判。read 取整段预算而不是块间隔，是为了让**语义判据先说话**：两者都设 10 秒
   时，一次卡住会随机报成 `CONNECT_TIMEOUT`（可重试）或 `STREAM_STALLED`（不可重试），
   同一故障两种重试语义比多等三十秒糟得多。代价写清：泵被 abandon 后最长还要挂到 read 超时
   才脱身，线程与连接在那之前不归还——这是「分层 + 泵线程」这条定案里已认下的账。
5. **`max_retries=0` 与 `stream_usage=True` 都是硬要求。** 前者不关就与 `call.py` 的执行器
   叠成 3x3 次捶上游（`embeddings.py` 第 2 条同一口径）；后者在自定义 base_url 下**不会自动
   开**，不开就没有 usage 块，`tokens_input` / `tokens_output` 两列永远为空。
6. **`enable_thinking` 不是 `ChatOpenAI` 参数**，要走 `extra_body`（实测平铺进顶层 JSON body）。
   写进 `model_kwargs` 会静默进 `extra_body` 之外的路径——即**不报错也不生效**，档位里勾了
   「思考模式」而模型根本没思考。
7. **`max_tokens` 在线上改名 `max_completion_tokens`**（实测 payload 已核对），而
   `reasoning_content` 会被 langchain 的 delta 转换丢掉。这两条是「我们以为传了、实际没传」
   与「我们以为拿到了、实际没有」的现形位置，别照 SDK 文档的旧字段名推断。
8. **`tools` 只能走 `bind_tools`，且空清单要整个跳过绑定**（实测三条路都能进 body，但构造级
   与 invoke-kwarg 两条各发一条 `UserWarning: tools is not default parameter`——把「我们的
   工具声明」降级成「一个被透传的未知参数」；bind 级没有那条警告）。`_construct` 因此是
   两条通路唯一的构造点：口径 4/5/6 是**客户端级**要求，复制到第二处迟早漂移。

**块语义在本模块**：`chunk_has_text` / `chunk_text` / `chunk_usage` 是「AIMessageChunk 上
哪个字段是什么」的唯一住处。`streaming.open_stream` 的「首字」判据是注入的，不是自己认的——
于是本层既没有把 usage 块当首字（那是空 content），生成层也不必自己去猜 `.content` 的类型。
**整条响应的语义**（`tool_calls` / `invalid_tool_calls` / `finish_reason` / 未知 role）住在
`toolcall.py`，与本层刻意分开：块是「按顺序到达、可能残缺」，整条是「已到齐、但 content
可能是块数组」，把两套判据合成一个函数就会有一侧判错。

**结算只有一个点**：交接之后的失败在本模块唯一的 `except Exception` 处调
`settle_stream_failure`，然后**原样上抛**。返回的 `Action` 只进留痕（`StreamSettled`），
不回灌控制流——`stream_started=True` 下 `decide` 产不出 `RETRY_SAME_MODEL`，而
`FALLBACK_MODEL` 在这里没有可执行的下一环（拼接两个模型对同一问题的输出，正是
「重复输出比缺一截更糟」要避免的东西）。要不要把半截答案交出去，是生成层的决定。

只捕 `Exception`：`GeneratorExit`（消费者提前丢掉生成器）与 `KeyboardInterrupt` 都不是
上游故障，把它们记进熔断桶就是让一个正常弃流变成模型健康问题。
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from .breaker import CircuitBreaker
from .call import CallChain, CallReport, run_call, settle_stream_failure
from .classify import classify_exception
from .policy import Action, FailureKind, RetryPolicy, TimeoutPolicy
from .streaming import StreamHandoff, ThreadPump, drain, open_stream

#: langchain 接受的消息形状是 `(role, content)` 元组，而它的规范词表是 `human` / `ai`。
#: 这张表是**唯一的翻译点**：实测 langchain 对我们的 `user` / `assistant` 也照收，wire 出来的
#: role 一模一样，所以漏掉它不会发错请求——它的价值是「`ChatRole` 的字面值不外泄到 langchain
#: 那一侧」，那个位置一旦散在两处，日后 langchain 收紧词表就是多处同改。
_LANGCHAIN_ROLE: dict[str, str] = {
    "system": "system",
    "user": "human",
    "assistant": "ai",
}

#: 第二张表按**第一张表的值**建键，不是按 `ChatRole` 建键：于是「role 词表」仍只有一处，
#: 新增一个 `ChatRole` 时漏了这里会以 `KeyError: 'tool'` 现形（点名的是 langchain 那一侧的
#: 规范名），而两张表都按 `ChatRole` 建键的写法漏一侧时，报错会是「没有这个类」——
#: 那句话指向错的一侧，排查的人会去改消息类而不是改词表。
_TAG_MESSAGE_TYPE: dict[str, type[BaseMessage]] = {
    "system": SystemMessage,
    "human": HumanMessage,
    "ai": AIMessage,
}


class ChatRole(StrEnum):
    """对话一方的身份。生成层拼 prompt 时用前两个，第三个留给带历史的档位。"""

    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


@dataclass(frozen=True, slots=True)
class ChatMessage:
    """一条消息。`content` 是可空串——「空内容」由调用方的输入校验管，不在这里判形状。"""

    role: ChatRole
    content: str


def prompt_messages(messages: Sequence[ChatMessage]) -> tuple[BaseMessage, ...]:
    """我们的 `ChatMessage` → langchain 消息对象（**这个方向**的唯一翻译处）。

    反方向（响应 → `AssistantTurn`）在 `toolcall.py`：那里要连 `tool_calls` 一起翻，
    而本模块的 `ChatMessage` 装不下它们（定案 3）。两个方向各住一处、彼此不调，
    比一个双向函数少一个「哪一侧负责判形状」的空隙。

    为什么不复用 `convert_to_messages(("human", text))`：本版本的
    `langchain_core.messages` 顶层**没有** `convert_to_message`（单数）这个名，而元组那条路
    会把「形状不对」的错误交给 langchain 的 `ValueError`——它说的是「unrecognized message
    type」，不指向我们真正该改的地方（`_LANGCHAIN_ROLE`）。
    """
    items = _as_messages(messages)
    return tuple(
        _TAG_MESSAGE_TYPE[_LANGCHAIN_ROLE[item.role.value]](content=item.content) for item in items
    )


@dataclass(frozen=True, slots=True)
class ChatSpec:
    """一次生成作业的采样形状。

    **没有 `model` 字段**，这是与 `EmbeddingSpec` 唯一的形状差别，也是刻意的：生成有降级链
    （`ModelProfile.fallback_llm_model`），而链上是几个模型由 `CallChain` 说，客户端按
    `stream(model=...)` 现构。把模型名也塞进 spec 就会出现「spec 说 A、链是 (A, B)」这种
    两个真值来源，而 `run_call` 传给调用点的恰恰是链上那一个。

    字段全必填：与 `EmbeddingSpec` 同一理由——留默认值就是允许「Defaults 与 Settings 实际值
    不一致」这个位置存在。
    """

    temperature: float
    max_output_tokens: int
    enable_thinking: bool

    def __post_init__(self) -> None:
        if self.temperature < 0:
            raise ValueError(f"temperature 不能为负，收到 {self.temperature}")
        if self.max_output_tokens < 1:
            raise ValueError(f"输出上限必须为正整数，收到 {self.max_output_tokens}")


class ChatClient(Protocol):
    """「这些问题、这个模型，回一条块流」。不在这里做重试、超时判定或结算。

    返回 `Iterator[object]` 而不是 `Iterator[AIMessageChunk]`：本层要能容纳测试替身，而块
    语义由 `chunk_has_text` / `chunk_text` / `chunk_usage` 三个注入点解释。真实现产出的
    就是 `AIMessageChunk`（实测）。
    """

    def stream(self, model: str, messages: tuple[ChatMessage, ...]) -> Iterator[object]: ...


class BailianChatClient:
    """百炼 compatible-mode 的生成客户端。

    **每次调用现构一个 `ChatOpenAI`，不缓存。** 本轮没有请求路径可命中缓存（`cache_key` 至今
    零消费者），而按模型名缓存会把「档位改了参数、客户端还是旧的」变成一种静默失效。客户端
    构造本身不建连接（实测 `stream()` 才发第一跳），所以现在构的代价是一次 pydantic 校验。
    P6 要加缓存时先回去看 `ModelProfile.cache_key` 是否已覆盖全部影响请求形状的字段。

    `client=` 是测试接缝：实测 langchain 见到已存在的 client 就原样保留，于是凭据校验、
    参数拼装、消息转换、chunk 解析全在真跑，只有最后一跳 HTTP 是假的。
    **注意注入 client 仍要给非空 `api_key`**——langchain 同时会构造 async 那一侧，
    空串在 `validate_environment` 里直接 `openai.OpenAIError: Missing credentials`，
    那句话看起来像「凭据问题」而不是「测试替身给错了」。
    """

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        spec: ChatSpec,
        policy: TimeoutPolicy,
        client: Any | None = None,
    ) -> None:
        if not base_url.strip():
            raise ValueError("base_url 不能为空（要带上 compatible-mode 的 /v1 前缀）")
        if client is None and not api_key.strip():
            # 与 `Settings.require_dashscope_key()` / `BailianEmbedder` 同一形状：把
            # 「没配凭据」说成没配凭据，而不是让 SDK 报「Sync client is not available」。
            raise RuntimeError("DASHSCOPE_API_KEY is not configured")
        self._api_key = api_key
        self._base_url = base_url
        self._spec = spec
        self._policy = policy
        self._client = client

    @property
    def spec(self) -> ChatSpec:
        return self._spec

    def _construct(self, model: str) -> ChatOpenAI:
        """全仓唯一的 `ChatOpenAI` 构造点：流式与决策两条通路共用同一份装配。

        抽出来不是因为两处代码像，是因为**口径 4/5/6 那三条硬要求是「客户端级」而不是
        「流式级」**：决策通路若自己再 `ChatOpenAI(...)`，少一个 `max_retries=0` 就是 SDK
        与 `run_call` 叠成 3x3 次捶上游（`rerank.py` 那条实测过的情形在这一层重演），
        而两边各自读代码都挑不出错。`stream_usage=True` 在这一层留着不影响非流式（实测非流式
        payload 里没有 `stream_options`），所以它不需要按通路分叉。
        """
        name = model.strip()
        if not name:
            raise ValueError("模型名不能为空")
        return ChatOpenAI(
            model=name,
            openai_api_base=self._base_url,
            openai_api_key=self._api_key,
            temperature=self._spec.temperature,
            # 线上字段是 max_completion_tokens，langchain 负责改名（第 7 条）
            max_tokens=self._spec.max_output_tokens,
            # 不是 ChatOpenAI 参数，必须走 extra_body（第 6 条）
            extra_body={"enable_thinking": self._spec.enable_thinking},
            request_timeout=(self._policy.connect_seconds, self._policy.total_budget_seconds),
            max_retries=0,
            stream_usage=True,
            client=self._client,
        )

    def stream(self, model: str, messages: tuple[ChatMessage, ...]) -> Iterator[object]:
        client = self._construct(model)
        payload = [(_LANGCHAIN_ROLE[message.role.value], message.content) for message in messages]
        return client.stream(payload)

    def invoke(
        self,
        model: str,
        messages: Sequence[BaseMessage],
        tools: Sequence[object] = (),
        *,
        parallel_tool_calls: bool = False,
    ) -> AIMessage:
        """一次非流式补全：决策步的唯一一跳。

        消息收 langchain 对象而不是 `ChatMessage`——一轮决策要带着 tool 消息与 assistant 的
        `tool_calls` 回灌，而 `ChatMessage` 装不下它们（定案 3 的取舍）。翻译点在
        `prompt_messages`（我们的 → langchain）与 `toolcall.py`（langchain 响应的 → 我们的）。

        **`tools` 为空时整个 `bind_tools` 跳过**，不发 `tools: []`：`ToolSpec.payload()` 一旦
        经过 `bind_tools`，langchain 会对每一项跑 `convert_to_openai_tool`；实测对已是 OpenAI
        形状的 dict 它是**逐字段原样透传**（内层同一对象），所以这条接缝不改写我们审过的 schema。
        但 `tools=[]` 这个形状本身没量过（待凭据，见 `tools/probe_tool_calling.py`），
        而「一个工具都没注册」时最安全的请求是**根本没有 tools 键**。

        `parallel_tool_calls` 恒显式传：默认 `False` 是「一次决策只调一个工具」这个预算的
        执行处，靠上游默认值兜就等于让上游决定我们的配额形状（上游是否认这个参数同样待实测）。
        """
        items = tuple(messages)
        if not items:
            raise ValueError("至少需要一条消息")
        bound: Any = self._construct(model)
        payloads = tuple(tools)
        if payloads:
            # 实测：bind 级不发 `tools is not default parameter` 的 UserWarning，
            # 构造级与 invoke-kwarg 两条路都发——所以走 bind_tools（第 8 条）
            bound = bound.bind_tools(list(payloads), parallel_tool_calls=parallel_tool_calls)
        return bound.invoke(list(items))


@dataclass(frozen=True, slots=True)
class TokenUsage:
    """一条答案的计费数。`None` 是「没记到」，不是 0。

    与 `QaMessage.tokens_input` / `tokens_output` 两列同形（都可空）。写 0 会把「上游没回
    usage」伪装成「这次调用免费」，而那正是账单对不上时最先被排除的假设。
    """

    input_tokens: int | None = None
    output_tokens: int | None = None

    def merged(self, other: TokenUsage) -> TokenUsage:
        """两块的计费数合并，后者优先（上游的 usage 块在末尾）。

        合并而不是覆盖：有的通路把输入数记在早一块、输出数记在末一块，覆盖会把先到的数洗掉。
        """
        return TokenUsage(
            input_tokens=other.input_tokens
            if other.input_tokens is not None
            else self.input_tokens,
            output_tokens=other.output_tokens
            if other.output_tokens is not None
            else self.output_tokens,
        )


@dataclass(frozen=True, slots=True)
class StreamSettled:
    """交接之后那次失败在唯一结算点留下的账。

    `action` **不被执行**，它进日志与 `refusal_reason` 的判定素材；少了它就看不出
    「决策说换模型而我们没有下一环」这件事发生过。
    """

    model: str
    attempt: int
    kind: FailureKind
    action: Action


def chunk_text(chunk: object) -> str:
    """一块的正文。非字符串 content 给空串。

    实测 `AIMessageChunk.content` 在同步流式下恒为 `str`，但这里不 assert 它：上游形状变了
    要落回「没有内容」这条安全分支，而不是让一个属性类型把整条链炸成 500。
    刻意**不 strip**：一个只有空格的块已经是「模型开始作答」，按 strip 判会把真实的首字
    往后推，而 `first_token_seconds` 量的就是这件事。
    """
    content = getattr(chunk, "content", None)
    return content if isinstance(content, str) else ""


def chunk_has_text(chunk: object) -> bool:
    """这块是不是「首字」。返回 bool 是因为 `streaming.open_stream` 的判据就是这个类型。

    与 `chunk_text` 同一判据（空串与非字符串都算「不是」），别两处各写一遍——分叉的方向是
    「has_text 说是、chunk_text 取出空串」，那会让首字判定与正文累积互相矛盾。
    """
    return bool(chunk_text(chunk))


def chunk_usage(chunk: object) -> TokenUsage | None:
    """一块带的计费数；没有或形状不认识就返回 None。

    读 `usage_metadata`（langchain 归一化过的那层）而不是 `response_metadata["token_usage"]`
    （原始 wire 名）。实测末块形如 `{'input_tokens': 11, 'output_tokens': 7, 'total_tokens': 18,
    'input_token_details': {}, 'output_token_details': {}}`。非整数的值**不当 0**：
    `bool` 是 `int` 的子类，`True` 会被 `int()` 收下来当成一次 token。
    """
    raw = getattr(chunk, "usage_metadata", None)
    if not isinstance(raw, dict):
        return None
    return TokenUsage(
        input_tokens=_count(raw.get("input_tokens")),
        output_tokens=_count(raw.get("output_tokens")),
    )


def _count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


def stream_chat(
    messages: Sequence[ChatMessage],
    *,
    client: ChatClient,
    chain: CallChain,
    retry: RetryPolicy,
    policy: TimeoutPolicy,
    has_text: Callable[[object], bool] = chunk_has_text,
    breaker: CircuitBreaker | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleeper: Callable[[float], None] = time.sleep,
    rng: Callable[[], float] = random.random,
    on_report: Callable[[CallReport], None] | None = None,
    on_settled: Callable[[StreamSettled], None] | None = None,
) -> Iterator[object]:
    """沿链开一条流，按上游顺序交出**每一个**块（含首字之前那几块）。

    顺序与不丢块是硬要求：`open_stream` 会把非内容块收进 `StreamHandoff.skipped`，
    其中就可能带着 usage——丢掉它们是「答案有、计费数没有」。

    两段语义严格分开，分界线是 `run_call` 的返回值：

    - **返回之前**（开流 + 首拉）：任何失败都由执行器照常处理——重试、换模型、睡一小段。
      这时还没向用户吐过一个字，换模型重来是安全的。
    - **返回之后**（drain）：只有一个 catch，调 `settle_stream_failure` 记完账就原样上抛。
      不重试、不换模型、不睡。

    调用方（`services/generation`）负责把块攒成答案、判拒答、结账；本函数不给出口形状。
    """
    items = _as_messages(messages)
    # 账里取「实际跑通的是哪个模型、第几次尝试」：`run_call` 只回传调用结果（口径 2）
    last_success: list[CallReport] = []

    def _record(report: CallReport) -> None:
        if report.is_success:
            last_success[:] = [report]
        if on_report is not None:
            on_report(report)

    def _open(model: str) -> StreamHandoff:
        """开流并拉到首字——这两件事都必须在重试保护区**之内**（口径 1）。"""
        pump = ThreadPump(client.stream(model, items))
        try:
            return open_stream(pump=pump, policy=policy, has_text=has_text, clock=clock)
        except BaseException:
            # 首字没等到就失败：这个泵没人接手，必须由开流这一层弃掉，否则线程与连接一起漏
            pump.abandon()
            raise

    handoff = run_call(
        _open,
        chain=chain,
        retry=retry,
        breaker=breaker,
        sleeper=sleeper,
        rng=rng,
        on_report=_record,
    )
    try:
        # 首字之前的块先补交，保持「上游顺序 + 一个不丢」
        yield from handoff.skipped
        yield handoff.first_chunk
        yield from drain(handoff, policy=policy, clock=clock)
    except Exception as exc:
        # 交接之后的唯一 catch：分类只走 `classify_exception`，结算只走 `settle_stream_failure`
        settled = last_success[-1] if last_success else None
        model, attempt = (
            (settled.model, settled.attempt)
            if settled is not None
            else (chain.models[0], 1)  # 到不了这里；兜底值只进日志，不影响 decide
        )
        kind = classify_exception(exc)
        action = settle_stream_failure(
            chain,
            retry,
            breaker=breaker,
            model=model,
            attempt=attempt,
            kind=kind,
        )
        if on_settled is not None:
            on_settled(StreamSettled(model=model, attempt=attempt, kind=kind, action=action))
        raise
    finally:
        # 正常结束、判死、弃流三种出口都要走到这里。线程不 join，理由见 `streaming` 模块 docstring
        handoff.pump.abandon()


def _as_messages(messages: Sequence[ChatMessage]) -> tuple[ChatMessage, ...]:
    """入参归一，与 `embeddings._as_texts` 同一族守卫。

    裸串必须拦：`list("你好")` 会得到两个「字符」，而 `ChatMessage` 检查会把它们报成
    「不是消息」——那已经是最清楚的读法了，但更早一步用 `TypeError` 点名更好，因为传串的人
    想表达的是「一条消息」而不是「两条」。空序列同样必须拦：它会打一次**没有问题**的请求，
    模型照常作答，而库里落一条与用户无关的答案。
    """
    if isinstance(messages, str | bytes):
        raise TypeError("messages 应为 ChatMessage 序列，不能直接传一个串")
    items = tuple(messages)
    if not items:
        raise ValueError("至少需要一条消息")
    for position, item in enumerate(items, start=1):
        if not isinstance(item, ChatMessage):
            raise TypeError(f"第 {position} 条消息应为 ChatMessage，收到 {type(item).__name__}")
    return items


__all__ = [
    "BailianChatClient",
    "ChatClient",
    "ChatMessage",
    "ChatRole",
    "ChatSpec",
    "StreamSettled",
    "TokenUsage",
    "chunk_has_text",
    "chunk_text",
    "chunk_usage",
    "prompt_messages",
    "stream_chat",
]
