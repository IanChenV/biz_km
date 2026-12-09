"""权限判定的唯一入口。

检索、问答、后台、机器人一律从这里取主体口径；任何入口不得自行拼过滤条件。
判定逻辑分散在多处时，改漏一处就是越权可见——这一条是本仓库的硬约束。

P1 阶段提供「标识口径 + 文档侧生效集 + 触发点分类与重算计划」；用户侧的祖先链与
标签展开在 P4 检索链路里做（要走闭包表查询）。重算计划只描述「该做什么」，
真正落 job/outbox 行由调用方在同一事务里完成，避免判定与投递分头提交。

P3-2 第二轮加的是**索引那一侧的形状**（`index_state`：物化主体集 + 它的内容指纹）。
它与标识口径分开放，因为代价不同：算错一个串是文档对全员失踪，算错一个版本是
全库无谓重写或权限静默不刷新。两处都不许在 `services/acl` 之外再实现一份。
"""

from .index_state import AclIndexState, acl_version_of, read_acl_index_state
from .principals import (
    AclEntry,
    AclTrigger,
    DocumentAclInput,
    effective_document_principals,
    needs_index_rewrite,
    parse_principal_ref,
    principal_ref,
    user_principal_refs,
)
from .recompute import (
    DEDUPE_KEY_MAX_LENGTH,
    PLAN_TABLE,
    CacheScope,
    RecomputePlan,
    dedupe_key,
    enqueues_job,
    event_type_for,
    index_rewriting_triggers,
    plan_for,
)

__all__ = [
    "DEDUPE_KEY_MAX_LENGTH",
    "PLAN_TABLE",
    "AclEntry",
    "AclIndexState",
    "AclTrigger",
    "CacheScope",
    "DocumentAclInput",
    "RecomputePlan",
    "acl_version_of",
    "dedupe_key",
    "effective_document_principals",
    "enqueues_job",
    "event_type_for",
    "index_rewriting_triggers",
    "needs_index_rewrite",
    "parse_principal_ref",
    "plan_for",
    "principal_ref",
    "read_acl_index_state",
    "user_principal_refs",
]
