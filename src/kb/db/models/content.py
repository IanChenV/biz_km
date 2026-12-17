"""内容域：模型档位、知识库、文档、版本、分块。

第一原则落在这里：**MySQL 是唯一真相源，Milvus 是可随时重建的派生索引**。
因此 chunk 正文、IR 的存放位置、每行所属的向量语义空间都必须落 MySQL——
一旦「只有向量库里有文本」，索引损坏就再也重建不回来。

四处刻意的设计决定：

1. 分块正文不入库即不可检索。embedding 丢了可以重算，正文丢了只能重新上传，
   所以 version 只记 IR 的对象存储坐标，chunk 记切好后的文本。
2. `embedding_model` 逐行记录。换 embedding 模型 = 换语义空间，旧向量查出来
   不报错只是不对；没有这一列，排查「检索结果莫名变差」时无从下手。
3. `document.current_version_id` 与 `document_version.document_id` 互为外键，
   形成环。用 use_alter 打破建表顺序依赖；删版本时置空指针而不是删文档。
4. `chunk.chunking_config_sha256` 用 NOT NULL + 空串哨件，**故意违反**本仓库
   「缺失用 None 而不是空串」的偏好。理由在这一列是筛选谓词（`!= :digest`）而不是载荷：
   可空会让三值逻辑把历史行整批静默排除在「需重切」之外。对照 `chunk.node_indices`——
   它是载荷、从不进谓词，所以走可空。两列一严一松，取舍写在各自的列注释里。
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import (
    # 别名是必需的，不是风格：`Chunk` 类体内就有名为 `text` 的列，类体里直接写 `text("''")`
    # 解析到的是那个 `MappedColumn`，import 期即 `TypeError: 'MappedColumn' object is not callable`
    text as sa_text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..base import Base
from .common import (
    BigIntPK,
    OwnedMixin,
    SoftDeleteMixin,
    TenantMixin,
    TimestampMixin,
    UTCDateTime,
    table_args,
)
from .enums import (
    AclLevel,
    ChunkKind,
    DocumentSource,
    DocumentStatus,
    KnowledgeBaseStatus,
    VersionStatus,
    enum_column,
)

if TYPE_CHECKING:
    from kb.domain.model_profile import ModelProfile

# 对象存储里的 key 允许带前缀与原始文件名，长度上限按 S3 规格取
OBJECT_KEY_MAX_LENGTH = 1024
# 十六进制 sha256 恒为 64 字符。向量侧的 text_sha256 用同一个口径，
# 避免「MySQL 存得下、Milvus 装不下」这类只在重灌时暴露的分歧
SHA256_HEX_MAX_LENGTH = 64
# `document.file_name` 与 `document.title` 的列宽，也就是下面两处 `String(512)` 的**唯一**声明处。
# 受理层要按它判长度（不是截断）：列宽是我们自己声明的，越过去在真库上是 1406，
# 而那条报错发生在 INSERT 上、看不出是「客户端给了超长文件名」还是「代码写坏了」。
# 「常量确实等于列宽」由 `tests/test_ingest_intake.py` 按列名机器比对（同 `workers/checks.py`
# 那三个常量的做法，只是那张表住在这里）。
FILE_NAME_MAX_LENGTH = 512
TITLE_MAX_LENGTH = 512
# `knowledge_base` 三列的列宽，也就是下面那三处 `String(n)` 的**唯一**声明处。
# 与上面那两枚同一条理由：列宽是我们自己声明的，服务层要按它判长度而不是截断——
# 越过去在真库上是 1406，而那条报错落在 INSERT 上，看不出是「客户端给了超长的名字」
# 还是「代码写坏了」。`slug` 那一枚额外被派生算法消费（`services/knowledge_bases/writes.py`
# 的截断上界），所以它是「界面能填多长」与「派生能留多长」的同一个真值。
KB_NAME_MAX_LENGTH = 200
KB_SLUG_MAX_LENGTH = 128
KB_DESCRIPTION_MAX_LENGTH = 1000


class ModelProfileRecord(TimestampMixin, Base):
    """模型档位。字段与 domain/model_profile.py 的冻结值对象一一对应。

    业务校验（温度区间、降级自环、正整数）留在 domain 层，表只保证唯一与列宽；
    两处都校验会让后台报错信息分裂，改一处忘另一处。
    """

    __tablename__ = "model_profile"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    # 业务主键：代码里传递的是它而不是自增 id，便于跨环境搬运档位
    profile_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    llm_model: Mapped[str] = mapped_column(String(128), nullable=False)
    rerank_model: Mapped[str] = mapped_column(String(128), nullable=False)
    # 空串表示不降级，由调用方转成拒答；语义与值对象一致
    fallback_llm_model: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    temperature: Mapped[float] = mapped_column(Float, nullable=False, default=0.2)
    max_output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=2048)
    max_context_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=32768)
    rerank_top_n: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    enable_thinking: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    note: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    tags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)

    __table_args__ = table_args()

    def to_domain(self) -> ModelProfile:
        from kb.domain.model_profile import ModelProfile

        return ModelProfile(
            profile_id=self.profile_id,
            display_name=self.display_name,
            llm_model=self.llm_model,
            rerank_model=self.rerank_model,
            temperature=self.temperature,
            max_output_tokens=self.max_output_tokens,
            max_context_tokens=self.max_context_tokens,
            rerank_top_n=self.rerank_top_n,
            enable_thinking=self.enable_thinking,
            is_enabled=self.is_enabled,
            fallback_llm_model=self.fallback_llm_model,
            note=self.note,
            tags=tuple(self.tags),
        )


class KnowledgeBase(TimestampMixin, TenantMixin, SoftDeleteMixin, OwnedMixin, Base):
    """知识库：权限与档位的绑定单位。

    不存 doc_count 一类计数字段——计数会漂移，需要时按 document 表聚合。
    """

    __tablename__ = "knowledge_base"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(KB_NAME_MAX_LENGTH), nullable=False)
    slug: Mapped[str] = mapped_column(String(KB_SLUG_MAX_LENGTH), nullable=False)
    description: Mapped[str | None] = mapped_column(String(KB_DESCRIPTION_MAX_LENGTH))
    owner_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("user.id", ondelete="SET NULL"), index=True
    )
    # 空 = 未绑定档位，运行时回落到 Settings 推导的默认档位
    profile_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("model_profile.profile_id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(
        enum_column(KnowledgeBaseStatus), nullable=False, default=KnowledgeBaseStatus.ACTIVE.value
    )
    # 曾有 `is_default`（「机器人默认问答范围」，为的是不让每个入口各自硬编码知识库 ID）。
    # 机器人入口随三家 IM 一起作废后它零消费者、零写者，2026-12-15 由 0006 DROP。
    # 「不硬编码库 ID」那条诉求没有消失，只是换了兑现方：它现在是界面侧的下拉读端
    # （`GET /v1/knowledge-bases`，P8 首格），由用户显式选，而不是由库里一个布尔位替所有人定。

    documents: Mapped[list[Document]] = relationship(back_populates="knowledge_base")

    __table_args__ = table_args(
        UniqueConstraint("tenant_id", "slug", name="uq_knowledge_base_tenant_slug"),
    )


class Document(TimestampMixin, TenantMixin, SoftDeleteMixin, OwnedMixin, Base):
    """文档主档。可见性基线在 acl_level，额外授权在 acl_grant。"""

    __tablename__ = "document"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    kb_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("knowledge_base.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(TITLE_MAX_LENGTH), nullable=False)
    source: Mapped[str] = mapped_column(
        enum_column(DocumentSource), nullable=False, default=DocumentSource.UPLOAD.value
    )
    status: Mapped[str] = mapped_column(
        enum_column(DocumentStatus), nullable=False, default=DocumentStatus.DRAFT.value
    )
    acl_level: Mapped[str] = mapped_column(
        enum_column(AclLevel), nullable=False, default=AclLevel.DEPARTMENT.value
    )
    # 归属部门在**受理落库时**从上传人的主部门快照进来，此后不再跟着 `user.primary_dept_id` 现值
    # 走：导入者调岗后已发布文档的范围跟着漂移等于悄悄扩权（也等于悄悄收权），两种都该是显式动作。
    # 快照点为什么在受理而不在发布/激活：ACL 物化跑在 CHUNK 跳（`services/acl/materialize.py`
    # 读的就是这一列），等激活再填会让第一次物化读到 NULL 而**静默**收窄成「仅作者可见」。
    # 部门被撤销或指向别租的脏值时置空（`intake._resolve_owner_dept` 的部门有效性读），
    # 重算按「无部门可见」收敛（fail-closed），需要管理员显式改归属，见 services/acl/principals
    owner_dept_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="SET NULL"), index=True
    )
    file_name: Mapped[str | None] = mapped_column(String(FILE_NAME_MAX_LENGTH))
    mime_type: Mapped[str | None] = mapped_column(String(128))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    # 原文件在对象存储里的位置；MySQL 只存坐标，不存内容
    object_key: Mapped[str | None] = mapped_column(String(OBJECT_KEY_MAX_LENGTH))
    file_sha256: Mapped[str | None] = mapped_column(String(SHA256_HEX_MAX_LENGTH), index=True)
    # 指向当前对外生效的版本。与 document_version.document_id 成环，需 use_alter
    current_version_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "document_version.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_document_current_version",
        ),
    )
    # 导入批次的幂等键：同一批重放时按它找回已有文档
    external_ref: Mapped[str | None] = mapped_column(String(128), index=True)
    last_indexed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    knowledge_base: Mapped[KnowledgeBase] = relationship(back_populates="documents")
    # 两表间有两条外键（current_version_id 与 document_id），join 条件必须显式指定，
    # 否则 SQLAlchemy 在首次使用时直接抛 InvalidRequestError
    versions: Mapped[list[DocumentVersion]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="DocumentVersion.version_no",
        foreign_keys="DocumentVersion.document_id",
    )

    __table_args__ = table_args()


class DocumentVersion(TimestampMixin, TenantMixin, OwnedMixin, Base):
    """一次解析产物的快照。重新导入是新版本，不覆盖旧行——回滚靠它。"""

    __tablename__ = "document_version"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("document.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        enum_column(VersionStatus), nullable=False, default=VersionStatus.PENDING.value
    )
    # 解析器标识与版本：IR 结构变更后要能筛出需要重解析的版本
    parser: Mapped[str | None] = mapped_column(String(SHA256_HEX_MAX_LENGTH))
    parser_version: Mapped[str | None] = mapped_column(String(32))
    ir_bucket: Mapped[str | None] = mapped_column(String(SHA256_HEX_MAX_LENGTH))
    ir_object_key: Mapped[str | None] = mapped_column(String(OBJECT_KEY_MAX_LENGTH))
    ir_sha256: Mapped[str | None] = mapped_column(String(SHA256_HEX_MAX_LENGTH))
    ir_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    # 正文规范化后的摘要：内容没变就跳过重新 embedding
    content_sha256: Mapped[str | None] = mapped_column(String(SHA256_HEX_MAX_LENGTH), index=True)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 对外可见开关。重建索引时新建版本置 active、旧版本置 inactive，不删行
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    failure_reason: Mapped[str | None] = mapped_column(String(1024))
    indexed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    # 同上：与 document 之间存在两条外键路径，显式指定本行的 document_id
    document: Mapped[Document] = relationship(
        back_populates="versions", foreign_keys="DocumentVersion.document_id"
    )
    chunks: Mapped[list[Chunk]] = relationship(
        back_populates="version", cascade="all, delete-orphan", order_by="Chunk.ordinal"
    )

    __table_args__ = table_args(
        UniqueConstraint("document_id", "version_no", name="uq_document_version_document_no"),
        Index("ix_document_version_document_active", "document_id", "is_active"),
    )


class Chunk(TimestampMixin, TenantMixin, Base):
    """检索命中单位。文本必须在这里，Milvus 只是它的派生索引。"""

    __tablename__ = "chunk"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    # 冗余 document_id：按文档批量删块与权限重算都以文档为单位，避免多一次 join
    document_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    version_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("document_version.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False, comment="版本内序号，从 0 开始")
    kind: Mapped[str] = mapped_column(
        enum_column(ChunkKind), nullable=False, default=ChunkKind.TEXT.value
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    # 面包屑路径，用于引用展示与「同章节相邻块」拼接
    section_path: Mapped[str | None] = mapped_column(String(OBJECT_KEY_MAX_LENGTH))
    heading: Mapped[str | None] = mapped_column(String(512))
    page_start: Mapped[int | None] = mapped_column(Integer)
    page_end: Mapped[int | None] = mapped_column(Integer)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 该行的向量属于哪个语义空间；换模型时靠它区分可复用与需重算
    embedding_model: Mapped[str] = mapped_column(String(128), nullable=False)
    text_sha256: Mapped[str] = mapped_column(String(SHA256_HEX_MAX_LENGTH), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # 层级检索（小块召回、大块喂模型）指回父块；不设级联删除，父块独立管理
    parent_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("chunk.id", ondelete="SET NULL")
    )
    # 重切闸的落点：本行是在哪个 `ChunkConfig.digest()` 下切出来的。
    #
    # 取 NOT NULL + 空串哨件而**不是**可空，是被筛选谓词决定的：重切扫描写的是
    # `chunking_config_sha256 != :digest`，若该列可空，SQL 三值逻辑会让 `NULL != 'x'` 求值为
    # UNKNOWN，历史行**一条都不入选**——「该重切的没重切」是最难发现的那一侧错。
    # 这与仓库一般偏好（空串 vs None 用 None 表缺失）相反，代价是「未知」与「算出来是空串」
    # 在这一列上无法区分，而 digest 恒为 64 位十六进制，空串只可能是「没记过」。
    #
    # 不建索引：全库通常只有一两个取值（选择度接近 0），索引只会拖慢写入。
    #
    # `server_default` 必须是 `sa_text("''")` 而不是空串：SQLAlchemy 把裸字符串**原样**拼进 DDL，
    # `server_default=""` 渲染出的是 `DEFAULT`（后面什么都没有），建表语句当场不合法。
    # 别名 `sa_text` 的原因见文件头 import 处（被本类的 `text` 列遮蔽）。
    chunking_config_sha256: Mapped[str] = mapped_column(
        String(SHA256_HEX_MAX_LENGTH),
        nullable=False,
        server_default=sa_text("''"),
        comment="重切闸：本行由哪个 ChunkConfig.digest 切出，空串表示历史行未记录",
    )
    # 贡献本块的 IR 节点下标（升序 int 列表），引用溯源与「第几页没进检索」都靠它。
    #
    # 可空**不是**语义选择而是 DDL 约束逼出来的：MySQL 8.4 的 JSON 列不接受字面量 DEFAULT，
    # 要 NOT NULL 只能写 `server_default=sa_text("(json_array())")`，而那串在测试用的 SQLite 上
    # 不是合法 DDL（`conftest.py` 直接 create_all）。所以这里是「NULL = 未知」，
    # 写路径（services/indexing）恒赋值，判读时与 chunking_config_sha256 一起看。
    # 同样不建索引：这一列从不进谓词。
    node_indices: Mapped[list[int] | None] = mapped_column(
        JSON, comment="贡献本块的 IR 节点下标，升序；NULL 表示迁移前的历史行"
    )

    version: Mapped[DocumentVersion] = relationship(back_populates="chunks")

    __table_args__ = table_args(
        UniqueConstraint("version_id", "ordinal", name="uq_chunk_version_ordinal"),
        Index("ix_chunk_tenant_document", "tenant_id", "document_id"),
    )
