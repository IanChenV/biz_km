"""生成探针的**读数层**：常量、数据类、判定与解析，全是纯函数。

为什么单独一个文件：`probe_chat_model.py` 在补完 review 那批修正后越过 800 行（读数层 + 网络层 +
报告层 + CLI 挤在一个文件里）。拆的方向是**依赖单向**——本文件不 import 通路层，`probe_chat_model`
import 本文件并把公开名再导出去，所以 `from kb.tools.probe_chat_model import measure` 仍然成立，
测试与文档里的模块名一个字都没变。

「纯」的边界划在这里有两个用处：这一半有离线覆盖且不需要凭据；那一半（`make_sampler` /
`raw_control`）才是真触网体，形状同 `probe_embeddings`。把判定挪进通路层的代价是**判定逻辑失去
离线覆盖**，而它恰恰是「报告看起来合理但是错的」那一族 bug 的藏身处。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from typing import Any

from ..core.config import Settings
from ..llm.classify import MAX_CAUSE_DEPTH, classify_exception
from ..llm.policy import (
    FailureKind,
    FirstTokenTimeoutError,
    StreamFailureError,
    StreamStalledError,
    TimeoutPolicy,
)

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

#: 只有这两类说明「上游对这个请求形状本身说不行」。其余一律让该点落进「没测出来」。
_REJECTING_KINDS: frozenset[FailureKind] = frozenset(
    {FailureKind.BAD_REQUEST, FailureKind.CONTEXT_TOO_LONG}
)

#: 两个真超时信号。`StreamEmptyError` 也是 `StreamFailureError`，但它是「上游一个字没发就关流」，
#: 说的是上游不是我们的钟——把它算进判死，排查的人会去抬预算，而预算对空流什么都改不了。
_DEADLINE_SIGNALS = (FirstTokenTimeoutError, StreamStalledError)

#: 上游错误码进报告时的长度上限（口径 5）。真实读数都在 30 字内，截断只为挡住反常的长回显。
ERROR_CODE_MAX_CHARS = 64


class Outcome(StrEnum):
    """一个探测点的结果。三态是必须的——**「没测出来」与「被拒」是两件事**（口径 3）。"""

    OK = "ok"
    REJECTED = "rejected"
    INCONCLUSIVE = "inconclusive"


class Budget(StrEnum):
    """这一点是在哪条预算下跑出来的。

    报告里「实测」与「推导」的分界就靠这个字段，**不靠 label 的措辞**：宽预算矩阵里的判死
    （块间隔 60s 到点）不是一次生产读数，把它写成「生产预算下被判死」等于凭空造一条结论，
    而那句话会被抄进 `rules/model-access.md`。
    """

    MEASURE = "measure"
    PRODUCTION = "production"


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
    """一次跑法失败时留下的账（口径 5：只有类型、kind、状态码、错误码，没有上游正文）。

    `type_name` 是**我们代码里抛出来的那一个**，`signal_name` 是它包着的流信号（`run_call`
    把 `open_stream` 的判死包成 `ModelCallError from exc`，`llm/call.py:257`）。两列都要：
    只留外壳，「首字超时」这一问就没有读数；只留信号，看不出失败是在重试保护区内还是外。
    """

    type_name: str
    kind: FailureKind | None = None
    status: int | None = None
    from_deadline: bool = False
    signal_name: str = ""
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
    """一次流式跑法的结论。派生列全在 `measure` 里算，构造期只挡互相矛盾的形状。

    失败那三列各说一件事，不许合并：`type_name` 是**我们代码里抛出的那一个**（生产链上是
    `ModelCallError`），`signal_name` 是它包着的流信号，`from_deadline` 才是「我们的钟到点没有」。
    只留最后一列，报告里就没有「炸在哪一层」；只留前两列，一次空流会被读成一次判死。
    """

    label: str
    outcome: Outcome
    note: str
    from_deadline: bool = False
    type_name: str = ""
    signal_name: str = ""
    budget: Budget = Budget.MEASURE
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
        failure: RunFailure | None = None,
        budget: Budget = Budget.MEASURE,
    ) -> Measurement:
        """从 `Stats` 拼一个点。走构造器而不是 `**` 解包：后者会让派生列与 `Measurement` 的字段
        表各存一份，加一列时只有一边会报错。失败那一列由 `failure` 带进来，省得调用点重抄一遍。"""
        return cls(
            label=label,
            outcome=outcome,
            note=note,
            from_deadline=bool(failure and failure.from_deadline),
            type_name=failure.type_name if failure else "",
            signal_name=failure.signal_name if failure else "",
            budget=budget,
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
    """裸 HTTP 对照的读数。只有 `model-access.md` 那条判别链用得上，不参与生产链判定。

    `status` 是**线上真回来的那个数**：重定向、204、非 2xx 都要留痕，硬写成 200 会让
    「base_url 少一段」被读成「模型不回话」。`failure` 非空即表示这一发没有完整读到帧。
    """

    label: str
    status: int | None
    error_code: str = ""
    data_frames: int = 0
    reasoning_frames: int = 0
    content_frames: int = 0
    comment_lines: int = 0
    max_gap_seconds: float | None = None
    failure: str = ""

    @property
    def frames_are_evidence(self) -> bool:
        """这一发的帧数能不能当证据用：必须 2xx 且没有中途断。

        「注释行 0」有两种来源——上游真没发 keepalive，与我们根本没读到（重定向、断流）。
        前者是读数，后者是缺数据；合成一句就把缺数据读成了读数。
        """
        return self.status is not None and 200 <= self.status < 300 and not self.failure


Sampler = Callable[[str, bool], tuple[tuple[Arrival, ...], RunFailure | None]]
"""`(model, enable_thinking) -> (块序列, 失败)`。网络只发生在实现这一侧，判定逻辑因此能离线测。"""


def build_context(**overrides: object) -> Settings:
    """探针的配置口径：进程环境变量优先，且**不读 `.env`**（第 1 条）。"""
    values: dict[str, Any] = {"_env_file": None, **overrides}
    return Settings(**values)


def measure(
    label: str,
    arrivals: Sequence[Arrival],
    failure: RunFailure | None,
    *,
    budget: Budget = Budget.MEASURE,
) -> Measurement:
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
            failure=failure,
            budget=budget,
        )
    if not arrivals:
        return Measurement(label, Outcome.INCONCLUSIVE, "上游一个字都没回（流为空）", budget=budget)
    stats = derive_stats(arrivals)
    if stats.first_text_seconds is None:
        note = f"回了 {stats.frames} 块但**没有一个带正文**（`chunk_text` 全判空）"
        return Measurement.of(label, Outcome.INCONCLUSIVE, note, stats, budget=budget)
    return Measurement.of(label, Outcome.OK, _ok_note(stats), stats, budget=budget)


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
    parts = [failure.type_name]
    if failure.signal_name:
        parts.append(f"signal={failure.signal_name}")
    parts.append(f"kind={failure.kind}")
    if failure.status is not None:
        parts.append(f"status={failure.status}")
    if failure.error_code:
        parts.append(f"code={failure.error_code}")
    if failure.from_deadline:
        parts.append("（我方预算超时，不是上游拒绝）")
    return " ".join(parts)


def run_matrix(sampler: Sampler, models: Sequence[str], flags: Sequence[bool]) -> list[Measurement]:
    """模型 x `enable_thinking` 两档。逐点独立，一个点炸了不影响其余点落账。

    矩阵恒按**宽预算**跑（口径 2），所以 `budget` 就是默认值——生产预算那一发由 `main` 单独记。
    """
    rows: list[Measurement] = []
    for model in models:
        for thinking in flags:
            label = f"{model} thinking={'on' if thinking else 'off'}"
            arrivals, failure = sampler(model, thinking)
            rows.append(measure(label, arrivals, failure))
    return rows


def classify_failure(exc: Exception) -> RunFailure:
    """分类只走 `classify_exception` 那一张表，探针不另起判据（跨模块硬规矩 6）。

    **三列都沿 `__cause__` 找**（`_cause_chain`）：生产链上 `run_call` 把 pre-handoff 的流信号
    包成 `ModelCallError from exc`（`llm/call.py:257`），只看最外层的话，`status` /
    `error_code` 读不到，而「首字超时」这一问的旗标干脆丢掉——报告于是会把一次真实判死
    说成「所有点都在预算内」。
    """
    raw = getattr(exc, "kind", None)
    kind = raw if isinstance(raw, FailureKind) else classify_exception(exc)
    signal = _first_stream_signal(exc)
    return RunFailure(
        type_name=type(exc).__name__,
        kind=kind,
        status=_status_of(exc),
        from_deadline=isinstance(signal, _DEADLINE_SIGNALS),
        signal_name=type(signal).__name__ if signal is not None else "",
        error_code=_error_code_of(exc),
    )


def _cause_chain(exc: BaseException) -> Iterator[BaseException]:
    """沿 `__cause__` 最多走 `MAX_CAUSE_DEPTH` 层（与 `classify_exception` 同一把上限）。"""
    current: BaseException | None = exc
    for _ in range(MAX_CAUSE_DEPTH):
        if current is None:
            return
        yield current
        current = current.__cause__


def _first_stream_signal(exc: BaseException) -> StreamFailureError | None:
    """链上第一个流信号。**信号名与判死旗标是两列**：前者说「炸在哪一层」，后者说「是不是
    我们的钟」。合成一列的后果在 `_DEADLINE_SIGNALS` 那条注释里——`StreamEmptyError` 也是
    流信号，把它算成判死，人就会去抬预算，而预算对一个空流什么都改不了。"""
    for item in _cause_chain(exc):
        if isinstance(item, StreamFailureError):
            return item
    return None


def _status_of(exc: BaseException) -> int | None:
    """沿 `__cause__` 找状态码。上游那个数挂在最里层，外层只有我们自己那句中文消息。"""
    for item in _cause_chain(exc):
        status = getattr(item, "status_code", None)
        if isinstance(status, int):
            return status
        code = getattr(getattr(item, "response", None), "status_code", None)
        if isinstance(code, int):
            return code
    return None


def _error_code_of(exc: BaseException) -> str:
    """沿 `__cause__` 找 `body["error"]["code"]` 这类机器词并截断（口径 5）。

    取不到给空串，不回显 message。

    与 `_status_of` 必须对称：判别链里最依赖这一列的是 pre-handoff 的拒答（404 `Model not exist` /
    403 `AllocationQuota` / 400 `url error`），而它们全在包装那一层之下。
    """
    for item in _cause_chain(exc):
        body = getattr(item, "body", None)
        if not isinstance(body, dict):
            continue
        error = body.get("error")
        raw = error.get("code") if isinstance(error, dict) else None
        if raw:
            return str(raw)[:ERROR_CODE_MAX_CHARS]
    return ""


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


__all__ = [
    "DEFAULT_MODELS",
    "ERROR_CODE_MAX_CHARS",
    "MEASURE_POLICY",
    "PROBE_QUESTION",
    "Arrival",
    "Budget",
    "Measurement",
    "Outcome",
    "RawRun",
    "RunFailure",
    "Sampler",
    "Stats",
    "build_context",
    "classify_failure",
    "derive_stats",
    "measure",
    "parse_sse_frames",
    "run_matrix",
    "sse_payload",
]
