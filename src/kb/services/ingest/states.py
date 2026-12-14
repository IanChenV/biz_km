"""版本状态机：谁能把 `document_version.status` 从哪一档写成哪一档，只在这一个文件里说。

为什么要有这张表（而不是让每一跳自己判 `if status == PARSING`）：这一轮的导入链有**五个**写者
（受理、PARSE、CHUNK、EMBED、INDEX 激活）外加一个结算侧的失败写者，而 `document_version.status`
只有六档——枚举里没有 `CHUNKING`，所以「分块完成等向量」与「向量计算中」共用 `INDEXING`。
判据散在五个模块里，改一处就漏四处，而漏掉的那一处表现是「文档卡在 INDEXING 不动」，
与「worker 没跑」不可区分。

表按**写者**点名而不是按 `JobKind`：`INTAKE` 不是 job（它在 HTTP 请求里同步落行），
`SETTLE` 也不是 job（失败状态写在 runner 的结算侧，handler 里写的会被那一次 `rollback()`
一起丢掉，见 `workers/runner.py` 与本文件末尾 SETTLE 那条注释）。两者恰恰是最容易被漏掉的两个写者。

两条口径是这张表的**全部内容**，别把它们当成注释：

1. **每一跳的入口集含它自己的出口值（自环）。** 租约超时后 worker 会重领同一条 job，而上一跳
   很可能**已经把状态推到出口**（CHUNK 写完 `INDEXING` 后在 Milvus 那一跳挂了）。入口若只认
   前驱档，重放就永久 409 直到烧尽 `max_attempts`，形状与「数据坏了」无法区分。自环不等于
   「跳过这一跳」——这一跳的**内容**本来就必须幂等（前缀复用 reconcile、整版重写、
   激活按现值裁决）。
2. **`INDEX` 能写 `STALE → READY`，这是唯一的写者。** 回滚到旧版本（对旧版重排一次 INDEX）
   只有这条边能走：旧版在上一轮激活时已被置 `STALE`，入口若只认 `READY` 就永远 409。

**本模块不兜脏值。** `current` 是调用方从库里读来的值；枚举列的行加载期后果在这里同样成立，
且**分方言两种坏法**（CLAUDE.md 规矩 11）——读侧要么窄读 +
`cast(..., String())` 自己判读，要么接受 SQLite 炸成 500、MySQL 静默折成不等于任何档位的空串。
把「脏数据」折进本模块会让它与「表外迁移」共用一个形状，而前者要修数据、后者要修代码。
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

from ...core.errors import AppError
from ...db.models.enums import VersionStatus

__all__ = [
    "TRANSITIONS",
    "Edge",
    "StateConflictError",
    "StatusWriter",
    "authorize",
    "entry_states",
    "exit_states",
    "require_entry",
]


class StateConflictError(AppError):
    """这一档不接受这一步。HTTP 409。

    与 `workers.errors.JobStateError` 同族而**不合并**：那条说的是「这条 job 行归不归你跑」，
    这条说的是「这个版本能不能被推到下一档」，修复动作不同（前者等租约过期，后者要查上一跳
    为什么没跑完）。共用一个码，后台「卡住的文档」列表里两种形状就会混成一条。
    """

    http_status = 409
    code = "state_conflict"


class StatusWriter(StrEnum):
    """六个写者。`SETTLE` 与 `INTAKE` 不在 `JobKind` 里，理由见模块 docstring。"""

    INTAKE = "intake"
    PARSE = "parse"
    CHUNK = "chunk"
    EMBED = "embed"
    INDEX = "index"
    SETTLE = "settle"


#: 一条边 = `(当前档, 目标档)`；`当前档 is None` 表示「新建这一行」。
#: 不用 `Literal` 也不用字符串，因为 `status` 列存的正是 `VersionStatus` 的 value，
#: 拿裸串比就会在「成员改名」这件事上静默通过。
Edge = tuple[VersionStatus | None, VersionStatus]

#: 迁移表的**唯一**声明处。加一条边是一次显式动作：`tests/test_ingest_states.py` 按字面值钉住
#: 每个写者的边集，改表必然红一次。
TRANSITIONS: Mapping[StatusWriter, frozenset[Edge]] = MappingProxyType(
    {
        # 受理只在请求内建行，且恒建 PARSING 而不是 PENDING：行一建出来 PARSE 就已经排进队了，
        # 「等解析」与「解析中」在这一档不可区分是事实，多一档 PENDING 只会让后台多一种读法。
        # PENDING 仍是列默认值（`eval_seed` 与手工导入路径的形状），故留在 PARSE 入口集里。
        StatusWriter.INTAKE: frozenset({(None, VersionStatus.PARSING)}),
        StatusWriter.PARSE: frozenset(
            {
                (VersionStatus.PENDING, VersionStatus.PARSING),
                (VersionStatus.PARSING, VersionStatus.PARSING),
                (VersionStatus.FAILED, VersionStatus.PARSING),
            }
        ),
        # 出口是 INDEXING 而不是 CHUNKING：枚举里没有 CHUNKING 档。代价是后台读 INDEXING 分不清
        # 「块写完了等向量」与「向量算到一半」，是本轮已认的有损项（分辨要加列，迁移预算已用尽）。
        StatusWriter.CHUNK: frozenset(
            {
                (VersionStatus.PARSING, VersionStatus.INDEXING),
                (VersionStatus.INDEXING, VersionStatus.INDEXING),
                (VersionStatus.FAILED, VersionStatus.INDEXING),
            }
        ),
        StatusWriter.EMBED: frozenset(
            {
                (VersionStatus.INDEXING, VersionStatus.READY),
                (VersionStatus.READY, VersionStatus.READY),
                (VersionStatus.FAILED, VersionStatus.READY),
            }
        ),
        # READY → READY 是「把已经是 READY 的这一版真正放行」；READY → STALE 是把上一版降档。
        # 刻意没有 (STALE, STALE)：降一个已经 STALE 的版本不是一个会发生的事，留这条边等于
        # 让「降错了对象」在表里合法。
        StatusWriter.INDEX: frozenset(
            {
                (VersionStatus.READY, VersionStatus.READY),
                (VersionStatus.STALE, VersionStatus.READY),
                (VersionStatus.READY, VersionStatus.STALE),
            }
        ),
        # 只允许把「正在工作」的两档写成 FAILED，READY 与 STALE **不在里面**：到了 READY 说明
        # 内容已经算好，失败的是激活那一跳，把版本写成 FAILED 会让一份好版本在后台显示成坏的。
        # 所以 ⑤ 的 `mark_version_failed` 应当按**谓词**更新（不匹配就不写），而不是先读后判——
        # 读判之间的那一步会把「正常的 INDEX 失败」变成结算路径里的一次异常。
        StatusWriter.SETTLE: frozenset(
            {
                (VersionStatus.PARSING, VersionStatus.FAILED),
                (VersionStatus.INDEXING, VersionStatus.FAILED),
            }
        ),
    }
)


def _require_writer(writer: object) -> StatusWriter:
    """裸串在这里就收窄。

    `StrEnum` 的成员与同值裸串哈希相同，所以 `TRANSITIONS["parse"]` 照样命中——放它过的代价是
    拼错的写者名走到 `KeyError` 才炸（`services/acl` 的 `AclTrigger` 那条老教训）。
    """
    if isinstance(writer, StatusWriter):
        return writer
    try:
        return StatusWriter(writer)  # type: ignore[arg-type]
    except ValueError as exc:
        raise ValueError(f"writer 必须是 StatusWriter 或其 value（收到 {writer!r}）") from exc


def _require_status(name: str, value: object) -> VersionStatus:
    if isinstance(value, VersionStatus):
        return value
    try:
        return VersionStatus(value)  # type: ignore[arg-type]
    except ValueError as exc:
        raise ValueError(f"{name} 必须是 VersionStatus 或其 value（收到 {value!r}）") from exc


def _edges(writer: StatusWriter) -> frozenset[Edge]:
    return TRANSITIONS[writer]


def entry_states(writer: StatusWriter) -> frozenset[VersionStatus]:
    """这个写者能接手的档位（不含「新建行」那一档）。"""
    resolved = _require_writer(writer)
    return frozenset(current for current, _ in _edges(resolved) if current is not None)


def exit_states(writer: StatusWriter) -> frozenset[VersionStatus]:
    """这个写者可能把状态写成的档位。"""
    resolved = _require_writer(writer)
    return frozenset(target for _, target in _edges(resolved))


def _accepted(writer: StatusWriter) -> tuple[str, ...]:
    """给人看的可接受档位，按名字排序。

    排序不是装饰：`frozenset` 的遍历序随进程哈希漂，报错文本里的这一串若跟着漂，
    同一份坏数据两次跑会打出两条不同的日志行，grep 与告警聚类就分不出是同一件事。
    """
    return tuple(sorted(item.value for item in entry_states(writer)))


def require_entry(writer: StatusWriter, current: VersionStatus) -> None:
    """这一跳能不能在当前档上开始。不能就 409，不降级、不自动推进。

    报错文本带「可接受档位」而不是只说「冲突」：运维看到这一条时，第一件要判断的事是
    「这个版本到底停在哪一档、本该由谁推进」。

    判的是「当前档在不在入口集里」，**不是**「存不存在一条以它为起点的边」——两者在今天等价，
    但后者会把「这个写者从这一档还能去别的档」误算成许可，而 `require_entry` 说的是「开始这一跳」。
    """
    resolved = _require_writer(writer)
    status = _require_status("current", current)
    if status not in entry_states(resolved):
        raise StateConflictError(
            f"{resolved.value} 这一步不能在 {status.value} 上开始"
            f"（可接受：{', '.join(_accepted(resolved))}）",
            detail={
                "writer": resolved.value,
                "current": status.value,
                "accepted": _accepted(resolved),
            },
        )


def authorize(writer: StatusWriter, current: VersionStatus | None, target: VersionStatus) -> None:
    """这条边在不在表里。不在就 `ValueError`——表外迁移是我方 bug，不是客户端的错。

    `ValueError` 在 HTTP 侧是 500（定案「`ValueError` 不是 API 面」）。与 `require_entry` 分工：
    那条挡的是**数据**的形状（库里这一行现在停在哪），这条挡的是**代码**的形状（这个写者有没有
    资格写这一档）。把两者合成一个 409 会让「handler 写错了状态」在后台读成「文档状态冲突」。
    """
    resolved = _require_writer(writer)
    goal = _require_status("target", target)
    origin = None if current is None else _require_status("current", current)
    if (origin, goal) in _edges(resolved):
        return
    raise ValueError(
        f"表外迁移：写者 {resolved.value} 无权把版本状态写成 {goal.value}"
        f"（当前 {origin.value if origin is not None else 'None'}，"
        f"许可：{', '.join(sorted(t.value for _, t in _edges(resolved)))}）"
    )
