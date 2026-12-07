"""触发点到重算计划的映射断言。

这个文件的价值不在行数，而在钉住三件容易写错、且写错以后不报错的事：

1. 新增 AclTrigger 必须同时补计划（穷尽性断言），否则 plan_for 在运行期才炸；
2. 组织树事件**绝不**触碰两个存储——判错一次的代价是每天通讯录同步重写整个向量库；
3. 判定侧（principals）与计划侧（recompute）的分类不许分叉，两处各说一套就是漏重算。

另外钉住 dedupe_key 的批次维度：outbox 的唯一约束是永久的，键里少了批次标识
会让「第二次收权」被当成重复事件丢弃，向量库停在前一轮的可见状态。
"""

from __future__ import annotations

import dataclasses

import pytest

from kb.db.models.job import OutboxEvent
from kb.services.acl.principals import (
    INDEX_REWRITING_TRIGGERS,
    AclTrigger,
    needs_index_rewrite,
)
from kb.services.acl.recompute import (
    DEDUPE_KEY_MAX_LENGTH,
    PLAN_TABLE,
    TOPIC_ACL_CHANGED,
    TOPIC_INDEX_DOCUMENTS,
    TOPIC_PRINCIPALS_STALE,
    CacheScope,
    dedupe_key,
    enqueues_job,
    event_type_for,
    index_rewriting_triggers,
    plan_for,
)

#: 只改「谁能算进来」，不改文档上挂的符号引用
ORG_TRIGGERS = (
    AclTrigger.DEPARTMENT_MOVED,
    AclTrigger.USER_MEMBERSHIP_CHANGED,
    AclTrigger.LABEL_MEMBERSHIP_CHANGED,
    AclTrigger.USER_LEFT,
)
#: 文档侧事实变了，索引必须跟着变
DOCUMENT_TRIGGERS = (
    AclTrigger.DOCUMENT_LEVEL_CHANGED,
    AclTrigger.DOCUMENT_OWNER_DEPT_CHANGED,
    AclTrigger.GRANT_ADDED,
    AclTrigger.GRANT_REVOKED,
    AclTrigger.VERSION_ACTIVATED,
)


def test_plan_table_covers_every_trigger_and_nothing_else() -> None:
    """漏配是运行期 ValueError，这里提前到测试期。"""
    assert set(PLAN_TABLE) == set(AclTrigger)


def test_plan_records_its_own_trigger() -> None:
    """表驱动最容易复制粘贴出错的一处：trigger 字段与键不一致。"""
    mismatched = [
        f"{trigger.value}->{plan.trigger.value}"
        for trigger, plan in PLAN_TABLE.items()
        if plan.trigger is not trigger
    ]

    assert mismatched == []


@pytest.mark.parametrize("trigger", ORG_TRIGGERS)
def test_org_events_touch_neither_store(trigger: AclTrigger) -> None:
    """document_acl 存符号引用，用户侧查询期展开闭包，组织树变动不该改索引。"""
    plan = plan_for(trigger)

    assert plan.rewrite_document_acl is False
    assert plan.sync_index is False
    assert plan.touches_stores is False


@pytest.mark.parametrize("trigger", ORG_TRIGGERS)
def test_org_events_bypass_the_job_queue(trigger: AclTrigger) -> None:
    """缓存失效必须即时生效；排队会让收权窗口拉长到 worker 轮询间隔。"""
    assert enqueues_job(trigger) is False
    assert plan_for(trigger).job_kind is None


@pytest.mark.parametrize("trigger", ORG_TRIGGERS)
def test_org_events_broadcast_stale_principals(trigger: AclTrigger) -> None:
    """不广播就没人清缓存，收权只在进程重启后才生效。"""
    assert plan_for(trigger).outbox_topic == TOPIC_PRINCIPALS_STALE


@pytest.mark.parametrize("trigger", DOCUMENT_TRIGGERS)
def test_document_events_always_sync_index(trigger: AclTrigger) -> None:
    assert plan_for(trigger).sync_index is True


@pytest.mark.parametrize(
    "trigger",
    [
        AclTrigger.DOCUMENT_LEVEL_CHANGED,
        AclTrigger.DOCUMENT_OWNER_DEPT_CHANGED,
        AclTrigger.GRANT_ADDED,
        AclTrigger.GRANT_REVOKED,
    ],
)
def test_membership_changing_events_rewrite_materialized_acl(trigger: AclTrigger) -> None:
    plan = plan_for(trigger)

    assert plan.rewrite_document_acl is True
    assert plan.outbox_topic == TOPIC_ACL_CHANGED
    assert plan.job_kind.value == "acl_recompute"


def test_version_activation_syncs_index_without_rewriting_acl() -> None:
    """版本切换改的是「哪些行对外生效」，主体集合本身没变。

    判成重写的后果：每次重新导入都会重算一遍 document_acl，把 GRANT 来源的
    显式授权按当前档位重刷，管理员单开的那条形同被撤销。
    """
    plan = plan_for(AclTrigger.VERSION_ACTIVATED)

    assert plan.rewrite_document_acl is False
    assert plan.sync_index is True
    assert plan.outbox_topic == TOPIC_INDEX_DOCUMENTS


def test_store_writes_and_cache_invalidation_are_exclusive() -> None:
    """一条事件只走一类路径。同时两类说明分类没想清楚，只碰缓存却标了重写更危险。"""
    ambiguous = [
        trigger.value
        for trigger, plan in PLAN_TABLE.items()
        if plan.touches_stores == (plan.cache_scope is not CacheScope.NONE)
    ]

    assert ambiguous == []


