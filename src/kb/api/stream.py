r"""SSE 帧契约：问答流式出口唯一的形状与唯一的通道。

分两个东西放一起，是因为它们是同一件事的两半：**帧的字节形状**（客户端按它分支）与
**答案线程 → HTTP 线程的那条通道**（决定哪些帧在什么时候发得出去）。拆成两个文件，
「封口」那条不变式就得跨文件表述——而它恰恰是最容易被后来人写坏的一条：在 `done` 之后
再补一串 delta，客户端看到的是两个答案。

五帧的分工是硬的，彼此不能顶替（规矩 10：各有归属的码不许合并计数）：

- `meta` 首帧，携带会话与问题行的身份。**它是断流之后唯一还能把已收到的 delta 归上账的东西**，
  所以必须早于任何正文，且一次都不许缺。
- `delta` 正文增量，**只发非空文本**。思考块与 usage-only 块不发（下条）。
- `done` 终帧，落库那一行的对外投影 + 两个身份列。成功与拒答**都**走它。
- `error` 终帧，**仅在流已经开始之后**使用。首字之前的失败根本不该走到这里——
  那时还没有响应体，端点直接 raise，走 `register_error_handlers` 的统一信封（规矩 20）。
- `ping` keepalive。本轮**定义了名字但没有发射点**，理由见 `ping_frame`。

关于 delta 有两件实测决定的事（`rules/model-access.md` 的步 N 探针与 `llm/chat.py` 口径 3）：
思考模型的 `reasoning_content` 在 langchain 的 delta 转换里**就被丢掉了**，本层拿不到，
所以「不转发思考」不是策略而是无货；`stream_usage=True` 带回来的 usage-only 块
`chunk_text` 判成空串，于是「不发 usage 帧」在发射点上自然成立（发射点只有一个，
在 `complete.py` 的 `if text:` 之内，见那里的注释）。

**`def` 端点 + 生成器**：本模块不提供 `async` 任何东西。答案住在同步线程里（同步 driver 与
同步模型客户端），HTTP 侧要的只是把队列里的东西写成 `str` 交出去。
"""

from __future__ import annotations

import json
import queue
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from ..core.errors import failure_reads
from ..llm.streaming import PUMP_PUT_TICK_SECONDS, PUMP_QUEUE_SIZE

if TYPE_CHECKING:
    from ..services.generation.outcome import AnswerOutcome

__all__ = [
    "FRAME_NAMES",
    "SSE_MEDIA_TYPE",
    "SSE_NO_BUFFER_HEADER",
    "SSE_RESPONSE_HEADERS",
    "DeltaRelay",
    "RelayDelta",
    "RelayDone",
    "RelayEvent",
    "RelayFailure",
    "RelayHead",
    "delta_frame",
    "done_frame",
    "encode_sse",
    "error_frame",
    "meta_frame",
    "ping_frame",
]

#: 帧名。字面值进客户端的 `addEventListener`，改名等于让所有已接入的页面静默收不到东西
#: （收不到不会报错——SSE 对未知事件名的一贯行为是忽略）。
DELTA_META: Final = "meta"
DELTA_DELTA: Final = "delta"
DELTA_DONE: Final = "done"
DELTA_ERROR: Final = "error"
DELTA_PING: Final = "ping"

#: 对外承诺的帧名全集。`tests/test_api_docs.py` 与本模块的用例都按它判「有没有第六种帧冒出来」。
FRAME_NAMES: Final[frozenset[str]] = frozenset(
    {DELTA_META, DELTA_DELTA, DELTA_DONE, DELTA_ERROR, DELTA_PING}
)

#: SSE 的注册媒体类型。**不带 charset**：规范定死流是 UTF-8，写了反而让某些客户端二次解码。
SSE_MEDIA_TYPE: Final = "text/event-stream"

#: 不让中间代理缓冲这个响应。`X-Accel-Buffering: no` 是 nginx 系的开关，缺了它
#: 症状不是报错而是「答案攒到最后一次到齐」——流式白做，且在本机直连时完全看不出来。
SSE_NO_BUFFER_HEADER: Final = ("X-Accel-Buffering", "no")

