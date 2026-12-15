"""权限触发点到「作业 / 事件 / 缓存失效」的映射。

调用链只有一处判定：入口事件 → plan_for() → worker。业务代码不许自己判断
「这次要不要重算」，否则就会重新出现「同一个权限在多处拼装」的问题。

分成三个输出而不是一个布尔，是因为代价差别很大：

- `rewrite_document_acl`：重写 MySQL 物化表（`materialize_document_acl` 按 (主体类型,
  主体标识) 对齐重建，删除谓词**不看 source**），随后要同步向量库。
- `sync_index`：只动 Milvus 的行（版本切换、删除文档），主体集合本身没变。
- `invalidate`：只让查询期的用户主体缓存失效，**两个存储都不碰**。

组织树变动（部门移动、人员调岗、标签改归属、离职）全部落在第三类：
document_acl 存的是符号引用 `department:12`，用户侧在查询时展开闭包，
所以一次部门迁移不该引起 Milvus 重写。把它们误判成第一类的后果是——
一次批量名册变更就要重写整个向量库。
（2026-12-15 之前这一句的主语是「每天通讯录同步」，那一族随三家 IM 整族作废；
换了主语，判据没换——自建名册下「管理员一次挪一棵子树」照样落第三类，
误判成第一类的代价照样按变更的批量放大。）
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from kb.db.models.enums import JobKind
from kb.services.acl.principals import AclTrigger

TOPIC_INDEX_DOCUMENTS = "index.documents"
TOPIC_ACL_CHANGED = "acl.changed"
TOPIC_PRINCIPALS_STALE = "acl.principals_stale"

#: outbox_event / ingest_job 的 dedupe_key 列宽，两侧共用一个口径
DEDUPE_KEY_MAX_LENGTH = 128
#: 批次标识由调用方给，形状不可信（2026-12-15 之前这里点名的是「外部回调（企微事件 id 等）」，
#: 回调一族随三家 IM 整族作废；今天两个生产调用方传的是可复算串，日后名册写端未必是），
#: 限定字符集以免把键拼成不可读的碎片，也避免把外部内容原样塞进唯一索引
_BATCH_PATTERN = re.compile(r"[A-Za-z0-9._:-]{1,64}")


class CacheScope(StrEnum):
    """需要失效的主体缓存范围。粒度越粗，下一次检索越慢，但不会算错。"""

    NONE = "none"
    SINGLE_USER = "single_user"
    DEPARTMENT_SUBTREE = "department_subtree"
    LABEL_HOLDERS = "label_holders"
    TENANT_ALL = "tenant_all"


@dataclass(frozen=True)
class RecomputePlan:
    trigger: AclTrigger
    rewrite_document_acl: bool
    sync_index: bool
    cache_scope: CacheScope
    job_kind: JobKind | None
    outbox_topic: str | None

    @property
    def touches_stores(self) -> bool:
        return self.rewrite_document_acl or self.sync_index


def _document_plan(
    trigger: AclTrigger,
    *,
    rewrite: bool,
    sync: bool,
    topic: str,
) -> RecomputePlan:
    return RecomputePlan(
        trigger=trigger,
        rewrite_document_acl=rewrite,
        sync_index=sync,
        cache_scope=CacheScope.NONE,
        job_kind=JobKind.ACL_RECOMPUTE,
        outbox_topic=topic,
    )


#: 表驱动，便于穷尽性测试；新增触发点必须在这里补一行，否则 plan_for 直接报错
PLAN_TABLE: dict[AclTrigger, RecomputePlan] = {
    AclTrigger.DOCUMENT_LEVEL_CHANGED: _document_plan(
        AclTrigger.DOCUMENT_LEVEL_CHANGED, rewrite=True, sync=True, topic=TOPIC_ACL_CHANGED
    ),
    AclTrigger.DOCUMENT_OWNER_DEPT_CHANGED: _document_plan(
        AclTrigger.DOCUMENT_OWNER_DEPT_CHANGED, rewrite=True, sync=True, topic=TOPIC_ACL_CHANGED
    ),
    AclTrigger.GRANT_ADDED: _document_plan(
        AclTrigger.GRANT_ADDED, rewrite=True, sync=True, topic=TOPIC_ACL_CHANGED
    ),
    AclTrigger.GRANT_REVOKED: _document_plan(
        AclTrigger.GRANT_REVOKED, rewrite=True, sync=True, topic=TOPIC_ACL_CHANGED
    ),
    # 版本切换改的是「哪些行对外生效」，主体集合没变，因此不重写 document_acl
    AclTrigger.VERSION_ACTIVATED: _document_plan(
        AclTrigger.VERSION_ACTIVATED, rewrite=False, sync=True, topic=TOPIC_INDEX_DOCUMENTS
    ),
    AclTrigger.DEPARTMENT_MOVED: RecomputePlan(
        AclTrigger.DEPARTMENT_MOVED,
        rewrite_document_acl=False,
        sync_index=False,
        cache_scope=CacheScope.DEPARTMENT_SUBTREE,
        job_kind=None,
        outbox_topic=TOPIC_PRINCIPALS_STALE,
    ),
    AclTrigger.USER_MEMBERSHIP_CHANGED: RecomputePlan(
        AclTrigger.USER_MEMBERSHIP_CHANGED,
        rewrite_document_acl=False,
        sync_index=False,
        cache_scope=CacheScope.SINGLE_USER,
        job_kind=None,
        outbox_topic=TOPIC_PRINCIPALS_STALE,
    ),
    AclTrigger.LABEL_MEMBERSHIP_CHANGED: RecomputePlan(
        AclTrigger.LABEL_MEMBERSHIP_CHANGED,
        rewrite_document_acl=False,
        sync_index=False,
        cache_scope=CacheScope.LABEL_HOLDERS,
        job_kind=None,
        outbox_topic=TOPIC_PRINCIPALS_STALE,
    ),
    # 离职：用户侧主体自然消失，不需要重写任何文档授权；
    # 缓存按租户整体失效，避免「漏了某个人的缓存」这种不可复现的收权失败
    AclTrigger.USER_LEFT: RecomputePlan(
        AclTrigger.USER_LEFT,
        rewrite_document_acl=False,
        sync_index=False,
        cache_scope=CacheScope.TENANT_ALL,
        job_kind=None,
        outbox_topic=TOPIC_PRINCIPALS_STALE,
    ),
}


def plan_for(trigger: AclTrigger) -> RecomputePlan:
    try:
        return PLAN_TABLE[trigger]
    except KeyError as exc:  # 漏配触发点时的显式失败，见 test_acl_recompute
        raise ValueError(f"未定义重算计划的触发点：{trigger!r}") from exc


def dedupe_key(trigger: AclTrigger, document_id: int, *, batch: str) -> str:
    """一个 (触发点, 文档, 批次) 对应一个键。

    一次导入会产生 acl_level + 多条 grant 变更，逐条重算等于把同一份主体集合连续写
    Milvus 数次；同批事件共享 batch，因此折叠成一条。

    `batch` 是必需参数，不是可选优化：`outbox_event.dedupe_key` 的唯一约束是**永久**
    的（投递完成只改状态、不删行），键里若只有 (trigger, document)，那么「一周后同一
    文档又收了一次权」会被判成重复事件丢掉，向量库停在上一轮「还能看见」的状态——
    收权静默失效，正是最难查的那类越权。批次标识只要求「同批内稳定、跨批不同」，
    uuid、可复算的业务坐标（今天两处生产派发点是 `intake:{version_id}` 与 `grant:{grant_id}`）
    都可以。2026-12-15 之前这里举的是「企微事件 id」与「通讯录同步批次 id」，两样都随三家 IM
    整族作废，而这条要求本身没变。
    """
    if document_id <= 0:
        raise ValueError(f"document_id 非法：{document_id}")

    token = batch.strip()
    if not _BATCH_PATTERN.fullmatch(token):
        raise ValueError(f"batch 只允许字母、数字与 . _ : -，长度 1-64，收到 {batch!r}")

    key = f"acl_recompute:{trigger.value}:{document_id}:{token}"
    if len(key) > DEDUPE_KEY_MAX_LENGTH:
        raise ValueError(f"dedupe_key 长度 {len(key)} 超过列宽 {DEDUPE_KEY_MAX_LENGTH}")
    return key


def event_type_for(trigger: AclTrigger) -> str:
    """outbox_event.event_type 的取值。

    与 topic 分开是因为 topic 是「谁消费」，event_type 是「发生了什么」。
    放在这里是为了让调用点不必自己再造一套命名——事件名分叉后，消费侧的分支
    就会开始漏事件，而漏的那条通常是收权。
    """
    value = trigger.value
    if len(value) > 64:  # event_type 列宽
        raise ValueError(f"event_type 超长（>64）：{value!r}")
    return value


def enqueues_job(trigger: AclTrigger) -> bool:
    """该触发点是否需要落一条 ingest_job。

    只碰缓存的事件不该进任务队列：它们必须即时生效，排队反而会拉长收权窗口。
    """
    return plan_for(trigger).job_kind is not None


def index_rewriting_triggers() -> frozenset[AclTrigger]:
    """从计划表反推「会重写 document_acl」的触发点集合。

    与 principals 侧的 INDEX_REWRITING_TRIGGERS 做双向断言（见测试），
    避免「分类表说要不要重算，计划表说做别的」这种分裂。
    """
    return frozenset(
        trigger
        for trigger, plan in PLAN_TABLE.items()
        if plan.rewrite_document_acl or plan.sync_index
    )


__all__ = [
    "DEDUPE_KEY_MAX_LENGTH",
    "PLAN_TABLE",
    "TOPIC_ACL_CHANGED",
    "TOPIC_INDEX_DOCUMENTS",
    "TOPIC_PRINCIPALS_STALE",
    "CacheScope",
    "RecomputePlan",
    "dedupe_key",
    "enqueues_job",
    "event_type_for",
    "index_rewriting_triggers",
    "plan_for",
]
