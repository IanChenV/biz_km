"""initial schema：P1 数据模型层的全部 21 张表

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-07

生成与校验口径（不是「autogenerate 出来就没看过」）：
1. ops 由 metadata 直接渲染（对空的内存 SQLite 跑 autogenerate，不反射任何库），
   所以 `with_variant` / `mysql.DATETIME(fsp=6)` / 表参数 / 唯一的 CHECK 约束全部保留；
   渲染挂的是 MySQL 方言——默认方言会把 ENUM 写成 VARCHAR、丢掉 AUTO_INCREMENT；
2. 与模型的一致性由 tests/test_migrations.py 离线比对：模型侧 mock engine 编译出的
   MySQL DDL 序列，对上本文件 `alembic upgrade head --sql` 的输出，归一化后逐语句等价
   （建表选项的书写差异与 CREATE TABLE 内约束的书写顺序除外，两边语义相同）；
3. 两处手改，autogenerate 都做不到，且都是静默失效：
   - upgrade 末尾补 `op.create_foreign_key('fk_document_current_version', ...)`。
     document ↔ document_version 是环，document 侧声明为 use_alter；而 op.create_table
     会把 use_alter 约束后置给 metadata 收尾，迁移没有这一层，**离线 SQL 里只剩列、
     没有外键**（比对第一次跑出来就是这条）。补在全部建表之后。
   - downgrade 先 `drop_constraint` 再删 document_version，否则 InnoDB 报 3730
     （被引用的表不能先删）；反向顺序只反转 ops，不认识环形依赖。
4. **未在真实 MySQL 上验证**：本机 Docker Hub 不可达，`upgrade`/`downgrade` 的实际
   执行、`DATETIME(6) DEFAULT (now())` 的接受度、utf8mb4_0900_ai_ci 落库、
   ENUM 与 CHECK 在 information_schema 里的形态，仍需在 docker/mysql.yml 上复核。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import mysql

from alembic import op

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('department',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('external_dept_id', sa.BigInteger(), nullable=False, comment='通讯录侧部门 ID；企微/钉钉根部门为 1，飞书为 0'),
    sa.Column('parent_id', sa.BigInteger(), nullable=True),
    sa.Column('name', sa.String(length=128), nullable=False),
    sa.Column('level', sa.Integer(), nullable=False),
    sa.Column('sort_order', sa.Integer(), nullable=False),
    sa.Column('is_partial', sa.Boolean(), nullable=False, comment='该子树是否因授权范围不全而残缺'),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.Column('deleted_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.ForeignKeyConstraint(['parent_id'], ['department.id'], name=op.f('fk_department_parent_id_department'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_department')),
    sa.UniqueConstraint('tenant_id', 'external_dept_id', name='uq_department_tenant_external'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_department_tenant_id'), 'department', ['tenant_id'], unique=False)
    op.create_table('label',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('name', sa.String(length=64), nullable=False),
    sa.Column('slug', sa.String(length=64), nullable=False),
    sa.Column('description', sa.String(length=255), nullable=True),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.Column('deleted_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_label')),
    sa.UniqueConstraint('tenant_id', 'slug', name='uq_label_tenant_slug'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_label_tenant_id'), 'label', ['tenant_id'], unique=False)
    op.create_table('model_profile',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('profile_id', sa.String(length=64), nullable=False),
    sa.Column('display_name', sa.String(length=128), nullable=False),
    sa.Column('llm_model', sa.String(length=128), nullable=False),
    sa.Column('rerank_model', sa.String(length=128), nullable=False),
    sa.Column('fallback_llm_model', sa.String(length=128), nullable=False),
    sa.Column('temperature', sa.Float(), nullable=False),
    sa.Column('max_output_tokens', sa.Integer(), nullable=False),
    sa.Column('max_context_tokens', sa.Integer(), nullable=False),
    sa.Column('rerank_top_n', sa.Integer(), nullable=False),
    sa.Column('enable_thinking', sa.Boolean(), nullable=False),
    sa.Column('is_enabled', sa.Boolean(), nullable=False),
    sa.Column('note', sa.String(length=512), nullable=False),
    sa.Column('tags', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_model_profile')),
    sa.UniqueConstraint('profile_id', name=op.f('uq_model_profile_profile_id')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('outbox_event',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('topic', sa.String(length=128), nullable=False),
    sa.Column('event_type', sa.String(length=64), nullable=False),
    sa.Column('payload', sa.JSON(), nullable=False),
    sa.Column('status', sa.Enum('pending', 'sent', 'dead', name='outboxstatus'), nullable=False),
    sa.Column('dedupe_key', sa.String(length=128), nullable=True),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('max_attempts', sa.Integer(), nullable=False),
    sa.Column('next_retry_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('published_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('last_error', sa.String(length=1024), nullable=True),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_outbox_event')),
    sa.UniqueConstraint('dedupe_key', name=op.f('uq_outbox_event_dedupe_key')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_outbox_event_next_retry_at'), 'outbox_event', ['next_retry_at'], unique=False)
    op.create_index('ix_outbox_event_status_retry', 'outbox_event', ['status', 'next_retry_at'], unique=False)
    op.create_index(op.f('ix_outbox_event_tenant_id'), 'outbox_event', ['tenant_id'], unique=False)
    op.create_index('ix_outbox_event_topic_status', 'outbox_event', ['topic', 'status'], unique=False)
    op.create_table('tenant',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('name', sa.String(length=128), nullable=False),
    sa.Column('slug', sa.String(length=64), nullable=False),
    sa.Column('status', sa.Enum('active', 'suspended', name='tenantstatus'), nullable=False),
    sa.Column('wecom_corp_id', sa.String(length=64), nullable=True),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tenant')),
    sa.UniqueConstraint('slug', name=op.f('uq_tenant_slug')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('department_closure',
    sa.Column('ancestor_id', sa.BigInteger(), nullable=False),
    sa.Column('descendant_id', sa.BigInteger(), nullable=False),
    sa.Column('depth', sa.Integer(), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.ForeignKeyConstraint(['ancestor_id'], ['department.id'], name=op.f('fk_department_closure_ancestor_id_department'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['descendant_id'], ['department.id'], name=op.f('fk_department_closure_descendant_id_department'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('ancestor_id', 'descendant_id', name=op.f('pk_department_closure')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_department_closure_descendant_id', 'department_closure', ['descendant_id'], unique=False)
    op.create_index(op.f('ix_department_closure_tenant_id'), 'department_closure', ['tenant_id'], unique=False)
    op.create_table('user',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('username', sa.String(length=64), nullable=False),
    sa.Column('display_name', sa.String(length=128), nullable=True),
    sa.Column('wecom_userid', sa.String(length=64), nullable=True),
    sa.Column('primary_dept_id', sa.BigInteger(), nullable=True),
    sa.Column('role', sa.Enum('member', 'dept_admin', 'kb_admin', 'auditor', 'super_admin', name='userrole'), nullable=False),
    sa.Column('status', sa.Enum('active', 'disabled', 'left', name='userstatus'), nullable=False),
    sa.Column('source', sa.Enum('wecom', 'manual', name='identitysource'), nullable=False),
    sa.Column('phone_digest', sa.String(length=64), nullable=True),
    sa.Column('phone_last4', sa.String(length=4), nullable=True),
    sa.Column('email_digest', sa.String(length=64), nullable=True),
    sa.Column('avatar_url', sa.String(length=512), nullable=True),
    sa.Column('synced_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('left_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.Column('deleted_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.ForeignKeyConstraint(['primary_dept_id'], ['department.id'], name=op.f('fk_user_primary_dept_id_department'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_user')),
    sa.UniqueConstraint('tenant_id', 'username', name='uq_user_tenant_username'),
    sa.UniqueConstraint('tenant_id', 'wecom_userid', name='uq_user_tenant_wecom_userid'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_user_email_digest'), 'user', ['email_digest'], unique=False)
    op.create_index(op.f('ix_user_phone_digest'), 'user', ['phone_digest'], unique=False)
    op.create_index(op.f('ix_user_tenant_id'), 'user', ['tenant_id'], unique=False)
    op.create_table('audit_log',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('actor_id', sa.BigInteger(), nullable=True),
    sa.Column('request_id', sa.String(length=64), nullable=True),
    sa.Column('action', sa.String(length=64), nullable=False),
    sa.Column('target_type', sa.String(length=64), nullable=True),
    sa.Column('target_id', sa.String(length=64), nullable=True),
    sa.Column('detail', sa.JSON(), nullable=False),
    sa.Column('ip', sa.String(length=45), nullable=True),
    sa.Column('user_agent', sa.String(length=255), nullable=True),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.ForeignKeyConstraint(['actor_id'], ['user.id'], name=op.f('fk_audit_log_actor_id_user'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_audit_log')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_audit_log_action'), 'audit_log', ['action'], unique=False)
    op.create_index(op.f('ix_audit_log_actor_id'), 'audit_log', ['actor_id'], unique=False)
    op.create_index(op.f('ix_audit_log_request_id'), 'audit_log', ['request_id'], unique=False)
    op.create_index('ix_audit_log_target', 'audit_log', ['target_type', 'target_id'], unique=False)
    op.create_index('ix_audit_log_tenant_created_at', 'audit_log', ['tenant_id', 'created_at'], unique=False)
    op.create_index(op.f('ix_audit_log_tenant_id'), 'audit_log', ['tenant_id'], unique=False)
    op.create_table('department_membership',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('department_id', sa.BigInteger(), nullable=False),
    sa.Column('is_primary', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['department_id'], ['department.id'], name=op.f('fk_department_membership_department_id_department'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], name=op.f('fk_department_membership_user_id_user'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_department_membership')),
    sa.UniqueConstraint('user_id', 'department_id', name='uq_membership_user_department'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_department_membership_department_id'), 'department_membership', ['department_id'], unique=False)
    op.create_index(op.f('ix_department_membership_tenant_id'), 'department_membership', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_department_membership_user_id'), 'department_membership', ['user_id'], unique=False)
    op.create_table('external_identity',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('platform', sa.Enum('wecom', 'dingtalk', 'feishu', name='platform'), nullable=False),
    sa.Column('corp_id', sa.String(length=64), nullable=False),
    sa.Column('external_user_id', sa.String(length=128), nullable=False),
    sa.Column('union_id', sa.String(length=128), nullable=True),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], name=op.f('fk_external_identity_user_id_user'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_external_identity')),
    sa.UniqueConstraint('platform', 'tenant_id', 'corp_id', 'external_user_id', name='uq_external_identity_scope'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_external_identity_tenant_id'), 'external_identity', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_external_identity_user_id'), 'external_identity', ['user_id'], unique=False)
    op.create_table('knowledge_base',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('slug', sa.String(length=128), nullable=False),
    sa.Column('description', sa.String(length=1000), nullable=True),
    sa.Column('owner_id', sa.BigInteger(), nullable=True),
    sa.Column('profile_id', sa.String(length=64), nullable=True),
    sa.Column('status', sa.Enum('active', 'archived', name='knowledgebasestatus'), nullable=False),
    sa.Column('is_default', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.Column('deleted_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('created_by', sa.BigInteger(), nullable=True),
    sa.ForeignKeyConstraint(['created_by'], ['user.id'], name=op.f('fk_knowledge_base_created_by_user'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['owner_id'], ['user.id'], name=op.f('fk_knowledge_base_owner_id_user'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['profile_id'], ['model_profile.profile_id'], name=op.f('fk_knowledge_base_profile_id_model_profile'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_knowledge_base')),
    sa.UniqueConstraint('tenant_id', 'slug', name='uq_knowledge_base_tenant_slug'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_knowledge_base_owner_id'), 'knowledge_base', ['owner_id'], unique=False)
    op.create_index(op.f('ix_knowledge_base_tenant_id'), 'knowledge_base', ['tenant_id'], unique=False)
    op.create_table('label_assignment',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('label_id', sa.BigInteger(), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=True),
    sa.Column('department_id', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.CheckConstraint('(user_id IS NULL) <> (department_id IS NULL)', name=op.f('ck_label_assignment_exactly_one_target')),
    sa.ForeignKeyConstraint(['department_id'], ['department.id'], name=op.f('fk_label_assignment_department_id_department'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['label_id'], ['label.id'], name=op.f('fk_label_assignment_label_id_label'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], name=op.f('fk_label_assignment_user_id_user'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_label_assignment')),
    sa.UniqueConstraint('label_id', 'department_id', name='uq_label_assignment_department'),
    sa.UniqueConstraint('label_id', 'user_id', name='uq_label_assignment_user'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_label_assignment_department_id', 'label_assignment', ['department_id'], unique=False)
    op.create_index(op.f('ix_label_assignment_label_id'), 'label_assignment', ['label_id'], unique=False)
    op.create_index(op.f('ix_label_assignment_tenant_id'), 'label_assignment', ['tenant_id'], unique=False)
    op.create_table('qa_session',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('channel', sa.Enum('web', 'robot', 'api', name='sessionchannel'), nullable=False),
    sa.Column('owner_id', sa.BigInteger(), nullable=True),
    sa.Column('external_key', sa.String(length=128), nullable=True),
    sa.Column('title', sa.String(length=255), nullable=True),
    sa.Column('profile_id', sa.String(length=64), nullable=True),
    sa.Column('kb_ids', sa.JSON(), nullable=False),
    sa.Column('last_message_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('is_closed', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.ForeignKeyConstraint(['owner_id'], ['user.id'], name=op.f('fk_qa_session_owner_id_user'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_qa_session')),
    sa.UniqueConstraint('tenant_id', 'external_key', name='uq_qa_session_tenant_external_key'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_qa_session_owner_id'), 'qa_session', ['owner_id'], unique=False)
    op.create_index('ix_qa_session_owner_last_message', 'qa_session', ['owner_id', 'last_message_at'], unique=False)
    op.create_index(op.f('ix_qa_session_tenant_id'), 'qa_session', ['tenant_id'], unique=False)
    op.create_table('document',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('kb_id', sa.BigInteger(), nullable=False),
    sa.Column('title', sa.String(length=512), nullable=False),
    sa.Column('source', sa.Enum('upload', 'manual', 'robot', name='documentsource'), nullable=False),
    sa.Column('status', sa.Enum('draft', 'active', 'archived', name='documentstatus'), nullable=False),
    sa.Column('acl_level', sa.Enum('private', 'department', 'public', name='acllevel'), nullable=False),
    sa.Column('owner_dept_id', sa.BigInteger(), nullable=True),
    sa.Column('file_name', sa.String(length=512), nullable=True),
    sa.Column('mime_type', sa.String(length=128), nullable=True),
    sa.Column('size_bytes', sa.BigInteger(), nullable=True),
    sa.Column('object_key', sa.String(length=1024), nullable=True),
    sa.Column('file_sha256', sa.String(length=64), nullable=True),
    sa.Column('current_version_id', sa.BigInteger(), nullable=True),
    sa.Column('external_ref', sa.String(length=128), nullable=True),
    sa.Column('last_indexed_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.Column('deleted_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('created_by', sa.BigInteger(), nullable=True),
    sa.ForeignKeyConstraint(['created_by'], ['user.id'], name=op.f('fk_document_created_by_user'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['current_version_id'], ['document_version.id'], name='fk_document_current_version', ondelete='SET NULL', use_alter=True),
    sa.ForeignKeyConstraint(['kb_id'], ['knowledge_base.id'], name=op.f('fk_document_kb_id_knowledge_base'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['owner_dept_id'], ['department.id'], name=op.f('fk_document_owner_dept_id_department'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_document')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_document_external_ref'), 'document', ['external_ref'], unique=False)
    op.create_index(op.f('ix_document_file_sha256'), 'document', ['file_sha256'], unique=False)
    op.create_index(op.f('ix_document_kb_id'), 'document', ['kb_id'], unique=False)
    op.create_index(op.f('ix_document_owner_dept_id'), 'document', ['owner_dept_id'], unique=False)
    op.create_index(op.f('ix_document_tenant_id'), 'document', ['tenant_id'], unique=False)
    op.create_table('qa_message',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('session_id', sa.BigInteger(), nullable=False),
    sa.Column('ordinal', sa.Integer(), nullable=False, comment='会话内序号，从 0 开始'),
    sa.Column('role', sa.Enum('user', 'assistant', name='messagerole'), nullable=False),
    sa.Column('content', sa.Text(), nullable=False),
    sa.Column('model', sa.String(length=128), nullable=True),
    sa.Column('requested_model', sa.String(length=128), nullable=True),
    sa.Column('is_degraded', sa.Boolean(), nullable=False),
    sa.Column('refusal_reason', sa.String(length=64), nullable=True),
    sa.Column('citations', sa.JSON(), nullable=False),
    sa.Column('tokens_input', sa.Integer(), nullable=True),
    sa.Column('tokens_output', sa.Integer(), nullable=True),
    sa.Column('latency_ms', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.ForeignKeyConstraint(['session_id'], ['qa_session.id'], name=op.f('fk_qa_message_session_id_qa_session'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_qa_message')),
    sa.UniqueConstraint('session_id', 'ordinal', name='uq_qa_message_session_ordinal'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_qa_message_session_id'), 'qa_message', ['session_id'], unique=False)
    op.create_index(op.f('ix_qa_message_tenant_id'), 'qa_message', ['tenant_id'], unique=False)
    op.create_table('acl_grant',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('document_id', sa.BigInteger(), nullable=False),
    sa.Column('principal_type', sa.Enum('user', 'department', 'label', 'everyone', name='principaltype'), nullable=False),
    sa.Column('principal_ref', sa.String(length=128), nullable=False, comment="user/department/label 一律存数值 id，everyone 存 '*'；存 slug 会让改名等于悄悄收权，见 services/acl/principals"),
    sa.Column('reason', sa.String(length=255), nullable=True),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.Column('created_by', sa.BigInteger(), nullable=True),
    sa.ForeignKeyConstraint(['created_by'], ['user.id'], name=op.f('fk_acl_grant_created_by_user'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['document_id'], ['document.id'], name=op.f('fk_acl_grant_document_id_document'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_acl_grant')),
    sa.UniqueConstraint('document_id', 'principal_type', 'principal_ref', name='uq_acl_grant_document_principal'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_acl_grant_document_id'), 'acl_grant', ['document_id'], unique=False)
    op.create_index(op.f('ix_acl_grant_tenant_id'), 'acl_grant', ['tenant_id'], unique=False)
    op.create_table('document_acl',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('document_id', sa.BigInteger(), nullable=False),
    sa.Column('principal_type', sa.Enum('user', 'department', 'label', 'everyone', name='principaltype'), nullable=False),
    sa.Column('principal_ref', sa.String(length=128), nullable=False),
    sa.Column('source', sa.Enum('level', 'grant', name='aclsource'), nullable=False),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.ForeignKeyConstraint(['document_id'], ['document.id'], name=op.f('fk_document_acl_document_id_document'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_document_acl')),
    sa.UniqueConstraint('document_id', 'principal_type', 'principal_ref', name='uq_document_acl_document_principal'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_document_acl_document_id'), 'document_acl', ['document_id'], unique=False)
    op.create_index(op.f('ix_document_acl_tenant_id'), 'document_acl', ['tenant_id'], unique=False)
    op.create_index('ix_document_acl_tenant_principal', 'document_acl', ['tenant_id', 'principal_type', 'principal_ref'], unique=False)
    op.create_table('document_version',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('document_id', sa.BigInteger(), nullable=False),
    sa.Column('version_no', sa.Integer(), nullable=False),
    sa.Column('status', sa.Enum('pending', 'parsing', 'indexing', 'ready', 'failed', 'stale', name='versionstatus'), nullable=False),
    sa.Column('parser', sa.String(length=64), nullable=True),
    sa.Column('parser_version', sa.String(length=32), nullable=True),
    sa.Column('ir_bucket', sa.String(length=64), nullable=True),
    sa.Column('ir_object_key', sa.String(length=1024), nullable=True),
    sa.Column('ir_sha256', sa.String(length=64), nullable=True),
    sa.Column('ir_size_bytes', sa.BigInteger(), nullable=True),
    sa.Column('content_sha256', sa.String(length=64), nullable=True),
    sa.Column('chunk_count', sa.Integer(), nullable=False),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('failure_reason', sa.String(length=1024), nullable=True),
    sa.Column('indexed_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.Column('created_by', sa.BigInteger(), nullable=True),
    sa.ForeignKeyConstraint(['created_by'], ['user.id'], name=op.f('fk_document_version_created_by_user'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['document_id'], ['document.id'], name=op.f('fk_document_version_document_id_document'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_document_version')),
    sa.UniqueConstraint('document_id', 'version_no', name='uq_document_version_document_no'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_document_version_content_sha256'), 'document_version', ['content_sha256'], unique=False)
    op.create_index('ix_document_version_document_active', 'document_version', ['document_id', 'is_active'], unique=False)
    op.create_index(op.f('ix_document_version_document_id'), 'document_version', ['document_id'], unique=False)
    op.create_index(op.f('ix_document_version_tenant_id'), 'document_version', ['tenant_id'], unique=False)
    op.create_table('feedback',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('message_id', sa.BigInteger(), nullable=False),
    sa.Column('voter_id', sa.BigInteger(), nullable=False),
    sa.Column('vote', sa.Enum('up', 'down', name='feedbackvote'), nullable=False),
    sa.Column('comment', sa.String(length=2000), nullable=True),
    sa.Column('triage', sa.Enum('new', 'confirmed', 'in_progress', 'resolved', 'rejected', name='feedbacktriage'), nullable=False),
    sa.Column('triaged_by', sa.BigInteger(), nullable=True),
    sa.Column('triaged_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('triage_note', sa.String(length=2000), nullable=True),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.ForeignKeyConstraint(['message_id'], ['qa_message.id'], name=op.f('fk_feedback_message_id_qa_message'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['triaged_by'], ['user.id'], name=op.f('fk_feedback_triaged_by_user'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['voter_id'], ['user.id'], name=op.f('fk_feedback_voter_id_user'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_feedback')),
    sa.UniqueConstraint('message_id', 'voter_id', name='uq_feedback_message_voter'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_feedback_message_id'), 'feedback', ['message_id'], unique=False)
    op.create_index(op.f('ix_feedback_tenant_id'), 'feedback', ['tenant_id'], unique=False)
    op.create_index('ix_feedback_triage_created_at', 'feedback', ['triage', 'created_at'], unique=False)
    op.create_index(op.f('ix_feedback_voter_id'), 'feedback', ['voter_id'], unique=False)
    op.create_table('chunk',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('document_id', sa.BigInteger(), nullable=False),
    sa.Column('version_id', sa.BigInteger(), nullable=False),
    sa.Column('ordinal', sa.Integer(), nullable=False, comment='版本内序号，从 0 开始'),
    sa.Column('kind', sa.Enum('text', 'table', 'code', 'list', 'image_caption', name='chunkkind'), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('section_path', sa.String(length=1024), nullable=True),
    sa.Column('heading', sa.String(length=512), nullable=True),
    sa.Column('page_start', sa.Integer(), nullable=True),
    sa.Column('page_end', sa.Integer(), nullable=True),
    sa.Column('char_count', sa.Integer(), nullable=False),
    sa.Column('token_count', sa.Integer(), nullable=False),
    sa.Column('embedding_model', sa.String(length=128), nullable=False),
    sa.Column('text_sha256', sa.String(length=64), nullable=False),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('parent_id', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.ForeignKeyConstraint(['parent_id'], ['chunk.id'], name=op.f('fk_chunk_parent_id_chunk'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['version_id'], ['document_version.id'], name=op.f('fk_chunk_version_id_document_version'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_chunk')),
    sa.UniqueConstraint('version_id', 'ordinal', name='uq_chunk_version_ordinal'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_chunk_document_id'), 'chunk', ['document_id'], unique=False)
    op.create_index('ix_chunk_tenant_document', 'chunk', ['tenant_id', 'document_id'], unique=False)
    op.create_index(op.f('ix_chunk_tenant_id'), 'chunk', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_chunk_version_id'), 'chunk', ['version_id'], unique=False)
    op.create_table('ingest_job',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('kind', sa.Enum('parse', 'chunk', 'embed', 'index', 'acl_recompute', 'reindex_all', name='jobkind'), nullable=False),
    sa.Column('status', sa.Enum('pending', 'running', 'succeeded', 'failed', 'canceled', name='jobstatus'), nullable=False),
    sa.Column('document_id', sa.BigInteger(), nullable=True),
    sa.Column('version_id', sa.BigInteger(), nullable=True),
    sa.Column('payload', sa.JSON(), nullable=False),
    sa.Column('dedupe_key', sa.String(length=128), nullable=True),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('max_attempts', sa.Integer(), nullable=False),
    sa.Column('run_after', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('locked_by', sa.String(length=64), nullable=True),
    sa.Column('locked_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('started_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('finished_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('last_error', sa.String(length=1024), nullable=True),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False, comment='租户隔离键；单企业阶段恒为 1，暂不建外键'),
    sa.ForeignKeyConstraint(['document_id'], ['document.id'], name=op.f('fk_ingest_job_document_id_document'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['version_id'], ['document_version.id'], name=op.f('fk_ingest_job_version_id_document_version'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_ingest_job')),
    sa.UniqueConstraint('dedupe_key', name=op.f('uq_ingest_job_dedupe_key')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_ingest_job_document_id'), 'ingest_job', ['document_id'], unique=False)
    op.create_index('ix_ingest_job_kind_status', 'ingest_job', ['kind', 'status'], unique=False)
    op.create_index(op.f('ix_ingest_job_run_after'), 'ingest_job', ['run_after'], unique=False)
    op.create_index('ix_ingest_job_status_run_after', 'ingest_job', ['status', 'run_after'], unique=False)
    op.create_index(op.f('ix_ingest_job_tenant_id'), 'ingest_job', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_ingest_job_version_id'), 'ingest_job', ['version_id'], unique=False)

    # document <-> document_version 互为外键，document 侧这条声明为 use_alter。
    # op.create_table 里的 use_alter 约束会被 SQLAlchemy 后置到 metadata 层，
    # 而迁移只创建单表、没有 metadata 收尾，于是约束**静默消失**（实测离线 SQL 里
    # 只有列、没有 FK）。必须显式补一条，且放在所有表建完之后。
    op.create_foreign_key(
        'fk_document_current_version',
        'document',
        'document_version',
        ['current_version_id'],
        ['id'],
        ondelete='SET NULL',
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_ingest_job_version_id'), table_name='ingest_job')
    op.drop_index(op.f('ix_ingest_job_tenant_id'), table_name='ingest_job')
    op.drop_index('ix_ingest_job_status_run_after', table_name='ingest_job')
    op.drop_index(op.f('ix_ingest_job_run_after'), table_name='ingest_job')
    op.drop_index('ix_ingest_job_kind_status', table_name='ingest_job')
    op.drop_index(op.f('ix_ingest_job_document_id'), table_name='ingest_job')
    op.drop_table('ingest_job')
    op.drop_index(op.f('ix_chunk_version_id'), table_name='chunk')
    op.drop_index(op.f('ix_chunk_tenant_id'), table_name='chunk')
    op.drop_index('ix_chunk_tenant_document', table_name='chunk')
    op.drop_index(op.f('ix_chunk_document_id'), table_name='chunk')
    op.drop_table('chunk')
    op.drop_index(op.f('ix_feedback_voter_id'), table_name='feedback')
    op.drop_index('ix_feedback_triage_created_at', table_name='feedback')
    op.drop_index(op.f('ix_feedback_tenant_id'), table_name='feedback')
    op.drop_index(op.f('ix_feedback_message_id'), table_name='feedback')
    op.drop_table('feedback')
    # document.current_version_id -> document_version.id 是环（use_alter 后置成 ALTER）。
    # 反向顺序会先删 document_version，InnoDB 以 3730 拒绝，因此先显式摘掉这条约束。
    # autogenerate 做不到这一点：它只反转 ops 顺序，不认识环形依赖。
    op.drop_constraint('fk_document_current_version', 'document', type_='foreignkey')
    op.drop_index(op.f('ix_document_version_tenant_id'), table_name='document_version')
    op.drop_index(op.f('ix_document_version_document_id'), table_name='document_version')
    op.drop_index('ix_document_version_document_active', table_name='document_version')
    op.drop_index(op.f('ix_document_version_content_sha256'), table_name='document_version')
    op.drop_table('document_version')
    op.drop_index('ix_document_acl_tenant_principal', table_name='document_acl')
    op.drop_index(op.f('ix_document_acl_tenant_id'), table_name='document_acl')
    op.drop_index(op.f('ix_document_acl_document_id'), table_name='document_acl')
    op.drop_table('document_acl')
    op.drop_index(op.f('ix_acl_grant_tenant_id'), table_name='acl_grant')
    op.drop_index(op.f('ix_acl_grant_document_id'), table_name='acl_grant')
    op.drop_table('acl_grant')
    op.drop_index(op.f('ix_qa_message_tenant_id'), table_name='qa_message')
    op.drop_index(op.f('ix_qa_message_session_id'), table_name='qa_message')
    op.drop_table('qa_message')
    op.drop_index(op.f('ix_document_tenant_id'), table_name='document')
    op.drop_index(op.f('ix_document_owner_dept_id'), table_name='document')
    op.drop_index(op.f('ix_document_kb_id'), table_name='document')
    op.drop_index(op.f('ix_document_file_sha256'), table_name='document')
    op.drop_index(op.f('ix_document_external_ref'), table_name='document')
    op.drop_table('document')
    op.drop_index(op.f('ix_qa_session_tenant_id'), table_name='qa_session')
    op.drop_index('ix_qa_session_owner_last_message', table_name='qa_session')
    op.drop_index(op.f('ix_qa_session_owner_id'), table_name='qa_session')
    op.drop_table('qa_session')
    op.drop_index(op.f('ix_label_assignment_tenant_id'), table_name='label_assignment')
    op.drop_index(op.f('ix_label_assignment_label_id'), table_name='label_assignment')
    op.drop_index('ix_label_assignment_department_id', table_name='label_assignment')
    op.drop_table('label_assignment')
    op.drop_index(op.f('ix_knowledge_base_tenant_id'), table_name='knowledge_base')
    op.drop_index(op.f('ix_knowledge_base_owner_id'), table_name='knowledge_base')
    op.drop_table('knowledge_base')
    op.drop_index(op.f('ix_external_identity_user_id'), table_name='external_identity')
    op.drop_index(op.f('ix_external_identity_tenant_id'), table_name='external_identity')
    op.drop_table('external_identity')
    op.drop_index(op.f('ix_department_membership_user_id'), table_name='department_membership')
    op.drop_index(op.f('ix_department_membership_tenant_id'), table_name='department_membership')
    op.drop_index(op.f('ix_department_membership_department_id'), table_name='department_membership')
    op.drop_table('department_membership')
    op.drop_index(op.f('ix_audit_log_tenant_id'), table_name='audit_log')
    op.drop_index('ix_audit_log_tenant_created_at', table_name='audit_log')
    op.drop_index('ix_audit_log_target', table_name='audit_log')
    op.drop_index(op.f('ix_audit_log_request_id'), table_name='audit_log')
    op.drop_index(op.f('ix_audit_log_actor_id'), table_name='audit_log')
    op.drop_index(op.f('ix_audit_log_action'), table_name='audit_log')
    op.drop_table('audit_log')
    op.drop_index(op.f('ix_user_tenant_id'), table_name='user')
    op.drop_index(op.f('ix_user_phone_digest'), table_name='user')
    op.drop_index(op.f('ix_user_email_digest'), table_name='user')
    op.drop_table('user')
    op.drop_index(op.f('ix_department_closure_tenant_id'), table_name='department_closure')
    op.drop_index('ix_department_closure_descendant_id', table_name='department_closure')
    op.drop_table('department_closure')
    op.drop_table('tenant')
    op.drop_index('ix_outbox_event_topic_status', table_name='outbox_event')
    op.drop_index(op.f('ix_outbox_event_tenant_id'), table_name='outbox_event')
    op.drop_index('ix_outbox_event_status_retry', table_name='outbox_event')
    op.drop_index(op.f('ix_outbox_event_next_retry_at'), table_name='outbox_event')
    op.drop_table('outbox_event')
    op.drop_table('model_profile')
    op.drop_index(op.f('ix_label_tenant_id'), table_name='label')
    op.drop_table('label')
    op.drop_index(op.f('ix_department_tenant_id'), table_name='department')
    op.drop_table('department')
