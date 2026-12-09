"""一条用例真跑 P1 → P2 → P3 → P4：导入 → 分块 → 物化 → 向量 → 召回 → 收权 → 带角标的答案。

分段回归各段都绿，而接缝此前是靠测试**手写** `DocumentAcl` 行糊上的（`plant_vectorizable`
的 `grants`）——那正是 `document_acl` 零生产者却没人发现的原因：每一段的用例都从「上一段已经把
该给的行给好了」出发，而那个「该给」从来没被任何一段执行过。本文件把接缝本身变成被测对象，
**全程不手写 `DocumentAcl` / `Chunk` / 索引行**，每一格都由上一层的真产出喂进来。

四件只有整条跑下来才暴露的事：

1. **摘要与指纹跨四跳仍对齐**：`content_sha256` / `ir_sha256` / `ChunkConfig.digest()` /
   `acl_version_of` 各自段内自洽过，跨段漂移（version 记了解析前的摘要、chunk 记了工厂默认
   digest……）只有把四跳串起来才看得见。
2. **查询侧拼的主体串与物化侧写进 ARRAY 的是同一批串**（收紧 `principal_ref` 的唯一实证）。
   分段用例里两边同出 `principal_ref`，命中是必然的；这里查询侧走的是 `principals_for_user`
   从 user / department / label 三张真表展开的 id，只有两边数值口径一致才召得回。
3. **收权是真收权，而且覆盖历史版本**：文档 A 故意 embed 两个版本，索引里因此同时留着 v1 与
   v2 的行。撤销后**两版的行都要变窄**——只按 version 刷的话，v1 那批行会停在旧主体集上继续
   可见，而它看起来完全正常（`is_active` 仍是真）。
4. **发给模型的那段正文就是 MySQL 里的那一行**：`answer` 交回的每条引用，其 `Chunk.text` 逐字
   出现在系统消息里，而看不见的那篇文档一个字都没进去。分段用例两边都从同一份 `search_hit`
   取正文，「引用闸 → 装配 → 生成」这条边只能在真索引上跑通。同一趟还顺带证了档位的
   `rerank_top_n` 真的决定了进提示的来源条数——`ask.py` 写明生产读路径漏传**不报错**，
   表现是某个库把条数调成 3 而线上仍交 5 条。还证了「embed 完成 ≠ 对外生效」：两版的索引行
   都已放行，而 `DocumentVersion.is_active` 仍是假，问出去只能是 `all_citations_dropped`
   且**一次模型调用都没烧**——分段用例把版本直接种成活的，这条边没人走得到。

它**不主张服务端结论**：后端是 Milvus Lite，COSINE 与向量长度无关（假向量都沿同一根轴 ⇒ 所有行
得分相同），所以召回断言一律按 `(document_id, version_id)` **集合**而不是次序；一致性窗口、IDF
口径、`partial_update` 的翻列语义、真 MySQL 8.4 上 `FOR UPDATE` 与领取路径的交叠仍按 CLAUDE.md 的
未测清单，要在 `docker/milvus.yml` 与真库里复验。生成侧同样只主张到替身级：**关流计数在这里是
竞态**（`stream_chat` 的 `finally` 只发停止旗标、不 join 泵线程，而 `close()` 发生在泵线程里），
所以本文件只断「开流几次」；「每条开出的流恰好关一次」住在 `tests/test_llm_streaming.py`，
那里泵是直接被测的。
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session

import factories as f
from acl_materialize_support import acl_rows
from kb.core.config import Settings
from kb.db.models import AclGrant, Chunk, Document, DocumentVersion, QaMessage, Tenant
from kb.db.models.enums import AclLevel, JobKind, JobStatus, PrincipalType
from kb.domain.model_profile import ModelProfile
from kb.llm.chat import ChatRole
from kb.llm.policy import RetryPolicy, TimeoutPolicy
from kb.services.acl import (
    AclTrigger,
    acl_version_of,
    materialize_document_acl,
    read_acl_index_state,
)
from kb.services.chunking import ChunkConfig, chunk_document
from kb.services.generation import AnswerOutcome, RefusalReason, answer
from kb.services.generation.prompt import dangling_markers, refusal_text
from kb.services.indexing import (
    AclSyncOutcome,
    ChunkWriteTarget,
    VectorWriteTarget,
    vectorize_version,
    write_chunks,
)
from kb.services.parsing import ParseLimits, digest_document, parse_document
from kb.services.retrieval import pipeline as pl
from kb.services.retrieval.config import RetrievalConfig
from kb.services.retrieval.pipeline import RetrievalResult
from kb.services.retrieval.principals import principals_for_user
from kb.services.retrieval.query import RetrievalQuery
from kb.services.storage import ensure_bucket, load_ir, store_ir
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs
from kb.workers import run_once
from kb.workers.dispatch import dispatch_acl_change
from kb.workers.handlers import build_acl_recompute_handler
from storage_fakes import BUCKET, _StubStorage
from stubs import (
    DIM,
    MODEL,
    ChatChunk,
    ChatStub,
    StubEmbedder,
    embedding_spec,
    identity_reranker,
    two_step_clock,
)

pytest.importorskip("milvus_lite")
# 缺 jieba 时建集合直接报错（不是静默退化成 standard 分词），跳过比让整文件一起红有信息量
pytest.importorskip("jieba", reason="Milvus Lite 的中文分词器需要 jieba")

COLLECTION = "kb_chunks"
#: 一批几条。刻意小于单篇文档的分块数，`embed_log` 才会出现不止一次 `embed:`，于是「真分块数 →
#: 真批次数」是一个看得见的除法，而不是「正好一批」的巧合
BATCH_SIZE = 3
#: 业务时钟：naive UTC，且**不等于**墙上时钟，好让 `indexed_at` 那条断的是透传而不是默认值
_CLOCK = datetime(2026, 12, 9, 7, 8, 9, tzinfo=UTC).replace(tzinfo=None)

#: 两篇样本都在码内（照 `pdf_samples.py` 的自写自读口径）。「总经理审批」必须两边都出现，
#: 否则「同事召不回 B」会因为 B 压根不相关而成立，那条负断言什么都没说
_DOC_A_V1 = """# 差旅报销制度

