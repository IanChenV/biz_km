"""枚举集中定义。数据库里存小写 value，Python 侧用 StrEnum 比较。

SQLAlchemy 默认把 `Enum(SomeEnum)` 的成员**名**写入数据库，改名即改数据；
因此统一走 `enum_column()` 的 values_callable，把 value 作为落库口径。
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from sqlalchemy import Enum


class StrValueEnum(StrEnum):
    """所有落库枚举的基类：value 即数据库字面量。"""


class TenantStatus(StrValueEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"


class UserRole(StrValueEnum):
    MEMBER = "member"
    DEPT_ADMIN = "dept_admin"
    KB_ADMIN = "kb_admin"
    AUDITOR = "auditor"
    SUPER_ADMIN = "super_admin"


class UserStatus(StrValueEnum):
    ACTIVE = "active"
    # 企微通讯录 status=5 即离职；离职不等于删除，历史权限判定还要回溯
    DISABLED = "disabled"
    LEFT = "left"


class Platform(StrValueEnum):
    WECOM = "wecom"
    DINGTALK = "dingtalk"
    FEISHU = "feishu"


class IdentitySource(StrValueEnum):
    """用户主档的权威来源。企微为权威源，其余平台只做登录映射。"""

    WECOM = "wecom"
    MANUAL = "manual"


class KnowledgeBaseStatus(StrValueEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class DocumentStatus(StrValueEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    ARCHIVED = "archived"


class VersionStatus(StrValueEnum):
    PENDING = "pending"
    PARSING = "parsing"
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"
    STALE = "stale"


class AclLevel(StrValueEnum):
    """文档的默认可见性档位。粗粒度先判档位，再按主体精确判定。

    曾有 TEAM="team"，已删除：本系统没有 team 实体（权限来源只有通讯录组织树与
    导入标签），一个无法解析的档位会被各处自行猜成「同级部门」「项目组」「直属
    上级子树」——猜错方向就是越权。要恢复它必须先有能落到 principal_ref 的实体。
    """

    PRIVATE = "private"
    DEPARTMENT = "department"
    PUBLIC = "public"


class PrincipalType(StrValueEnum):
    """ACL 主体。权限来源只有两处：通讯录组织树，与导入时上传者打的标签。

    LABEL 必须有——「上传者按标签授权」是本系统唯一的文档级主动授权手段
    （企微/钉钉/飞书都不提供企业内全量文档 ACL）。少了它就只能退化成
    「整棵部门树」这一种粒度。
    """

    USER = "user"
    DEPARTMENT = "department"
    LABEL = "label"
    EVERYONE = "everyone"


class DocumentSource(StrValueEnum):
    UPLOAD = "upload"
    MANUAL = "manual"
    # 机器人在会话里沉淀的问答，经管理员确认后入库；不计入原始文档配额
    ROBOT = "robot"


class ChunkKind(StrValueEnum):
    """分块的形态。表格与代码块不能按字数硬切，检索侧据此选择拼接方式。"""

    TEXT = "text"
    TABLE = "table"
    CODE = "code"
    LIST = "list"
    IMAGE_CAPTION = "image_caption"


class AclSource(StrValueEnum):
    """这条主体**为什么**在生效集里，而不是「这一行归谁管」。

    区别是有后果的：按后者理解就会把重算写成「删掉 source=level 的整批再插」，于是调一次
    `acl_level` 顺手撤掉管理员单开的那条形（它当时恰好也来自档位基线）。现在的口径是
    `services/acl/materialize.py` 按 `(主体类型, 主体标识)` 对齐整张表，来源只是留痕与解释字段，
    **不参与删除谓词**。撤权的唯一路径是删 `acl_grant` 行。
    """

    #: 由文档的 acl_level 与作者 / 归属部门推导
    LEVEL = "level"
    #: 由上传者或管理员显式授权（acl_grant），或与档位基线撞在同一主体上因而按显式意图记
    GRANT = "grant"


class SessionChannel(StrValueEnum):
    """问答会话的来源。机器人的会话与后台会话混在一起会让统计与排查互相污染。"""

    WEB = "web"
    ROBOT = "robot"
    API = "api"


class JobKind(StrValueEnum):
    PARSE = "parse"
    CHUNK = "chunk"
    EMBED = "embed"
    INDEX = "index"
    ACL_RECOMPUTE = "acl_recompute"
    REINDEX_ALL = "reindex_all"
    #: 通讯录同步：它是这一族的第一个**组织级**作业——不挂 `document_id`（软删那条定点判死按
    #: `document_id` 扫，扫不到它也不该扫到），也不是文档四跳之一（`services/ingest/keys.py`
    #: 的 `HOP_KINDS` 明确拒它）。追加在末尾而非按语义分组插到 `REINDEX_ALL` 之前：
    #: MySQL 的 ENUM 落库存**序号**，插到中间会把既有行的 `kind` 静默重解释成另一个作业类型。
    CONTACT_SYNC = "contact_sync"


class JobStatus(StrValueEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"
    #: 永久性失败：重试不会改变结果，因此不进重试、不烧 `max_attempts`。
    #: 与 `FAILED` 分开的理由是留痕不许静默——「跑坏了」与「压根不该跑」要能一句话区分，
    #: 前者看 `attempts` 是否耗尽，后者根本不该有 attempts 增长。
    #: 追加在末尾而非插在 `FAILED` 之后：MySQL 只在末尾追加 ENUM 成员时可 INPLACE。
    REJECTED = "rejected"


class OutboxStatus(StrValueEnum):
    PENDING = "pending"
    SENT = "sent"
    DEAD = "dead"


class MessageRole(StrValueEnum):
    USER = "user"
    ASSISTANT = "assistant"


class FeedbackVote(StrValueEnum):
    UP = "up"
    DOWN = "down"


class FeedbackTriage(StrValueEnum):
    NEW = "new"
    CONFIRMED = "confirmed"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    REJECTED = "rejected"


def enum_column(enum_cls: type[StrValueEnum], **kwargs: Any) -> Enum:
    """落库存 value（小写字符串），不是成员名。"""
    return Enum(
        enum_cls,
        name=None,
        values_callable=lambda cls: [member.value for member in cls],
        **kwargs,
    )
