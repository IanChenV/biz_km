"""任务、会话、反馈、审计四张表的形状与边界。

重点测三件事：队列表的索引形状（缺索引表现为「莫名变慢」）、
唯一约束里 NULL 的语义差异（企微会话键 vs 全员可见占位）、
以及审计表「改不掉、删不净」。
"""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import UniqueConstraint, select, text
from sqlalchemy.exc import IntegrityError

from factories import make_document, make_kb, make_tenant, make_user, make_version
from kb.db.models import (
    DEFAULT_MAX_ATTEMPTS,
    AuditLog,
    Feedback,
    IngestJob,
    OutboxEvent,
    QaMessage,
    QaSession,
)
from kb.db.models.enums import (
    FeedbackTriage,
    FeedbackVote,
    JobKind,
    JobStatus,
    MessageRole,
    OutboxStatus,
    SessionChannel,
)


def _index_columns(table, name):  # type: ignore[no-untyped-def]
    return [col.name for col in next(ix for ix in table.indexes if ix.name == name).columns]


def _job(session, tenant, **kwargs):  # type: ignore[no-untyped-def]
    job = IngestJob(tenant_id=tenant.id, kind=kwargs.pop("kind", JobKind.PARSE).value, **kwargs)
    session.add(job)
    session.flush()
    return job


def _session_row(session, tenant, owner, **kwargs):  # type: ignore[no-untyped-def]
    row = QaSession(tenant_id=tenant.id, owner_id=owner.id, **kwargs)
    session.add(row)
    session.flush()
    return row


def _message(session, tenant, qa, ordinal=0, role=MessageRole.USER):  # type: ignore[no-untyped-def]
    msg = QaMessage(
        tenant_id=tenant.id,
        session_id=qa.id,
        ordinal=ordinal,
        role=role.value,
        content="差旅报销标准是什么？",
    )
    session.add(msg)
    session.flush()
    return msg


def test_ingest_job_defaults(db_session) -> None:
    tenant = make_tenant(db_session)
    job = _job(db_session, tenant)

    assert job.status == JobStatus.PENDING.value
    assert job.attempts == 0
    # 重试上限有唯一出处，worker 与建表不能各写一个数字
    assert job.max_attempts == DEFAULT_MAX_ATTEMPTS
    assert job.payload == {}


def test_queue_claim_indexes_have_expected_shape() -> None:
    assert _index_columns(IngestJob.__table__, "ix_ingest_job_status_run_after") == [
        "status",
        "run_after",
    ]
    assert _index_columns(OutboxEvent.__table__, "ix_outbox_event_status_retry") == [
        "status",
        "next_retry_at",
    ]
    assert _index_columns(OutboxEvent.__table__, "ix_outbox_event_topic_status") == [
        "topic",
        "status",
    ]


def test_job_dedupe_key_is_unique(db_session) -> None:
    tenant = make_tenant(db_session)
    _job(db_session, tenant, dedupe_key="version:1:chunk")

    with pytest.raises(IntegrityError):
        _job(db_session, tenant, dedupe_key="version:1:chunk")


def test_the_same_dedupe_key_across_two_tenants_is_two_rows(db_session) -> None:
    """唯一作用域是 `(tenant_id, dedupe_key)`，这条**不经 helper**直接撞列。

    上一条钉住「同租户仍然撞」，这一条钉住「跨租户不许撞」。后者是 0003 改的那一维：
    写成全库唯一时，A 租户排过的 `parse-1` 会让 B 租户的 INSERT 撞 IntegrityError，
    而 `workers/queue.py` 的前置查询若不带租户谓词就更早出错——返回 A 的那一行。
    放在本文件而不是 worker 用例里，是因为这里失败指向 schema、那里失败指向查询。
    """
    alpha = make_tenant(db_session, "alpha")
    beta = make_tenant(db_session, "beta")
    first = _job(db_session, alpha, dedupe_key="parse-1")
    second = _job(db_session, beta, dedupe_key="parse-1")

    assert second.id != first.id
    assert {first.tenant_id, second.tenant_id} == {alpha.id, beta.id}


def test_outbox_dedupe_key_is_unique_per_tenant_too(db_session) -> None:
    """`outbox_event` 与 `ingest_job` 同一口径：同租户撞、跨租户各一行。

    两张表分开写用例是有意的——它们各自一条独立索引，只修一张的话另一张照样漏。
    """
    alpha = make_tenant(db_session, "alpha")
    beta = make_tenant(db_session, "beta")

    def emit(tenant) -> int:  # type: ignore[no-untyped-def]
        row = OutboxEvent(
            tenant_id=tenant.id,
            topic="chunk.changed",
            event_type="upsert",
            dedupe_key="acl-42",
            status=OutboxStatus.PENDING.value,
        )
        db_session.add(row)
        db_session.flush()
        return row.id

    emit(alpha)
    # 先证跨租户共存，再证同租户相撞：反过来写的话那次 IntegrityError 会把外层事务里的
    # alpha 行一起回滚掉，「共存」就只剩个空壳断言
    assert emit(beta) > 0
    with pytest.raises(IntegrityError):
        emit(alpha)
    db_session.rollback()