## 发票要求

差旅报销必须提供增值税发票原件，同时附行程单。发票遗失需要书面说明并抄送财务负责人。

## 额度标准

| 项目 | 标准 | 备注 |
| --- | --- | --- |
| 市内交通 | 每日 100 元 | 凭票据实报 |
| 住宿 | 每晚 400 元 | 超标需说明 |

## 审批流程

单笔超过两千元的报销需要总经理审批，其余由部门负责人确认后即可提交财务。

## 打款时间

财务在每周三集中打款，遇节假日顺延到下一个工作日。
"""

#: v2 只改「打款时间」一节：正文变了，`content_sha256` 与那一批分块摘要都要跟着变
_DOC_A_V2 = _DOC_A_V1.replace(
    "财务在每周三集中打款，遇节假日顺延到下一个工作日。",
    "财务在每周二与周五各打款一次，遇节假日顺延到下一个工作日，名单见内网公告。",
)

_DOC_B = """# 服务器采购手册

## 型号清单

服务器采购需要先提交配置清单，由平台部汇总后统一询价并走集团框架协议。

## 审批流程

金额超过五万元的采购需要总经理审批，五万元以下由部门负责人确认后执行。

## 到货验收

设备到货后三天内完成验收，验收单扫描件上传到资产系统归档。
"""

#: 召回宽度取到远大于本文件的数据量，负断言才不会是「被截断」造成的
_RETRIEVAL = RetrievalConfig(
    collection=COLLECTION,
    embedding_model=MODEL,
    expected_vector_dim=DIM,
    candidate_width=64,
    rerank_top_n=64,
    hnsw_ef_search=64,
)

_QUERY = "总经理审批"
#: 索引侧要回看的列。`acl_version` 是字面量——`schema.py` 里它只有 FieldSchema 名字，没有常量
_INDEX_FIELDS = ("chunk_id", "version_id", vs.PRINCIPALS_FIELD, "is_active", "acl_version")


@pytest.fixture(scope="module")
def settings(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    """一套真 Settings：Lite 后端（`milvus_uri` 留空）+ 小分块预算。

    预算调小是**唯一**偏离出厂默认的地方，理由是可观测性：默认 512 token 下这两篇样本各只切出
    一块，「分批 embed」「按文档全版本重写」根本没有第二次发生。走的仍是 `from_settings` 这条
    生产通路，只是运维配了个小预算——与真机上配错预算的形状完全一致。
    """
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        milvus_uri="",
        milvus_lite_path=str(tmp_path_factory.mktemp("mainline_lite") / "data" / "lite.db"),
        chunk_max_tokens=48,
        chunk_min_tokens=8,
    )


@pytest.fixture(scope="module")
def collection(settings: Settings) -> Iterator[Any]:
    client = vc.open_client(settings)
    vc.ensure_collection(client, collection=COLLECTION, dim=DIM)
    try:
        yield client
    finally:
        client.close()


@pytest.fixture(autouse=True)
def empty_collection(collection: Any) -> None:
    """每个用例从空索引起步。集合是模块级的（建一次真 Lite 很贵），而 `db_session` 是用例级的，
    不冲掉索引就会出现「上一个用例的行被下一个用例召回」——那比红更难查。"""
    collection.delete(collection_name=COLLECTION, filter="chunk_id >= 0")


@pytest.fixture
def store() -> _StubStorage:
    """内存桶。IR 的真往返（长度 → 摘要 → `from_json_bytes`）由 `storage` 那层负责，本文件要的
    是「回读出来的 IR 才交给分块」这条接缝，后端换真 RustFS 不改断言。"""
    return _StubStorage()


# --- 链路的各段：只拼参数，断言全部留在用例里 ----------------------------------


def _import_version(
    session: Session,
    store: _StubStorage,
    settings: Settings,
    *,
    tenant: Tenant,
    document: Document,
    version_no: int,
    file_name: str,
    source: str,
) -> Any:
    """markdown 字节 → IR 落库 → **回读** → 分块 → 写 chunk 行。

    分块吃的是 `load_ir` 回读出来的那份 IR，不是内存里的 `parsed`：「重建路径就是
    from_json_bytes + chunk_document」这句话只有在这里才不是 docstring 里的宣称。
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
    return SimpleNamespace(
        version=version,
        parsed=parsed,
        digest=digest,
        location=location,
        config=config,
        plan=plan,
        write=write,
    )


