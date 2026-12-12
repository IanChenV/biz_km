"""`services/acl` 内部共用的入参守卫。

为什么要单独一个文件而不是各写一份：这一层有两个入口会拿同样的坐标
（`index_state.read_acl_index_state` 读物化结果、`materialize.materialize_document_acl` 写物化
结果），两边对「tenant_id / document_id 长什么样」的判断必须**逐字相同**。分两处写迟早分叉，
而分叉的形状是「一侧收下 0、另一侧拒」——那正好绕过了谓词里的租户条件。

为什么这里的报错是 `ValidationError`（422）而 `workers/checks.py` 的是裸 `ValueError`：
worker 那几个入口只被常驻循环与 runner 调用，坏入参是我们自己的代码写错，不需要 HTTP 形状；
ACL 这一层将来会被后台 REST 直接调（改档位、加授权），「id 不是正整数」在那条路上是
**用户提交的内容**，必须是 422 而不是 500。两处都对，别互相抄。
"""

from __future__ import annotations

from kb.core.errors import ValidationError


def positive_id(value: object, *, name: str) -> None:
    """租户 id 与文档 id 只可能是已落库的正整数。

    `bool` 单独挡：它是 `int` 的子类，不挡就会把 `tenant_id=True` 安静当成租户 1——
    而这一层的谓词靠 `tenant_id` 做隔离，猜错租户不是报错而是读到别人的授权。
    与 `principals.principal_ref`、`workers/handlers.py:require_job_id` 同一口径。
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{name} 应为整数，收到 {type(value).__name__}")
    if value <= 0:
        raise ValidationError(f"{name} 必须为正整数，收到 {value}")


__all__ = ["positive_id"]
