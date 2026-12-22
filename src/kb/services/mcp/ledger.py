"""MCP 的进程内账：每台每个来源最近一次连接的事实，加一把「同一台不许同时测两次」的锁。

不落库、不进 `audit_log`，理由与 `app.state.breaker` 同族：它是**本进程**最近连过什么，
不是业务事实。因此两句限定要一起说（`rules/http-entry.md` 第⑤区那条同族口径）：
**跨副本不可聚合**，界面不许把它画成集群健康度；**重启清空**，
「这台从没测过」与「测过但进程换过了」在账上是同一个缺席。

五条形状只有写成代码才守得住：

1. **值对象不可变，写时替换整枚**（用户级偏好与 `rules/ecc/zh/coding-style.md` 的同一条）。
   就地改字段会让并发读端拿到「半新半旧的一台」——`discovered` 来自这一通而 `verdict` 来自上一通，
   那种行在界面上完全自洽，没有任何断言能发现它。
2. **问答来源与探针来源各留一栏**。这一轮立件的那一问是「一次**真问答**里连了几次 MCP」，
   而管理员手点一发探针会把那一格顶掉——两件事指向不同动作（规矩 10 不许互顶）。
   上界因此天然存在：两栏各自按声明表定长，不随轮次增长。
3. **`unused` 留名字、`denied` 只留计数**。名字分两种来源：`unused` 是**我们**的 allowlist 里
   没匹配上的那几行（运维自己写的，管理端要交出的正是它），`denied` 是**远端**声明的工具名
   （远端写的串不出响应体，与 `services/agent/mcp.py` 的 `denied_for_log()` 同一个取舍）。
   两件事指向不同旋钮（改 allowlist 那行 vs 换一台 server），合一个数就丢了线索（规矩 10）。
4. **探针锁按台而不是全局**。一台挂住不该让另一台测不了；但同一台并发测两次必须退 409——
   两个探针同时打同一台会互相把对方读成「连不上」，那是一次**由观测本身制造**的假阴性。
5. **锁的键集来自声明表**，不为没声明的名字造锁：那会让一个客户端可控的字符串变成进程内无界增长。
"""

from __future__ import annotations

import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from kb.core.errors import ConflictError, NotFoundError

#: 四档 verdict 是对外译名表的真值面（`frontend` 的 `MCP_VERDICT_LABELS` 与
#: `tests/test_frontend_values_contract.py` 的 `POOL_TRUTH` 拍的就是这四枚）。
#:
#: `Final` 不是装饰而是**能用**：裸赋值时 mypy 把常量当 `str`（字面量在模块级会拓宽），
#: 于是任何把它们递进 `McpVerdict` 形参的写法都红——`wiring.py` 第一次做这件事时量到的
#: 就是那六条。运行时值一字未变，故对拍闸照旧逐字相等。
VERDICT_CONNECTED: Final = "connected"
VERDICT_UNREACHABLE: Final = "unreachable"
VERDICT_GATE_REJECTED: Final = "gate_rejected"
VERDICT_NEVER_PROBED: Final = "never_probed"

#: 对外的那一份名单。四枚常量与这枚 `Literal` 是**同一件事的两处写法**，因此由
#: `tests/test_mcp_ledger.py::test_the_verdict_constants_are_the_literal` 钉成逐字相等——
#: 不靠派生（`Literal[VERDICT_CONNECTED]` 在静态检查里不成立），也不靠 review。
#: 走 `Literal` 而不是新建枚举类：它**不进** `db/models/enums.py`，因为没有库侧行携带它。
#: 写法与 `api/chat.py:ChatMode` 一致（那枚也是裸赋值而非 `TypeAlias` 标注），
#: 因为对拍闸取的是 `get_args(...)`，`type` 语句造出的别名在那儿返回空 tuple。
McpVerdict = Literal["connected", "unreachable", "gate_rejected", "never_probed"]

#: 同一件事的两处写法，同上（锚 `test_the_source_members_are_the_two_the_read_end_renders`）。
SOURCE_TURN: Final = "turn"
SOURCE_PROBE: Final = "probe"

#: 读数是从哪一路来的。只有两栏而不是三栏：来源不是 verdict 那样的对外档位，
#: 它是「这一格是谁写的」的坐标，读端按它分别渲染「最近一次问答」与「最近一次手测」。
McpSource = Literal["turn", "probe"]

