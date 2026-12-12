"""导入链四跳的 `dedupe_key`：拼串只在这一处。

为什么键里要带 `a{attempt}`（而不是 `parse:{version_id}` 了事）：
`ingest_job` 的终态行**只改状态不删行**，而唯一索引是 `(tenant_id, dedupe_key)` 且**永久**有效。
所以一个不带轮次的键会让「永久失败后运维重排」这一条被幂等吃掉——`enqueue` 回读那条
`status=failed` 的旧行直接返回，新作业压根不进队，表现是「点了重导但什么都没发生」，
而且**零报错**。带上轮次后：同一轮内的重放仍然幂等（这是幂等键本来的职责），
换一轮就是一个新键。

`attempt` 只能取自 job 行（`IngestJob.attempts`），不能让 handler 自报：自报的值在
租约易主后就是错的，而错的 attempt 会造出两个键指向同一轮，幂等就此失效。
受理侧没有既有行，所以恒为 `FIRST_ATTEMPT`。

键里**只有整数与枚举 value**，没有文件名、没有租户名、没有 slug——`workers/queue.py` 的
模块 docstring 记着 MySQL 侧 `utf8mb4_0900_ai_ci` 会折叠大小写（已实测 `'a'='A'` 为真），
拿原始文件名当键会让「换个大小写重传」重复排队，而这条差异在测试用的 SQLite 上看不见。

**这里不再验字符集与列宽。** `enqueue` 那一层已有 `_require_dedupe_key`（挡空白与超长），
`services/acl/recompute.py` 也各自挡过一遍——同一个形状判据在两处各写一份，迟早漂成两套，
与「收紧只发生在 `principal_ref` 一处」是同一条 doctrine。键的字符集因此是**白名单的性质**：
下面 `HOP_KINDS` 的 value 全是字面量，`{version_id}` 走 `require_positive_id`，
所以能拼出白名单外字符的唯一路径是有人往 `HOP_KINDS` 里加了个非字面量成员，而那一步必然
连带改这张表，review 看得见。
"""

from __future__ import annotations

from ...db.models.enums import JobKind
from ...workers.checks import require_positive_id

__all__ = ["FIRST_ATTEMPT", "HOP_KINDS", "hop_dedupe_key"]

#: 导入链的四跳。`ACL_RECOMPUTE` 的键由 `services/acl/recompute.py` 按批拼（形状不同且含
#: batch 段），`REINDEX_ALL` 压根没有 version 坐标——两者都不该走到这个函数，所以是白名单
#: 而不是「随便传个 JobKind」。白名单坏了的红，比一个拼错形状的键进了库再查便宜得多。
HOP_KINDS: tuple[JobKind, ...] = (
    JobKind.PARSE,
    JobKind.CHUNK,
    JobKind.EMBED,
    JobKind.INDEX,
)

#: 受理时 PARSE 尚未被领过，第一轮就是 1。写成常量而不是散落的 `1`，是为了让
#: 「attempt 从哪来」在 grep 里只有一个答案。
FIRST_ATTEMPT = 1


def hop_dedupe_key(kind: JobKind, version_id: int, attempt: int = FIRST_ATTEMPT) -> str:
    """`{kind}:{version_id}:a{attempt}`。

    入参形状错一律 `ValueError` 而**不是** `AppError`：这三个参数全是我们自己代码算出来的，
    走到这里还错就是编程错误，HTTP 侧应当是 500（定案「`ValueError` 不是 API 面」），
    而不是把运维支到「让调用方改参数」的死路上。
    """
    resolved = _as_hop(kind)
    version = require_positive_id("version_id", version_id)
    round_no = require_positive_id("attempt", attempt)
    return f"{resolved.value}:{version}:a{round_no}"


def _as_hop(kind: object) -> JobKind:
    if isinstance(kind, JobKind) and kind in HOP_KINDS:
        return kind
    known = ", ".join(item.value for item in HOP_KINDS)
    name = kind.value if isinstance(kind, JobKind) else repr(kind)
    raise ValueError(f"hop_dedupe_key 只接受导入链的跳（{known}），收到 {name}")
