"""带凭据手工跑的 compatible-mode **生成通路**探针。

三件事至今没有实测结论，而 P6 的问答出口全压在它们上面（`.claude/rules/generation.md` 末尾那张
「仍未实测」清单、`.claude/rules/model-access.md` 里那句「P6 真跑清单凡打 `llm_model` 的步骤现在都会
撞 403」）：

1. 换一个生成模型名（本轮问的是 `qwen3.8-flash`）在**当前这把 key 与当前这个 base_url** 上能不能
   流式跑通；
2. 思考模式下「上游开始回字节」与「第一个**正文**字到达」之间隔多久——`llm/chat.py` 口径 7 记着
   `reasoning_content` 会被 langchain 的 delta 转换**丢掉**，所以那段在我们的链路上是不可见的，
   而 `streaming.open_stream` 的「首字」判据正是「带文本」。思考期长过
   `llm_first_token_timeout_seconds` 时，症状不是慢而是 502；
3. DashScope 是否真发 SSE keepalive（不发则 `inter_chunk_seconds` 的实际松紧与文档设想不同）。

它探的是**生产通路的行为**：`BailianChatClient` → `stream_chat`（含 `open_stream` 的泵与
`judge_deadline`）→ `chunk_text` / `chunk_usage`，与问答端点将来跑的是同一条链，连
`extra_body={"enable_thinking": ...}` 的拼装都复用 `wiring.chat_spec_from_profile`。用裸 HTTP 量出的
首字延迟回到我们自己的判据下可能不成立——那正是「测了，但测的不是这条链」。裸 HTTP 在这里只做
**对照**，且对照的是另一问（线上到底有没有 `reasoning_content`），报告里两者分开署名。

五条会写错的口径：

1. **凭据只从进程环境读，且不读 `.env`**（`Settings(_env_file=None)`），同 `probe_embeddings`。
2. **量延迟用宽预算，判生产用生产预算**。宽预算（首字 120s）是为了**看清**思考期有多长——拿生产的
   15s 去量，思考一超 15s 就什么数字都拿不到，只得到「死了」。而「生产会不会死」这个结论是
   **比出来的**（实测首字 vs 配置值），要直接读数就加 `--production-budget` 再跑一发。报告里两者的
   措辞不同：一个是实测，一个是推导。
3. **我方预算判死不许读成「模型被拒」**。`StreamFailureError` 那一族（首字超时、流卡死）与上游
   说不行（`BAD_REQUEST`，含 404 `Model not exist`）在两列数据里长得一样，含义相反：前者说的是
   「这个名字在这条预算下不可用」，后者说的是「这个名字不存在」。`Measurement.__post_init__`
   把它做成构造期不变式，不只是报告文案——文案会被改写，闸门不会。
4. **链长恒为 1，不配降级**。探针要回答的是「这一个名字怎么样」；链上有退路时「跑通了」就不再等于
   「问的那个名字跑通了」——`chat.py` 口径 2 说得很清楚，实际跑通的模型只能从账里取。
5. **只打异常类型、`FailureKind`、HTTP 状态码，与一个截断过的上游错误码**（如 `AllocationQuota` /
   `Model not exist`），不打上游正文。错误码是机器词不是自由文本，而它是 `model-access.md` 那条
   判别链（401 = 没走到路由 / 404 = 名单里没有 / 403 = 额度或账号模式 / 400 = 形状不对）唯一的
   读数来源；不打它就分不清「名字不行」与「账号模式不行」。问句是本脚本自己写的通用问题，
   不含业务数据。

`print` 在这里是允许的：这是 CLI 脚本，不是可测内核。但脚本**不写文件、不改配置**——
要不要把 `LLM_MODEL` 换掉是人的决定。判定逻辑（`measure` / `parse_sse_frames` / 六个
`*_statement` / 退码）是纯函数且有离线用例；真触网那两段没有离线覆盖，形状同 `probe_embeddings`。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from itertools import pairwise
from typing import Any

import httpx

from ..core.config import Settings
from ..domain.model_profile import ModelProfile, build_default_profile
from ..llm.call import CallChain
from ..llm.chat import (
    BailianChatClient,
    ChatMessage,
    ChatRole,
    chunk_text,
    chunk_usage,
    stream_chat,
)
from ..llm.classify import MAX_CAUSE_DEPTH, classify_exception
from ..llm.policy import FailureKind, RetryPolicy, StreamFailureError, TimeoutPolicy
from ..llm.wiring import chat_spec_from_profile, timeout_policy_from_settings

#: 待试的模型名。首个是本轮想切的（`switch_statement` 拿它做结论），后两个此前已知 200
#: （`rules/model-access.md` 的 2026-12-11 读数），留着当对照：对照组也失败说的是账号或网络，
#: 只有目标组失败才指向这个名字。
DEFAULT_MODELS: tuple[str, ...] = ("qwen3.8-flash", "qwen-plus", "qwen3.7-max")

#: 问句刻意与知识库内容无关：探针测的是「这个模型怎么回」，不是「它知不知道我们的事」。
PROBE_QUESTION = "用三句话解释什么是检索增强生成，并说明它的一个主要局限。"

#: 量延迟用的宽预算。四个值都是**测量用途**，不是生产值（口径 2）：首字给到 120s，
#: 是为了让长思考也量得出「第一个正文字」究竟几秒到。
MEASURE_POLICY = TimeoutPolicy(
    connect_seconds=10.0,
    first_token_seconds=120.0,
    inter_chunk_seconds=60.0,
    total_budget_seconds=300.0,
)

#: 探针不带重试：一次失败就是「一次失败」，重试会把「这个模型不行」洗成「这一发运气不好」。
_NO_RETRY = RetryPolicy(max_attempts=1, backoff_base_ms=1, backoff_cap_ms=1)

#: 只有这两类说明「上游对这个请求形状本身说不行」。其余一律让该点落进「没测出来」。
_REJECTING_KINDS: frozenset[FailureKind] = frozenset(
    {FailureKind.BAD_REQUEST, FailureKind.CONTEXT_TOO_LONG}
)

#: 上游错误码进报告时的长度上限（口径 5）。真实读数都在 30 字内，截断只为挡住反常的长回显。
_ERROR_CODE_MAX_CHARS = 64

#: 拿不到数字时的说法。写成一句可抄进文档的话，比 `None` 好读，也比空串诚实。
_UNMEASURED = "未实测"


class Outcome(StrEnum):
    """一个探测点的结果。三态是必须的——**「没测出来」与「被拒」是两件事**（口径 3）。"""

    OK = "ok"
    REJECTED = "rejected"
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True, slots=True)
class Arrival:
    """一块到达时的观测。`text` 是 `chunk_text` 的结果，`has_usage` 是 `chunk_usage` 命中与否。"""

    at_seconds: float
    text: str
    has_usage: bool

    def __post_init__(self) -> None:
        if self.at_seconds < 0:
            raise ValueError(f"块到达时刻不能为负，收到 {self.at_seconds}")


@dataclass(frozen=True, slots=True)
class RunFailure:
    """一次跑法失败时留下的账（口径 5：只有类型、kind、状态码、错误码，没有上游正文）。"""

    type_name: str
    kind: FailureKind | None = None
    status: int | None = None
    from_deadline: bool = False
    error_code: str = ""


@dataclass(frozen=True, slots=True)
class Stats:
    """`measure` 的中间量。单独一个类型是为了让成功路径与失败路径共用同一份派生读数，
    而不是各算一遍（各算一遍时「静默块」的口径最先漂，而它正是 keepalive 那问的依据）。"""

    first_byte_seconds: float | None = None
    first_text_seconds: float | None = None
    thinking_seconds: float | None = None
    frames: int = 0
    text_frames: int = 0
    usage_only_frames: int = 0
    silent_frames: int = 0
    max_gap_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class Measurement:
    """一次流式跑法的结论。派生列全在 `measure` 里算，构造期只挡互相矛盾的形状。"""

    label: str
    outcome: Outcome
    note: str
    from_deadline: bool = False
    first_byte_seconds: float | None = None
    first_text_seconds: float | None = None
    thinking_seconds: float | None = None
    frames: int = 0
    text_frames: int = 0
    usage_only_frames: int = 0
    silent_frames: int = 0
    max_gap_seconds: float | None = None

    @classmethod
    def of(
        cls,
        label: str,
        outcome: Outcome,
        note: str,
        stats: Stats,
        *,
        from_deadline: bool = False,
    ) -> Measurement:
        """从 `Stats` 拼一个点。走构造器而不是 `**` 解包：后者会让派生列与 `Measurement` 的字段
        表各存一份，加一列时只有一边会报错。"""
        return cls(
            label=label,
            outcome=outcome,
            note=note,
            from_deadline=from_deadline,
            first_byte_seconds=stats.first_byte_seconds,
            first_text_seconds=stats.first_text_seconds,
            thinking_seconds=stats.thinking_seconds,
            frames=stats.frames,
            text_frames=stats.text_frames,
            usage_only_frames=stats.usage_only_frames,
            silent_frames=stats.silent_frames,
            max_gap_seconds=stats.max_gap_seconds,
        )

    def __post_init__(self) -> None:
        # 口径 3 的落点。放在构造期而不是报告里：报告文案会被改写，闸门不会。
        # 这个矛盾一旦出现，就说明有人把一次我方超时当成了「名单里没有这个名字」的证据。
        if self.from_deadline and self.outcome is Outcome.REJECTED:
            raise ValueError("deadline 判死不能记成「请求形状被拒」")
        if self.outcome is Outcome.OK and self.first_text_seconds is None:
            raise ValueError("判定为可用时必须有「第一个正文字」的读数")
        first, text = self.first_byte_seconds, self.first_text_seconds
        if first is not None and text is not None and text < first:
            raise ValueError("第一个正文字不可能早于第一个块")


@dataclass(frozen=True, slots=True)
class RawRun:
    """裸 HTTP 对照的读数。只有 `model-access.md` 那条判别链用得上，不参与生产链判定。"""

    label: str
    status: int | None
    error_code: str = ""
    data_frames: int = 0
    reasoning_frames: int = 0
    content_frames: int = 0
    comment_lines: int = 0
    max_gap_seconds: float | None = None
    failure: str = ""


Sampler = Callable[[str, bool], tuple[tuple[Arrival, ...], RunFailure | None]]
"""`(model, enable_thinking) -> (块序列, 失败)`。网络只发生在这里，判定逻辑因此能离线测。"""


def build_context(**overrides: object) -> Settings:
    """探针的配置口径：进程环境变量优先，且**不读 `.env`**（第 1 条）。"""
    values: dict[str, Any] = {"_env_file": None, **overrides}
    return Settings(**values)


def measure(label: str, arrivals: Sequence[Arrival], failure: RunFailure | None) -> Measurement:
    """把一串到达的块翻成一个点。**纯函数**：网络与时间都在 sampler 那一侧。

    三个分支对应三问的不同答法：失败了（要分「被拒」与「没测出来」）、一个字节都没回
    （空流不是「被拒」，是我们没拿到证据）、真回了但全是不带正文的块。
    """
    if failure is not None:
        rejected = not failure.from_deadline and failure.kind in _REJECTING_KINDS
        outcome = Outcome.REJECTED if rejected else Outcome.INCONCLUSIVE
        return Measurement.of(
            label,
            outcome,
            _failure_note(failure),
            derive_stats(arrivals),
            from_deadline=failure.from_deadline,
        )
    if not arrivals:
        return Measurement(label, Outcome.INCONCLUSIVE, "上游一个字都没回（流为空）")
    stats = derive_stats(arrivals)
    if stats.first_text_seconds is None:
        note = f"回了 {stats.frames} 块但**没有一个带正文**（`chunk_text` 全判空）"
        return Measurement.of(label, Outcome.INCONCLUSIVE, note, stats)
    return Measurement.of(label, Outcome.OK, _ok_note(stats), stats)


def _ok_note(stats: Stats) -> str:
    return (
        f"{stats.frames} 块 / 正文 {stats.text_frames} / usage-only {stats.usage_only_frames}"
        f" / 静默 {stats.silent_frames}"
    )


def derive_stats(arrivals: Sequence[Arrival]) -> Stats:
    """八列派生读数。

    「静默块」（既无正文也无 usage）单独计数：它是 langchain 补的合成末块、或上游 keepalive 被翻成
    空 chunk 的落点。与 usage-only 块混成一格，「帧层要不要过滤它」就没有依据。
    """
    if not arrivals:
        return Stats()
    texts = tuple(item for item in arrivals if item.text)
    first_byte = arrivals[0].at_seconds
    first_text = texts[0].at_seconds if texts else None
    return Stats(
        first_byte_seconds=first_byte,
        first_text_seconds=first_text,
        thinking_seconds=_thinking(first_byte, first_text),
        frames=len(arrivals),
        text_frames=len(texts),
        usage_only_frames=sum(1 for item in arrivals if not item.text and item.has_usage),
        silent_frames=sum(1 for item in arrivals if not item.text and not item.has_usage),
        max_gap_seconds=_widest_gap(tuple(item.at_seconds for item in arrivals)),
    )


def _thinking(first_byte: float, first_text: float | None) -> float | None:
    """思考期 = 首个正文字 - 首块。没有正文字时不给 0（那是「量不到」不是「没思考」）。"""
    if first_text is None:
        return None
    return round(first_text - first_byte, 3)


def _widest_gap(stamps: Sequence[float]) -> float | None:
    """相邻两次「有东西到达」之间的最大间隔。两条通道共用这一个判据——它们回答的是同一个问题。

    少于两次到达给 `None` 而不是 0：0 会被读成「没有卡顿」，那是个结论不是缺数据。
    在 SDK 这一侧它仍是 keepalive 的**间接**读数：上游真发注释帧时 `inter_chunk_seconds` 被重置，
    而 langchain 不给我们空块，所以那一格的答案住在 `RawRun.comment_lines`，不在这里。
    """
    if len(stamps) < 2:
        return None
    return round(max(b - a for a, b in pairwise(stamps)), 3)


def _failure_note(failure: RunFailure) -> str:
    parts = [failure.type_name, f"kind={failure.kind}"]
    if failure.status is not None:
        parts.append(f"status={failure.status}")
    if failure.error_code:
        parts.append(f"code={failure.error_code}")
    if failure.from_deadline:
        parts.append("（我方预算超时，不是上游拒绝）")
    return " ".join(parts)


def make_sampler(
    settings: Settings,
    *,
    policy: TimeoutPolicy = MEASURE_POLICY,
    client: Any | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> Sampler:
    """造真触网的取样函数。凭据缺失时在**这里**抛 `RuntimeError`，不在拼 spec 时抛。

    `client=` 是 langchain 级的注入缝（透给 `BailianChatClient`，同 `probe_embeddings` 的
    `client=`）；`clock=` 让「块到达时刻」可注入，于是 `thinking_seconds` 的算法有离线覆盖。
    """
    key = settings.require_dashscope_key()
    messages = (ChatMessage(role=ChatRole.USER, content=PROBE_QUESTION),)

    def sample(model: str, thinking: bool) -> tuple[tuple[Arrival, ...], RunFailure | None]:
        chat = BailianChatClient(
            api_key=key,
            base_url=settings.dashscope_base_url,
            spec=chat_spec_from_profile(_profile_of(settings, model, thinking)),
            policy=policy,
            client=client,
        )
        started = clock()
        arrivals: list[Arrival] = []
        try:
            for chunk in _stream(chat, model, messages, policy):
                arrivals.append(_to_arrival(chunk, clock() - started))
        except Exception as exc:  # 探针要的就是「哪一类失败」，落成 RunFailure 而不是往上抛
            return (tuple(arrivals), classify_failure(exc))
        return (tuple(arrivals), None)

    return sample


def _profile_of(settings: Settings, model: str, thinking: bool) -> ModelProfile:
    """档位只用来喂 `chat_spec_from_profile`。`fallback_llm_model=""` 是口径 4 的落点：链长恒 1。"""
    return build_default_profile(
        llm_model=model,
        rerank_model=settings.rerank_model,
        enable_thinking=thinking,
        fallback_llm_model="",
    )


def _stream(
    chat: BailianChatClient,
    model: str,
    messages: tuple[ChatMessage, ...],
    policy: TimeoutPolicy,
) -> Iterator[object]:
    return stream_chat(
        messages,
        client=chat,
        chain=CallChain((model,)),
        retry=_NO_RETRY,
        policy=policy,
    )


def _to_arrival(chunk: object, at_seconds: float) -> Arrival:
    """块的语义只走 `llm/chat.py` 的判据函数，探针不自己读 `.content`——那是第二个真值来源。

    不拿 `isinstance(chunk, AIMessageChunk)` 过滤：替身给的可能是任何带 `content` 的对象，
    而 `chunk_text` 的契约就是「不认识就给空串」，那个空串本身是一格要计数的读数（静默块）。
    """
    return Arrival(
        at_seconds=round(at_seconds, 3),
        text=chunk_text(chunk),
        has_usage=chunk_usage(chunk) is not None,
    )


def classify_failure(exc: Exception) -> RunFailure:
    """分类只走 `classify_exception` 那一张表，探针不另起判据（跨模块硬规矩 6）。"""
    raw = getattr(exc, "kind", None)
    kind = raw if isinstance(raw, FailureKind) else classify_exception(exc)
    return RunFailure(
        type_name=type(exc).__name__,
        kind=kind,
        status=_status_of(exc),
        from_deadline=isinstance(exc, StreamFailureError),
        error_code=_error_code_of(exc),
    )


def _status_of(exc: BaseException) -> int | None:
    """沿 `__cause__` 找状态码，层数复用 `classify.MAX_CAUSE_DEPTH`（同 `probe_embeddings`）。"""
    current: BaseException | None = exc
    for _ in range(MAX_CAUSE_DEPTH):
        if current is None:
            return None
        status = getattr(current, "status_code", None)
        if isinstance(status, int):
            return status
        code = getattr(getattr(current, "response", None), "status_code", None)
        if isinstance(code, int):
            return code
        current = current.__cause__
    return None


def _error_code_of(exc: BaseException) -> str:
    """只取 `body["error"]["code"]` 这类机器词并截断（口径 5）。取不到给空串，不回显 message。"""
    body = getattr(exc, "body", None)
    if not isinstance(body, dict):
        return ""
    error = body.get("error")
    raw = error.get("code") if isinstance(error, dict) else None
    return str(raw)[:_ERROR_CODE_MAX_CHARS] if raw else ""


def run_matrix(sampler: Sampler, models: Sequence[str], flags: Sequence[bool]) -> list[Measurement]:
    """模型 x `enable_thinking` 两档。逐点独立，一个点炸了不影响其余点落账。"""
    rows: list[Measurement] = []
    for model in models:
        for thinking in flags:
            label = f"{model} thinking={'on' if thinking else 'off'}"
            arrivals, failure = sampler(model, thinking)
            rows.append(measure(label, arrivals, failure))
    return rows


def parse_sse_frames(lines: Sequence[tuple[float, str]], label: str = "raw") -> RawRun:
    """裸 HTTP 对照的**纯**解析：`data:` 帧数、其中带 `reasoning_content` / `content` 的帧数、
    注释行数、最大间隔。

    注释行（以 `:` 开头）就是 SSE 的 keepalive 位置——这是「上游真发保活帧」的唯一直接读数，
    langchain 那一侧看不到它。`[DONE]` 是终止哨兵，不算数据帧。

    **计帧与求间隔用的是两套口径**：只有非空的 `data:` 帧计数，但间隔对**全部到达的行**求——
    空白行是分帧符，它到达同样代表「那段时间里有字节」，把它剔掉会把上游的保活节奏量成卡顿。
    """
    kept = tuple(item for item in lines if item[1].strip())
    data = reasoning = content = comments = 0
    for _, raw in kept:
        text = raw.strip()
        if text.startswith(":"):
            comments += 1
            continue
        payload = sse_payload(text)
        if payload is None:
            continue
        data += 1
        delta = _delta_of(payload)
        if delta.get("reasoning_content"):
            reasoning += 1
        if delta.get("content"):
            content += 1
    return RawRun(
        label=label,
        status=None,
        data_frames=data,
        reasoning_frames=reasoning,
        content_frames=content,
        comment_lines=comments,
        max_gap_seconds=_widest_gap(tuple(item[0] for item in lines)),
    )


def sse_payload(text: str) -> dict[str, Any] | None:
    """一行 SSE → payload 字典；不是 `data:` 帧、坏 JSON、`[DONE]` 一律 `None`。"""
    if not text.startswith("data:"):
        return None
    body = text[len("data:") :].strip()
    if not body or body == "[DONE]":
        return None
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _delta_of(payload: dict[str, Any]) -> dict[str, Any]:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return {}
    first = choices[0]
    delta = first.get("delta") if isinstance(first, dict) else None
    return delta if isinstance(delta, dict) else {}


def raw_control(
    settings: Settings,
    model: str,
    *,
    thinking: bool,
    transport: httpx.BaseTransport | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> RawRun:
    """对照那一发：裸 SSE 打同一个 base_url，问的是「`reasoning_content` 到底在不在响应里」。

    与 `run_matrix` 分开的理由是**问题不同**：生产链量「我们看得到的块」，这里量「线上真有什么」。
    合成一个函数，就会有人拿 SDK 侧的「没看到思考」去证明「上游没发思考」——那正是 `chat.py`
    口径 7 要防的误读。`transport=` 是 httpx 级的注入缝（测试给 `MockTransport`）。
    """
    key = settings.require_dashscope_key()
    url = f"{settings.dashscope_base_url.rstrip('/')}/chat/completions"
    body: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": PROBE_QUESTION}],
        "stream": True,
        "enable_thinking": thinking,
    }
    label = f"raw {model} thinking={'on' if thinking else 'off'}"
    started = clock()
    lines: list[tuple[float, str]] = []
    timeout = MEASURE_POLICY.total_budget_seconds
    try:
        with (
            httpx.Client(transport=transport, timeout=timeout) as api,
            api.stream("POST", url, json=body, headers=_bearer(key)) as response,
        ):
            if response.status_code >= 400:
                return RawRun(
                    label=label,
                    status=response.status_code,
                    error_code=_raw_error_code(response.read()),
                )
            for line in response.iter_lines():
                lines.append((clock() - started, line))
    except httpx.HTTPError as exc:
        return RawRun(label=label, status=None, failure=type(exc).__name__)
    return replace(parse_sse_frames(lines, label), status=200)


def _bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def _raw_error_code(payload: bytes) -> str:
    """失败响应体里只取错误码（口径 5）。整个 body 不回显——它含 message 自由文本。"""
    try:
        parsed = json.loads(payload.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return ""
    if not isinstance(parsed, dict):
        return ""
    error = parsed.get("error")
    raw = error.get("code") if isinstance(error, dict) else parsed.get("code")
    return str(raw)[:_ERROR_CODE_MAX_CHARS] if raw else ""


def availability_statement(rows: Sequence[Measurement]) -> str:
    """每个模型一句：跑通 / 被拒 / 没测出来。**没测出来不许写成被拒**（口径 3）。"""
    if not rows:
        return f"**{_UNMEASURED}**——一个点都没跑"
    lines: list[str] = []
    for row in rows:
        match row.outcome:
            case Outcome.OK:
                lines.append(f"- `{row.label}`：跑通，第一个正文字在 {row.first_text_seconds}s")
            case Outcome.REJECTED:
                lines.append(f"- `{row.label}`：**被拒**（{row.note}）")
            case _:
                lines.append(f"- `{row.label}`：**未测出**（{row.note}）——不等于该名字不可用")
    return "\n".join(lines)


def budget_statement(rows: Sequence[Measurement], policy: TimeoutPolicy) -> str:
    """把实测首字与**生产**预算比。没跑 `--production-budget` 时这一句是推导不是实测（口径 2）。"""
    killed = tuple(row for row in rows if row.from_deadline)
    if killed:
        names = "、".join(f"`{row.label}`" for row in killed)
        return (
            f"生产预算下被判死的点：{names}（直接读数）。症状是 `FirstTokenTimeoutError` → 502，"
            "**不是慢**"
        )
    over = tuple(
        row
        for row in rows
        if row.first_text_seconds is not None
        and row.first_text_seconds > policy.first_token_seconds
    )
    if over:
        worst = max(float(row.first_text_seconds or 0.0) for row in over)
        names = "、".join(f"`{row.label}`" for row in over)
        return (
            f"推导：{names} 的首字 {worst}s 已超生产 first_token={policy.first_token_seconds}s"
            " ⇒ 生产链会在思考期判死（要直接读数加 --production-budget）"
        )
    if not any(row.first_text_seconds is not None for row in rows):
        return f"**{_UNMEASURED}**——没有任何点拿到「第一个正文字」的时刻"
    return f"所有跑通的点首字都在生产 {policy.first_token_seconds}s 预算内"


def thinking_statement(rows: Sequence[Measurement]) -> str:
    """思考期（首块 → 首个正文字）有多长。这一格决定 `enable_thinking` 开得起还是开不起。"""
    measured = tuple(row for row in rows if row.thinking_seconds is not None)
    if not measured:
        return f"**{_UNMEASURED}**——没有既拿到思考又拿到正文的点"
    worst = max(measured, key=lambda item: float(item.thinking_seconds or 0.0))
    return (
        f"最长思考期 {worst.thinking_seconds}s（见 `{worst.label}`）；这段在链路上不可见"
        "（`chat.py` 口径 7），只吃首字预算不吃字节"
    )


def usage_statement(rows: Sequence[Measurement]) -> str:
    """usage-only 块在不在。在，则帧层必须过滤它（它既不是 delta 也不是答案）。"""
    seen = tuple(row for row in rows if row.usage_only_frames)
    if not seen:
        if any(row.outcome is Outcome.OK for row in rows):
            return "跑通的点里**没有** usage-only 块 ⇒ `stream_usage=True` 在这个模型上没兑现"
        return f"**{_UNMEASURED}**——没有跑通的点可判"
    worst = max(seen, key=lambda item: item.usage_only_frames)
    return (
        f"出现 usage-only 块（最多 {worst.usage_only_frames} 块，见 `{worst.label}`）⇒ 帧层要过滤"
    )


def keepalive_statement(raws: Sequence[RawRun]) -> str:
    """keepalive 只由裸 HTTP 那一发说话：langchain 不给我们注释行（见 `_widest_gap`）。"""
    if not raws:
        return f"**{_UNMEASURED}**——裸 HTTP 对照没跑（加 --with-raw）"
    lines = [
        (
            f"- {row.label}：status={row.status} data 帧 {row.data_frames}"
            f"（reasoning {row.reasoning_frames} / content {row.content_frames}）"
            f"，注释行 {row.comment_lines}，最大间隔 {row.max_gap_seconds}"
            f"{' ' + row.failure if row.failure else ''}"
        )
        for row in raws
    ]
    if any(row.comment_lines for row in raws):
        lines.append(
            "- 注释行 > 0 ⇒ **上游真发 SSE keepalive**（`inter_chunk_seconds` 会被它重置）"
        )
    else:
        lines.append("- 注释行为 0 ⇒ 这一发**没看到** keepalive；单点观测，不足以上游不会发")
    return "\n".join(lines)


def switch_statement(rows: Sequence[Measurement], *, target: str, policy: TimeoutPolicy) -> str:
    """唯一要回答的那一句：`LLM_MODEL` 该不该换成 target。

    判据只用 `thinking=off` 那一档——生产默认档不开思考（`chat_spec_from_profile` 跟着 profile 走，
    而 `build_default_profile` 的 `enable_thinking` 默认 `False`）。开了思考再切是另一笔决定，
    不要混进这一句里。
    """
    candidates = tuple(row for row in rows if row.label.startswith(f"{target} "))
    off = next((row for row in candidates if row.label.endswith("thinking=off")), None)
    if off is None:
        return f"**{_UNMEASURED}**——`{target}` 没有 thinking=off 的读数"
    if off.outcome is not Outcome.OK:
        return f"不要切：thinking=off 下没跑通（{off.note}）"
    if off.first_text_seconds is not None and off.first_text_seconds > policy.first_token_seconds:
        return (
            f"可以切，但**必须同时抬预算**：首字 {off.first_text_seconds}s 超过生产 "
            f"{policy.first_token_seconds}s（抬 first_token 要连带抬 total_budget，"
            "见 `core/config.py` 的跨字段构造期闸）"
        )
    return "可以切：thinking=off 跑通且首字在预算内（单点观测，非容量结论）"


def render_report(
    rows: Sequence[Measurement],
    raws: Sequence[RawRun],
    settings: Settings,
    production: TimeoutPolicy,
    target: str,
) -> str:
    """`## 明细` 是逐点账，`## VERDICT` 是六问的答复。两节的节名被文档引用，别改。"""
    return "\n".join(
        [
            "# compatible-mode 生成通路探针",
            f"base_url {settings.dashscope_base_url}；问句固定（不含业务数据）；探针不重试；链长 1",
            (
                f"测量预算 首字 {MEASURE_POLICY.first_token_seconds}s / 整段 "
                f"{MEASURE_POLICY.total_budget_seconds}s；生产预算 首字 "
                f"{production.first_token_seconds}s / 整段 {production.total_budget_seconds}s"
            ),
            "",
            "## 明细",
            *(_detail_line(row) for row in rows),
            "",
            "## VERDICT",
            f"- 可用性：\n{availability_statement(rows)}",
            f"- 首字与生产预算：{budget_statement(rows, production)}",
            f"- 思考期：{thinking_statement(rows)}",
            f"- usage 块：{usage_statement(rows)}",
            f"- keepalive：\n{keepalive_statement(raws)}",
            f"- 换模型：**{switch_statement(rows, target=target, policy=production)}**",
            "- 以上只覆盖本机这一次观测：不是容量结论，也不替代生产凭据下的复验。",
        ]
    )


def _detail_line(row: Measurement) -> str:
    head = f"- [{row.outcome}] {row.label} :: {row.note}"
    if row.first_text_seconds is None:
        return head
    return (
        f"{head}\n  首块 {row.first_byte_seconds}s / 正文 {row.first_text_seconds}s"
        f" / 思考 {row.thinking_seconds}s / 最大间隔 {row.max_gap_seconds}s"
    )


def _thinking_flags(raw: str | None) -> tuple[bool, ...]:
    """`--thinking both|on|off`。默认两档各跑：只跑一档就量不出「思考吃掉了多少秒」。"""
    match (raw or "both").strip().lower():
        case "on":
            return (True,)
        case "off":
            return (False,)
        case "both":
            return (False, True)
        case other:
            raise ValueError(f"--thinking 只接受 both/on/off，收到 {other!r}")


def _parse_models(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return DEFAULT_MODELS
    names = tuple(item.strip() for item in raw.split(",") if item.strip())
    if not names:
        raise ValueError("--models 解析后是空的")
    return names


def main(argv: Sequence[str] | None = None) -> int:
    """退出码：**0** 可用性与预算两问都有结论；**1** 至少一问未测出；**2** 没凭据或旗标敲错。"""
    parser = argparse.ArgumentParser(
        description="量 compatible-mode 生成通路的模型、思考期与块语义"
    )
    parser.add_argument(
        "--models", default=None, help="逗号分隔的模型名，首个为目标，默认再带两个对照"
    )
    parser.add_argument("--thinking", default=None, help="both / on / off，默认两档各跑")
    parser.add_argument(
        "--with-raw", action="store_true", help="补一发裸 HTTP 对照（看 reasoning_content）"
    )
    parser.add_argument(
        "--production-budget",
        action="store_true",
        help="用 Settings 的生产预算再跑一发目标模型（拿判死的直接读数）",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    # 顺序是旗标 → 配置 → 凭据：手打错一个字母就去查 key，是把人支到错的那一侧
    try:
        models = _parse_models(args.models)
        flags = _thinking_flags(args.thinking)
    except ValueError as exc:
        sys.stderr.write(f"旗标无效：{exc}\n")
        return 2

    settings = build_context()
    production = timeout_policy_from_settings(settings)
    try:
        sampler = make_sampler(settings)
    except RuntimeError as exc:
        sys.stderr.write(
            f"{exc}\n探针不读 .env，请显式导出后重跑：DASHSCOPE_API_KEY=... python -m {__name__}\n"
        )
        return 2

    rows = run_matrix(sampler, models, flags)
    if args.production_budget:
        tight = make_sampler(settings, policy=production)
        arrivals, failure = tight(models[0], False)
        rows.append(measure(f"{models[0]} 生产预算 thinking=off", arrivals, failure))

    raws: list[RawRun] = []
    if args.with_raw:
        raws = [raw_control(settings, models[0], thinking=flag) for flag in flags]

    sys.stdout.write(render_report(rows, raws, settings, production, models[0]) + "\n")
    return 0 if any(row.outcome is Outcome.OK for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