#: 「配置里没有这台」那句对外文案的唯一住所。放在本模块而不是 `reads.py`，是因为**两个读者**
#: 都要说它：`probe_slot` 在锁表上查不到时抛 404，读端在声明表里查不到时也要抛 404。
#: 两处分头写就会长成两句话，而它们是同一个事实（与规矩 10 的「码不许互顶」同族，这里是不许互扩）。
#: 不回显服务名的理由在 `probe_slot` 里，读端沿用同一取舍。
NO_SUCH_SERVER_MESSAGE: Final = "配置里没有这台 MCP 服务"


@dataclass(frozen=True, slots=True)
class McpAttempt:
    """某一台 server 最近一次「连上过」的事实。字段全部由写入方算好递进来——本模块不读钟。"""

    server: str
    #: 账本里**不会**出现 `never_probed`：那一档是「账里没有这一台」的渲染，由读端补，
    #: 不由写入方发射——让写入方也能写它，就造出了「记了一次从未发生的事件」这种行。
    verdict: McpVerdict
    at: datetime
    elapsed_ms: int
    discovered: int
    bridged: int
    denied_count: int
    unused: tuple[str, ...] = ()
    #: 传输失败时那一跳的名字（`stdio.py` 的 `detail["stage"]`）；成功是空串。
    #: 它让「握手就没起来」与「握手起来而 `tools/list` 没回」在界面上分得开——两格处置人不同。
    stage: str = ""


class McpLedger:
    """`{(来源, 服务名): 最近一次事实}` + 每枚一把探针锁。全部状态在 `threading.Lock` 之后。"""

    def __init__(self, servers: Sequence[str] = ()) -> None:
        # 声明表在构造那一刻就固定：`create_app` 解析一次，读端「配了哪台」因此不依赖有没有人测过。
        self._declared: tuple[str, ...] = tuple(servers)
        self._lock = threading.Lock()
        self._probe_locks: dict[str, threading.Lock] = {
            name: threading.Lock() for name in self._declared
        }
        self._attempts: dict[tuple[str, str], McpAttempt] = {}

    @property
    def declared(self) -> tuple[str, ...]:
        """配置里声明了哪几台（顺序即声明顺序）。"""
        return self._declared

    def record(self, attempt: McpAttempt, *, source: McpSource) -> None:
        """记下该来源的最近一次；未声明的服务名整条丢弃。

        丢弃而不是收录：读端按声明表逐行渲染，多出来的一行**永远不会被读到**，
        而「有一枚事实没人读得到」正是规矩 10 反对的那一族。真到了那一步说明接线错了，
        而错在接线上的代价应该是一次当场红（`tests/test_mcp_ledger.py` 钉它不落账），
        不是一行幽灵数据。
        """
        with self._lock:
            if attempt.server not in self._probe_locks:
                return
            self._attempts[(source, attempt.server)] = attempt

    def attempt(self, server: str, *, source: McpSource) -> McpAttempt | None:
        with self._lock:
            return self._attempts.get((source, server))

    def snapshot(self, *, source: McpSource) -> tuple[McpAttempt, ...]:
        """该来源按服务名排序的新 tuple。

        排序而不是插入序：插入序会被「先测哪台」影响，于是两次读取逐字不同而前端把它画成「配置变了」。
        """
        with self._lock:
            return tuple(
                self._attempts[key] for key in sorted(k for k in self._attempts if k[0] == source)
            )

    @contextmanager
    def probe_slot(self, server: str) -> Iterator[None]:
        """同一台串行；拿不到锁退 409（复用既有 `ConflictError`，零新错误码）。

        非阻塞获取是刻意的：探针已经会阻塞到 `open_timeout`（默认 20s），再让第二个人等一把锁
        只是把一次超时叠成两次，而那两个请求**都**不会因此拿到更新的读数。
        """
        with self._lock:
            slot = self._probe_locks.get(server)
        if slot is None:
            # 未声明 = 配置里没有这台 = 404，不是「锁被人占着」的 409。
            # 文案里不带那串服务名：它是客户端写进 URL 的任意串，而 `errors.py` 把 message
            # 原样写进响应体——回显等于交一次页面反射（与 `_validation_error` 不回显提交值同取舍）。
            raise NotFoundError(NO_SUCH_SERVER_MESSAGE)
        if not slot.acquire(blocking=False):
            raise ConflictError("这台 MCP 服务正在被另一次探测占用")
        try:
            yield
        finally:
            slot.release()


__all__ = [
    "NO_SUCH_SERVER_MESSAGE",
    "SOURCE_PROBE",
    "SOURCE_TURN",
    "VERDICT_CONNECTED",
    "VERDICT_GATE_REJECTED",
    "VERDICT_NEVER_PROBED",
    "VERDICT_UNREACHABLE",
    "McpAttempt",
    "McpLedger",
    "McpSource",
    "McpVerdict",
]
