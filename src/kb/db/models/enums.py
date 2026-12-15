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
    # 停用不等于离职，也不等于删除：停用是「先别让他进来」（可逆，历史权限判定要回溯），
    # 离职是「这个人已经走了」。2026-12-15 之前这里的注释写的是企微通讯录的 status=5，
    # 那个来源整族作废后两档的语义不变——变的只是谁来把它们翻成这两档。
    DISABLED = "disabled"
    LEFT = "left"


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

    曾有 TEAM="team"，已删除：本系统没有 team 实体（权限来源只有自建组织树与
    导入标签），一个无法解析的档位会被各处自行猜成「同级部门」「项目组」「直属
    上级子树」——猜错方向就是越权。要恢复它必须先有能落到 principal_ref 的实体。
    """

    PRIVATE = "private"
    DEPARTMENT = "department"
    PUBLIC = "public"


class PrincipalType(StrValueEnum):
    """ACL 主体。权限来源只有两处：自建组织树，与导入时上传者打的标签。

    LABEL 必须有——「上传者按标签授权」是本系统唯一的文档级主动授权手段。少了它就只能
    退化成「整棵部门树」这一种粒度。

    依据在 2026-12-15 换过：这一句原来由三家 IM「都不提供企业内全量文档 ACL」这个读数撑着，
    而三家整族作废后读数不再有任何可核对的对象。结论**留着**，依据改成
    「外部平台的 ACL 没有通路映射进自建名册」——它说的是我们的 schema 里不存在那条映射列
    （`external_identity` 已由 0006 DROP），而不是说别人做不到。差别有后果：按旧依据读，
    将来接一家 IM 就可能推翻这条；按新依据读，推翻它的动作是**自己加一条映射通路**。
    """

    USER = "user"
    DEPARTMENT = "department"
    LABEL = "label"
    EVERYONE = "everyone"


class DocumentSource(StrValueEnum):
    UPLOAD = "upload"
    MANUAL = "manual"
    # 曾有 ROBOT="robot"（机器人在会话里沉淀的问答经确认后入库），2026-12-15 随三家 IM 与
    # 机器人入口整族作废而摘掉。摘它安全是因为它**在末尾**：MySQL 的 ENUM 落库存序号，
    # 末尾摘值不动任何存活取值的序号。同文件 `SessionChannel.ROBOT` 是反例——那一枚在中间，
    # 摘它会把 `api` 的序号前移，已落库的行就地读错，所以它只能登记、不能摘。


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
    """问答会话的来源。

    `ROBOT` 今天**零生产者**（机器人入口随三家 IM 一起作废），但它**不许摘**：它落在
    `web, robot, api` 的中间，而 MySQL 的 ENUM 落库存序号——摘掉它会把 `api` 从 2 挪成 1，
    已入库的 `api` 会话读出来就成了 `robot`。这是「看着能清其实不能清」的那一类，
    判据是**声明序里的位置**而不是「还有没有人用」。同一族的 `DocumentSource` 答案相反
    （`robot` 在末尾，2026-12-15 已摘），两列放一起才是这条规矩完整的形状。
    """

    WEB = "web"
    #: 无生产者。因声明序不可摘，见类 docstring；`tests/test_migrations.py` 的
    #: `test_no_enum_column_moves_a_live_value` 会在任何人把它挪走或挪位时当场红
    ROBOT = "robot"
    API = "api"


class JobKind(StrValueEnum):
    PARSE = "parse"
    CHUNK = "chunk"
    EMBED = "embed"
    INDEX = "index"
    ACL_RECOMPUTE = "acl_recompute"
    REINDEX_ALL = "reindex_all"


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