def test_departure_invalidates_the_whole_tenant_cache() -> None:
    """离职宁可粗粒度整体失效，也不要「漏掉某个人」这种不可复现的收权失败。"""
    assert plan_for(AclTrigger.USER_LEFT).cache_scope is CacheScope.TENANT_ALL


def test_every_trigger_has_an_outbox_topic() -> None:
    """topic 为空等于事件静默丢失，检索侧会继续用旧主体集合。"""
    missing = sorted(trigger.value for trigger, plan in PLAN_TABLE.items() if not plan.outbox_topic)

    assert missing == []


def test_topics_are_the_declared_three() -> None:
    used = {plan.outbox_topic for plan in PLAN_TABLE.values()}

    assert used == {TOPIC_ACL_CHANGED, TOPIC_INDEX_DOCUMENTS, TOPIC_PRINCIPALS_STALE}


def test_plan_side_agrees_with_judgement_side() -> None:
    """双向断言：分类表说会重写，计划表就得真的重算，反之亦然。"""
    assert index_rewriting_triggers() == INDEX_REWRITING_TRIGGERS


@pytest.mark.parametrize("trigger", list(AclTrigger))
def test_needs_index_rewrite_matches_the_plan(trigger: AclTrigger) -> None:
    assert needs_index_rewrite(trigger) is plan_for(trigger).touches_stores


def test_plan_for_rejects_unconfigured_trigger() -> None:
    with pytest.raises(ValueError, match="未定义重算计划"):
        plan_for("totally_unknown_trigger")  # type: ignore[arg-type]


def test_plans_are_frozen() -> None:
    plan = plan_for(AclTrigger.GRANT_ADDED)

    with pytest.raises(dataclasses.FrozenInstanceError):
        plan.sync_index = False  # type: ignore[misc]


def test_dedupe_key_collapses_within_one_batch() -> None:
    """一次导入产生 acl_level + 多条 grant 变更，应当只重算一次。"""
    first = dedupe_key(AclTrigger.GRANT_ADDED, 42, batch="run-7")
    second = dedupe_key(AclTrigger.GRANT_ADDED, 42, batch="run-7")

    assert first == second


def test_dedupe_key_separates_batches() -> None:
    """唯一约束是永久的：不带批次，第二轮收权会被当成重复事件丢弃。"""
    earlier = dedupe_key(AclTrigger.GRANT_REVOKED, 42, batch="run-7")
    later = dedupe_key(AclTrigger.GRANT_REVOKED, 42, batch="run-9")

    assert earlier != later


@pytest.mark.parametrize("trigger", list(AclTrigger))
def test_dedupe_key_carries_trigger_document_and_batch(trigger: AclTrigger) -> None:
    """三个维度都得在键里，少一个就会把不该折叠的事件折叠掉。"""
    key = dedupe_key(trigger, 42, batch="run-7")

    assert key == f"acl_recompute:{trigger.value}:42:run-7"
    assert key != dedupe_key(trigger, 43, batch="run-7")
    for other in AclTrigger:
        if other is not trigger:
            assert key != dedupe_key(other, 42, batch="run-7")


def test_dedupe_key_trims_batch_token() -> None:
    assert dedupe_key(AclTrigger.GRANT_ADDED, 1, batch=" run-7 ") == dedupe_key(
        AclTrigger.GRANT_ADDED, 1, batch="run-7"
    )


@pytest.mark.parametrize(
    "batch",
    ["", "   ", 'run"7', "run 7", "run;drop", "run-7" + "x" * 64, "批次一"],
)
def test_dedupe_key_rejects_unsafe_batch_tokens(batch: str) -> None:
    """批次标识常来自外部回调，它进的是唯一索引，不能原样拼接。"""
    with pytest.raises(ValueError, match="batch"):
        dedupe_key(AclTrigger.GRANT_ADDED, 42, batch=batch)


@pytest.mark.parametrize("document_id", [0, -1, -9223372036854775808])
def test_dedupe_key_rejects_non_positive_document(document_id: int) -> None:
    with pytest.raises(ValueError, match="document_id"):
        dedupe_key(AclTrigger.GRANT_ADDED, document_id, batch="run-7")


def test_dedupe_key_width_matches_the_column() -> None:
    """键拼在应用侧，列宽定义在模型侧，两处口径必须一致。"""
    length = OutboxEvent.__table__.columns["dedupe_key"].type.length

    assert length == DEDUPE_KEY_MAX_LENGTH


def test_worst_case_key_still_fits_the_column() -> None:
    """最长触发点名 + BIGINT 上限 + 最长合法批次，仍要在 128 以内，否则入队直接报错。"""
    longest = max(AclTrigger, key=lambda trigger: len(trigger.value))
    key = dedupe_key(longest, 9_223_372_036_854_775_807, batch="x" * 64)

    assert len(key) <= DEDUPE_KEY_MAX_LENGTH


@pytest.mark.parametrize("trigger", list(AclTrigger))
def test_event_type_is_the_trigger_value_within_column_width(trigger: AclTrigger) -> None:
    """消费侧按 event_type 分支，命名分叉就是漏事件。"""
    assert event_type_for(trigger) == trigger.value
    assert len(event_type_for(trigger)) <= OutboxEvent.__table__.columns["event_type"].type.length