def _materialize_and_embed(
    session: Session, client: Any, embedder: StubEmbedder, *, world: Any
) -> Any:
    """物化 `document_acl`，再把这一版 embed 进索引——就是生产的作业顺序。"""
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


def _build(session: Session, client: Any, store: _StubStorage, settings: Settings) -> Any:
    """两篇文档、四个人、三个版本，全程只有真产出。

    - 文档 A：`department` 档 + 归属部门 + 上传者，**没有任何人工授权**——主体集完全来自文档
      事实，是「档位基线」那一支。embed 两个版本，索引里因此同时有 v1 与 v2 的行。
    - 文档 B：`private` 档 + 没有上传者，只有一条 `acl_grant`（标签）——它是「人工授权」那一支，
      也是 emptied 分支的入口（删掉 grant 就没人可见了）。
    """
    tenant = f.make_tenant(session, "mainline")
    kb = f.make_kb(session, tenant, slug="handbook")
    dept = f.make_department(session, tenant, 100, "平台部")
    author = f.make_user(session, tenant, "author")
    colleague = f.make_user(session, tenant, "colleague", primary_dept_id=dept.id)
    label_member = f.make_user(session, tenant, "label-member")
    outsider = f.make_user(session, tenant, "outsider")
    label = f.make_label(session, tenant, slug="ops", name="运维专项")
    f.assign_label(session, tenant, label, user=label_member)

    doc_a = f.make_document(
        session,
        tenant,
        kb,
        "差旅报销制度",
        acl_level=AclLevel.DEPARTMENT.value,
        created_by=author.id,
        owner_dept_id=dept.id,
    )
    doc_b = f.make_document(
        session,
        tenant,
        kb,
        "服务器采购手册",
        acl_level=AclLevel.PRIVATE.value,
        created_by=None,
        owner_dept_id=None,
    )
    grant_b = AclGrant(
        tenant_id=tenant.id,
        document_id=doc_b.id,
        principal_type=PrincipalType.LABEL.value,
        principal_ref=str(label.id),
        reason="运维专项材料",
    )
    session.add(grant_b)
    session.flush()

    embed_log: list[str] = []
    embedder = StubEmbedder(spec=embedding_spec(batch_size=BATCH_SIZE), log=embed_log)

    a_v1 = _import_version(
        session,
        store,
        settings,
        tenant=tenant,
        document=doc_a,
        version_no=1,
        file_name="expense.md",
        source=_DOC_A_V1,
    )
    a_v2 = _import_version(
        session,
        store,
        settings,
        tenant=tenant,
        document=doc_a,
        version_no=2,
        file_name="expense.md",
        source=_DOC_A_V2,
    )
    b_v1 = _import_version(
        session,
        store,
        settings,
        tenant=tenant,
        document=doc_b,
        version_no=1,
        file_name="purchase.md",
        source=_DOC_B,
    )

    def coords(document: Document, version: DocumentVersion) -> Any:
        return SimpleNamespace(tenant_id=tenant.id, document_id=document.id, version_id=version.id)

    run_a1 = _materialize_and_embed(session, client, embedder, world=coords(doc_a, a_v1.version))
    # 第二个版本复用同一次物化（主体集与版本无关），但 embed 必须再跑一遍
    run_a2 = _materialize_and_embed(session, client, embedder, world=coords(doc_a, a_v2.version))
    run_b1 = _materialize_and_embed(session, client, embedder, world=coords(doc_b, b_v1.version))
    session.commit()

    return SimpleNamespace(
        tenant=tenant,
        kb=kb,
        dept=dept,
        label=label,
        author=author,
        colleague=colleague,
        label_member=label_member,
        outsider=outsider,
        doc_a=doc_a,
        doc_b=doc_b,
        grant_b=grant_b,
        a_v1=a_v1,
        a_v2=a_v2,
        b_v1=b_v1,
        run_a1=run_a1,
        run_a2=run_a2,
        run_b1=run_b1,
        embed_log=embed_log,
    )