#: 流式响应的其它响应头。`Cache-Control` 挡的是「中间层把一次答案缓存成所有人的答案」——
#: 问答按人授权，缓存它等于造一条绕过 ACL 的旁路，这一条比性能考虑优先。
SSE_RESPONSE_HEADERS: Final[Mapping[str, str]] = {
    "Cache-Control": "no-cache, no-transform",
    SSE_NO_BUFFER_HEADER[0]: SSE_NO_BUFFER_HEADER[1],
}


def encode_sse(event: str, data: Mapping[str, Any]) -> str:
    r"""一帧的字节形状：`event: <名>\ndata: <json>\n\n`。

    **端点不许自拼这个串**。帧名与字段形状是对外契约（`docs/api.md` 的小节就是照着这里写的），
    拼装点散到调用处，就会出现「某一处少了一个空行，客户端把两帧读成一帧」这种只在
    生产可见的坏法。本函数是全仓唯一的构造点。

    三件取值理由：

    - `ensure_ascii=False`：正文以中文为主，转义成 `\\uXXXX` 会让每一帧大六倍，且没人能在
      日志里读懂它。
    - **刻意不给 `default=`**：不可序列化的值必须在这里就地抛错，而不是被静默 stringify 成
      一个对象 repr——那与 `core/observability.py` 拒收非标量是同一条判断（定案 7：repr 里
      可能带密钥与整份正文）。抛出去之后由端点的失败路径接住，转成 `error` 帧。
    - `data` 恒为一行：`json.dumps` 已经把换行转义进字符串了，因此不需要按 SSE 规矩把长正文
      拆成多个 `data:` 行（拆了反而要客户端再拼回来，而拼回来的边界条件没人测过）。
    """
    payload = json.dumps(dict(data), ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {payload}\n\n"


def meta_frame(
    *,
    session_id: int,
    message_id: int,
    model: str,
    acl_version: int,
    chain: str,
) -> str:
    """首帧：把「这一段流属于哪次会话、走的是哪条链」交给客户端。

    五个键各自是什么，以及为什么不能是别的东西：

    - `session_id` / `message_id` 来自**已经 flush 的问答两行**，其中 `message_id` 是
      **问题行**的 id——答案行此刻还不存在。把它们留到 `done` 里就等于让断流的客户端
      无处归账，而「断流之后还能不能对上账」正是这一帧存在的全部理由。
    - `model` 是**请求的链首模型**，不是实际出图的那个。此刻一个字都没落，真实的模型
      要到终帧才有（`done` 的 `model` 与 `requested_model` 两列分开就是为了说出降级，
      见 `outcome.py` 口径 2）。在这里填 `generated.model` 既拿不到，也会造成两个真值来源。
    - `acl_version` 是**读方自己主体集**的内容指纹
      （`services/acl/index_state.py:acl_version_of`）。它的含义是「这批 delta 是在哪一份
      权限快照下算出来的」，与索引行上那个「文档主体集的指纹」**不是同一件事**，
      拿它去比对 `chunk.acl_version` 会得到一个永远不相等的结论。
    - `chain` 是**本轮实际走的那条链**（`api/chat.py` 的档位常量），2026-12-21 起在场。它是
      **必填而无默认值**：给了默认值，漏传的调用点会静默发出一枚写死的链名。自同一日起两档的
      帧形不再分岔（agent 档也发 delta），于是「这一段是谁答的」在响应里只剩这一格说得出——
      它错的症状不是报错，而是界面把 agent 的读数归到固定管线上，正是本仓最怕的那类假读数。
    """
    return encode_sse(
        DELTA_META,
        {
            "session_id": session_id,
            "message_id": message_id,
            "model": model,
            "acl_version": acl_version,
            "chain": chain,
        },
    )


def delta_frame(text: str) -> str:
    """正文增量。**空串也发出去**——「只发非空」这条闸在发射点（`complete.py`），不在这里。

    两处各判一遍就是两个真值来源，而它们的判据迟早漂移：漂移的形状是「发射点放了一颗空块
    出去，帧层把它吃掉」，于是 delta 拼接串与落库正文的**前缀关系**看不出问题，
    但客户端的渲染少了一拍。这里保持哑管道，判据只住发射点。
    """
    return encode_sse(DELTA_DELTA, {"text": text})


def done_frame(*, outcome: AnswerOutcome, role: str, ordinal: int) -> str:
    """终帧：落库那一行的对外投影，加两个身份列。

    键集是**现拼**的（`column_values()`）而不是抄一份清单，这是本模块唯一一条结构性的
    防漂移设计：加一列 `qa_message` 时，文档对拍的门禁会红（它读真响应的键集），
    而如果这里手抄一遍，「文档说有十列、实际十一列」就会变成一个需要人记着的改动。

    `role` 与 `ordinal` 是那两个身份列，来自 `qa_message` 而**不来自 `AnswerOutcome`**——
    生成层刻意不产出身份列（`outcome.py:19-21` 原话点名了这一组）。为什么不选
    `session_id` / `message_id`：那两个名字已经在 `meta` 里，且 `message_id` 指的是
    **问题行**，同名两义正是本仓最怕的形状（规矩 10 的「码之间不许互相顶替」同一族）。

    两件事前端必须自己处理，写在这里是因为它们不能从字段名推出来：

    - **`content` 只在拒答类才有新含义**。正常答案的正文已经从 delta 里到过一遍，
      终帧再给一份全文是为了让「一个 delta 都没收到就被拒」那种形状也有可读的输出。
    - **`refusal_reason: "stream_aborted"` 的 `content` 是真半截正文**，不是话术。
      它刻意不在 `SPOKEN_REFUSALS` 里（`outcome.py` 口径 3），所以前端要**同时**渲染
      「已中断」标记与那半截正文——只渲染标记就是把一段可能正是答案的文字丢掉。
    """
    payload: dict[str, Any] = dict(outcome.column_values())
    payload["role"] = role
    payload["ordinal"] = ordinal
    return encode_sse(DELTA_DONE, payload)


def error_frame(exc: BaseException) -> str:
    """失败终帧。**仅在流已经开始之后**发。

    携带的是 `(code, message)`，取自 `core/errors.py:failure_reads`——与非流式那半边的信封
    共用同一份投影。**这里偏离了计划原文**（原文写「取 `GenerationCode` / `RefusalReason`
    既有值」），理由是那两套枚举说的是「答案被降级了 / 被拒了」而不是「这次请求失败了」：
    拿 `model_exhausted` 当失败码，会让「一次问答返回了拒答话术」与「问答线程在落库前崩了」
    共用一个格子，而处置人完全不同（前者是知识库与档位，后者是我方 bug）。改用
    `AppError.code` 之后，「首字前用信封、首字后用帧」共享同一套失败词汇，且**不新增任何码**。

    本帧之后队列即封口（`DeltaRelay.stop`），不会再有第二串 delta。
    """
    code, message = failure_reads(exc)
    return encode_sse(DELTA_ERROR, {"code": code, "message": message})


def ping_frame() -> str:
    """keepalive 帧。名字已进对外契约，**本轮没有发射点**。

    为什么不发：计划把这一帧的条件写在「步 N 量到上游真发 SSE keepalive」上。2026-12-13 探针
    真跑了两通（`--with-raw`，`rules/model-access.md` 有逐格读数），**两发的 raw 注释行都是 0**
    ——也就是这一发没看到上游发 keepalive。但**单点观测不足以判「上游不会发」**：思考期的字节
    间隔在 flash 上是 0.121s、`qwen-plus` 开思考时首字前静默 15.78s，两种形状下会不会插注释行
    没有对照样本。所以条件仍是「没量到就不发」，不是「量到了不发」。自造一个定时发 ping 的循环属于
    「没量到问题就先上药」——`inter_chunk_seconds` 今天由 `judge_deadline` 判，多一条心跳线
    只会让「这段流多久算死」有两个答案。

    那为什么不干脆删掉：帧名是客户端要**预先**登记的东西（未知事件名被忽略而非报错），
    与 `docs/api.md` 里那张「已定义但尚未对外」的错误码表同一种处理——名字在场、
    生产不产出，是写清楚的范围而不是遗漏。
    """
    return encode_sse(DELTA_PING, {})


# --- 通道 -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RelayHead:
    """问答两行已经落住（未提交），身份可用。"""

    session_id: int
    message_id: int


@dataclass(frozen=True, slots=True)
class RelayDelta:
    """一段正文增量。来自生成层唯一的发射点，不是来自 SSE 侧的再切分。"""

    text: str


@dataclass(frozen=True, slots=True)
class RelayDone:
    """答案账 + 那两个身份列。到这里账已经 commit 成功——**先落账再交帧**，反过来会让
    客户端拿着 `done` 去查一条还没提交的会话。"""

    outcome: AnswerOutcome
    role: str
    ordinal: int


@dataclass(frozen=True, slots=True)
class RelayFailure:
    """答案线程失败。携带异常本体而不是码，是为了让 HTTP 侧决定形状：还没吐过字就
    原样 raise（→ 信封 + 正确状态码），已经吐过字才发 `error` 帧。"""

    error: BaseException


RelayEvent = RelayHead | RelayDelta | RelayDone | RelayFailure


class DeltaRelay:
    """答案线程投向 HTTP 生成器的单向通道：**有界、永不抛、可封口**。

    这三个形容词各挡一种事故，其中第二种是本轮最容易写错的：

    - **有界**（容量沿用 `llm/streaming.py` 的 `PUMP_QUEUE_SIZE`，不另开一个数）。无界队列
      在「客户端慢、模型快」时会把整段答案攒在内存里，于是「流式」变成「异步地全量缓冲」。
      容量 1 不是吞吐取值，是**不假装缓冲**：背压直接回到生成线程，而生成线程唯一的反应
      是等——等的这段时间正是用户在读的这段时间。
    - **永不抛**。前提 4 记的那条教训：`_generate` 外面那个 `except Exception` 会把任何
      从注入位逃出来的异常收成 `aborted`，表现成「流中断 + 半截正文」而真实原因是我们自己
      弃流。队列满时 `put_nowait` 正会抛，所以这里改成**看停止旗标重试投递**，形状逐字照抄
      `streaming.py:ThreadPump._offer`。tick 复用 `PUMP_PUT_TICK_SECONDS` 而不是新写一个
      `0.05`：两处说的是同一件事（弃流之后最多还活多久），写成两个数就会漂。
    - **可封口**。`stop()` 由生成器的 `finally` 调用，是**唯一**一处让答案线程知道
      「消费者已经不在了」的通路。它不改变线程的其余职责——账照常落（见 `api/chat.py`
      的模块 docstring：客户端走了，账还是要落）。

    刻意不做的一件事：**不接 `answer()` 的返回值**。终局走 `RelayDone` / `RelayFailure`，
    于是「线程侧的异常」与「帧侧的失败事件」是同一条链上的两个形状，不需要在两端各判一次。
    """

    def __init__(self, *, maxsize: int = PUMP_QUEUE_SIZE) -> None:
        self._queue: queue.Queue[RelayEvent] = queue.Queue(maxsize=maxsize)
        self._stopped = threading.Event()

    @property
    def stopped(self) -> bool:
        """消费者是否已走。答案线程不需要读它（`offer` 自己看），留给用例断封口。"""
        return self._stopped.is_set()

    def offer(self, event: RelayEvent) -> bool:
        """投一件，回「消费者是否还接着」。**永不抛**。

        返回值不是给生成线程分支用的——它没有可退的路（账已经写了一半）。它是这条通道
        唯一可观测的出口，用例据此断「封口之后投递不再落队」。
        """
        while not self._stopped.is_set():
            try:
                self._queue.put(event, timeout=PUMP_PUT_TICK_SECONDS)
                return True
            except queue.Full:  # 消费者还压在上一件上：等一拍再看旗标，不扩容也不丢弃
                continue
        return False

    def take(self, timeout: float | None = None) -> RelayEvent | None:
        """取一件；`timeout` 到点回 `None`（调用方决定继续等多久）。

        `api/chat.py` 用的是默认值 `None`（一直等）。**这里没有入口级 deadline**，
        与 `services/retrieval/ask.py`、`llm/wiring.py:read_retry_policy_from_settings`
        记的是同一笔欠账：真要加，得先给 `llm/call.py:run_call` 装总预算
        （`TimeoutPolicy.total_budget_seconds` 今天全仓零消费者），在本层叠一个第二个数
        只会让「多久算超时」有两个答案。
        """
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def stop(self) -> None:
        """封口。幂等（`threading.Event.set` 本身可重复调用）。"""
        self._stopped.set()