def test_dedupe_unique_is_declared_as_a_composite_constraint() -> None:
    """把「唯一键带 tenant_id」写成声明层的字面量，而不只靠 INSERT 行为反推。

    行为用例挡得住「改成全库唯一」，挡不住「全库唯一和复合唯一**同时留着**」——
    那种写法两条索引都在，先撞上的是全局那条，行为上仍是跨租户报错。所以这里核对的
    是整张表的唯一约束**集合**：一张表恰好一条，列序就是 `(tenant_id, dedupe_key)`。
    MySQL 上 UNIQUE 约束就是 UNIQUE 索引（`sqlalchemy/dialects/mysql/base.py:2318`），
    没有第二条同义索引可留。

    变异试验（2026-12-08）：在 `dedupe_key` 上**同时**留一个 `unique=True`（复合约束不动），
    本文件两条 + `test_workers_claim.py` 那条 + 迁移门禁一起红，没有一条是空转的。
    """
    expected = {
        IngestJob: "uq_ingest_job_tenant_dedupe_key",
        OutboxEvent: "uq_outbox_event_tenant_dedupe_key",
    }
    for model, name in expected.items():
        unique = {
            constraint.name: tuple(column.name for column in constraint.columns)
            for constraint in model.__table__.constraints
            if isinstance(constraint, UniqueConstraint)
        }
        assert unique == {name: ("tenant_id", "dedupe_key")}


def test_job_targets_are_optional_but_validated(db_session) -> None:
    """REINDEX_ALL 不挂文档；挂了就必须存在，否则 worker 会空转。"""
    tenant = make_tenant(db_session)
    _job(db_session, tenant, kind=JobKind.REINDEX_ALL)

    with pytest.raises(IntegrityError):
        _job(db_session, tenant, document_id=999)


def test_document_deletion_keeps_job_and_nulls_pointer(db_session) -> None:
    """失败导入的任务记录要留得下来，否则「为什么没入库」无从查起。"""
    tenant = make_tenant(db_session)
    kb = make_kb(db_session, tenant, "hr")
    document = make_document(db_session, tenant, kb)
    version = make_version(db_session, tenant, document, 1)
    job = _job(db_session, tenant, document_id=document.id, version_id=version.id)
    job_id = job.id
    db_session.commit()

    db_session.execute(text("DELETE FROM document WHERE id = :id"), {"id": document.id})
    db_session.commit()
    db_session.refresh(job)

    stored = db_session.get(IngestJob, job_id)
    assert stored is not None
    assert stored.document_id is None
    assert stored.version_id is None


def test_outbox_defaults_to_pending(db_session) -> None:
    tenant = make_tenant(db_session)
    event = OutboxEvent(
        tenant_id=tenant.id,
        topic="index.documents",
        event_type="document.indexed",
        payload={"document_id": 1},
    )
    db_session.add(event)
    db_session.commit()

    assert event.status == OutboxStatus.PENDING.value
    assert event.published_at is None
    assert event.payload == {"document_id": 1}


def test_web_sessions_may_have_null_external_key(db_session) -> None:
    """NULL 不参与唯一比较，正好适配「网页会话没有外部键」；

    这与 everyone 主体必须用 '*' 占位是相反的判断——那边需要「同一条只能有一次」。
    """
    tenant = make_tenant(db_session)
    owner = make_user(db_session, tenant, "u1")

    _session_row(db_session, tenant, owner, external_key=None)
    _session_row(db_session, tenant, owner, external_key=None)
    db_session.flush()

    with pytest.raises(IntegrityError):
        _session_row(db_session, tenant, owner, external_key="wecom:conv-1")
        _session_row(db_session, tenant, owner, external_key="wecom:conv-1")
        db_session.flush()


def test_session_defaults_to_web_channel_and_open(db_session) -> None:
    tenant = make_tenant(db_session)
    owner = make_user(db_session, tenant, "u1")
    qa = _session_row(db_session, tenant, owner)

    assert qa.channel == SessionChannel.WEB.value
    assert qa.is_closed is False
    assert qa.kb_ids == []


def test_message_ordinal_is_unique_per_session(db_session) -> None:
    tenant = make_tenant(db_session)
    owner = make_user(db_session, tenant, "u1")
    qa = _session_row(db_session, tenant, owner)
    _message(db_session, tenant, qa, 0)

    with pytest.raises(IntegrityError):
        _message(db_session, tenant, qa, 0)


