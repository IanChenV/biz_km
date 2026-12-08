"""`ingest_job.payload` 的两份拷贝：进列的可写，进快照的不可写。

`payload` 是 JSON 列，装的是分块策略、批次大小、`config_digest` 这类**执行参数**。它有两个
方向要隔开，而两个方向要的形状不一样：

- **写入方向（`queue.enqueue`）**：调用方传进来的 dict 之后还会被它自己改。必须深拷贝——
  浅拷贝只隔开顶层，`payload["ids"]` 仍是同一个 list 对象，调用方 `append` 一下就改到了已入队
  那一行的内存副本；而 JSON 列默认不带变更跟踪，那次改动**永远不会** UPDATE 出去，两侧就此
  分叉且零报错。
- **读出方向（`claim._snapshot`）**：给 handler 的除了隔开，还要**改不动**。只深拷贝不冻结的
  话，`job.payload["stage"] = "done"` 会静默成功再静默丢失（同上，列没有变更跟踪），handler
  作者以为写了。逐层冻结后它是 `TypeError`——悄悄丢中间结果比报错难查得多。

list 冻成 tuple 是刻意的：快照是只读的，元组才是它的自然形状。代价是 handler 读到的容器类型
与当初 `enqueue` 写进去的不完全一样，因此往返用例（`tests/test_workers_claim_mysql.py` 与
`tests/test_workers_payload.py`）把 tuple 写成字面断言，别让后来人以为是 JSON 规范化。

两个函数都**只认 Mapping 与 list/tuple**，`set` 一类的容器原样透出（既不平也不冻）。这不是漏
：JSON 列的序列化器在 **Python 侧**运行（`json.dumps`），SQLite 上实测它在 flush 期抛
`StatementError`，包着 `TypeError: Object of type set is not JSON serializable`；MySQL 走同一个
序列化器（这一条是推断，未在真库上跑过），所以「库里的 payload 含 set」这个形状经本层
写入路径不存在，领取侧也就永远冻不到一个 set。前提由
`tests/test_workers_claim.py::test_a_set_inside_the_payload_dies_at_the_flush` 钉住——变了就会红，
那时 `freeze_payload` 会悄悄交出一个可变的 set，只读承诺漏一个洞。不为一个走不到的形状加分支：
那正是「改错了也不会红」的死表面。

不往包级 `__all__` 里放：这一对函数是**层内管道**，出界的两端（`enqueue` / `claim_next_jobs`）
已经替调用方做完了该做的拷贝。让外面能自己 `freeze_payload` 只会多出一条「绕开领取层冻一份
别人能改的东西」的路。
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

__all__ = ["copy_payload", "freeze_payload"]

#: 空 payload 的共用只读视图：`payload` 列 NOT NULL，而「没带参数」是最常见的一种入队
_EMPTY_PAYLOAD: Mapping[str, object] = MappingProxyType({})


def _require_mapping(source: object, name: str = "payload") -> Mapping[str, object]:
    """非 Mapping 当场拒。

    不挡的话，`payload=["a"]` 会在**下一次 flush** 撞成 SQLAlchemy JSON 的类型错或 MySQL
    1525，报错位置离这里几百层栈，而事实只是「入队的人传错了形状」。
    """
    if not isinstance(source, Mapping):
        raise ValueError(f"{name} 必须是 Mapping（收到 {type(source).__name__}）")
    return source


def _to_plain(value: object) -> object:
    """递归拷成普通容器（dict / list），给 JSON 列用——它要能被 `json.dumps` 直接吃下。"""
    if isinstance(value, Mapping):
        return {str(key): _to_plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_plain(item) for item in value]
    return value


def _to_frozen(value: object) -> object:
    """递归冻成只读视图：Mapping → `MappingProxyType`，序列 → `tuple`，标量原样。

    标量里包括 `str` / `bytes`——它们是 `Iterable` 但不是容器，所以这里按**容器类型**判定而
    不用 `Iterable`，否则一个字符串会被冻成一串单字符元组。
    """
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _to_frozen(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_to_frozen(item) for item in value)
    return value


def copy_payload(payload: Mapping[str, object] | None) -> dict[str, object]:
    """给 JSON 列的一份深拷贝（普通 dict / list，可写）。"""
    if payload is None:
        return {}
    source = _require_mapping(payload)
    return {str(key): _to_plain(value) for key, value in source.items()}


def freeze_payload(payload: Mapping[str, object] | None) -> Mapping[str, object]:
    """给 DTO 的一份只读深拷贝（任何深度都改不动）。"""
    if payload is None:
        return _EMPTY_PAYLOAD
    source = _require_mapping(payload)
    if not source:
        return _EMPTY_PAYLOAD
    return MappingProxyType({str(key): _to_frozen(value) for key, value in source.items()})
