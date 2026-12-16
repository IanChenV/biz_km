"""模型注册入口。Alembic autogenerate 依赖此处导入全部模型模块。

顺序无关，但任何新模型都必须在此登记，否则 autogenerate 会把它当成
「数据库里多出来的表」并生成 DROP TABLE。
"""

from __future__ import annotations

from .acl import (
    EVERYONE_REF,
    PRINCIPAL_REF_MAX_LENGTH,
    AclGrant,
    DocumentAcl,
    Label,
    LabelAssignment,
)
from .audit import ACTION_MAX_LENGTH, IP_MAX_LENGTH, AuditLog
from .auth import (
    CSRF_TOKEN_MAX_LENGTH,
    PASSWORD_HASH_MAX_LENGTH,
    REVOKE_DEPARTED,
    REVOKE_DISABLED,
    REVOKE_LOGOUT,
    REVOKE_REASON_MAX_LENGTH,
    REVOKE_REASONS,
    TOKEN_DIGEST_MAX_LENGTH,
    UserSession,
)
from .common import (
    OwnedMixin,
    SoftDeleteMixin,
    TenantMixin,
    TimestampMixin,
    utc_now,
)
from .content import (
    Chunk,
    Document,
    DocumentVersion,
    KnowledgeBase,
    ModelProfileRecord,
)
from .enums import (
    AclLevel,
    AclSource,
    ChunkKind,
    DocumentSource,
    DocumentStatus,
    FeedbackTriage,
    FeedbackVote,
    JobKind,
    JobStatus,
    KnowledgeBaseStatus,
    MessageRole,
    OutboxStatus,
    PrincipalType,
    TenantStatus,
    UserRole,
    UserStatus,
    VersionStatus,
)
from .identity import (
    Department,
    DepartmentClosure,
    DepartmentMembership,
    Tenant,
    User,
)
from .job import CLAIM_TIMEOUT_SECONDS, DEFAULT_MAX_ATTEMPTS, IngestJob, OutboxEvent
from .qa import COMMENT_MAX_LENGTH, Feedback, QaMessage, QaSession

__all__ = [
    "ACTION_MAX_LENGTH",
    "CLAIM_TIMEOUT_SECONDS",
    "COMMENT_MAX_LENGTH",
    "CSRF_TOKEN_MAX_LENGTH",
    "DEFAULT_MAX_ATTEMPTS",
    "EVERYONE_REF",
    "IP_MAX_LENGTH",
    "PASSWORD_HASH_MAX_LENGTH",
    "PRINCIPAL_REF_MAX_LENGTH",
    "REVOKE_DEPARTED",
    "REVOKE_DISABLED",
    "REVOKE_LOGOUT",
    "REVOKE_REASONS",
    "REVOKE_REASON_MAX_LENGTH",
    "TOKEN_DIGEST_MAX_LENGTH",
    "AclGrant",
    "AclLevel",
    "AclSource",
    "AuditLog",
    "Chunk",
    "ChunkKind",
    "Department",
    "DepartmentClosure",
    "DepartmentMembership",
    "Document",
    "DocumentAcl",
    "DocumentSource",
    "DocumentStatus",
    "DocumentVersion",
    "Feedback",
    "FeedbackTriage",
    "FeedbackVote",
    "IngestJob",
    "JobKind",
    "JobStatus",
    "KnowledgeBase",
    "KnowledgeBaseStatus",
    "Label",
    "LabelAssignment",
    "MessageRole",
    "ModelProfileRecord",
    "OutboxEvent",
    "OutboxStatus",
    "OwnedMixin",
    "PrincipalType",
    "QaMessage",
    "QaSession",
    "SoftDeleteMixin",
    "Tenant",
    "TenantMixin",
    "TenantStatus",
    "TimestampMixin",
    "User",
    "UserRole",
    "UserSession",
    "UserStatus",
    "VersionStatus",
    "utc_now",
]
