"""带凭据手工跑的 compatible-mode **生成通路**探针（网络层 + 报告层 + CLI）。

纯判定与数据类住在 `probe_chat_read.py`，本文件从这里往右走：真触网的两段
（`make_sampler` / `raw_control`）、把读数翻成六句话的报告层、旗标与退码。读数层不 import 本文件，
依赖是单向的；`from kb.tools.probe_chat_model import measure` 这类既有引用靠下面的再导出继续成立。

三件事至今没有实测结论，而 P6 的问答出口全压在它们上面（`.claude/rules/generation.md` 末尾那张
「仍未实测」清单、`.claude/rules/model-access.md` 里那句「P6 真跑清单凡打 `llm_model` 的步骤现在都会
撞 403」）：

1. 换一个生成模型名（本轮问的是 `qwen3.8-flash`）在**当前这把 key 与当前这个 base_url** 上能不能
   流式跑通；
2. 思考模式下「上游开始回字节」与「第一个**正文**字到达」之间隔多久——`llm/chat.py` 口径 7 记着
   `reasoning_content` 会被 langchain 的 delta 转换**丢掉**，所以那段在我们的链路上是不可见的，
   而 `streaming.open_stream` 的「首字」判据正是「带文本」。思考期长过
   `llm_first_token_timeout_seconds` 时，症状不是慢而是 502。
   **这一问 2026-12-13 有了答案，且不是原本预期的那种**：SDK 通道上「开始回字节」这件事
   根本不发生（思考期零个块下发），所以那两个时刻**重合**、差值恒 0。问句要改成「开思考之后
   首个正文字晚到几秒」，答案在 `thinking_statement` 的同名两档对照里（实测 flash +1.36s、
   `qwen-plus` +15.2s——后者已超生产 15.0s）。别再把 `thinking_seconds` 那一列当思考期读。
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
   措辞不同：一个是实测，一个是推导。落点是 `Budget` 这一列——**分界靠数据不靠 label 措辞**。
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
from dataclasses import replace
from typing import Any

import httpx
from pydantic import ValidationError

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
from ..llm.classify import MAX_CAUSE_DEPTH
from ..llm.policy import RetryPolicy, TimeoutPolicy
from ..llm.wiring import chat_spec_from_profile, timeout_policy_from_settings
from .probe_chat_read import (
    DEFAULT_MODELS,
    ERROR_CODE_MAX_CHARS,
    MEASURE_POLICY,
    PROBE_QUESTION,
    Arrival,
    Budget,
    Measurement,
    Outcome,
    RawRun,
    RunFailure,
    Sampler,
    build_context,
    classify_failure,
    derive_stats,
    measure,
    parse_sse_frames,
    run_matrix,
    sse_payload,
)

#: 探针不带重试：一次失败就是「一次失败」，重试会把「这个模型不行」洗成「这一发运气不好」。
_NO_RETRY = RetryPolicy(max_attempts=1, backoff_base_ms=1, backoff_cap_ms=1)

#: 拿不到数字时的说法。写成一句可抄进文档的话，比 `None` 好读，也比空串诚实。
_UNMEASURED = "未实测"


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

    `status` 取**线上真回来的那个数**（不是「走到这一行了就是 200」）：`httpx.Client` 默认不跟
    重定向，把 3xx 写成 200 会让一次 base_url 配错读成「这个模型不回话」。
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
            if response.status_code >= 300:
                code = _raw_error_code(response.read()) if response.status_code >= 400 else ""
                return RawRun(
                    label=label,
                    status=response.status_code,
                    error_code=code,
                    failure=f"HTTP {response.status_code}",
                )
            for line in response.iter_lines():
                lines.append((clock() - started, line))
            return replace(parse_sse_frames(lines, label), status=response.status_code)
    except httpx.HTTPError as exc:
        # 已经到达的行要留下：扔掉它们等于把「证据被丢弃」读成「证据为零」，而那两句话相反
        return replace(parse_sse_frames(lines, label), status=None, failure=type(exc).__name__)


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
    return str(raw)[:ERROR_CODE_MAX_CHARS] if raw else ""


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
    """把实测首字与**生产**预算比。没跑 `--production-budget` 时这一句是推导不是实测（口径 2）。

    「被判死」那一支只认 `Budget.PRODUCTION` 的行：宽预算矩阵里的判死说的是「这条流会卡到
    `MEASURE_POLICY.inter_chunk_seconds`s」，与「生产 15s 会不会判死」是两个问题。混成的那句
    会被抄进 `rules/model-access.md` 当成一条从没量过的生产读数。
    """
    direct = tuple(row for row in rows if row.from_deadline and row.budget is Budget.PRODUCTION)
    if direct:
        return (
            f"生产预算下被判死的点（直接读数）：{_names(direct)}。"
            f"症状是 {_symptoms(direct)} ⇒ 502 或半截回复，**不是慢**"
        )
    wide_note = _wide_death_note(rows)
    over = tuple(
        row
        for row in rows
        if row.first_text_seconds is not None
        and row.first_text_seconds > policy.first_token_seconds
    )
    if over:
        worst = max(float(row.first_text_seconds or 0.0) for row in over)
        return (
            f"推导：{_names(over)} 的首字 {worst}s 已超生产 first_token="
            f"{policy.first_token_seconds}s ⇒ 生产链会在思考期判死"
            f"（要直接读数加 --production-budget）{wide_note}"
        )
    if not any(row.first_text_seconds is not None for row in rows):
        return f"**{_UNMEASURED}**——没有任何点拿到「第一个正文字」的时刻{wide_note}"
    return f"所有跑通的点首字都在生产 {policy.first_token_seconds}s 预算内{wide_note}"


def _names(rows: Sequence[Measurement]) -> str:
    return "、".join(f"`{row.label}`" for row in rows)


def _symptoms(rows: Sequence[Measurement]) -> str:
    """症状取那一行**真炸的**那个信号名，不写死成 `FirstTokenTimeoutError`：
    流中段卡死与首字等不到是两种故障，处置也不同（前者已吐出半截答案，后者一个字都没出）。"""
    return "、".join(f"`{row.signal_name or row.type_name}`" for row in rows)


def _wide_death_note(rows: Sequence[Measurement]) -> str:
    """宽预算那一发的判死仍然要说，但要说清它量的是哪条窗口。"""
    wide = tuple(row for row in rows if row.from_deadline)
    if not wide:
        return ""
    return (
        f"。另有宽预算下的判死点 {_names(wide)}（{_symptoms(wide)}，窗口 first_token="
        f"{MEASURE_POLICY.first_token_seconds}s / 块间隔 {MEASURE_POLICY.inter_chunk_seconds}s）"
        "——那**不是**生产预算的读数"
    )


def thinking_statement(rows: Sequence[Measurement]) -> str:
    """思考期有多长。这一格决定 `enable_thinking` 开得起还是开不起。

    **2026-12-13 的读数把这一格的读法改写了**：四个跑通的点里「首块」与「首个正文字」**逐字相同**
    （0.803/0.803、2.159/2.159、0.537/0.537、15.78/15.78）。原因是构造的——`derive_stats` 取
    `arrivals[0]` 当首块，而 langchain 在思考期**一个块都不下发**（`chat.py` 口径 7），于是
    `thinking_seconds` 恒为 0.0。**这个 0.0 说的是「本通道看不见思考期」，不是「模型没思考」**；
    把它印成「最长思考期 0.0s」会恰好把本格的结论说反（对照：raw 通道同一发里有 44 个
    `reasoning_content` 帧）。思考段唯一可读的量是**同名两档的首字对照**——它整段计入
    `first_token` 预算，所以那一格才是决策依据。
    """
    measured = tuple(
        row for row in rows if row.budget is Budget.MEASURE and row.thinking_seconds is not None
    )
    if not measured:
        return f"**{_UNMEASURED}**——没有既拿到正文又落在宽预算的点"
    if any(float(row.thinking_seconds or 0.0) > 0.0 for row in measured):
        worst = max(measured, key=lambda item: float(item.thinking_seconds or 0.0))
        return (
            f"通道内可见的思考期最长 {worst.thinking_seconds}s（见 `{worst.label}`）；"
            "这段在链路上不可见（`chat.py` 口径 7），只吃首字预算不吃字节"
        )
    return (
        "通道内**看不见**思考期：宽预算各点的「首块」与「首个正文字」同时刻"
        "（`thinking_seconds` 恒 0.0），因为思考期的块不下发到 SDK 迭代器"
        "——**这不等于模型没思考**，别把它抄成结论。" + _thinking_contrast(measured)
    )


def _thinking_contrast(rows: Sequence[Measurement]) -> str:
    """同名 `thinking=off` → `thinking=on` 的首字对照：思考段加进 first_token 预算的量。"""
    pairs: list[str] = []
    for row in rows:
        if not row.label.endswith("thinking=on") or row.first_text_seconds is None:
            continue
        off = next(
            (
                item
                for item in rows
                if item.label == f"{row.label[: -len('thinking=on')]}thinking=off"
            ),
            None,
        )
        # 配对行的首字判据放在这里而不是生成器里：生成器的谓词不会把类型收窄传给 `next` 的结果。
        if off is None or off.first_text_seconds is None:
            continue
        delta = round(float(row.first_text_seconds) - float(off.first_text_seconds), 3)
        pairs.append(
            f"`{row.label[: -len(' thinking=on')]}`：{off.first_text_seconds}s → "
            f"{row.first_text_seconds}s（思考段 +{delta}s 计入 first_token）"
        )
    if not pairs:
        return "；同名两档没有成对读数，所以思考段的长度今天不可读。"
    return "可读的是同名两档的首字对照——" + "；".join(pairs)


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
    """keepalive 只由裸 HTTP 那一发说话：langchain 不给我们注释行（见 `_widest_gap`）。

    结论只从 `frames_are_evidence` 那些行取。非 2xx 或中途断流的那一发**没读到帧**，
    它的「注释行 0」是缺数据不是读数。
    """
    if not raws:
        return f"**{_UNMEASURED}**——裸 HTTP 对照没跑（加 --with-raw）"
    lines = [
        (
            f"- {row.label}：status={row.status} data 帧 {row.data_frames}"
            f"（reasoning {row.reasoning_frames} / content {row.content_frames}）"
            f"，注释行 {row.comment_lines}，最大间隔 {row.max_gap_seconds}"
            f"{' code=' + row.error_code if row.error_code else ''}"
            f"{' ' + row.failure if row.failure else ''}"
        )
        for row in raws
    ]
    usable = tuple(row for row in raws if row.frames_are_evidence)
    if not usable:
        lines.append("- 这一发没读到完整响应 ⇒ 帧数**不构成证据**，别读成「上游没发 keepalive」")
    elif any(row.comment_lines for row in usable):
        lines.append(
            "- 注释行 > 0 ⇒ **上游真发 SSE keepalive**（`inter_chunk_seconds` 会被它重置）"
        )
    else:
        lines.append("- 注释行为 0 ⇒ 这一发**没看到** keepalive；单点观测，不足以上游不会发")
    return "\n".join(lines)


def switch_statement(rows: Sequence[Measurement], *, target: str, policy: TimeoutPolicy) -> str:
    """唯一要回答的那一句：`LLM_MODEL` 该不该换成 target。

    判据只用**宽预算**的 `thinking=off` 那一档——生产默认档不开思考
    （`chat_spec_from_profile` 跟着 profile 走，而 `build_default_profile` 的 `enable_thinking`
    默认 `False`）。开了思考再切是另一笔决定，不要混进这一句里。
    `--thinking on` 时矩阵里没有 off 行，此时**不许**拿那条紧预算行顶上：那是「预算太紧」
    的读数，不是「off 档跑不跑得通」的读数。
    """
    candidates = tuple(
        row for row in rows if row.budget is Budget.MEASURE and row.label.startswith(f"{target} ")
    )
    off = next((row for row in candidates if row.label.endswith("thinking=off")), None)
    if off is None:
        return f"**{_UNMEASURED}**——`{target}` 没有宽预算 thinking=off 的读数"
    match off.outcome:
        case Outcome.OK:
            pass
        case Outcome.REJECTED:
            return f"不要切：thinking=off 被上游判**拒**（{off.note}）"
        case _:
            return f"**未测出**：thinking=off 这一发没给结论（{off.note}）——不等于不能切"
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


def _config_error_line(exc: ValidationError) -> str:
    """把 pydantic 那一坨栈折成一句能照着改的话。同族探针（`probe_embeddings` /
    `probe_llm_judge`）都是这个形状：跨字段配错是运维事实，不是栈信息。"""
    errors = exc.errors()
    if not errors:
        return f"配置无效：{type(exc).__name__}"
    first = errors[0]
    field = ".".join(str(part) for part in first["loc"]) or "Settings"
    return f"配置无效：{field}：{first['msg']}"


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

    try:
        settings = build_context()
        production = timeout_policy_from_settings(settings)
    except ValidationError as exc:
        sys.stderr.write(
            f"{_config_error_line(exc)}\n（探针不读 .env，改的是进程环境里的这两个值）\n"
        )
        return 2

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
        rows.append(
            measure(
                f"{models[0]} 生产预算 thinking=off",
                arrivals,
                failure,
                budget=Budget.PRODUCTION,
            )
        )

    raws: list[RawRun] = []
    if args.with_raw:
        raws = [raw_control(settings, models[0], thinking=flag) for flag in flags]

    sys.stdout.write(render_report(rows, raws, settings, production, models[0]) + "\n")
    return 0 if any(row.outcome is Outcome.OK for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "DEFAULT_MODELS",
    "ERROR_CODE_MAX_CHARS",
    "MAX_CAUSE_DEPTH",
    "MEASURE_POLICY",
    "PROBE_QUESTION",
    "Arrival",
    "Budget",
    "Measurement",
    "Outcome",
    "RawRun",
    "RunFailure",
    "Sampler",
    "availability_statement",
    "build_context",
    "classify_failure",
    "derive_stats",
    "keepalive_statement",
    "make_sampler",
    "measure",
    "parse_sse_frames",
    "raw_control",
    "render_report",
    "run_matrix",
    "sse_payload",
    "thinking_statement",
    "usage_statement",
]
