"""权限判定的唯一入口。

检索、问答、后台、机器人一律从这里取主体口径；任何入口不得自行拼过滤条件。
判定逻辑分散在多处时，改漏一处就是越权可见——这一条是本仓库的硬约束。

P1 阶段提供「标识口径 + 文档侧生效集 + 触发点分类与重算计划」；用户侧的祖先链与
标签展开在 P4 检索链路里做（要走闭包表查询）。重算计划只描述「该做什么」，
真正落 job/outbox 行由调用方在同一事务里完成，避免判定与投递分头提交。
"""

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
    "AclTrigger",
    "CacheScope",
    "DocumentAclInput",
    "RecomputePlan",
    "dedupe_key",
    "effective_document_principals",
    "enqueues_job",
    "event_type_for",
    "index_rewriting_triggers",
    "needs_index_rewrite",
    "parse_principal_ref",
    "plan_for",
    "principal_ref",
    "user_principal_refs",
]
