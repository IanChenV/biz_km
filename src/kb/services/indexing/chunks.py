"""`ChunkPlan` → `chunk` 表：前缀复用、两遍写父链、不可入库整版拒收。

写入语义不是「整批替换」，而是**复用命中前缀的 reconcile**。决定性的理由不是性能，是主键：
`vectorstore/schema.py:137-143` 的 Milvus 主键就是 `chunk.id`（`auto_id=False`，列描述写着
「重灌与 upsert 都靠它对齐」），而 `ingest_job.attempts/max_attempts` 意味着重跑是常态路径。
整批替换会让内容一字未变的分块换掉主键，派生索引里那批向量立刻变成对不上号的孤儿——
「MySQL 是真相源、Milvus 是派生索引」这条第一原则要避免的正是这个。所以本模块里
「哪些行的 id 不许动」是正确性要求，`reused_ordinals` / `inserted_ordinals` 分开返回也是同一条：
前者是 P3-2b 的「这几行不必重新 embed」，后者是「这几行要算向量」，混成一个数就都没了。

`text_sha256` 在这里第一次被当作**行身份**消费：命中只说明该行的向量仍然对得上正文，
**不说明元数据没变**（改一次 `path_separator` 只重写 `section_path` 一列，而 `digest()`
刻意不含它）。所以前缀命中的行仍要就地 UPDATE 非文本列——「命中即跳过整行」会留下一批
旧面包屑，而且无从发现。

`ordinal` 侧的三条不变式共同决定删除是安全的：库里同版本的 ordinal 从 0 稠密（本函数校验）、
`parent_ordinal < ordinal`（`chunking/draft.py:136-142`）、`uq_chunk_version_ordinal`。
第二条推出「保留段（小编号）的行不可能被删除段（大编号）的行引用」，这才是保留行父链的
**全部**保障——不是删除顺序。第三条与「删除段与新插入段的 ordinal 重叠」合起来要求
**先 flush 删除再插入**：唯一约束是立即生效的，不能指望 unit-of-work 自己排对顺序。

**别再把「降序删尾段」当成保障**（2026-12-08 实测推翻）：同一 mapper 的多条
`session.delete` 会被 unit of work 合成一次 executemany，发射顺序由 SQLAlchemy 决定而不是我请求的
顺序——实测两条 `DELETE FROM chunk WHERE chunk.id = ?` 的 params 是 `[(3,), (4,)]`，即按插入序，
与我写的 `reversed()` 相反。所以删除段内部确实会瞬时触发一次 `fk_chunk_parent` 的 `SET NULL`，
但那次 SET NULL 只落在紧接着同批删掉的行上（它自己的父先走），保留行一条都碰不到。
`tests/test_indexing_chunks.py::test_deleting_the_tail_never_touches_a_kept_row_parent` 断的就是
这个结果；将来若放宽 `parent_ordinal < ordinal`（允许父序号大于子序号），它会红。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Column, Enum, String, select, type_coerce, update
from sqlalchemy.orm import Session

from ...db.models import Chunk, DocumentVersion
from ...services.chunking import (
    CHUNK_TEXT_MAX_STORE_BYTES,
    ChunkDraft,
    ChunkNote,
    ChunkPlan,
)
from .errors import ChunkUnstorableError, ChunkWriteStateError
from .target import ChunkWriteTarget

__all__ = ["ChunkWriteResult", "write_chunks"]

#: 与 `storage/ir_store.py:53` 同一写法：列宽是 String(64)，摘要口径换算法就得同时改模型
_SHA256_HEX_RE = re.compile(r"\A[0-9a-f]{64}\Z")


def _enum_columns_of_chunk() -> tuple[tuple[Column[Any], tuple[str, ...]], ...]:
    """`chunk` 上会走 `Enum` 结果处理器的列，连同各自的合法取值。

    **从 mapper 元数据推导，不手写名单**：漏掉一列的形态正是下面那条守卫要抓的行加载期
    下场——SQLite 抛裸 `LookupError`，MySQL 连炸都不炸、静默折成空串（规矩 11 的两支），
    而漏的人永远是「以后加枚举列的人」，不是本轮写它的人。
    取值也一并从元数据拿（`Enum.enums` 就是 `values_callable` 落出来的那串），
    免得这里再抄一份 `ChunkKind` 成员表变成第二口径。
    """
    found: list[tuple[Column[Any], tuple[str, ...]]] = []
    for column in Chunk.__mapper__.columns:
        column_type = column.type
        if isinstance(column_type, Enum):
            found.append((column, tuple(column_type.enums)))
    return tuple(found)


#: 模块加载期算一次：mapper 元数据在进程内不变，且这条推导本身就是「当前只有 `kind` 一列」
#: 的证据（实测 `('kind',)`），加列时会连带出现在这里，不需要有人记得回来补
_CHUNK_ENUM_COLUMNS = _enum_columns_of_chunk()

#: 「命中即相同」的两列，就地更新时必须跳过。
#:
#: `ordinal` 是位置、`text` 是内容，两者都一致才叫复用；写回去虽是同一个值，
#: 却让一次「元数据刷新」在 binlog 里变成整行改写，重切排查时看不出谁真的变了。
_IDENTITY_COLUMNS = ("ordinal", "text")


@dataclass(frozen=True, slots=True)
class ChunkWriteResult:
    """一次 reconcile 的账目。集合字段一律升序 tuple——「确定性靠纯返回元组」是既有口径。

    `notes` / `fingerprint` / `config_digest` 是给编排层的：分块层「只留痕不裁决」，
    编排层拿不到留痕就等于留痕白做（这些值要进 `ingest_job.payload` 与日志）。
    """

    version_id: int
    #: 下标即 ordinal，与 `plan.drafts` 一一对应
    chunk_ids: tuple[int, ...]
    reused_ordinals: tuple[int, ...]
    inserted_ordinals: tuple[int, ...]
    deleted: int
    notes: tuple[ChunkNote, ...]
    fingerprint: str
    config_digest: str


def _require_digest(digest: object) -> str:
    """digest 必须是 64 位小写十六进制。

    写坏它等于把重切闸换成噪声：大写或短串永远不等于任何 `ChunkConfig.digest()` 的输出，
    于是那批行会被反复判定成「需重切」，而没人能看出是谁写坏的。
    """
    if not isinstance(digest, str) or not _SHA256_HEX_RE.match(digest):
        raise ValueError("config_digest 必须是 64 位小写十六进制串")
    return digest


def _require_all_storable(drafts: tuple[ChunkDraft, ...]) -> None:
    """任一块超 `Chunk.text` 的列容量红线就整版拒收，且必须发生在碰库之前。

    不摘块：`ChunkPlan.__post_init__` 要求 ordinal 从 0 稠密（`draft.py:250-254`），
    摘一块既破坏稠密性、又让节点覆盖不再完整，而计划本身没有「安全摘除一块」的操作。
    真正的处置（拆块 / 判失败 / 放行）要等有 worker 与后台展示那一轮再定。
    """
    for draft in drafts:
        if draft.is_storable:
            continue
        raise ChunkUnstorableError(
            f"ordinal {draft.ordinal} 的正文为 {draft.text_bytes} 字节，"
            f"超过 chunk.text 的列容量红线 {CHUNK_TEXT_MAX_STORE_BYTES}，整个计划拒收",
            detail={
                "ordinal": draft.ordinal,
                "text_bytes": draft.text_bytes,
                "limit": CHUNK_TEXT_MAX_STORE_BYTES,
            },
        )


def _require_version(session: Session, target: ChunkWriteTarget) -> None:
    """版本行必须存在、属于本租户、且属于 target 说的那个文档。

    守卫排在建行之前有两个理由。其一是 `Chunk.document_id` **没有外键**（冗余列，见
    `db/models/content.py:257-258`），坏 id 不会在 INSERT 时被数据库发现，只会写出一批孤儿行。
    其二是形状：`Chunk.version_id` 有 FK，坏 version_id 会撞成 `IntegrityError`，
    而那是 500 而不是「两侧不一致」的 409（与 `storage/ir_store.load_ir` 把「对象不存在」
    报成 409 同一个判断）。

    这里只取标量列、不 `session.get(DocumentVersion, ...)`：只需要两个字段，
    把版本实例拉进 identity map 只是多一次无谓的 lazy-load 面。
    注意**调用方自己加载过 `version.chunks` 并不破坏本函数**——曾担心 `delete-orphan`
    会让直接删子行变成「`version_id` 置 NULL」（该列 NOT NULL），实测不会，
    由 `test_a_caller_that_already_loaded_the_version_collection_can_still_reconcile` 钉住。
    """
    # `scalars()` 不是可选的写法偏好：`execute(...).one_or_none()` 返回的是 `Row`，
    # 拿 `(1,) != 1` 判文档归属会让每一条合法写入都被拒成 409
    row = session.scalars(
        select(DocumentVersion.document_id).where(
            DocumentVersion.id == target.version_id,
            DocumentVersion.tenant_id == target.tenant_id,
        )
    ).one_or_none()
    if row is None:
        raise ChunkWriteStateError(
            f"版本 {target.version_id} 在租户 {target.tenant_id} 下不存在",
            detail={"version_id": target.version_id, "tenant_id": target.tenant_id},
        )
    if row != target.document_id:
        raise ChunkWriteStateError(
            f"版本 {target.version_id} 属于文档 {row}，与写入目标的 {target.document_id} 不符",
            detail={"version_document_id": row, "target_document_id": target.document_id},
        )


def _require_readable_enums(session: Session, target: ChunkWriteTarget) -> None:
    """库里枚举列的取值必须仍在代码枚举内，否则报 409，**不要**让行加载去出规矩 11 的下场
    （SQLite 抛裸 `LookupError`；MySQL 更安静，见下）。

    `_existing_rows` 加载的是 `Chunk` 实体，而 `enum_column` 的结果处理器在行加载期就把枚举外的
    取值抛成 `LookupError`（本机 SQLite 实测 `sqlalchemy/sql/sqltypes.py:1895`；真 MySQL 上
    这一步不抛，`mysql.ENUM` 把脏值静默折成空串，规矩 11 的 MySQL 那支）。`core/errors.py` 只把
    `AppError` 映射成 4xx，所以那一档异常在 HTTP 侧是 500「未知异常」、在 worker 侧是一条没有
    「数据坏了」这个形状的失败——而它明明是「两侧不一致，该修的是那一行」，与 ordinal 不稠密同族，
    所以走 `ChunkWriteStateError`（409）。

    脏值怎么进库有两条真路径，都不需要假设：SQLite 侧 `Enum` 默认不生成 CHECK（实测建表 DDL 里没有，
    `make_chunk` 写什么都收）；MySQL 侧列定义是 ENUM('text','table',...)，strict 模式拒非法值，
    但**枚举成员被删或改名**后旧行就落在代码枚举之外——回滚一次部署即可复现。

    谓词用 `type_coerce(..., String())` 而不是 `cast(..., String())`：要的是「别套 Enum
    结果处理器」，不是「让数据库做一次类型转换」。后者在两种方言上是两串不同的 SQL，
    前者是一行的取数口径。
    NULL 不会被这套谓词捞出（`NULL NOT IN (...)` 求值为 UNKNOWN），而 `None` 过一个 Enum 结果处理器
    本来就不报错——只在「非空但读不懂」上失败，与可空列的现状一致。
    """
    for column, allowed in _CHUNK_ENUM_COLUMNS:
        raw = type_coerce(column, String())
        offending = session.execute(
            select(Chunk.ordinal, raw)
            .where(
                Chunk.version_id == target.version_id,
                raw.notin_(allowed),
            )
            .order_by(Chunk.ordinal.asc())
        ).all()
        if not offending:
            continue
        raise ChunkWriteStateError(
            f"版本 {target.version_id} 已有分块的 {column.key} 取值不在代码枚举内，"
            "这些行读不出来：先修那几行，或把取值补回枚举",
            # message 面向用户，不回显库里的原始串；detail 只进日志（`errors.py:75-77`），
            # 那里越具体越好——排查的人要的就是「缺了哪个成员名」
            detail={
                "column": column.key,
                "ordinals": [int(ordinal) for ordinal, _ in offending],
                "seen": sorted({str(value) for _, value in offending}),
            },
        )


def _existing_rows(session: Session, target: ChunkWriteTarget) -> list[Chunk]:
    """该版本已有的行，按 ordinal 升序，且必须恰为 `range(len(rows))`。

    前缀复用是按「下标 == ordinal」推进的，库里缺号会让它悄悄错位——把新块挂到错误的旧行上。
    坏数据在这里显式失败，而不是猜一个补齐方案。
    """
    rows = list(
        session.scalars(
            select(Chunk).where(Chunk.version_id == target.version_id).order_by(Chunk.ordinal.asc())
        )
    )
    expected = list(range(len(rows)))
    actual = [row.ordinal for row in rows]
    if actual != expected:
        raise ChunkWriteStateError(
            f"版本 {target.version_id} 已有分块的 ordinal 不稠密，前缀复用无法安全推进",
            detail={"expected": expected, "actual": actual},
        )
    return rows


def _divergence_point(rows: list[Chunk], drafts: tuple[ChunkDraft, ...]) -> int:
    """第一个正文摘要对不上的位置。两侧都跑满则取较短一侧的长度。

    收缩（新计划更短）与增长（新计划更长）都落在这里：`limit = min(...)` 之后，
    尾段删除与新增插入各自接管一侧，不需要分叉出两条代码路径。
    """
    limit = min(len(rows), len(drafts))
    index = 0
    while index < limit and rows[index].text_sha256 == drafts[index].text_sha256:
        index += 1
    return index


def _columns_from(draft: ChunkDraft, digest: str) -> dict[str, object]:
    """草案能提供的列值。**一律取 `ChunkDraft` 的 property，不在这一层另算一套。**

    第二套口径迟早与 `text` 脱钩，而脱钩的旧 `text_sha256` 意味着旧向量被当成仍然有效。
    """
    return {
        "ordinal": draft.ordinal,
        "kind": draft.kind.value,
        "text": draft.text,
        "section_path": draft.section_path,
        "heading": draft.heading,
        "page_start": draft.page_start,
        "page_end": draft.page_end,
        "char_count": draft.char_count,
        "token_count": draft.token_count,
        "text_sha256": draft.text_sha256,
        "chunking_config_sha256": digest,
        # JSON 列收 list；tuple 也序列化成数组，但声明上是 `list[int] | None`，按声明给
        "node_indices": list(draft.node_indices),
    }


def _refresh_kept(row: Chunk, draft: ChunkDraft, target: ChunkWriteTarget, digest: str) -> None:
    """就地更新命中行：主键不动，非文本列跟上新计划。

    不写 `text` / `ordinal` / `text_sha256`（命中即相同）也不写 `version_id`。
    `is_active` 跟 target 走：它是调用方对「这一版的块现在可见吗」的声明，
    不跟着更新就会让重跑永远无法把一批旧行放行或收回。
    """
    for key, value in _columns_from(draft, digest).items():
        if key in _IDENTITY_COLUMNS:
            continue
        setattr(row, key, value)
    row.embedding_model = target.embedding_model
    row.is_active = target.is_active


def write_chunks(
    session: Session,
    plan: ChunkPlan,
    target: ChunkWriteTarget,
    config_digest: str,
) -> ChunkWriteResult:
    """把一个 `ChunkPlan` 落进 `chunk` 表，并回填 `DocumentVersion.chunk_count`。

    事务边界属于调用方：本函数只 flush，不 commit——入库 worker 要把「写块」与
    「记 job 进度」放进同一个 unit of work。

    不碰 `DocumentVersion.status` 与 `indexed_at`：本轮写完只是「块落住了」，
    版本就绪要等 embedding 与 Milvus upsert 之后判定，现在说 READY 是假声明。
    """
    digest = _require_digest(config_digest)
    drafts = plan.drafts
    _require_all_storable(drafts)
    _require_version(session, target)
    # 必须排在 `_existing_rows` 之前：加载实体本身就是会炸的那一步，守卫晚一步就没机会说话
    _require_readable_enums(session, target)
    rows = _existing_rows(session, target)

    kept = _divergence_point(rows, drafts)
    deleted = len(rows) - kept

    # 尾段删除后**必须显式 flush**：新行的 ordinal 与被删段重叠，`uq_chunk_version_ordinal`
    # 是立即生效的唯一约束，不能指望 unit of work 自己把 DELETE 排到 INSERT 前面。
    # 循环顺序不写 `reversed()`：实测它决定不了 SQL 发射顺序（见文件 docstring 那段推翻记录）
    for row in rows[kept:]:
        session.delete(row)
    session.flush()

    created: list[Chunk] = []
    for draft in drafts[kept:]:
        chunk = Chunk(
            tenant_id=target.tenant_id,
            document_id=target.document_id,
            version_id=target.version_id,
            embedding_model=target.embedding_model,
            is_active=target.is_active,
            # 父行此刻可能还不存在，parent_id 留给第二遍
            parent_id=None,
            **_columns_from(draft, digest),
        )
        session.add(chunk)
        created.append(chunk)
    session.flush()

    for row, draft in zip(rows[:kept], drafts[:kept], strict=True):
        _refresh_kept(row, draft, target, digest)
    session.flush()

    final = [*rows[:kept], *created]
    _resolve_parents(final, drafts)
    session.flush()

    expected = len(final)
    session.execute(
        update(DocumentVersion)
        .where(
            DocumentVersion.id == target.version_id,
            DocumentVersion.tenant_id == target.tenant_id,
        )
        .values(chunk_count=expected)
    )
    session.flush()
    # **回读比数，不信 rowcount**（CLAUDE.md 规矩 12）。此处原先写的是「pymysql 报改变行数、
    # SQLite 报匹配行数，所以第一次重放会报回填没落上」——那个归因 2026-12-16 步 C' 撤掉：
    # 经本仓通路两侧都报匹配数（`CLIENT.FOUND_ROWS`，canonical 在 `rules/indexing.md`
    # 「结算不信任 rowcount」那一格），那一次重放在两根管子上是两个数而不是两个方言。
    # 判据仍只能是回读：`attempts/max_attempts` 意味着重跑是常态路径，而计数说不清
    # 「这列本来就是我打算写的值」与「这一行压根没匹配到」是不是同一件事。
    # 不关 `synchronize_session`：本层的用例（以及 `eval_seed`）随后要 `session.get` 这一行读块数，
    # 不同步就会读到陈旧值——要换的是判据，不是 ORM 的同步语义。
    recorded = session.execute(
        select(DocumentVersion.chunk_count).where(
            DocumentVersion.id == target.version_id,
            DocumentVersion.tenant_id == target.tenant_id,
        )
    ).first()
    if recorded is None:
        # 前置守卫已查过；走到这里说明两次读之间版本行被人删了。与下一支分开 reason：
        # 「行没了」重放也不会更好，「数不对」是有别人在写同一行（规矩 10：码不许互相顶替）。
        raise ChunkWriteStateError(
            f"回填 chunk_count 时版本 {target.version_id} 的行已不在本租户下",
            detail={"version_id": target.version_id, "reason": "version_missing"},
        )
    landed = recorded[0]
    if landed != expected:
        raise ChunkWriteStateError(
            f"版本 {target.version_id} 的 chunk_count 回填后为 {landed}，应为 {expected}",
            detail={
                "version_id": target.version_id,
                "expected": expected,
                "recorded": landed,
                "reason": "count_not_written",
            },
        )

    return ChunkWriteResult(
        version_id=target.version_id,
        chunk_ids=tuple(row.id for row in final),
        reused_ordinals=tuple(draft.ordinal for draft in drafts[:kept]),
        inserted_ordinals=tuple(draft.ordinal for draft in drafts[kept:]),
        deleted=deleted,
        notes=plan.notes,
        fingerprint=plan.fingerprint(),
        config_digest=digest,
    )


def _resolve_parents(rows: list[Chunk], drafts: tuple[ChunkDraft, ...]) -> None:
    """第二遍：把 `parent_ordinal` 翻译成 `parent_id`。

    映射必须**同时覆盖保留行与新行**——新块的父完全可以是上一轮留下的旧行。
    只映射新插入的行会让「新子块挂旧父块」落成 `parent_id=NULL`，层级检索就此断掉，
    而且断得毫无声响（NULL 是合法值）。
    """
    by_ordinal = {row.ordinal: row.id for row in rows}
    for row, draft in zip(rows, drafts, strict=True):
        desired: int | None = None
        if draft.parent_ordinal is not None:
            parent = by_ordinal.get(draft.parent_ordinal)
            if parent is None:
                raise ChunkWriteStateError(
                    f"ordinal {draft.ordinal} 的父序号 {draft.parent_ordinal} 在计划里没有对应行",
                    detail={"ordinal": draft.ordinal, "parent_ordinal": draft.parent_ordinal},
                )
            desired = parent
        # 只在值真不同时赋值：全库重切时绝大多数行的父链没变，无谓 UPDATE 是纯噪声
        if row.parent_id != desired:
            row.parent_id = desired