def test_degraded_answer_records_both_models(db_session) -> None:
    """降级不静默：请求的模型与实际出图的模型都要能查出来。"""
    tenant = make_tenant(db_session)
    owner = make_user(db_session, tenant, "u1")
    qa = _session_row(db_session, tenant, owner)
    asked = _message(db_session, tenant, qa, 0)
    answered = _message(db_session, tenant, qa, 1, role=MessageRole.ASSISTANT)
    answered.requested_model = "qwen-max"
    answered.model = "qwen-plus"
    answered.is_degraded = True
    answered.citations = [{"chunk_id": 7, "document_id": 3}]
    db_session.commit()

    assert asked.model is None and asked.is_degraded is False
    assert (answered.requested_model, answered.model) == ("qwen-max", "qwen-plus")
    assert answered.citations[0]["chunk_id"] == 7


def test_session_deletion_cascades_messages(db_session) -> None:
    tenant = make_tenant(db_session)
    owner = make_user(db_session, tenant, "u1")
    qa = _session_row(db_session, tenant, owner)
    _message(db_session, tenant, qa, 0)
    _message(db_session, tenant, qa, 1, role=MessageRole.ASSISTANT)
    db_session.commit()
    qa_id = qa.id

    db_session.execute(text("DELETE FROM qa_session WHERE id = :id"), {"id": qa_id})
    db_session.commit()

    assert db_session.execute(select(QaMessage)).scalars().all() == []


def test_feedback_is_one_vote_per_voter(db_session) -> None:
    tenant = make_tenant(db_session)
    owner = make_user(db_session, tenant, "u1")
    other = make_user(db_session, tenant, "u2")
    qa = _session_row(db_session, tenant, owner)
    msg = _message(db_session, tenant, qa, 1, role=MessageRole.ASSISTANT)

    db_session.add(
        Feedback(
            tenant_id=tenant.id,
            message_id=msg.id,
            voter_id=owner.id,
            vote=FeedbackVote.DOWN.value,
            comment="引用对不上",
        )
    )
    db_session.flush()

    # 换人投票合法
    db_session.add(
        Feedback(
            tenant_id=tenant.id, message_id=msg.id, voter_id=other.id, vote=FeedbackVote.UP.value
        )
    )
    db_session.flush()

    db_session.add(
        Feedback(
            tenant_id=tenant.id, message_id=msg.id, voter_id=owner.id, vote=FeedbackVote.UP.value
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_feedback_requires_real_voter(db_session) -> None:
    """刷票防线：投票人必须是通讯录里的人，匿名反馈不进评测集。"""
    tenant = make_tenant(db_session)
    owner = make_user(db_session, tenant, "u1")
    qa = _session_row(db_session, tenant, owner)
    msg = _message(db_session, tenant, qa, 1, role=MessageRole.ASSISTANT)

    db_session.add(
        Feedback(tenant_id=tenant.id, message_id=msg.id, voter_id=999, vote=FeedbackVote.UP.value)
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_feedback_triage_defaults_to_new(db_session) -> None:
    tenant = make_tenant(db_session)
    owner = make_user(db_session, tenant, "u1")
    qa = _session_row(db_session, tenant, owner)
    msg = _message(db_session, tenant, qa, 1, role=MessageRole.ASSISTANT)
    feedback = Feedback(
        tenant_id=tenant.id, message_id=msg.id, voter_id=owner.id, vote=FeedbackVote.DOWN.value
    )
    db_session.add(feedback)
    db_session.commit()

    assert feedback.triage == FeedbackTriage.NEW.value
    assert feedback.triaged_by is None


def test_audit_log_has_no_mutation_or_soft_delete_path() -> None:
    columns = set(AuditLog.__table__.c.keys())

    assert "updated_at" not in columns
    assert "deleted_at" not in columns
    assert "created_at" in columns


def test_audit_row_survives_missing_target(db_session) -> None:
    """被审计对象可以不存在：删掉文档不能顺手删掉「谁删的」这条证据。"""
    tenant = make_tenant(db_session)
    actor = make_user(db_session, tenant, "admin")

    db_session.add(
        AuditLog(
            tenant_id=tenant.id,
            actor_id=actor.id,
            action="document.delete",
            target_type="document",
            target_id="12345",
            detail={"title": "报销制度"},
            request_id="req-1",
            ip="203.0.113.9",
        )
    )
    db_session.commit()

    stored = db_session.execute(select(AuditLog)).scalars().one()
    assert isinstance(stored.created_at, datetime)
    assert stored.detail == {"title": "报销制度"}

    db_session.execute(text("DELETE FROM user WHERE id = :id"), {"id": actor.id})
    db_session.commit()
    db_session.refresh(stored)
    assert stored.actor_id is None
    assert db_session.execute(select(AuditLog)).scalars().all() != []


def test_audit_compliance_query_is_indexed() -> None:
    assert _index_columns(AuditLog.__table__, "ix_audit_log_tenant_created_at") == [
        "tenant_id",
        "created_at",
    ]
    assert _index_columns(AuditLog.__table__, "ix_audit_log_target") == ["target_type", "target_id"]