# --- 读回 --------------------------------------------------------------


def _index_rows(client: Any, *, tenant_id: int, document_id: int) -> list[dict[str, Any]]:
    """按文档级谓词直接读索引，**不带** `is_active` 与主体条件：
    要断的是「这批行的 principals 列变成了什么」，加上可见性就只剩「看得见的那些」。"""
    return client.query(
        COLLECTION,
        filter=f"tenant_id == {tenant_id} and document_id == {document_id}",
        output_fields=list(_INDEX_FIELDS),
    )


def _status(session: Session, version_id: int) -> tuple[str, Any]:
    """逐列 + CAST 读状态：整实体加载会在枚举列的行加载期抛裸 `LookupError`。"""
    row = session.execute(
        select(cast(DocumentVersion.status, String()), DocumentVersion.indexed_at).where(
            DocumentVersion.id == version_id
        )
    ).one()
    return str(row[0]), row[1]


def _chunk_rows(session: Session, version_id: int) -> list[tuple[int, str, str, int]]:
    """(ordinal, text_sha256, chunking_config_sha256, token_count)。"""
    return [
        (int(ordinal), str(sha), str(config_sha), int(tokens))
        for ordinal, sha, config_sha, tokens in session.execute(
            select(
                Chunk.ordinal,
                Chunk.text_sha256,
                Chunk.chunking_config_sha256,
                Chunk.token_count,
            )
            .where(Chunk.version_id == version_id)
            .order_by(Chunk.ordinal)
        ).all()
    ]


def _query_vector() -> tuple[float, ...]:
    """查询向量也走**同一个**假 embedder。

    手写一个 `[1.0, 0, ...]` 就把「查询侧与写入侧同一套向量口径」换成了用例自己的假设。这里宁可
    多造一个一次性实例，让向量规则只有一个出处；`log=[]` 丢掉是刻意的——查询向量不算入库批次。
    """
    return StubEmbedder(spec=embedding_spec(batch_size=1), log=[]).embed([_QUERY])[0]


def _recall(session: Session, client: Any, *, world: Any, user: Any) -> RetrievalResult:
    view = principals_for_user(session, tenant_id=world.tenant.id, user_id=user.id)
    query = RetrievalQuery.create(
        text=_QUERY,
        vector=_query_vector(),
        tenant_id=world.tenant.id,
        principal_refs=view.refs,
        kb_ids=(world.kb.id,),
    )
    vc.ensure_loaded(client, collection=COLLECTION)
    return pl.retrieve(client, query, config=_RETRIEVAL, reranker=None)


def _hits(result: RetrievalResult) -> frozenset[tuple[int, int]]:
    """命中集合按 `(document_id, version_id)`。

    不看次序：Lite 的 COSINE 与向量长度无关，所有行同分，次序是并列之后的任意序。
    """
    return frozenset((int(chunk.document_id), int(chunk.version_id)) for chunk in result.chunks)


def _b_pairs(world: Any) -> frozenset[tuple[int, int]]:
    """文档 B 的可见坐标对。写成函数而不是让三条用例各拼一遍，是为了避免有人把上一个用例的
    id 抄进下一个——两个用例各自建世界，id 不保证相同。"""
    return frozenset({(world.doc_b.id, world.b_v1.version.id)})


def _a_pairs(world: Any) -> frozenset[tuple[int, int]]:
    """文档 A 的可见坐标对：**两个版本都在**。主链路第一验收项的核心断言形状。"""
    return frozenset(
        {(world.doc_a.id, world.a_v1.version.id), (world.doc_a.id, world.a_v2.version.id)}
    )


def _recompute(
    session: Session,
    client: Any,
    *,
    world: Any,
    document_id: int,
    trigger: AclTrigger,
    batch: str,
) -> tuple[Any, list[Any]]:
    """改完库现状之后走真派发：`dispatch_acl_change` → `run_once`(ACL_RECOMPUTE handler)。

    返回 (那条 job 的落点, handler 报上来的 `AclSyncResult` 列表)。派发只 flush，所以这里必须
    自己提交——生产里那一提交属于改权限的那个 API 事务，不在本层。
    """
    job = dispatch_acl_change(
        session,
        tenant_id=world.tenant.id,
        trigger=trigger,
        document_id=document_id,
        batch=batch,
    )
    assert job is not None, "这两个触发点都必须排一条 ACL_RECOMPUTE"
    assert job.kind == JobKind.ACL_RECOMPUTE
    session.commit()

    reports: list[Any] = []
    handler = build_acl_recompute_handler(
        client=client,  # type: ignore[arg-type]
        collection=COLLECTION,
        clock=lambda: _CLOCK,
        on_report=reports.append,
    )
    results = run_once(
        session,
        worker_id="mainline-worker",
        now=_CLOCK,
        handlers={JobKind.ACL_RECOMPUTE: handler},
    )
    assert len(results) == 1, f"派发了一条就该领到一条，实际 {len(results)}"
    return results[0], reports


