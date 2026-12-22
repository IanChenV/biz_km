"""首字量具的**读数层**：常量、帧解析、判定、报告与 curl 参数构造，全是纯函数。

为什么单独一个文件：`probe_first_token.py` 把「真起子进程」与「怎么判」写在同一处时会越过 800 行
（读数层 + 触网层 + CLI 挤在一起），拆的方向与 `probe_chat_model.py` / `probe_chat_read.py` 完全一致
——**依赖单向**：本文件不 import 通路层，`probe_first_token` import 本文件并把公开名再导出去，
所以 `from kb.tools.probe_first_token import parse_frames` 与直接引本文件都成立。

「纯」的边界划在这里的用处与那一对同一：判定逻辑（`parse_frames` / `classify` / `aggregate_of` /
`exit_code_for` / `wait_until_ready`）有离线用例且不需要凭据；真触网那四段（`spawn_server` /
`run_streamed` / `upload_seed` / `run_worker_drain`）没有离线覆盖。把判定挪进通路层的代价是
**报告看起来合理但数字是错的**——那族 bug 只能靠离线用例挡，而离线用例只能打在纯函数上。

帧名（`meta` / `delta` / `done` / `error`）从这里 import `api.stream` 的常量而不是重抄字面量：
量具与端点必须共用同一份契约名，抄一份就会在端点改名那天静默失效（所有帧都读成「无 delta」，
于是每一发都判成拒答）。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from ..api.stream import DELTA_DELTA, DELTA_DONE, DELTA_ERROR, DELTA_META

# ------------------------------------------------------------------- 常量与路径旋钮

#: 只绑回环。这一发不进任何对外网卡，`0.0.0.0` 会把一个 lab 端点变成同网段可达的端点。
HOST: Final = "127.0.0.1"

#: 端口 0 表示「自己挑一个空闲端口并自起服务」；给定端口则**不 spawn**，打现成的服务。
DEFAULT_PORT: Final = 0

READY_PATH: Final = "/readyz"
CHAT_PATH: Final = "/v1/chat/stream"
DOCUMENTS_PATH: Final = "/v1/documents"

#: 服务启动到 `/readyz` 转绿的上界。真 Milvus 的建连在 lifespan 里，比裸 FastAPI 慢得多。
SERVER_READY_TIMEOUT_SECONDS: Final = 90.0
READY_POLL_SECONDS: Final = 0.5
#: 单发问答的上界（curl `--max-time` 与我们自己的看门狗共用）。生产侧整段预算是 45s 一档，
#: 这里是**测量**用途，比生产宽——拿生产预算去量，慢的那一发直接死掉，两个时刻都拿不到。
REQUEST_TIMEOUT_SECONDS: Final = 180.0
#: worker 排空队列的上界（`--seed` 用）。四跳各是一次真上游调用，宽一点是有意的。
DRAIN_TIMEOUT_SECONDS: Final = 600.0
DRAIN_MAX_ROUNDS: Final = 60

#: curl 每次读的最大字节。它不改变到达时刻（内核给多少读多少），只避免一次读满整个响应。
READ_CHUNK_BYTES: Final = 65536
#: 失败时回显的 curl / 服务日志尾巴长度。够看清「连接被拒」与「协议不对」这两类，
#: 又不至于把整份访问日志打进终端。
TAIL_CHARS: Final = 400
#: 子进程退出后收管道与退码的上界。
JOIN_TIMEOUT_SECONDS: Final = 10.0

#: 默认问句刻意与知识库内容无强关联——量的是**时延形状**，不是它答得好不好。
PROBE_QUESTION: Final = "这份材料里最主要的一条规则是什么？请用三句话回答。"

#: `worker_stopped` 日志行里要往外报的计数字段。**刻意不含 `last_failure`**（口径 5）。
DRAIN_COUNTERS: Final = ("rounds", "claimed", "succeeded", "failed", "reclaimed", "aborted")


# ------------------------------------------------------------------------- 判定层


class Outcome(StrEnum):
    """一发的结论。**「没量到」与「量到了别的形状」是两件事**（口径 4）。"""

    OK = "ok"
    REFUSED = "refused"
    STREAM_ERROR = "stream_error"
    ABORTED = "aborted"
    NOT_SSE = "not_sse"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class Frame:
    """一帧 SSE 及其**到达时刻**（相对 curl 启动）。"""

    event: str
    at_seconds: float
    payload: Mapping[str, Any]
    #: `data:` 那一段能不能解成 JSON 对象。解不成一律 False，**不猜**——把半截字节当成空 dict
    #: 会让「正文为空」与「帧没收全」长得一模一样。
    parses: bool

    @property
    def delta_text(self) -> str:
        """这一帧的正文增量；非 delta 帧与解不开的帧都是空串。"""
        if self.event != DELTA_DELTA or not self.parses:
            return ""
        text = self.payload.get("text")
        return text if isinstance(text, str) else ""


@dataclass(frozen=True, slots=True)
class Surface:
    """一次问答的线上形状。"""

    status: int | None
    content_type: str
    frames: tuple[Frame, ...]
    first_byte_at: float | None
    bytes_total: int
    #: 最后一段字节没有以空行收尾 ⇒ 流在帧中间断掉（连接被掐，不是端点发了终帧）。
    tail_unterminated: bool
    #: curl 自己超时或被杀。为真时 frames 是**截断到那一刻**的读数。
    timed_out: bool
    curl_exit: int
    #: 响应头里的 `x-request-id`：那一发工具账（`audit_log`）的归属键。空串 = 没读到，
    #: 与「读到了但那一发确实一跳没发」是两件事（跳数会跟着报「未读到」而不是 0）。
    #: **只能挂在末尾**：dataclass 不许「有缺省的字段后面还跟着没缺省的」。
    request_id: str = ""


@dataclass(frozen=True, slots=True)
class Sample:
    """一发的判定结果。报告层只读这些数，不再回头看帧。"""

    outcome: Outcome
    first_byte_at: float | None
    head_at: float | None
    first_delta_at: float | None
    last_frame_at: float | None
    delta_frames: int
    content_chars: int
    bytes_total: int
    #: 请求里点名的档位。**必填无缺省**：给了缺省值，漏递的调用点就会静默把 agent 的读数
    #: 记到固定管线账上（同 `api/stream.py:meta_frame` 的 `chain` 一条判例）。
    mode_requested: str
    #: `meta.chain` 交回的实测链。空串 = 服务端没说，**绝不用 `mode_requested` 顶替**。
    chain_observed: str
    #: 第几轮（1 起）。两轮用例是 §9 的硬要求，而分组与会话续用都按它排。
    turn: int
    #: 那一发在 `audit_log` 里的工具跳数。`None` = 没读到（缺归属键或没连上库），
    #: 与 `0` = 读到且确实一跳没发——两者不许互顶（规矩 10）。
    hops: int | None = None
    #: 归属键本身，报告里点名用；空串同上。
    request_id: str = ""


def parse_frames(
    chunks: Sequence[tuple[float, bytes]],
    *,
    status: int | None,
    content_type: str,
    timed_out: bool = False,
    curl_exit: int = 0,
) -> Surface:
    """把「(到达时刻, 字节)」切成帧。纯函数，不碰网络也不碰时钟。

    两个不显然的取舍：

    - **帧边界按空行找，不按 `event:` 行找**：`api/stream.py:encode_sse` 是全仓唯一构造点，
      它发的是 `event: <名>\ndata: <json>\n\n`，而 `json.dumps` 已把正文里的换行转义掉，
      所以一个空行确实是一帧的结束。若端点哪天改成多行 `data:`，这里会把一帧拆成两帧——
      那属于契约变更，`docs/api.md` 的帧形状那一节会先红。
    - **CRLF 归一化**：SSE 允许 `\r\n`，量具不该要求端点只用 `\n`。归一化在切分之前做。
    - **到达时刻挂在帧的末字节上**：一帧要收全才算「客户端看得见」，记首字节时刻会低估。
    """
    buffer = bytearray()
    frames: list[Frame] = []
    first_byte_at: float | None = None
    total = 0
    for at, data in chunks:
        if not data:
            continue
        if first_byte_at is None:
            first_byte_at = at
        total += len(data)
        buffer.extend(data.replace(b"\r\n", b"\n"))
        while True:
            index = buffer.find(b"\n\n")
            if index < 0:
                break
            raw = bytes(buffer[:index])
            del buffer[: index + 2]
            frames.append(_one_frame(raw, at))
    return Surface(
        status=status,
        content_type=content_type,
        frames=tuple(frames),
        first_byte_at=first_byte_at,
        bytes_total=total,
        tail_unterminated=bool(buffer.strip()),
        timed_out=timed_out,
        curl_exit=curl_exit,
    )


def _one_frame(raw: bytes, at: float) -> Frame:
    event = ""
    data_lines: list[str] = []
    for line in raw.decode("utf-8", errors="replace").split("\n"):
        if line.startswith("event:"):
            event = line[len("event:") :].strip()
        elif line.startswith("data:"):
            data_lines.append(line[len("data:") :].strip())
    payload: Mapping[str, Any] = {}
    parses = False
    if data_lines:
        try:
            decoded = json.loads("\n".join(data_lines))
        except ValueError:
            decoded = None
        if isinstance(decoded, dict):
            payload = decoded
            parses = True
    return Frame(event=event, at_seconds=at, payload=payload, parses=parses)


def head_frame_of(surface: Surface) -> Frame | None:
    """第一枚 `meta` 帧。没有就回 None——**不拿 delta 顶替**（顶了就看不出 peek 没成）。"""
    return next((frame for frame in surface.frames if frame.event == DELTA_META), None)


def first_delta_frame_of(surface: Surface) -> Frame | None:
    """第一枚**带正文**的 delta 帧。空串 delta 不算（`delta_frame` 允许空块落地，发射点才判空）。"""
    return next(
        (frame for frame in surface.frames if frame.event == DELTA_DELTA and frame.delta_text),
        None,
    )


def classify(surface: Surface) -> Outcome:
    """一发的三态判定。次序是「越靠近连接层越先判」，别让信封与拒答互相顶替。"""
    if surface.status is None or surface.curl_exit != 0:
        return Outcome.UNAVAILABLE
    if surface.status != 200 or not surface.content_type.startswith("text/event-stream"):
        # 首字之前的失败走信封（`api/chat.py` 的 peek 那一支），所以非 SSE 是**预期形状**之一，
        # 只是它不回答本探针的三问。
        return Outcome.NOT_SSE
    if any(frame.event == DELTA_ERROR for frame in surface.frames):
        return Outcome.STREAM_ERROR
    if surface.timed_out or surface.tail_unterminated:
        return Outcome.ABORTED
    if first_delta_frame_of(surface) is not None:
        return Outcome.OK if _has_terminal(surface) else Outcome.ABORTED
    return Outcome.REFUSED if _has_terminal(surface) else Outcome.ABORTED


def _has_terminal(surface: Surface) -> bool:
    return any(frame.event == DELTA_DONE for frame in surface.frames)


def to_sample(surface: Surface, *, mode: str, turn: int, hops: int | None = None) -> Sample:
    """从帧表算出报告要的那几个时刻。

    `mode`（请求的档位）与 `turn`（第几轮）**必填**：这道签名就是「漏递就当没这一格」的防线。
    实测链另算——它从帧里读，读不到就是空串，绝不拿 `mode` 顶。

    `hops` 反过来：**缺省就是「没读到」**（`None`），因为跳数不在帧表里、只有通路层回数库才有。
    这一格的缺省值是安全的——它渲染成 `跳数 ——`，不是 `跳数 0`（规矩 10）。"""
    head = head_frame_of(surface)
    first_delta = first_delta_frame_of(surface)
    deltas = tuple(frame for frame in surface.frames if frame.delta_text)
    return Sample(
        outcome=classify(surface),
        first_byte_at=surface.first_byte_at,
        head_at=head.at_seconds if head is not None else None,
        first_delta_at=first_delta.at_seconds if first_delta is not None else None,
        last_frame_at=surface.frames[-1].at_seconds if surface.frames else None,
        delta_frames=len(deltas),
        content_chars=sum(len(frame.delta_text) for frame in deltas),
        bytes_total=surface.bytes_total,
        mode_requested=mode,
        chain_observed=chain_of(surface),
        turn=turn,
        hops=hops,
        request_id=surface.request_id,
    )


def aggregate_of(samples: Sequence[Sample]) -> dict[str, tuple[float, float, float]]:
    """把多发的同一列聚成 (min, median, max)。没有读数的列**整列消失**，不填 0——
    填 0 会把「没量到」说成「0 秒到」，那正是口径 4 要挡的那件事。"""
    columns: dict[str, tuple[float | None, ...]] = {
        "首字节": tuple(sample.first_byte_at for sample in samples),
        "meta 帧": tuple(sample.head_at for sample in samples),
        "首个带正文 delta": tuple(sample.first_delta_at for sample in samples),
        "末帧": tuple(sample.last_frame_at for sample in samples),
        # 生成段与那三个「绝对时刻」不同，是**差值**；它进聚合是因为 §9 要的就是这一列的分布，
        # 而对照行必须复用同一个中位数（别处再算一次就是第二口径）。
        "生成段": tuple(answer_seconds_of(sample) for sample in samples),
    }
    out: dict[str, tuple[float, float, float]] = {}
    for label, values in columns.items():
        picked = sorted(value for value in values if value is not None)
        if picked:
            out[label] = (picked[0], _median(picked), picked[-1])
    return out


def _median(ordered: Sequence[float]) -> float:
    """偶数取中间两数的平均。空序列不许走到这里（调用侧已挡）。"""
    count = len(ordered)
    middle = count // 2
    if count % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def exit_code_for(outcomes: Sequence[Outcome]) -> int:
    """退码三态。`NOT_SSE` 算 1 不算 2：信封是端点的**正确**行为，只是它没回答这三问。"""
    if any(outcome is Outcome.UNAVAILABLE for outcome in outcomes):
        return 2
    return 0 if Outcome.OK in outcomes else 1


#: 每种非 OK 结论后面要跟的那句话。分开的理由同规矩 10：合并成「没量到」就看不出该查什么。
OUTCOME_NOTE: Final[Mapping[Outcome, str]] = {
    Outcome.OK: "两个时刻都量到",
    Outcome.REFUSED: "只有终帧没有正文 delta ⇒ 这一发是拒答，第二问未量到"
    "（该查索引里有没有可召回的内容，不该查帧装配）",
    Outcome.STREAM_ERROR: "出现流内 `error` 帧 ⇒ 首字之后的失败，落帧不落信封",
    Outcome.ABORTED: "既无终帧也无 error 帧，或读超时 ⇒ 断流",
    Outcome.NOT_SSE: "响应不是 SSE（信封）⇒ 首字之前就失败了",
    Outcome.UNAVAILABLE: "curl 没跑成或拿不到状态行",
}


def comparison_lines(groups: Sequence[tuple[str, Sequence[Sample]]]) -> tuple[str, ...]:
    """§9 要的三分量对照：工具跳数 / 首字 TTFB / 生成段，每行带各档中位数与差值。

    **对照行不起第二套口径**：`首字 TTFB` 就是 `aggregate_of` 里「首个带正文 delta」那列的中位数，
    `生成段` 就是「生成段」那列的中位数。两半各算一次就是第二真值源——漂移时报告内部自相矛盾，
    而没人会去比它。差值只在**恰好两档**时印：一档印「无差值」，三档以上不猜哪两档相减。"""
    labels = tuple(label for label, _ in groups)
    rows: list[str] = []
    ttfb = _medians(groups, lambda sample: sample.first_delta_at)
    answer = _medians(groups, answer_seconds_of)
    hop_values = {label: _hops_of(group) for label, group in groups}
    hops = {label: _mid_of(values) for label, values in hop_values.items()}
    # 空表回 None 而**不是** 0：`sum(())` 是 0.0，于是「整档都没读到跳数」会被印成「合计 0 跳」——
    # 那正是本量具要答的那一格，把没测到说成测到是 0（规矩 10）。变异复验量到的，见用例注释。
    hops_total = {
        label: float(sum(values)) if values else None for label, values in hop_values.items()
    }
    rows.append(f"对照 首字 TTFB：{_tier_seconds(ttfb, labels)}{_seconds_diff(ttfb, labels)}")
    rows.append(f"对照 生成段：{_tier_seconds(answer, labels)}{_seconds_diff(answer, labels)}")
    rows.append(
        f"对照 工具跳数：{_tier_hops(hops, labels)}"
        f" · {_tier_hops(hops_total, labels, prefix='合计 ')}{_hops_diff(hops, labels)}"
    )
    return tuple(rows)


def _medians(
    groups: Sequence[tuple[str, Sequence[Sample]]],
    column: Callable[[Sample], float | None],
) -> dict[str, float | None]:
    """逐档取同一列的中位数。两个时间对照列**都走这里**：同一列在对照行与聚合行各算一次
    就是第二真值源，而报告里那两处印的是同一个数——它们必须本来就是同一个调用。"""
    return {label: _mid_of(column(sample) for sample in group) for label, group in groups}


def _hops_of(group: Sequence[Sample]) -> tuple[float, ...]:
    """只取**读到**的跳数。整组都没读到时会回空表，由 `_tier_hops` 报「未读到」而不是 0。"""
    return tuple(float(hop) for hop in (sample.hops for sample in group) if hop is not None)


def _mid_of(values: Iterable[float | None]) -> float | None:
    picked = sorted(value for value in values if value is not None)
    return _median(picked) if picked else None


def _tier_seconds(by_label: Mapping[str, float | None], labels: Sequence[str]) -> str:
    parts = [f"{label} {by_label[label]:.3f}s" for label in labels if by_label[label] is not None]
    return "中位 " + " / ".join(parts) if parts else "无读数"


def _tier_hops(
    by_label: Mapping[str, float | None],
    labels: Sequence[str],
    *,
    prefix: str = "中位 ",
) -> str:
    parts = [f"{label} {by_label[label]:g} 跳" for label in labels if by_label[label] is not None]
    return prefix + " / ".join(parts) if parts else "未读到"


def _seconds_diff(by_label: Mapping[str, float | None], labels: Sequence[str]) -> str:
    if len(labels) != 2:
        return f" · {'单档，无差值' if len(labels) == 1 else f'{len(labels)} 档，未定义差值'}"
    first, second = by_label.get(labels[0]), by_label.get(labels[1])
    if first is None or second is None:
        return " · 一档无读数，差值未定义"
    return f" · 差 {second - first:+.3f}s"


def _hops_diff(by_label: Mapping[str, float | None], labels: Sequence[str]) -> str:
    if len(labels) != 2:
        return ""
    first, second = by_label.get(labels[0]), by_label.get(labels[1])
    if first is None or second is None:
        return ""
    return f" · 差 {second - first:+g} 跳"


def report_lines(
    samples: Sequence[Sample],
    *,
    base_url: str,
    spawned: bool,
    boot_seconds: float | None,
    drain_notes: Sequence[str],
) -> tuple[str, ...]:
    """人抄回 rules 的那几行。**每行都自带它的边界**，不留「显然」给下一个读者。

    分组只动**聚合与对照**那几段；`run N:` 仍按跑的次序排——跨档时重排会让「run 2 比 run 1 慢」
    失去所指。"""
    lines = [
        f"目标：{base_url}（{'本探针自起的服务' if spawned else '外部现成服务'}）",
        "身份来源：IDENTITY_SOURCE=trusted_headers（注入头，非 P7 登录态）",
    ]
    if boot_seconds is not None:
        lines.append(f"服务启动到 readyz：{boot_seconds:.2f}s（**不计入下面任何时刻**）")
    lines.extend(drain_notes)
    for index, sample in enumerate(samples, start=1):
        gap = _gap(sample.head_at, sample.first_delta_at)
        hops = "——" if sample.hops is None else f"{sample.hops}"
        parts = [
            f"run {index}: {sample.outcome.value}",
            f"档 {sample.mode_requested}→{sample.chain_observed or '未报'}·第{sample.turn}轮",
            _fmt("首字节", sample.first_byte_at),
            _fmt("meta", sample.head_at),
            _fmt("首个正文 delta", sample.first_delta_at),
            _fmt("末帧", sample.last_frame_at),
            f"meta→正文 {gap or '——'}",
            _fmt("正文→末帧", answer_seconds_of(sample)),
            f"跳数 {hops}",
            f"delta 帧 {sample.delta_frames}",
            f"正文字符 {sample.content_chars}",
            f"字节 {sample.bytes_total}",
        ]
        lines.append(" | ".join(parts))
        if sample.outcome is not Outcome.OK:
            lines.append(f"  注：{OUTCOME_NOTE[sample.outcome]}")
    groups = groups_of(samples)
    for label, group in groups:
        for column, (low, mid, high) in aggregate_of(group).items():
            spread = f"min {low:.3f}s / median {mid:.3f}s / max {high:.3f}s"
            lines.append(f"聚合 [{label}] {column}：{spread}")
        lines.append(_hop_summary(label, group))
    lines.extend(comparison_lines(groups))
    for note in _tier_mismatch_notes(samples):
        lines.append(f"注：{note}")
    lines.append(f"VERDICT: {_verdict(samples).value}")
    lines.append("边界：本机回环 + 真上游的一次观测，不是容量结论；正文未回显（口径 5）")
    return tuple(lines)


def _hop_summary(label: str, group: Sequence[Sample]) -> str:
    """跳数行**恒在场**，没读到要说出来。

    这与「无读数的时间列整列消失」是**相反**的规则，理由是两档对照里丢掉跳数那一行会被读成
    「0 跳」——而「agent 档到底发没发工具」正是本量具要答的那一格，静默它等于把结论造出来。"""
    known = tuple(hop for hop in (sample.hops for sample in group) if hop is not None)
    if not known:
        return f"跳数 [{label}]：未读到（{len(tuple(group))} 发，缺 x-request-id 或没连上库）"
    return f"跳数 [{label}]：逐发 {'/'.join(str(hop) for hop in known)} · 合计 {sum(known)} 跳"


def _tier_mismatch_notes(samples: Sequence[Sample]) -> tuple[str, ...]:
    """请求的档位与实测链不符 ⇒ 逐对点名。

    今天这一格**结构上不可达**（`api/chat.py` 的分派与签发读同一个值，且没有回落），
    正因为不可达，量具一旦看见它就必须说：那意味着有人改了分派而报告还在按「两档各测各的」读。"""
    counts: dict[tuple[str, str], int] = {}
    for sample in samples:
        if sample.chain_observed and sample.chain_observed != sample.mode_requested:
            key = (sample.mode_requested, sample.chain_observed)
            counts[key] = counts.get(key, 0) + 1
    return tuple(
        f"档位不符 {count} 发 —— 请求 {asked} 而 meta 报 {ran}（查 `api/chat.py` 的分派与装配）"
        for (asked, ran), count in counts.items()
    )


def _fmt(label: str, value: float | None) -> str:
    return f"{label} {value:.3f}s" if value is not None else f"{label} ——"


def _gap(low: float | None, high: float | None) -> str:
    if low is None or high is None:
        return ""
    return f"{high - low:.3f}s"


def _verdict(samples: Sequence[Sample]) -> Outcome:
    """整体结论取「最有信息量的那一发」：有 OK 就 OK，否则照第一发的形状报。"""
    outcomes = tuple(sample.outcome for sample in samples)
    if Outcome.OK in outcomes:
        return Outcome.OK
    return outcomes[0] if outcomes else Outcome.UNAVAILABLE


def tail_text(value: str) -> str:
    """失败话的尾巴：去空白后取最后 `TAIL_CHARS` 字符。

    取**尾巴**而不是头部：curl 与 uvicorn 的坏消息都是「前面是噪音、最后一行才是原因」的形状
    （`Connection refused` 与 traceback 的末行都在尾部）。
    """
    stripped = value.strip()
    return stripped[-TAIL_CHARS:] if stripped else ""


# ------------------------------------------------------------------ argv 构造（可离线断言）


def build_stream_argv(
    url: str,
    *,
    headers: Mapping[str, str],
    body: str,
    header_dump: str,
    timeout: float,
) -> tuple[str, ...]:
    """问答那一发的 curl 参数。`--no-buffer` 关 curl 自己的输出缓冲

    不加它量到的就不是服务端的首字时刻，而是 curl 攒满 stdio 缓冲那一刻——这是本探针唯一一处
    「工具本身会造出所量之物」的地方，所以它进参数构造而不是进注释。"""
    return (
        "curl",
        "--silent",
        "--show-error",
        "--no-buffer",
        "--max-time",
        f"{timeout:g}",
        *_header_args(headers),
        "--dump-header",
        header_dump,
        "-X",
        "POST",
        "--data-binary",
        body,
        url,
    )


def build_request_argv(
    url: str,
    *,
    headers: Mapping[str, str] = {},
    body: str | None = None,
    form: Sequence[str] = (),
    header_dump: str | None = None,
    output: str | None = None,
    timeout: float = 30.0,
) -> tuple[str, ...]:
    """非计时的哪一发都行（readyz、上传、终态回读）。`body` 与 `form` 至多有一格在场。"""
    argv = ["curl", "--silent", "--show-error", "--max-time", f"{timeout:g}"]
    argv += _header_args(headers)
    if header_dump is not None:
        argv += ["--dump-header", header_dump]
    if output is not None:
        argv += ["-o", output]
    if body is not None:
        argv += ["-X", "POST", "--data-binary", body]
    elif form:
        argv += ["-X", "POST"]
        for field_name in form:
            argv += ["-F", field_name]
    argv.append(url)
    return tuple(argv)


def _header_args(headers: Mapping[str, str]) -> list[str]:
    return [item for name, value in headers.items() for item in ("-H", f"{name}: {value}")]


def status_code_of_headers(raw: bytes) -> int | None:
    """从 curl 的 header dump 里取**最后一个**状态行（重定向链以最终那次为准）。"""
    code: int | None = None
    for line in _header_text(raw).splitlines():
        if line.upper().startswith("HTTP/"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                code = int(parts[1])
    return code


def content_type_of_headers(raw: bytes) -> str:
    for line in _header_text(raw).splitlines():
        if line.lower().startswith("content-type:"):
            return line.split(":", 1)[1].strip().lower()
    return ""


def _header_text(raw: bytes) -> str:
    # 头名与值是 ASCII，用 iso-8859-1 只是为了不让一个非法字节把整份头读没了。
    return raw.decode("iso-8859-1", errors="replace")


def wait_until_ready(
    probe: Callable[[], int | None],
    *,
    deadline: float,
    now: Callable[[], float] = time.perf_counter,
    sleep: Callable[[float], None] = time.sleep,
    poll_seconds: float = READY_POLL_SECONDS,
) -> bool:
    """反复问 `probe()` 直到它回 200，或 `deadline`（绝对 perf_counter 值）到点。

    注入 `now` / `sleep` 是为了这一格有离线用例——「readyz 不绿就退 2」这条判据若错了，
    症状是所有读数全空而退码是 1，读的人会去查上游而不是查服务没起。
    """
    while True:
        if probe() == 200:
            return True
        if now() >= deadline:
            return False
        sleep(poll_seconds)


def chat_body(*, question: str, kb_id: int, session_id: int | None, mode: str) -> str:
    """请求体。`session_id` 为 None 时**整键不出现**，而不是出现一个 null——那是对外契约的形状。

    `mode` 必填而**本层不给缺省值**：不点名档位就等于把「我要量哪条链」交给了服务端的缺省，
    而那格缺省值今天叫 `fixed`、明天可以改，量具不该跟着它漂。取值由入口层从
    `api.chat` 的常量带来，本层只见 `str`（判定层不 import 那个模块，别在两端各抄一份名单）。"""
    payload: dict[str, Any] = {"question": question, "kb_ids": [kb_id], "mode": mode}
    if session_id is not None:
        payload["session_id"] = session_id
    return json.dumps(payload, ensure_ascii=False)


# ------------------------------------------------------------- 档位：实测、分组、对照


def chain_of(surface: Surface) -> str:
    """`meta` 帧里服务端自报的链名；没 meta、解不开、缺键一律空串。

    **空串不等于请求那一档**：拿 `mode_requested` 顶替就把「服务端没说」读成「服务端说了」，
    而这句报告唯一要防的就是「两档读数其实来自同一条链」。同 `tests/test_agent_flow_server.py`
    那族 `Run.chain` 的取法——用空串而不是 KeyError。"""
    head = head_frame_of(surface)
    if head is None or not head.parses:
        return ""
    chain = head.payload.get("chain")
    return chain if isinstance(chain, str) else ""


def request_id_of_headers(raw: bytes) -> str:
    """响应头里的 `x-request-id`：那一发工具账的归属键。取**最后一个**（重定向链以最终那次为准，
    与 `status_code_of_headers` 同一条理由），头名大小写不敏感。缺席回空串。

    它来自 `main.py` 的中间件而不是探针自造：两档共用同一签发点，所以工具账分得开。"""
    found = ""
    for line in _header_text(raw).splitlines():
        name, _, value = line.partition(":")
        if name.strip().lower() == "x-request-id":
            found = value.strip()
    return found


def answer_seconds_of(sample: Sample) -> float | None:
    """生成段 = 末帧 - 首个带正文 delta。§9 要的是把墙钟差拆开看，只报总秒数不接受。

    缺任一格回 None（拒答那一发压根没有正文）：**不许退化成整段耗时**，那会把「等」算进「生成」。"""
    if sample.first_delta_at is None or sample.last_frame_at is None:
        return None
    return sample.last_frame_at - sample.first_delta_at


def group_label_of(sample: Sample) -> str:
    """聚合分组的键 = **实测链**，不是请求的那一档。请求而服务端没说时另立一档，
    让「服务端没报链」在报告里显形，而不是被并入它以为走了的那档。"""
    if sample.chain_observed:
        return sample.chain_observed
    return f"未报链（请求 {sample.mode_requested}）"


def groups_of(samples: Sequence[Sample]) -> tuple[tuple[str, tuple[Sample, ...]], ...]:
    """按实测链分组，组间次序 = 该档首次出现的次序（稳定，不按字符串排，免得两档并排时读反）。

    两档进**同一行**聚合是这格唯一真正要挡的坏法：混算出来的中位数两边都不是，
    而报告看起来完全正常。"""
    order: list[str] = []
    buckets: dict[str, list[Sample]] = {}
    for sample in samples:
        label = group_label_of(sample)
        if label not in buckets:
            buckets[label] = []
            order.append(label)
        buckets[label].append(sample)
    return tuple((label, tuple(buckets[label])) for label in order)


def tiers_of(modes: Sequence[str] | None, *, fallback: str) -> tuple[str, ...]:
    """把「没传 `--mode`」折成档位列表的**唯一**一处，并按出现次序去重。

    两件事决定了它的形状：**(a)** 入口层把 `--mode` 的 `default` 写成 `None` 而不是 `[]`——实测
    （Python 3.13.3）`default=[]` 时 argparse 把 default 那个列表**对象本身**交回，
    就地 append 会漏进同一个 parser 的下一次 parse（同文件的 `--seed` 仍是 `default=[]`，
    它只被读、没人往它身上 append，所以那格成立的是「不触发」而不是「已挡住」）；
    **(b)** 兜底值由调用方递进来
    （入口层给 `api.chat` 的常量），本层**不写档位字面值**，
    否则端点改档名时就多一处会跟着漂移的副本。重复档折成一档：同一 repeat 里两枚同名档位
    会各拿一个会话分组却共用聚合标签，那正是分组要挡的混算。"""
    picked: list[str] = []
    for mode in modes or ():
        if mode not in picked:
            picked.append(mode)
    return tuple(picked) if picked else (fallback,)


@dataclass(frozen=True, slots=True)
class PlannedTurn:
    """计划里的一发。`group` 是**会话分组键**：同组内续用 session，跨组一律新开。"""

    mode: str
    turn: int
    question: str
    group: int


def plan_turns(
    *,
    modes: Sequence[str],
    question: str,
    followup: str | None,
    repeat: int,
) -> tuple[PlannedTurn, ...]:
    """跑次序是 repeat → mode → turn（**同一 repeat 内两档相邻**）。

    按档分块会把先跑那一档整段占住上游状态（冷启动、限流、配额回收），两档的差值就分不清
    是链的差别还是时刻的差别。而**同一 repeat 内不同档位的 `group` 必须不同**：否则固定档
    那一问的历史里躺着 agent 档的答案，那不是「两条链对照」，是一条链抄另一条链。
    `followup` 缺席时只有一轮——「有历史 vs 无历史」的对照不加新旗标，跑两次即可
    （一次带 `--followup`，一次把指代句当 `--question` 冷发）。"""
    turns = (question,) if followup is None else (question, followup)
    plan: list[PlannedTurn] = []
    for repetition in range(repeat):
        for mode in modes:
            group = repetition * len(modes) + _index_of(modes, mode)
            for turn, text in enumerate(turns, start=1):
                plan.append(PlannedTurn(mode=mode, turn=turn, question=text, group=group))
    return tuple(plan)


def _index_of(modes: Sequence[str], mode: str) -> int:
    for index, candidate in enumerate(modes):
        if candidate == mode:
            return index
    return 0


__all__ = [
    "CHAT_PATH",
    "DEFAULT_PORT",
    "DOCUMENTS_PATH",
    "DRAIN_COUNTERS",
    "DRAIN_MAX_ROUNDS",
    "DRAIN_TIMEOUT_SECONDS",
    "HOST",
    "JOIN_TIMEOUT_SECONDS",
    "OUTCOME_NOTE",
    "PROBE_QUESTION",
    "READY_PATH",
    "READY_POLL_SECONDS",
    "READ_CHUNK_BYTES",
    "REQUEST_TIMEOUT_SECONDS",
    "SERVER_READY_TIMEOUT_SECONDS",
    "TAIL_CHARS",
    "Frame",
    "Outcome",
    "PlannedTurn",
    "Sample",
    "Surface",
    "aggregate_of",
    "answer_seconds_of",
    "build_request_argv",
    "build_stream_argv",
    "chain_of",
    "chat_body",
    "classify",
    "comparison_lines",
    "content_type_of_headers",
    "exit_code_for",
    "first_delta_frame_of",
    "group_label_of",
    "groups_of",
    "head_frame_of",
    "parse_frames",
    "plan_turns",
    "report_lines",
    "request_id_of_headers",
    "status_code_of_headers",
    "tail_text",
    "tiers_of",
    "to_sample",
    "wait_until_ready",
]
