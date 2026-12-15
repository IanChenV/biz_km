"""权限判定的唯一入口。

检索、问答、后台一律从这里取主体口径；任何入口不得自行拼过滤条件。
（2026-12-15 之前这里还列着「机器人」，那一族入口随三家 IM 整族作废，P8 换的是自建 Web 界面——
它走的仍是同一个 `api/identity.py` 接缝，不新增第二处取口径的地方。）
判定逻辑分散在多处时，改漏一处就是越权可见——这一条是本仓库的硬约束。

P1 阶段提供「标识口径 + 文档侧生效集 + 触发点分类与重算计划」；用户侧的祖先链与
标签展开在 P4 检索链路里做（要走闭包表查询）。重算计划只描述「该做什么」，
真正落 job/outbox 行由调用方在同一事务里完成，避免判定与投递分头提交。

P3-2 第二轮加的是**索引那一侧的形状**（`index_state`：物化主体集 + 它的内容指纹）。
它与标识口径分开放，因为代价不同：算错一个串是文档对全员失踪，算错一个版本是
全库无谓重写或权限静默不刷新。两处都不许在 `services/acl` 之外再实现一份。

P3-3 第一轮补上了**写侧**（`materialize`：`document_acl` 的唯一生产者）。在那之前这张表全仓
零写入点，所以生产里的 EMBED 作业必然在 `read_acl_index_state` 报 409「没有物化主体」——
那不是 embedding 坏了，是权限链断在这一格。读写两侧的失败方向刻意相反（读侧宁可炸也不少刷
一条主体，写侧宁可多删一行也不留没人认领的旧主体），理由见 `materialize` 的模块 docstring，
别把其中一侧「顺手对齐」成另一侧。

P6 第三轮步 Q 补上**授权写侧**（`grants`：`acl_grant` 的第一个生产者）。它是本包**唯一不在下面
re-export 清单里的模块**，这不是漏写：`grants` 顶层 import `kb.workers.dispatch`（同事务派发
`ACL_RECOMPUTE`），而 `dispatch` 顶层 import 本包的 `AclTrigger / dedupe_key / enqueues_job /
plan_for`。把 `grants` 再挂进 `__init__`，那条 import 链就成了环。坏的位置**取决于插在哪儿**，
两种都在 2026-12-13 复现过（改回后两条 `import` 通路各退 0）：

- 按字母序插在既有 import 块里 → 装应用当场失败：`ImportError: cannot import name 'AclTrigger'
  from partially initialized module 'kb.services.acl'`。这种至少是响的。
- 追加在文件末尾 → `import kb.main` **仍然是绿的**，只有先 import `kb.workers.dispatch` 的通路报
  `cannot import name 'dispatch_acl_change' from partially initialized module`。这种才是要挡的：
  「这次改动有没有坏」变成取决于测试收集的先后，而不是链路本身。

所以用 `grants` 的一律走全路径 `from kb.services.acl.grants import …`，
`tests/test_acl_layer_boundaries.py::test_the_acl_package_does_not_reexport_the_grants_module`
按 AST 钉着这条（两种插法都红，已变异复验）。
"""

from .index_state import AclIndexState, acl_version_of, read_acl_index_state
from .materialize import Materialization, materialize_document_acl
from .principals import (
    NO_PRINCIPAL_REASON,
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
    "NO_PRINCIPAL_REASON",
    "PLAN_TABLE",
    "AclEntry",
    "AclIndexState",
    "AclTrigger",
    "CacheScope",
    "DocumentAclInput",
    "Materialization",
    "RecomputePlan",
    "acl_version_of",
    "dedupe_key",
    "effective_document_principals",
    "enqueues_job",
    "event_type_for",
    "index_rewriting_triggers",
    "materialize_document_acl",
    "needs_index_rewrite",
    "parse_principal_ref",
    "plan_for",
    "principal_ref",
    "read_acl_index_state",
    "user_principal_refs",
]
