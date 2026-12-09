"""检索层的错误分类：运维配错、索引故障、返回形状漂移是三件不同的事。

三条边界，改之前先读：

1. **只有 `AppError` 子类会被映射成 4xx/5xx**（`core/errors.py: register_error_handlers`）。
   裸 ValueError 在这里会变成 500 internal_error，看不出「是配置矛盾」还是「索引坏了」，
   所以本层的每一类失败都有自己的子类。
2. **配置矛盾在构造期抛**，不留到 RPC 之后。这与 `Settings._validate_chunk_budget` 是同族
   教训：一路走到 worker 里才失败，报错就没有「运维配错了」这个形状。
3. **返回形状不符不是「没查到」**。`IndexShapeError` 表示客户端与本层对 `search` 返回值的
   理解错开了（主键不在顶层、不是「每条查询一组」的嵌套结构）。把它当空结果吞掉，
   故障表现就是「检索正常但永远查不到」——最难查的那一类。
"""

from __future__ import annotations

from typing import Any

from kb.core.errors import AppError


class RetrievalError(AppError):
    """本层所有失败的基类，便于调用点一次性兜住检索异常。"""

    code = "retrieval_error"
    http_status = 500


class RetrievalConfigError(RetrievalError):
    """检索参数互相矛盾：候选宽度比最终条数还窄、ef 比 limit 还小、rrf_k 非正等。

    `detail` 固定带上**冲突双方的实际取值**：只说「配置不合法」的报错无法运维。
    """

    code = "retrieval_config_error"
    http_status = 500


class RetrievalUnavailableError(RetrievalError):
    """索引侧失败：集合没 load、RPC 超时、服务端拒绝。对上游是 502，不是空结果。

    为什么不能返回空集：空集会被生成层读成「知识库里没有这篇内容」并触发拒答，
    等于把基础设施故障伪装成内容缺失。
    """

    code = "retrieval_unavailable"
    http_status = 502


class IndexShapeError(RetrievalError):
    """`search` 的返回值与本层的实测口径不一致。

    这一类错误**不能**靠重试解决，也不能降级：宁可 500 让人来查 schema，
    也不要拿一份解释不了的行去排序与引用。
    """

    code = "index_shape_error"
    http_status = 500


def config_conflict(what: str, values: dict[str, Any]) -> RetrievalConfigError:
    """构造一条「两个字段互相矛盾」的配置错误，detail 里带双方取值。"""
    rendered = ", ".join(f"{name}={value!r}" for name, value in values.items())
    return RetrievalConfigError(
        f"检索配置矛盾：{what}（{rendered}）",
        detail=dict(values),
    )


__all__ = [
    "IndexShapeError",
    "RetrievalConfigError",
    "RetrievalError",
    "RetrievalUnavailableError",
    "config_conflict",
]