# --- 用例 --------------------------------------------------------------


def test_the_chain_lands_every_seam_the_units_could_not_see(
    db_session: Session, collection: Any, store: _StubStorage, settings: Settings
) -> None:
    world = _build(db_session, collection, store, settings)
    tenant_id = world.tenant.id
    imported = (world.a_v1, world.a_v2, world.b_v1)

    # 1a. P2 → 版本行：四个摘要/位置列记的都是解析的真产出
    for step in imported:
        version = step.version
        assert version.ir_sha256 == step.location.sha256 == step.digest.sha256
        assert version.ir_size_bytes == len(step.digest.payload) == step.digest.size_bytes
        assert version.content_sha256 == step.digest.content_sha256
        assert version.parser == step.parsed.parser
        assert version.parser_version == step.parsed.parser_version
        # 对象键只由整数 id 组成：原始文件名进去就同时带来路径穿越面与日志泄漏面
        assert version.ir_object_key == f"ir/{tenant_id}/{version.document_id}/{version.id}/ir.json"

    # 1b. P3-1 → chunk 行：记的是**这一版实际用的** config，且这些行确实出自 `write_chunks`
    for step in imported:
        rows = _chunk_rows(db_session, step.version.id)
        assert len(rows) > 1, f"只切出一块，分批 embed 无从发生：{step.version.id}"
        assert [row[0] for row in rows] == list(range(len(rows))), "ordinal 不从 0 稠密"
        assert {row[2] for row in rows} == {step.config.digest()}
        assert all(row[2] != f.FACTORY_CONFIG_DIGEST for row in rows), (
            "chunk 带的是工厂 digest —— 这些行是手种的，不是 write_chunks 写的"
        )
        assert all(len(row[1]) == 64 and row[1] != "0" * 64 for row in rows)
        assert all(row[3] > 0 for row in rows)

    # 1c. 两版正文不同 ⇒ 摘要集合必须不同（否则「内容没变就跳过重嵌」会误判）
    v1_digests = {row[1] for row in _chunk_rows(db_session, world.a_v1.version.id)}
    v2_digests = {row[1] for row in _chunk_rows(db_session, world.a_v2.version.id)}
    assert v1_digests != v2_digests

    # 1d. 真分块数 → 真批次数。批次边界是**每个版本**各算各的（`vectorize_version` 一次只管一版），
    # 所以期望值按版本逐段拼出来，而不是当成一条全局流水
    sizes = [int(item.split(":")[1]) for item in world.embed_log]
    expected: list[int] = []
    for step in imported:
        count = len(_chunk_rows(db_session, step.version.id))
        expected.extend([BATCH_SIZE] * (count // BATCH_SIZE))
        if count % BATCH_SIZE:
            expected.append(count % BATCH_SIZE)
    assert len(sizes) > 2, "只发了一批，「分批」这件事没被跑过"
    assert all(0 < size <= BATCH_SIZE for size in sizes)
    assert sizes == expected

    # 2. 物化：A 只有档位基线，B 只有人工授权，且两边都是数值标识
    assert acl_rows(db_session, world.doc_a.id, tenant_id) == [
        ("department", str(world.dept.id), "level"),
        ("user", str(world.author.id), "level"),
    ]
    assert acl_rows(db_session, world.doc_b.id, tenant_id) == [
        ("label", str(world.label.id), "grant")
    ]
    # 读写两侧不许分叉：`read_acl_index_state` 读回的版本就是物化算出的那个
    for document_id, run in ((world.doc_a.id, world.run_a2), (world.doc_b.id, world.run_b1)):
        state = read_acl_index_state(db_session, tenant_id=tenant_id, document_id=document_id)
        assert state.acl_version == run.materialized.acl_version
        assert state.acl_version == acl_version_of(run.materialized.principals)

    # 3. 向量：READY 是 `vectorize_version` 结算的，时钟是透传的
    for step in imported:
        assert _status(db_session, step.version.id) == ("ready", _CLOCK)

    # 4. 裁决 2 的实证：真后端 ARRAY 列里的每一串，标识部分都是数字
    for document_id in (world.doc_a.id, world.doc_b.id):
        for row in _index_rows(collection, tenant_id=tenant_id, document_id=document_id):
            for ref in row[vs.PRINCIPALS_FIELD]:
                _kind, _, identity = str(ref).partition(":")
                assert identity.isdigit(), f"slug 落进了真后端：{ref}"

    # 5. 召回：四个人的可见集合各不相同，且没有一条是靠第二道判定拦下来的
    a_pairs, b_pairs = _a_pairs(world), _b_pairs(world)
    author = _recall(db_session, collection, world=world, user=world.author)
    colleague = _recall(db_session, collection, world=world, user=world.colleague)
    label_member = _recall(db_session, collection, world=world, user=world.label_member)
    outsider = _recall(db_session, collection, world=world, user=world.outsider)

    assert _hits(author) == a_pairs, "上传者召不回自己的两个版本"
    assert _hits(colleague) == a_pairs, "同部门同事召不回 A，或多看了只靠授权可见的 B"
    assert _hits(label_member) == b_pairs, "标签成员看见的不该只是 B，也不该多到 A"
    assert _hits(outsider) == frozenset(), "局外人看见了东西"

    # 局外人那条负断言要有正对照：同一个 query、同一个集合，别人召得回，说明「零命中」是收权
    # 造成的，不是检索本身坏了
    assert len(colleague.chunks) > 0 and len(label_member.chunks) > 0
    for result in (author, colleague, label_member):
        assert result.acl_dropped == 0, "索引表达式放行的行被结果侧二次判定拦下"
        assert result.dense_hits > 0 and result.sparse_hits > 0


def test_revoking_the_department_narrows_every_indexed_version(
    db_session: Session, collection: Any, store: _StubStorage, settings: Settings
) -> None:
    world = _build(db_session, collection, store, settings)
    tenant_id = world.tenant.id
    before = {
        int(row["chunk_id"]): row[vs.PRINCIPALS_FIELD]
        for row in _index_rows(collection, tenant_id=tenant_id, document_id=world.doc_a.id)
    }
    assert len(before) == len(_chunk_rows(db_session, world.a_v1.version.id)) + len(
        _chunk_rows(db_session, world.a_v2.version.id)
    )
    # 收权之前同事看得见 A 的两个版本——「之后看不见」只有在同一个用例里有「之前看得见」当前提，
    # 才断的是收权而不是别的什么
    assert _hits(_recall(db_session, collection, world=world, user=world.colleague)) == _a_pairs(
        world
    )

    # 收权：档位降 private + 归属部门摘掉。没有任何人工授权兜底，于是只剩上传者
    world.doc_a.acl_level = AclLevel.PRIVATE.value
    world.doc_a.owner_dept_id = None
    db_session.flush()

    outcome, reports = _recompute(
        db_session,
        collection,
        world=world,
        document_id=world.doc_a.id,
        trigger=AclTrigger.DOCUMENT_LEVEL_CHANGED,
        batch="mainline-1",
    )
    assert outcome.succeeded, outcome.error
    assert outcome.settled_as is JobStatus.SUCCEEDED

    assert len(reports) == 1
    report = reports[0]
    assert report.outcome is AclSyncOutcome.REWRITTEN
    assert report.index_rows_read == len(before)
    # 全版本：v1 与 v2 的行都进了重写清单（只刷当前版的话这条必然少一半）
    assert set(report.rewritten_chunk_ids) == set(before)
    assert report.rewritten_chunk_ids == tuple(sorted(report.rewritten_chunk_ids))

    assert acl_rows(db_session, world.doc_a.id, tenant_id) == [
        ("user", str(world.author.id), "level")
    ]

    after = {
        int(row["chunk_id"]): row
        for row in _index_rows(collection, tenant_id=tenant_id, document_id=world.doc_a.id)
    }
    assert set(after) == set(before), "收权不该摘行（那是 emptied 分支的动作）"
    expected = f"user:{world.author.id}"
    assert all(row[vs.PRINCIPALS_FIELD] == [expected] for row in after.values())
    assert all(int(row["acl_version"]) == acl_version_of((expected,)) for row in after.values())
    # 收权不是下架：`is_active` 一字未动（`acl_sync` 口径 5），于是「召不回」只能来自主体集
    assert all(bool(row["is_active"]) for row in after.values())

    # 召回侧：同事失去 A 的**两个**版本（它靠部门才看得见 A，而部门刚被摘掉，B 又从不属于它），
    # 上传者仍在，标签成员与另一篇文档完全不受牵连
    assert _hits(_recall(db_session, collection, world=world, user=world.colleague)) == frozenset()
    assert _hits(_recall(db_session, collection, world=world, user=world.author)) == _a_pairs(world)
    assert _hits(_recall(db_session, collection, world=world, user=world.label_member)) == (
        _b_pairs(world)
    )


def test_revoking_the_only_grant_takes_the_document_out_of_the_index(
    db_session: Session, collection: Any, store: _StubStorage, settings: Settings
) -> None:
    world = _build(db_session, collection, store, settings)
    tenant_id = world.tenant.id
    assert _hits(_recall(db_session, collection, world=world, user=world.label_member)) == (
        _b_pairs(world)
    )

    # 撤销 = 删 `acl_grant` 行。B 既无档位基线也无上传者，于是生效集为空
    db_session.delete(world.grant_b)
    db_session.flush()

    outcome, reports = _recompute(
        db_session,
        collection,
        world=world,
        document_id=world.doc_b.id,
        trigger=AclTrigger.GRANT_REVOKED,
        batch="mainline-2",
    )
    assert outcome.succeeded, outcome.error
    assert reports[0].outcome is AclSyncOutcome.EMPTIED

    # 空集走的是摘行，不是「写一个空数组」：那两种形状在检索结果上不可区分
    assert _index_rows(collection, tenant_id=tenant_id, document_id=world.doc_b.id) == []
    assert acl_rows(db_session, world.doc_b.id, tenant_id) == []
    # A 一行为都不该被牵连——文档级谓词带 document_id，摘错文档是另一回事
    assert _index_rows(collection, tenant_id=tenant_id, document_id=world.doc_a.id)
    assert _hits(_recall(db_session, collection, world=world, user=world.label_member)) == (
        frozenset()
    )
    # 正对照：同一个人被摘掉之前看得见，说明这条负断言是收权造成的，不是查询本身
    assert _hits(_recall(db_session, collection, world=world, user=world.author))

    remaining = db_session.execute(
        select(func.count()).select_from(AclGrant).where(AclGrant.document_id == world.doc_b.id)
    ).one()
    assert int(remaining[0]) == 0


# --- 生成段：只替最后一跳（chat 的剧本与重排器），其余全是真产出 ----------------


#: 一次问答的读侧预算。四个数在这里都不参与判定（时钟是注入的两步钟，见 `two_step_clock`），
#: 摆出真形状是为了「生成的四个语义超时第一次有消费者」这件事在本文件里也是真的
_ANSWER_TIMEOUT = TimeoutPolicy(
    connect_seconds=5.0,
    first_token_seconds=15.0,
    inter_chunk_seconds=10.0,
    total_budget_seconds=45.0,
)

#: 模型吐出的两段正文。角标只指 [1] 与 [2]——档位把最终条数定成 2，越界就不是安全形状而是 bug
_ANSWER_PARTS = (
    "差旅报销必须提供增值税发票原件，同时附行程单 [1]。",
    "住宿每晚 400 元，超标需说明；单笔两千元以上要总经理审批 [2]。",
)

#: 答案剧本。次序照实测的线上形状：**正文在前，usage 在末位**，最后补一个合成的空块
#: （langchain 的 `chunk_position='last'`）。把 usage 摆在末尾不是随手写的——`open_stream`
#: 只认「有正文的块」为首字，非内容块要么进 `skipped` 要么在 drain 里原样补交；放在开头就
#: 永远走不到末位那一路，而 `tokens_output` 在真上游只有末位这一种形状。
_ANSWER_BLOCKS: list[object] = [
    ChatChunk(_ANSWER_PARTS[0]),
    ChatChunk(_ANSWER_PARTS[1]),
    ChatChunk(usage_metadata={"input_tokens": 11, "output_tokens": 7, "total_tokens": 18}),
    ChatChunk(),
]


def _ask(
    session: Session,
    client: Any,
    *,
    world: Any,
    user: Any,
    chat: ChatStub,
    profile: ModelProfile,
) -> AnswerOutcome:
    """一个人问同一句话，走 `answer` 的完整链：检索 → 引用 → 装配 → 生成 → 结算。

    与 `_recall` 同一口径：查询向量出自**同一个**假 embedder 规则（手写一个向量就把「读写同套
    向量口径」换成用例自己的假设），档位**显式**传进生成入口——`ask.py` 写明生产读路径漏传不
    报错，所以这里不给「忘记传」这个形状存在的机会。
    """
    vc.ensure_loaded(client, collection=COLLECTION)
    return answer(
        _QUERY,
        session=session,
        index=client,
        embedder=StubEmbedder(spec=embedding_spec(batch_size=1), log=[]),
        chat=chat,
        profile=profile,
        principal_view=principals_for_user(session, tenant_id=world.tenant.id, user_id=user.id),
        tenant_id=world.tenant.id,
        config=_RETRIEVAL,
        retry=RetryPolicy(max_attempts=1),
        embed_retry=RetryPolicy(max_attempts=1),
        timeout=_ANSWER_TIMEOUT,
        reranker=identity_reranker(),
        kb_ids=(world.kb.id,),
        clock=two_step_clock(),
        sleeper=lambda _: None,
        rng=lambda: 0.5,
    )


def test_the_question_comes_back_marked_and_the_outsider_gets_nothing(
    db_session: Session, collection: Any, store: _StubStorage, settings: Settings
) -> None:
    world = _build(db_session, collection, store, settings)
    profile = ModelProfile.create(
        profile_id="mainline",
        display_name="主链路档位",
        llm_model="qwen-max",
        rerank_model="qwen3-rerank",
        # 退路留空：本用例要断的是「一次就答上」。链上换模型那一支由 `test_generation_answer.py`
        # 钉，混在这里只会让 `chat.calls` 读不出「为什么开了两次」
        fallback_llm_model="",
        # 比 config 的 64 与档位默认的 5 都小 ⇒ 最终条数只可能来自档位
        rerank_top_n=2,
    )
    # `vectorize_version` **不碰** `DocumentVersion.is_active`（「向量算完了」与「这一版对外生效」
    # 是两件事，见 CLAUDE.md 入库写路径）。此刻去问，引用闸会把每一行都摘掉，而索引里全是活的行——
    # 这是「未发布」应有的形状。它的正对照就在下面：激活两版后同事答得上来。
    unpublished = ChatStub({"qwen-max": [[]]})
    before = _ask(
        db_session, collection, world=world, user=world.colleague, chat=unpublished, profile=profile
    )
    assert before.refusal_reason is RefusalReason.ALL_CITATIONS_DROPPED
    assert before.citations == ()
    # 全摘掉就不该烧一次模型调用（与 `no_relevant_sources` 同一形状，但处置人不同：这里查发布状态）
    assert unpublished.calls == []

    world.a_v1.version.is_active = True
    world.a_v2.version.is_active = True
    db_session.flush()

    chat = ChatStub({"qwen-max": [list(_ANSWER_BLOCKS)]})
    outcome = _ask(
        db_session, collection, world=world, user=world.colleague, chat=chat, profile=profile
    )

    assert outcome.refusal_reason is None
    assert outcome.is_refusal is False
    # 零降级是本用例的形状：两路召回都在、给了重排器、一次答上、没换模型、没砍引用。
    # 有人往 `settle` 里硬塞一个码，这一条当场红
    assert outcome.degraded_codes == ()
    assert outcome.is_degraded is False
    assert outcome.content == "".join(_ANSWER_PARTS)

    # 档位那条边的实证：两个数（config 的 64 / 默认 5）都给不出 2
    assert [item.number for item in outcome.citations] == [1, 2]
    assert all(item.document_id == world.doc_a.id for item in outcome.citations), (
        "同事靠部门看得见 A；B 只授权给标签成员"
    )

    assert [name for name, _ in chat.calls] == ["qwen-max"], "答上了就不该有第二次开流"
    # `model` 取自最后一条成功账（`run_call` 不回传它），不是按链首猜的
    assert (outcome.requested_model, outcome.model) == ("qwen-max", "qwen-max")

    assert dangling_markers(outcome.content, len(outcome.citations)) == ()
    # 反向对照：同一段文字在只有一条来源时确实报越界——否则上一条断言是恒真的
    assert dangling_markers(_ANSWER_PARTS[1], 1) == (2,)

    system, asked = chat.calls[0][1]
    assert [system.role, asked.role] == [ChatRole.SYSTEM, ChatRole.USER]
    assert asked.content == _QUERY
    for citation in outcome.citations:
        stored = db_session.execute(
            select(Chunk.text).where(Chunk.id == citation.chunk_id)
        ).scalar_one()
        # 编号印在块首，模型才可能是「抄」而不是猜
        assert f"[{citation.number}] 来源：" in system.content
        assert stored in system.content, "提示里的正文与 MySQL 里那一行不是同一份"
    # 收权一路透到提示里：看不见的文档一个字都不该出现。正对照是上面那两条真源确实在
    invisible = (
        db_session.execute(select(Chunk.text).where(Chunk.version_id == world.b_v1.version.id))
        .scalars()
        .all()
    )
    assert invisible, "B 一篇都没切出来，「没进提示」就没有对照"
    assert all(text not in system.content for text in invisible)

    # usage 走的是末位那一路（drain 补交，不是 skipped）
    assert (outcome.tokens_input, outcome.tokens_output) == (11, 7)
    assert outcome.latency_ms == 2000, "时延是注入时钟的差，不是墙上时间"

    # 输出契约由真产出填满，而**本轮不落库**：那一行属于 P6 的事务
    columns = outcome.column_values()
    assert columns["model"] == "qwen-max"
    assert columns["refusal_reason"] is None
    assert columns["is_degraded"] is False
    assert [row["number"] for row in columns["citations"]] == [1, 2]
    assert all("text" not in row and "text_sha256" not in row for row in columns["citations"])
    assert int(db_session.execute(select(func.count()).select_from(QaMessage)).scalar_one()) == 0

    # 局外人问同一句：拒答，且**一次模型调用都没烧**。负断言的正对照就在上面——同 query、
    # 同集合、同档位，同事答得上来，所以「零开流」说的是收权，不是链路坏了
    silent = ChatStub({"qwen-max": [[]]})
    refused = _ask(
        db_session, collection, world=world, user=world.outsider, chat=silent, profile=profile
    )
    assert refused.refusal_reason is RefusalReason.NO_RELEVANT_SOURCES
    assert refused.content == refusal_text(RefusalReason.NO_RELEVANT_SOURCES)
    assert refused.citations == ()
    assert refused.is_degraded is True
    assert silent.calls == []
