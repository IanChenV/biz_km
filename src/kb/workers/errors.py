"""任务层的错误类型。

分界沿用 `services/indexing/errors.py`：**数据边界事实**用 `AppError` 子类（有 code 与
http_status，P6 的端点与后台列表直接映射），**形状错误**用 `ValueError`（那是调用方代码
的 bug，不该伪装成 4xx）。混用的代价是排查方向错——把「有人把 `datetime.now(UTC)` 传进来了」
说成 409，运维会去查数据库而不是查那次提交。

形状错误（列宽、正负、naive/aware）在 `checks.py` 里直接抛 `ValueError`，不进本文件。
"""

from __future__ import annotations

from ..core.errors import AppError

__all__ = ["JobStateError", "LeaseLostError"]


class JobStateError(AppError):
    """库里的现状与结算/回收的前提对不上。HTTP 409。

    三种触发都是「两侧不一致，该修的是调用方」：job 行不存在、要结算的行不在 running、
    入队时给出的键与既有行冲突到无法调和。与 `ChunkWriteStateError` 同族——走到这一步
    说明 MySQL 自己矛盾了，或者有人绕过了这一层直接改表。
    """

    http_status = 409
    code = "job_state"


class LeaseLostError(JobStateError):
    """结算者已不是当前持有者。HTTP 409，但单独一个类型。

    它与「行不存在」必须能分开判：前者意味着**两个 worker 同时跑完了同一条 job**——租约
    太短、handler 卡死过、或者时钟不一致，是必须被点名的事件；后者只是调用方手里的 id 是猜的。
    合成一个类型的话，运维只能靠读错误文本分诊，而错误文案是最先被人顺手改掉的东西。
    """

    code = "job_lease_lost"
