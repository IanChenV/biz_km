"""引用层的取数：四张表的批量查询与它们的值对象都留在这里。

分成两个模块的理由是**关注点不同**，不是凑行数。本模块只回答「库里这几行长什么样」，
`citations.py` 只回答「这一行还能不能被引用」。判读要的证据（原因码、顺序、丢弃形状）
都在那边，这里不出现 `DropReason`，也**不 import `citations`**——依赖是单向的：
引用层依赖取数层，取数层不认识引用层。

## 枚举列一律按原始串读

这是本模块存在的首要原因，也是 `citations.py` 的判读能够 fail-closed 的前提。

`select(Chunk)` 这类整体加载由 SQLAlchemy 的行加载器把 `chunk.kind` 送进 `Enum` 的结果
处理器，遇到枚举外的取值**在加载期**就抛 `LookupError`（本机 SQLite 实测：
`'ghost' is not among the defined enum values. Enum name: chunkkind`）。那一抛比调用方
任何判定都早——一条脏行不是丢一条，而是把整批引用装配变成 500。**这句只对 SQLite 成立**：
真 MySQL 的行加载不抛，`mysql.ENUM` 把成员外的值静默折成空串（CLAUDE.md 规矩 11；机制量在
`ingest_job.status` 上，见 `services/ingest/progress.py` 的模块口径三）——500 换成零信号，
只能窄读这一点两支都一样。而且这不是理论风险：
SQLite 侧那列本就是普通 VARCHAR（SQLAlchemy 的 `Enum` 默认不生成 CHECK，实测建表 DDL
里没有），MySQL 非 strict 的 `sql_mode` 会把枚举外的值写成空串，再加上「代码里枚举收窄了、
库里还留着旧取值」，三条路都能造出读不出来的行。

出路只有「别让结果处理器碰到那一列」：`cast(<enum_column>, String())` 绕开处理器拿到原始串，
判读交回 Python。`populate_existing` 一类 execution_options **不解决**这个问题——它只强制
重发 SELECT，行加载期照样抛。

两条边界要说准：

- **`enum_column` 落库存的就是成员 value**（`db/models/enums.py` 的 `values_callable`），
  所以 CAST 与枚举装载在正常行上同值。**CAST 在真 MySQL 8.4 上有读数了**（2026-12-13 步 L 的
  L1，`tests/test_mainline_stack_server.py`：真链跑完 `load_citations` 装配出引用，`chunk.kind`
  走的就是这一条；同轮另有两列读回 `'ready'` 与 `'rejected'`），口径与 SQLite 同值。
  **仍未证的只剩「库里真有枚举外取值」那一支**（MySQL strict 下写不进去，要手工造行才量得到）：
  那种行拿到的是原始脏串，仍然落到判读失败这一侧，方向不变。
- 本模块其余查询**只取标量列**（`id / title / principal_ref`），枚举列根本不进结果集，
  因此不存在同一档暴露面。日后若要读 `Tenant.status` / `KnowledgeBaseStatus` 之类，
  得按同一条规矩加 CAST，而不是改回整实体加载。

`known_kind` 读不懂返回 `None`，**不降级成 `text`**：那会让一条分块口径写错类型的块带着
正常引用身份进答案，而 `kind` 正是下游决定「这块怎么展示、算不算正文」的输入。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import String, cast, select

from kb.db.models import Chunk, Document, DocumentAcl, DocumentVersion
from kb.db.models.enums import ChunkKind, PrincipalType
from kb.services.acl.principals import principal_ref

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.orm import Session


@dataclass(frozen=True)
class ChunkRow:
    """引用层真正要读的 `chunk` 列，**逐列取回而不是加载实体**。

    字段序与 `chunk_rows` 的 select 列序一致，但构造走关键字而不靠位置，避免日后加列时
    静默错位。不含 `char_count / token_count / embedding_model / chunking_config_sha256 /
    node_indices`：引用层不判它们，多取一列就多一份「看起来在用其实没用」的耦合。
    `kind` 是原始串——判读在 `known_kind`，不在 SQLAlchemy 的结果处理器里。
    """

    id: int
    tenant_id: int
    document_id: int
    version_id: int
    ordinal: int
    is_active: bool
    text: str
    kind: str
    text_sha256: str
    heading: str | None
    section_path: str | None
    page_start: int | None
    page_end: int | None


def known_kind(raw: object) -> str | None:
    """枚举外的 `chunk.kind` → None（调用方据此丢弃），认得则回成员 value 的规范串。

    回 `.value` 而不是成员本身：`Citation.kind` 是字符串，会被序列化进响应与日志，
    枚举对象的 `str()` 在不同 Python 版本上不是稳定契约。
    """
    try:
        return ChunkKind(str(raw)).value
    except ValueError:
        return None


def chunk_rows(session: Session, chunk_ids: Sequence[int]) -> dict[int, ChunkRow]:
    """一次 `IN` 取回全部命中行。

    **不带租户谓词**：跨租命中要能报成 `TENANT_MISMATCH` 而不是 `MISSING`。读回来的行只在
    判定通过后才会进 `Citation`，所以「按 id 取、在 Python 里判租」不会扩大出口，
    只多读一行永远发不出去的数据。

    逐列 select 而**不是** `select(Chunk)`：见模块 docstring 的「枚举列一律按原始串读」。
    """
    if not chunk_ids:
        return {}
    stmt = select(
        Chunk.id,
        Chunk.tenant_id,
        Chunk.document_id,
        Chunk.version_id,
        Chunk.ordinal,
        Chunk.is_active,
        Chunk.text,
        cast(Chunk.kind, String()).label("kind"),
        Chunk.text_sha256,
        Chunk.heading,
        Chunk.section_path,
        Chunk.page_start,
        Chunk.page_end,
    ).where(Chunk.id.in_(chunk_ids))
    rows: dict[int, ChunkRow] = {}
    for raw in session.execute(stmt):
        row = ChunkRow(
            id=int(raw.id),
            tenant_id=int(raw.tenant_id),
            document_id=int(raw.document_id),
            version_id=int(raw.version_id),
            ordinal=int(raw.ordinal),
            is_active=bool(raw.is_active),
            text=str(raw.text),
            kind=str(raw.kind),
            text_sha256=str(raw.text_sha256),
            heading=None if raw.heading is None else str(raw.heading),
            section_path=None if raw.section_path is None else str(raw.section_path),
            page_start=None if raw.page_start is None else int(raw.page_start),
            page_end=None if raw.page_end is None else int(raw.page_end),
        )
        rows[row.id] = row
    return rows


def active_version_ids(session: Session, version_ids: Sequence[int]) -> frozenset[int]:
    """只回「还在且 active」的版本 id。

    缺失与 inactive 在这里合并成同一个答案：对引用而言两者都是「这一版对外不生效」。

    这里**不**受枚举列加载问题影响，是有意选择的形状而非疏漏：只 select `DocumentVersion.id`，
    `status`（同为 `enum_column`）根本不进结果集，规矩 11 的两支下场（SQLite 的
    `LookupError`、MySQL 的静默空串）都无从触发。判活只需要 `is_active`，`status` 的语义
    （PENDING / READY / FAILED）与「能不能引用」无关，把它取回来只会新增一条
    「脏 status 让整批引用 500（MySQL 侧则是沉默）」的暴露面。
    """
    if not version_ids:
        return frozenset()
    stmt = select(DocumentVersion.id).where(
        DocumentVersion.id.in_(version_ids),
        DocumentVersion.is_active.is_(True),
    )
    return frozenset(int(value) for value in session.scalars(stmt))


def live_titles(session: Session, document_ids: Sequence[int]) -> dict[int, str]:
    """未软删文档的标题。不在结果里就等于「不可引用」，不再区分软删与缺失。

    同 `active_version_ids`：只取 `id / title`，`Document` 上那三个枚举列
    （`source / status / acl_level`）不进结果集，因此规矩 11 的两支下场都不在：SQLite 侧没有
    脏枚举把装配打成 500 的面，MySQL 侧也没有静默空串混进引用集的面。
    """
    if not document_ids:
        return {}
    stmt = select(Document.id, Document.title).where(
        Document.id.in_(document_ids),
        Document.deleted_at.is_(None),
    )
    return {int(doc_id): str(title) for doc_id, title in session.execute(stmt)}


def materialized_principals(
    session: Session, *, document_ids: Sequence[int], tenant_id: int
) -> dict[int, tuple[str, ...]]:
    """把 `document_acl` 的两列拼回索引那侧的串，按文档分组。

    带 `tenant_id` 谓词：这张表按文档查主体，而文档 id 是全局自增的，不带谓词就等于把
    别人的授权读进本进程再丢掉。

    `principal_type` 走 `cast(..., String)` 而不是直接选列：那列的 ORM 类型是
    `Enum(PrincipalType)`，读到枚举外的值会先抛 `LookupError`（本机 SQLite 实测），于是
    `_compose_principal` 的 fail-closed 分支**永远到不了**；MySQL 那支更安静——不抛，
    静默折成空串（规矩 11）。取回原始串才让「读不懂就丢这一条」
    成为事实而不是承诺。
    """
    if not document_ids:
        return {}
    stmt = select(
        DocumentAcl.document_id,
        cast(DocumentAcl.principal_type, String()),
        DocumentAcl.principal_ref,
    ).where(
        DocumentAcl.tenant_id == tenant_id,
        DocumentAcl.document_id.in_(document_ids),
    )
    grouped: dict[int, set[str]] = {}
    for doc_id, raw_type, raw_ref in session.execute(stmt):
        ref = _compose_principal(raw_type, raw_ref)
        if ref is not None:
            grouped.setdefault(int(doc_id), set()).add(ref)
    # 元组化并排序：frozen 值对象里的集合字段一律用有序元组，
    # 让「同一份库两次装配产出同一个对象」成为可比的事实而不是巧合
    return {doc_id: tuple(sorted(refs)) for doc_id, refs in grouped.items()}


def _compose_principal(raw_type: object, raw_ref: object) -> str | None:
    """(type, 裸 id) → 索引那侧的主体串。读不懂就返回 None（fail-closed）。

    脏值有两个来路：MySQL 非 strict 的 `sql_mode` 会把枚举外的值写成空串，而 SQLite 侧那列
    本就是普通 VARCHAR。此外「代码里的枚举收窄了、库里还留着旧取值」也走到这里。
    不猜前缀：拼错一个字符的后果是文档对全员不可见，而「不认这一条」的后果只是这一条不授权。
    """
    try:
        kind = PrincipalType(str(raw_type))
    except ValueError:
        return None
    try:
        return principal_ref(kind, str(raw_ref))
    except ValueError:
        return None


__all__ = [
    "ChunkRow",
    "active_version_ids",
    "chunk_rows",
    "known_kind",
    "live_titles",
    "materialized_principals",
]
