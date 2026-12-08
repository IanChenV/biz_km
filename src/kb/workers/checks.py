"""入口校验：把「写坏一列」的错误挡在触库之前。

四件事都在这一层做，理由各不相同，但都属于同一个 doctrine——**能在这里报错的就不要交给
数据库报错**：数据库的报错形状与我们的语义无关（1406 是「行太长」，不是「谁写坏的」），
而非 strict 模式下它还会静默截断。

- naive UTC：`UTCDateTime` 存的是裸值，而 `now()` 取的是**会话时区**（实测把会话设成
  `+08:00` 后立刻偏移 8 小时）。所以这一层所有时间入参都拒绝 tz-aware，避免「数字看着对、
  时刻差 8 小时」的租约与退避——那类错在元数据上完全看不出来。
- 正整数 id 与非空 worker_id：`locked_by` 是持有者校验的唯一凭据，两个 worker 的标识
  撞成同一个（空白串、或被非 strict 模式截断的超长进程名）时，`renew` / `fail` 会替对方改写行。
- 有限的正秒数：`heartbeat` 的拍间隔与 `loop` 的轮询 / 回收 / 退避间隔共用同一份判据，
  因为 NaN 与 inf 的坏法完全不同（一个是死循环、一个是永不停摆），两份实现迟早分叉。
- `last_error` 截断：它是 `String(1024)`，一条完整 traceback 远超它。截断要留痕，
  不能悄悄吃掉尾巴。
"""

from __future__ import annotations

import math
from datetime import datetime

__all__ = [
    "ERROR_TEXT_MAX_LENGTH",
    "WORKER_ID_MAX_LENGTH",
    "require_limit",
    "require_naive_utc",
    "require_positive_id",
    "require_seconds",
    "require_worker_id",
    "truncate_error_text",
]

#: 对齐 `db/models/job.py:62` 的 `String(64)`
WORKER_ID_MAX_LENGTH = 64

#: 对齐 `db/models/job.py:66` 的 `String(1024)`
ERROR_TEXT_MAX_LENGTH = 1024

#: 截断后保留的头部长度，剩下的位置留给「被截断了」这句话与原始长度
_ERROR_KEEP_LENGTH = 900


def require_naive_utc(value: datetime, name: str) -> datetime:
    """naive UTC 才收。tz-aware 的 `now` 是调用方的 bug，不是用户的输入。

    这里不「顺手 `value.replace(tzinfo=None)`」：一个 aware 入参说明上游已经混了两套时钟，
    把它洗成 naive 就是把故障藏起来，租约错 8 小时而没人报错。
    """
    if not isinstance(value, datetime):
        raise ValueError(f"{name} 必须是 datetime（收到 {type(value).__name__}）")
    if value.tzinfo is not None:
        raise ValueError(
            f"{name} 必须是 naive UTC（收到带时区的 {value.isoformat()}），"
            "这一层的时间列按裸 UTC 存储，不做任何时区换算"
        )
    return value


def require_positive_id(name: str, value: object) -> int:
    """id 只可能是已 flush 出来的正整数。

    `bool` 是 `int` 的子类：不收掉就会让 `tenant_id=True` 安静落成租户 1。
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 必须是正整数（收到 {value!r}）")
    if value <= 0:
        raise ValueError(f"{name} 必须是正整数（收到 {value!r}）")
    return value


def require_worker_id(value: object) -> str:
    """worker 标识：strip 后非空，且不超列宽。

    不 strip 就用会让 `"worker-a "` 与 `"worker-a"` 成为两个持有者——回收与续租都会判成
    「不是我的 job」，任务永远等租约超时。
    """
    if not isinstance(value, str):
        raise ValueError(f"worker_id 必须是字符串（收到 {type(value).__name__}）")
    worker_id = value.strip()
    if not worker_id:
        raise ValueError("worker_id 不能为空白")
    if len(worker_id) > WORKER_ID_MAX_LENGTH:
        raise ValueError(
            f"worker_id 超过列宽 {WORKER_ID_MAX_LENGTH} 字符（收到 {len(worker_id)} 字符）"
        )
    return worker_id


def require_limit(value: object, name: str = "limit") -> int:
    """批量上限必须是正整数。`limit=0` 会让「什么都领不到」变成正常结果，掩盖调度故障。

    校验本身完全复用 `require_positive_id`，不在此重写「<= 0 / bool / 非 int」那三条——
    先前这里额外挂了一次 `limit <= 0`，实测那行永远不执行（正整数判定已经挡掉），
    重复的分支只会让同一件事有两个可能分叉的口径。
    """
    return require_positive_id(name, value)


def require_seconds(value: object, name: str) -> float:
    """必须是**有限的正秒数**。NaN 与 inf 各自挡一次，因为坏法完全不同。

    `Event.wait(nan)` / `sleep(nan)` 立刻返回——NaN 会把心跳或空转轮询变成不留空隙的数据库
    死循环，把「按时敲」做成对队列表的压测；inf 则**永远等不到下一拍**，心跳不再续租、
    常驻循环直接停摆。两种在运行期都只表现为「什么都没发生」，所以只能在入口挡掉。

    `bool` 是 `int` 的子类：不显式挡掉就会让 `interval_seconds=True` 安静变成 1 秒一拍。

    放在 `checks` 而不是各模块自己写一份，是因为 `heartbeat.py`（拍间隔）与 `loop.py`
    （轮询 / 回收 / 退避）消费的是同一个口径；两份实现早晚会在 NaN 那一档分叉。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} 必须是秒数（收到 {value!r}）")
    seconds = float(value)
    if math.isnan(seconds):
        raise ValueError(f"{name} 不能是 NaN（NaN 会让 wait 立刻返回，节拍退化成数据库死循环）")
    if math.isinf(seconds):
        raise ValueError(f"{name} 不能是无穷（无穷等于永远等不到下一拍，节拍就此停摆）")
    if seconds <= 0:
        raise ValueError(f"{name} 必须是正秒数（收到 {seconds}）")
    return seconds


def truncate_error_text(error: str) -> str:
    """错误文本裁到列宽以内，并留下「被截断」的痕迹与原始长度。

    只保留头部是因为异常类型与第一句人话通常在最前面；traceback 的尾巴对定位贡献最小，
    而它恰恰最长。不留痕的话，运维看到的是一句停在半个词上的话，无从判断是不是被截过。
    """
    text = str(error)
    if len(text) <= ERROR_TEXT_MAX_LENGTH:
        return text
    marker = f"…[截断，原文 {len(text)} 字符]"
    return text[:_ERROR_KEEP_LENGTH] + marker
