"""P5 金标的装配半边：种 `CORPUS`、只走生产写入链，并替索引侧记账 RPC。

**为什么新开一份而不是 import `test_mainline_lite`**：主链用例是「两篇文档、四个人、一次权限
撤销」的形状，金标要的是「四篇文档、三个身份、五个版本」，两者共享的只有**同一批链路基元**
（`parse_document` → `store_ir` → `load_ir` → `chunk_document` → `write_chunks` →
`materialize_document_acl` → `vectorize_version`）。tests 之间互不 import 是全仓既有口径——
共享的东西一律住不带 `test_` 前缀的模块（`factories.py` / `stubs.py` / `storage_fakes.py` /
`acl_materialize_support.py`），而 import 一个测试模块会连带把它的 fixture 与 autouse 冲库钩子
一起拖进金标文件。金标**不能**沿用那个 autouse 冲库钩子：每用例重建一次索引，Lite 的
`delete + 重灌` 会造出不同的小 segment 布局，而 Lite 的 BM25 IDF **只在 segment 内统计**
（CLAUDE.md 已记），于是同一份语料在不同用例次序下给出不同的分。装配因此只做一次，
清库也只排在种子之前一次。

**这里不手写任何 `DocumentAcl` / `Chunk` / 索引行**——与主链用例同一条纪律。金标钉的是「生产链
跑出来的数」，手写行会让基线退化成自己造给自己测的装置。
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

import factories as f
from kb.core.config import Settings
from kb.db.models import Chunk, Document, DocumentVersion
from kb.db.models.enums import AclLevel
from kb.evaluation.corpus import CORPUS
from kb.evaluation.spans import SpanRow
from kb.llm.policy import RetryPolicy
from kb.services.acl import materialize_document_acl
from kb.services.chunking import ChunkConfig, chunk_document
from kb.services.indexing import (
    ChunkWriteTarget,
    VectorWriteTarget,
    vectorize_version,
    write_chunks,
)
from kb.services.parsing import ParseLimits, digest_document, parse_document
from kb.services.retrieval.config import DEFAULT_COLLECTION
from kb.services.storage import ensure_bucket, load_ir, store_ir
from kb.vectorstore import schema as vs
from storage_fakes import BUCKET, _StubStorage
from stubs import DIM, MODEL, StubEmbedder, embedding_spec

#: 与 `Settings.milvus_collection` 的默认值、`retrieval.config.DEFAULT_COLLECTION` 同一个串。
#: 这里取常量而不是写字面量，是为了让「金标跑的就是线上那个集合名」在改任何一侧时都当场红
COLLECTION = DEFAULT_COLLECTION

#: 一批几条。刻意小于单篇文档的分块数，「真分块数 → 真批次数」才是一次看得见的除法
BATCH_SIZE = 3

#: 业务时钟：naive UTC，且**不等于**墙上时钟。金标不钉时延，但 `indexed_at` 与物化时间必须
#: 出自一个可复现的钟——否则同一份语料在不同日期种出不同的 `updated_at`，而 `acl_version`
#: 是主体集的指纹不是时间序版本，任何「顺手把时间掺进指纹」的改动都会在这里先炸
_CLOCK = datetime(2026, 12, 11, 6, 30, 0, tzinfo=UTC).replace(tzinfo=None)

#: 索引侧要回看的列。`acl_version` 是字面量——`schema.py` 里它只有 FieldSchema 名字，没有常量
_INDEX_FIELDS = ("chunk_id", "version_id", vs.PRINCIPALS_FIELD, "is_active", "acl_version")

#: 三个身份各自一个**平铺**部门（互不父子）。金标不需要组织树：部门基线那一支只要
#: 「这个人属于这个部门」，而 `principals._department_ids` 里 `every = ancestors | set(seeds)`
#: 无条件并入 seeds，所以不写 `department_closure` 行也展开得开（闭包表的形状由
#: `test_retrieval_principals.py` 钉，不在这里重复）
IDENTITIES: tuple[str, ...] = tuple(sorted({"staff", "finance", "outsider"}))


def import_version(
    session: Session,
    store: _StubStorage,
    settings: Settings,
    *,
    tenant: Any,
    document: Document,
    version_no: int,
    file_name: str,
    source: str,
) -> SimpleNamespace:
    """markdown 字节 → IR 落库 → **回读** → 分块 → 写 chunk 行（主链用例的同一条次序）。

    分块吃的是 `load_ir` 回读出来的那份 IR，不是内存里的 `parsed`——「正文渲染只允许走
    `parsing.node_lines`」这句话在内存对象上永远成立，只有绕一圈对象存储才验得到。
    """
    version = f.make_version(session, tenant, document, version_no=version_no)
    limits = ParseLimits.from_settings(settings)
    parsed = parse_document(
        source.encode("utf-8"),
        file_name=file_name,
        mime_type="text/markdown",
        limits=limits,
    )
    digest = digest_document(parsed)
    ensure_bucket(store, bucket=BUCKET)
    location = store_ir(
        store,
        digest=digest,
        bucket=BUCKET,
        tenant_id=tenant.id,
        document_id=document.id,
        version_id=version.id,
    )
    version.ir_bucket = location.bucket
    version.ir_object_key = location.object_key
    version.ir_sha256 = location.sha256
    version.ir_size_bytes = location.size_bytes
    version.content_sha256 = digest.content_sha256
    version.parser = parsed.parser
    version.parser_version = parsed.parser_version
    session.flush()

    reloaded = load_ir(store, location)
    config = ChunkConfig.from_settings(settings)
    plan = chunk_document(reloaded, config)
    write = write_chunks(
        session,
        plan,
        ChunkWriteTarget(
            tenant_id=tenant.id,
            document_id=document.id,
            version_id=version.id,
            embedding_model=MODEL,
            is_active=False,
        ),
        config.digest(),
    )
    return SimpleNamespace(version=version, plan=plan, config=config, write=write)


def materialize_and_embed(
    session: Session, client: Any, embedder: StubEmbedder, *, world: Any
) -> Any:
    """物化 `document_acl`，再把这一版 embed 进索引——生产的作业顺序。"""
    materialized = materialize_document_acl(
        session,
        tenant_id=world.tenant_id,
        document_id=world.document_id,
        now=_CLOCK,
    )
    vector = vectorize_version(
        session,
        client,  # type: ignore[arg-type]
        target=VectorWriteTarget(
            tenant_id=world.tenant_id,
            document_id=world.document_id,
            version_id=world.version_id,
            collection=COLLECTION,
            embedding_model=MODEL,
            embedding_dim=DIM,
        ),
        embedder=embedder,  # type: ignore[arg-type]
        now=_CLOCK,
        retry=RetryPolicy(max_attempts=1),
        sleeper=lambda _: None,
    )
    return SimpleNamespace(materialized=materialized, vector=vector)


def _coords(tenant: Any, document: Document, version: DocumentVersion) -> SimpleNamespace:
    return SimpleNamespace(tenant_id=tenant.id, document_id=document.id, version_id=version.id)


def seed_corpus(
    session: Session, client: Any, store: _StubStorage, settings: Settings
) -> SimpleNamespace:
    """`CORPUS` 的四篇 / 五版全部走完导入 → 分块 → 物化 → 放行，并**激活每篇的现行版**。

    激活是必须的而不是修饰：`vectorize_version` 不碰 `DocumentVersion.is_active`（「向量算完了」
    与「这一版对外生效」是两件事），全不激活的话八条用例统统落在 `all_citations_dropped` 上，
    金标就只剩一格可读。而**只激活末版**正是 `payment-days-after-update` 那条 `forbids` 唯一
    生产得出来的形状——旧版本的索引行仍然 `is_active=True`（两版都真 embed 过），拦住它的只有
    `load_citations` 的 `VERSION_INACTIVE` 闸。这就是金标的证据读数落在**引用集**而不是
    召回集的原因，见 `test_eval_golden.py` 的模块 docstring。
    """
    tenant = f.make_tenant(session, "eval")
    kb = f.make_kb(session, tenant, slug="golden")

    depts: dict[str, Any] = {}
    owners: dict[str, Any] = {}
    askers: dict[str, Any] = {}
    for index, identity in enumerate(IDENTITIES, start=1):
        dept = f.make_department(session, tenant, 100 + index, identity)
        depts[identity] = dept
        # 每个身份造**两个人**：owner 是文档上传者，asker 只靠部门基线看得见。
        # 只有 owner 的话，「看得见」可能来自 `user:<owner>` 那一支，档位基线那一条支路
        # 就没被任何一条用例走过——而它是定案 4 里 grant 之外唯一还在产主体集的东西。
        owners[identity] = f.make_user(
            session, tenant, f"{identity}-owner", primary_dept_id=dept.id
        )
        askers[identity] = f.make_user(
            session, tenant, f"{identity}-asker", primary_dept_id=dept.id
        )

    documents: dict[str, Document] = {}
    versions: dict[tuple[str, int], DocumentVersion] = {}
    resolver: dict[tuple[str, int], tuple[int, int]] = {}
    span_rows: dict[tuple[int, int], tuple[SpanRow, ...]] = {}

    embedder = StubEmbedder(spec=embedding_spec(batch_size=BATCH_SIZE), log=[])

    for doc in CORPUS:
        dept = depts[doc.visible_to]
        owner = owners[doc.visible_to]
        document = f.make_document(
            session,
            tenant,
            kb,
            doc.title,
            acl_level=AclLevel.DEPARTMENT.value,
            created_by=owner.id,
            owner_dept_id=dept.id,
        )
        documents[doc.key] = document
        imported = [
            import_version(
                session,
                store,
                settings,
                tenant=tenant,
                document=document,
                version_no=index,
                file_name=f"{doc.key}.md",
                source=body,
            )
            for index, body in enumerate(doc.versions, start=1)
        ]
        for index, step in enumerate(imported, start=1):
            versions[(doc.key, index)] = step.version
            resolver[(doc.key, index)] = (document.id, step.version.id)
            # 主体集与版本无关，但 `vectorize_version` 读的是**这一版**的行，所以逐版 embed
            materialize_and_embed(
                session, client, embedder, world=_coords(tenant, document, step.version)
            )
        # 现行版 = 最后一版
        imported[-1].version.is_active = True
        session.flush()

        # 只收**这篇文档**的版本行。按累计的 `versions` 字典收会把上一篇文档的版本号
        # 与这一篇的 document_id 配成对，`span_rows` 的键就此指向一个不存在的版本对，
        # 而结构闸会在两份不同坐标之间比较（洞表恒空，且没有任何一处报错）。
        for step in imported:
            span_rows[(document.id, step.version.id)] = _span_rows(session, step.version.id)

    session.commit()

    return SimpleNamespace(
        tenant=tenant,
        kb=kb,
        depts=depts,
        owners=owners,
        askers=askers,
        documents=documents,
        versions=versions,
        resolver=resolver,
        span_rows=span_rows,
        active_pairs=frozenset(
            (document_id, version_id)
            for document_id, version_id in (
                session.execute(
                    select(DocumentVersion.document_id, DocumentVersion.id).where(
                        DocumentVersion.tenant_id == tenant.id,
                        DocumentVersion.is_active.is_(True),
                    )
                )
            )
        ),
    )


def _span_rows(session: Session, version_id: int) -> tuple[SpanRow, ...]:
    """这一版的全部分块行，按 ordinal 升序折成 `SpanRow`。

    逐列取数而不是加载实体：`chunk.kind` 是 `Enum`，行加载期遇到枚举外的值抛裸
    `LookupError`（CLAUDE.md「枚举列的读路径」那条）。这里只要四列，`kind` 不在其中。
    """
    return tuple(
        SpanRow(chunk_id=chunk_id, parent_id=parent_id, ordinal=ordinal, text=text)
        for chunk_id, parent_id, ordinal, text in session.execute(
            select(Chunk.id, Chunk.parent_id, Chunk.ordinal, Chunk.text)
            .where(Chunk.version_id == version_id)
            .order_by(Chunk.ordinal)
        )
    )


class RecordingIndex:
    """包一层索引客户端：**只记 `search` 的 kwargs**，其余原样转发、返回值原样交回。

    金标要断「runner 真的按全局默认发 RPC」，而 `retrieve_by_text` 不回传它算出来的 config——
    唯一的观测点是最外层那两次 RPC。刻意不改任何行为：`limit` / `search_params` /
    `consistency_level` 三个数一旦被人改成「harness 自己传一个大宽度以便多召回」，被记下来的
    就是那个改后的数，而金标数字随之改变。
    """

    def __init__(self, inner: object) -> None:
        self._inner = inner
        self.searches: list[dict[str, Any]] = []

    def search(self, **kwargs: Any) -> Any:
        self.searches.append(dict(kwargs))
        return self._inner.search(**kwargs)  # type: ignore[attr-defined]

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def indexed_row_count(client: Any) -> int:
    """索引侧现在的总行数。`filter="chunk_id >= 0"` 是主链用例那份清库谓词的同一形状——
    它恒真，所以这里读到的就是「全部」，不是「可见的」。"""
    rows = client.query(
        COLLECTION,
        filter="chunk_id >= 0",
        output_fields=list(_INDEX_FIELDS),
    )
    return len(list(rows))
