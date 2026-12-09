"""失败退避：`attempts -> 下一次可领时刻`，纯函数。

为什么单独一个模块、且做成纯函数：退避表是这一层唯一「会被运维想调」的数值，一旦它跟
SQL 混在一个函数里，就没法在不碰数据库的情况下证明它单调、有界、不溢出。本仓库的口径是
**不在应用侧 sleep**（`run_after` 才是延时机制，见 `db/models/job.py` 的
`IngestJob.run_after`），所以这里算出的
是一个**时刻**，不是一个等待时长——写进列里，由下一次 claim 的谓词去判断到没到点。

三个常量是运维口径，改动要连带 `tests/test_workers_claim.py` 里的
`test_backoff_constants_are_the_documented_ones`：

- `BACKOFF_BASE_SECONDS`：第一次失败后的等待。设小是因为导入的第一次失败常是瞬时抖动
  （连接池、上游 429），等太久用户会以为「点了导入没反应」。
- `BACKOFF_FACTOR`：倍率。2 是「一轮比一轮贵一倍」，够把持续故障拉开又不至于第三次就等半天。
- `BACKOFF_CAP_SECONDS`：上限。没有上限时 `attempts` 一大就会算出一个「几年后」的 `run_after`，
  那条 job 事实上消失了但状态是 pending——比直接判 failed 更难查。有上限后它仍然在队里，
  只是在慢速重试，运维看得见。

`attempts` 的取值口径与 `claim.py` 一致：**领取时 +1**，所以一次失败之后 `attempts >= 1`，
指数是 `attempts - 1`（第一次失败等一档，不是两档）。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from .checks import require_naive_utc

__all__ = [
    "BACKOFF_BASE_SECONDS",
    "BACKOFF_CAP_SECONDS",
    "BACKOFF_FACTOR",
    "next_run_after",
]

BACKOFF_BASE_SECONDS = 5
BACKOFF_FACTOR = 2
BACKOFF_CAP_SECONDS = 3600


def _delay_seconds(attempts: int, base: int, factor: int, cap: int) -> int:
    """`base * factor ** (attempts - 1)`，封顶 `cap`，且**不构造大指数幂**。

    直接写 `base * factor ** (attempts - 1)` 在 `attempts` 是脏数据（库里一个 10 亿）时会
    先算出一个天文数字的 int 再 `min` 掉——Python 不溢出，但会把 CPU 吃在一次「查一条 job」
    上。改成递推、一到达上限就退出，循环次数只与 `cap` 有关（默认口径下不超过 10 次）。

    `factor < 2` 时没有「指数」可言（1 是常量、0 会塌成 0），退化成「恒等于 base 且不超过 cap」，
    顺带避免上面的循环变成 `exponent` 次空转。
    """
    if attempts <= 1 or factor < 2:
        return min(base, cap)
    delay = base
    step = 0
    while step < attempts - 1 and delay < cap:
        delay *= factor
        step += 1
    return min(delay, cap)


def next_run_after(
    now: datetime,
    attempts: int,
    *,
    base_seconds: int = BACKOFF_BASE_SECONDS,
    factor: int = BACKOFF_FACTOR,
    cap_seconds: int = BACKOFF_CAP_SECONDS,
) -> datetime:
    """第 `attempts` 次尝试失败之后，这条 job 最早可以再被领走的时刻。

    保证三条，全部有对应用例钉住（`tests/test_workers_claim.py` 第 6 组）：

    1. **单调不减**：`attempts` 变大不会让等待变短——否则一次持续故障会被越试越勤。
    2. **有上限**：最大只会推迟 `cap_seconds`。
    3. **不溢出、不变慢**：`attempts` 取 10 亿也只是一个循环，不是一个 3 亿位的整数。

    `now` 必须是 naive UTC（同 `claim` / `settle` 的口径）；`attempts <= 0` 只可能是脏数据
    或「没跑过就失败」的调用错误，退到最短一档而不是算出一个过去的时刻。
    """
    require_naive_utc(now, "now")
    if base_seconds < 0 or cap_seconds < 0:
        raise ValueError("退避时长不能为负")
    delay = _delay_seconds(attempts, base_seconds, factor, cap_seconds)
    return now + timedelta(seconds=delay)
