"""一条用例真跑 P1 → P2 → P3 → P4 → Agentic：导入 → 分块 → 物化 → 向量 → 召回 → 收权 →
带角标的答案 → 两个工具的事实与来源合成同一条答案。

分段回归各段都绿，而接缝此前是靠测试**手写** `DocumentAcl` 行糊上的（`plant_vectorizable`
的 `grants`）——那正是 `document_acl` 零生产者却没人发现的原因：每一段的用例都从「上一段已经把
该给的行给好了」出发，而那个「该给」从来没被任何一段执行过。本文件把接缝本身变成被测对象，
**全程不手写 `DocumentAcl` / `Chunk` / 索引行**，每一格都由上一层的真产出喂进来。

六件只有整条跑下来才暴露的事：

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
5. **一张图跑完时「来源」与「业务事实」仍是两份东西**：Agentic 段把同一个人的同一次问答拆成
   一个 `kb_search` 与一个 `expense_report`，两半各自的答案面（引用编号来自
   `load_citations` 的 MySQL 回查，超标结论来自 `evaluate_overruns` 的整数分判定）在分段用例里
   谁也不认识谁。只有在这条链上才看得见四件事：政策正文里的限额数字与判定用的限额是**同一个
   常量渲染的**（R14，两侧单测各自都绿的那种漂移）、facts 段排在来源段之后且**不带角标**、
   `audit_log` 的轨迹序与工具执行序一致（第一处生产者），以及假数据那一条降级码确实从网关
   一路走到 `degraded_codes`（定案 11 的读数在图上而不是在工具里）。
6. **激活是引用闸的另一半，且它一个索引字节都不碰**（P6 第二轮步 I）：召回谓词读索引行的
   `is_active`，引用回查读 MySQL 的 `DocumentVersion.is_active`——同名、不同表、不同写者。
   上面第 4 条只量到了「未激活 ⇒ 全摘」那一侧；
   `test_activating_a_version_is_what_makes_the_index_citable`
   跑真 INDEX 跳（真排队 + 真领取），一次量到三件事：激活 ⇒ 只放被激活的那一版、前后逐行对比
   索引不变（零 RPC），以及 `dispatch_acl_change` 排出的那条 `ACL_RECOMPUTE` 在真 handler 手里
   确实跑得动。生成段那条用例**仍手工置 `is_active`**：它要两个版本同时生效，而步 I 只做首版
   （`services/ingest/activation.py` 口径 2——多版本替换要先补索引侧的降档能力）。

它**不主张服务端结论**：后端是 Milvus Lite，COSINE 与向量长度无关（假向量都沿同一根轴 ⇒ 所有行
得分相同），所以召回断言一律按 `(document_id, version_id)` **集合**而不是次序；一致性窗口、IDF
口径、`partial_update` 的翻列语义、真 MySQL 8.4 上 `FOR UPDATE` 与领取路径的交叠仍按 CLAUDE.md 的
未测清单，要在 `docker/milvus.yml` 与真库里复验。生成侧同样只主张到替身级：**关流计数在这里是
竞态**（`stream_chat` 的 `finally` 只发停止旗标、不 join 泵线程，而 `close()` 发生在泵线程里），
所以本文件只断「开流几次」；「每条开出的流恰好关一次」住在 `tests/test_llm_streaming.py`，
那里泵是直接被测的。Agentic 段的决策模型同样是个记账替身（`stubs.DecisionStub`），它编码的是
② 那份实测契约（脚本越界取末项、每拍记下**真正收到的**历史）；因此本文件断「`AIMessage` 上带
两个 `tool_calls` 时图真的分两条执行」，**不断**「上游会在一轮里给两个」——后者要
`tools/probe_tool_calling.py` 带凭据量。
"""

from __future__ import annotations

import json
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
from kb.core.observability import EventName
from kb.db.models import (
    AclGrant,
    AuditLog,
    Chunk,
    Document,
    DocumentVersion,
    IngestJob,
    QaMessage,
    Tenant,
)
from kb.db.models.enums import AclLevel, JobKind, JobStatus, PrincipalType, VersionStatus
from kb.domain.model_profile import ModelProfile
from kb.llm.call import CallChain
from kb.llm.chat import ChatRole
from kb.llm.policy import RetryPolicy, TimeoutPolicy
from kb.processes import worker
from kb.services.acl import (
    AclTrigger,
    acl_version_of,
    materialize_document_acl,
    read_acl_index_state,
)
from kb.services.agent.context import ActorContext
from kb.services.agent.graph import build_runner, soft_max_steps
from kb.services.agent.ledger import AUDIT_ACTION, AUDIT_TARGET_TYPE
from kb.services.agent.nodes import AgentNodes
from kb.services.agent.outcome import AgentOutcome
from kb.services.agent.tool import ToolExecutionError, ToolRegistry
from kb.services.agent.tools.expense import ExpenseSnapshot, ExpenseTool
from kb.services.agent.tools.facts import (
    FIELD_SEPARATOR,
    MARK_IN_LIMIT,
    MARK_NO_LEDGER,
    MARK_OVERRUN,
    MARK_UNRATED,
)
from kb.services.agent.tools.kb_search import KbSearchTool
from kb.services.agent.tools.mock import (
    MOCK_LIMITS_CENTS,
    MOCK_SEEDED_ACTOR_ID,
    MOCK_SEEDED_MONTH,
    MOCK_SEEDED_TENANT_ID,
    MockExpenseGateway,
)
from kb.services.agent.tools.money import format_cents
from kb.services.agent.tools.period import Period
from kb.services.chunking import ChunkConfig, chunk_document
from kb.services.generation import AnswerOutcome, GenerationCode, RefusalReason, answer
from kb.services.generation.prompt import (
    _FACTS_HEADING,
    dangling_markers,
    fact_line,
    refusal_text,
)
from kb.services.indexing import (
    AclSyncOutcome,
    ChunkWriteTarget,
    VectorWriteTarget,
    vectorize_version,
    write_chunks,
)
from kb.services.ingest.intake import accept_upload
from kb.services.ingest.keys import FIRST_ATTEMPT, hop_dedupe_key
from kb.services.parsing import ParseLimits, digest_document, parse_document
from kb.services.retrieval import pipeline as pl
from kb.services.retrieval.citations import DropReason, load_citations
from kb.services.retrieval.config import RetrievalConfig
from kb.services.retrieval.pipeline import RetrievalResult
from kb.services.retrieval.principals import principals_for_user
from kb.services.retrieval.query import RetrievalQuery
from kb.services.storage import ensure_bucket, load_ir, store_ir
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs
from kb.workers import enqueue, run_once
from kb.workers.dispatch import dispatch_acl_change
from kb.workers.hop_acl import build_acl_recompute_handler
from kb.workers.hop_index import build_index_handler
from storage_fakes import BUCKET, _StubStorage
from stubs import (
    DIM,
    MODEL,
    ChatChunk,
    ChatStub,
    DecisionStub,
    StubEmbedder,
    assistant_with_calls,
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


def _limit_rows() -> str:
    """额度标准那一节的表体，**从判定用的那张常量表渲染**（R14 / 用例 10）。

    这里一个限额数字都不写出来：政策正文说 1000 而 `MOCK_LIMITS_CENTS` 是 1200，演示答案里的
    「超出 200 元」就与它自己引用的原文对不上，而两侧单测各自全绿——`evaluate_overruns` 只读
    网关返回的限额，`load_citations` 只读库里的正文，两边没有任何一条边连着对方。唯一挡得住的
    写法是让它们出自同一个源，所以本文件里**限额只有一处字面量**，就是 `mock.py` 那张表。

    次序取 `sorted`（码位序）而不是常量表的插入序：插入序会随有人重排那张表一起变，那会让整篇
    文档的 `ir_sha256` 与全部 `text_sha256` 静默漂移，而红的位置在分块金标准指纹上，不像「有人
    改了演示数据」。
    """
    return "\n".join(
        f"| {category} | 每自然月 {format_cents(MOCK_LIMITS_CENTS[category])} | 凭票据实报 |"
        for category in sorted(MOCK_LIMITS_CENTS)
    )


#: 两篇样本都在码内（照 `pdf_samples.py` 的自写自读口径）。「总经理审批」必须两边都出现，
#: 否则「同事召不回 B」会因为 B 压根不相关而成立，那条负断言什么都没说。
#: 「未列项目」那一节是**故意不给数字**的：`通讯费` 在 seeded 台账里花了钱而没有标准，它要成为
#: 一条「无法判定」的事实行而不是从输出里消失（定案 9 补充的第三类形状）
_DOC_A_V1 = f"""# 差旅报销制度

## 发票要求

差旅报销必须提供增值税发票原件，同时附行程单。发票遗失需要书面说明并抄送财务负责人。

## 额度标准

| 项目 | 标准 | 备注 |
| --- | --- | --- |
{_limit_rows()}

## 未列项目

通讯费与办公费不在上面的额度表里，由行政按职级另行核定，报销系统对它们不给出是否超标的结论。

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
    dept = f.make_department(session, tenant, "平台部")
    author = f.make_user(session, tenant, "author")
    colleague = f.make_user(session, tenant, "colleague", primary_dept_id=dept.id)
    label_member = f.make_user(session, tenant, "label-member")
    outsider = f.make_user(session, tenant, "outsider")
    # Agentic 段的请求者。取**显式 id** 而不是「碰巧排在第几个」：演示台账按
    # `(tenant_id, actor_user_id)` 建索引，靠插入次序对齐等于把「这条链跑的是 seeded 那一份」
    # 变成一句要靠人数才成立的话——以后多造一个人，问出来的也是一份空台账（定案 13）。
    # 他也挂在部门下，好让「同一个人既召得回政策、又拿得到台账」是同一条身份链而不是两个人。
    asker = f.make_user(session, tenant, "asker", id=MOCK_SEEDED_ACTOR_ID, primary_dept_id=dept.id)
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
        asker=asker,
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


def _activation_view(
    session: Session, *, document_id: int, version_id: int
) -> tuple[bool, int | None]:
    """窄读激活写的那两列（版本级 `is_active` + 文档现役指针）。

    逐列 select 而不加载实体：`document_version.status` 是 `enum_column`，整实体读会在行加载期
    抛裸 `LookupError`（同 `_status` 那条理由）。
    """
    flag = session.execute(
        select(DocumentVersion.is_active).where(DocumentVersion.id == version_id)
    ).scalar_one()
    pointer = session.execute(
        select(Document.current_version_id).where(Document.id == document_id)
    ).scalar_one()
    return bool(flag), None if pointer is None else int(pointer)


def _run_index_hop(session: Session, *, world: Any, version: DocumentVersion) -> Any:
    """真排队 → 真领取 → 真 handler，跑一次 INDEX 跳。返回那条 job 的落点。

    幂等键用 `hop_dedupe_key(INDEX, version_id, FIRST_ATTEMPT)` 而不是随手一个串：生产里这一跳
    的键由上一跳拼（2026-12-13 步 K 起落在 `workers/hop_embed.py:_queue_index`，轮次段取领取后的
    `job.attempts`，第一轮时与这里同值）。本 helper 仍是手排——它服务的用例只跑这一跳，注册表全链
    那条形状由 `test_the_registered_chain_carries_uploaded_bytes_to_a_citable_version` 承担。排队
    只 flush，所以这里自己提交——生产里那次排点与 EMBED 的结算同批提交（`runner.run_once` 的两处
    提交点之一），本文件把它拆开提交与 `_recompute` 同一取舍。
    """
    enqueue(
        session,
        tenant_id=world.tenant.id,
        kind=JobKind.INDEX,
        dedupe_key=hop_dedupe_key(JobKind.INDEX, version.id, FIRST_ATTEMPT),
        document_id=version.document_id,
        version_id=version.id,
    )
    session.commit()
    results = run_once(
        session,
        worker_id="mainline-worker",
        now=_CLOCK,
        handlers={JobKind.INDEX: build_index_handler(clock=lambda: _CLOCK)},
    )
    assert len(results) == 1, f"排了一条 INDEX 就该领到一条，实际 {len(results)}"
    return results[0]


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


def test_activating_a_version_is_what_makes_the_index_citable(
    db_session: Session, collection: Any, store: _StubStorage, settings: Settings
) -> None:
    """INDEX 跳在真后端上的形状：它只写 MySQL 两列，而引用闸因此从「全摘」变成「放行本版」。

    分段用例把版本直接种成活的，所以「激活」在单元层只能证到「那一列被写了」。整链才看得见它
    **为什么必须存在**：召回谓词读的是索引行的 `is_active`（`vectorstore/filters.py`），引用回查
    读的是 MySQL 版本行的 `DocumentVersion.is_active`（`retrieval/citations.py` 的
    `VERSION_INACTIVE`）——两个同名不同表的列。EMBED 结算之后、激活之前，一篇文档
    「召得回却一个字都引用不到」；步 I 之前全仓没有后一列的写者，那句话是永久形状而不是边界态。

    三条各自要有形状可红：

    - **激活是逐版的**：只激活 v1，则 v2 那批行（索引侧仍是活的）逐条按 `VERSION_INACTIVE` 摘掉，
      而摘的依据来自 MySQL，不来自索引。
    - **本跳零索引 RPC**：行数与 `is_active` / `principals` / `acl_version` 逐行不变。
      「激活」这个名字最容易让人以为它顺手去翻索引（CLAUDE.md 规矩 13 因此在这一跳不适用）。
    - **`dispatch_acl_change` 的首个生产调用方排出的那条 job 跑得动**：真 handler 领到它并落在
      `ALREADY_CURRENT`——主体集没变，所以是一次幂等空转，而不是「排了个没人能跑的行」。

    两次的引用输入是**同一批** `RetrievedChunk`（同一次召回的结果对象）：只有 MySQL 侧变了，
    「摘掉的原因从 VERSION_INACTIVE 变成放行」才不是靠重新检索凑出来的。
    """
    world = _build(db_session, collection, store, settings)
    tenant_id = world.tenant.id
    document_id = world.doc_a.id
    v1 = world.a_v1.version
    v2 = world.a_v2.version

    # 1. 前提：两版都没生效，而索引里全是活的行、同事两个版本都召得回
    rows_before = _index_rows(collection, tenant_id=tenant_id, document_id=document_id)
    assert rows_before and all(bool(row["is_active"]) for row in rows_before)
    assert _activation_view(db_session, document_id=document_id, version_id=v1.id) == (False, None)
    hits = _recall(db_session, collection, world=world, user=world.colleague)
    assert _hits(hits) == _a_pairs(world), "召回池里没有两个版本的行，下面的对照不成立"
    unpublished = load_citations(
        db_session, tenant_id=tenant_id, chunks=hits.chunks, visibility=hits.visibility
    )
    assert unpublished.citations == ()
    assert unpublished.dropped, "召得回却一条候选都没有——引用层根本没被喂到"
    assert {item.reason for item in unpublished.dropped} == {DropReason.VERSION_INACTIVE}

    # 2. 真跑一跳：真排队、真领取、真 handler。本用例只装一格注册表（测的是这一跳的落点），
    #    五员注册表驱动整链的形状见下一条用例。
    result = _run_index_hop(db_session, world=world, version=v1)
    assert result.succeeded, result.error
    assert _activation_view(db_session, document_id=document_id, version_id=v1.id) == (True, v1.id)
    # `status` 与 `indexed_at` 都是 EMBED 结算留下的，本跳一个字节都不重述
    assert _status(db_session, v1.id) == ("ready", _CLOCK)

    # 3. 零索引 RPC
    assert _index_rows(collection, tenant_id=tenant_id, document_id=document_id) == rows_before

    # 4. 派发出去的那条 ACL_RECOMPUTE 在真 handler 手里跑得动
    reports: list[Any] = []
    follow = run_once(
        db_session,
        worker_id="mainline-worker",
        now=_CLOCK,
        handlers={
            JobKind.ACL_RECOMPUTE: build_acl_recompute_handler(
                client=collection,  # type: ignore[arg-type]
                collection=COLLECTION,
                clock=lambda: _CLOCK,
                on_report=reports.append,
            )
        },
    )
    assert len(follow) == 1, "激活没有排出 ACL_RECOMPUTE，撤销链路在这里仍然是断的"
    assert follow[0].succeeded, follow[0].error
    assert reports[0].outcome is AclSyncOutcome.ALREADY_CURRENT
    assert _index_rows(collection, tenant_id=tenant_id, document_id=document_id) == rows_before

    # 5. 引用闸只放被激活的那一版
    cited = load_citations(
        db_session, tenant_id=tenant_id, chunks=hits.chunks, visibility=hits.visibility
    )
    assert cited.citations, "激活之后仍装配不出引用"
    assert {int(item.version_id) for item in cited.citations} == {int(v1.id)}
    v2_ids = {
        int(one)
        for one in db_session.execute(select(Chunk.id).where(Chunk.version_id == v2.id)).scalars()
    }
    assert {int(item.chunk_id) for item in cited.dropped} == v2_ids
    assert {item.reason for item in cited.dropped} == {DropReason.VERSION_INACTIVE}


# --- 注册表段：唯一一条「生产入口拼的表」跑全链的用例 ---------------------------


#: `run_once` 一次只领一条（`runner.RUN_ONCE_BATCH = 1`），所以轮次数 == 领到的 job 数。
#: 实测六轮：PARSE / ACL_RECOMPUTE / CHUNK / EMBED / INDEX / ACL_RECOMPUTE。上界留到 9 是给
#: 余量——超上限还领得到东西时红话会打出已领序列，那比「循环没退出」可定位得多。
_ROUND_CAP = 9

#: `build_handlers` 里 `settings.require_dashscope_key()` 是**被顶掉的那个类的实参**，照样求值；
#: 空凭据会抛 `RuntimeError`。这一串不是凭据，是让装配走到下一行的占位（同 `test_process_worker`）。
_FAKE_UPSTREAM_KEY = "not-a-real-key"

#: drift 的事件名。它**不在** `EventName` 里（`build_sinks.log_drift` 走 `logger.warning`，
#: 账本六类之外），所以这里只能照字面写；`processes/worker.py` 没有把它做成公开常量，是因为
#: 全仓只有它自己那一处产点。名字对不上时本用例红在「drift 为空」，不是静默通过。
_EVENT_DRIFT = "job_drift"


class _Ledger:
    """账本与留痕的收件处：只记「谁被调、带了什么」。

    **不用 caplog**——`core/logging.py` 是 `PrintLoggerFactory`，caplog 在本仓恒空（口径见
    `rules/http-entry.md`）。`.info` 收两个账本事件名（`embed_batch` / `acl_sync`），`.warning`
    收 `job_drift`。不 import `test_process_worker._Recorder`：`tests/` 不是包，跨文件取私有类
    会让两个门禁文件互相牵着跑，而这里要的只是同一件十行的事。

    **同一个实例要同时挂在两个位置上，这是实测出来的不是设计偏好**（2026-12-13）：
    `build_sinks` 把 `embed` / `acl` 两个 sink 交给 `sink_for(..., logger=event_logger)`，而
    `drift` 那条**刻意**走 `worker.py` 自己的模块 logger（`:243-244`，理由是 drift 的字段已被
    `handlers._report_drift` 摊平，不再翻译一遍）。所以只顶 `event_logger` 时 drift 断言红成
    `[]`，而 stdout 里那条 `job_drift … outcome=nothing_indexed` 照样打得出来——两个收件处
    缺一处就是「有痕没读到」。取证因此是 `build_sinks(event_logger=ledger)` +
    `monkeypatch.setattr(worker, "logger", ledger)` 两发。
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def info(self, event: str, **fields: Any) -> None:
        self.calls.append(("info", event, fields))

    def warning(self, event: str, **fields: Any) -> None:
        self.calls.append(("warning", event, fields))

    def error(self, event: str, **fields: Any) -> None:
        self.calls.append(("error", event, fields))

    def names(self) -> list[str]:
        return [event for _, event, _ in self.calls]

    def drifts(self) -> list[dict[str, Any]]:
        return [fields for _, event, fields in self.calls if event == _EVENT_DRIFT]


def test_the_registered_chain_carries_uploaded_bytes_to_a_citable_version(
    db_session: Session,
    collection: Any,
    store: _StubStorage,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """一篇真上传的 markdown，靠**生产那张五格注册表**走到「可引用」，中间没有一处是测试拼的。

    本文件前五条用例的装配是手写的：每跳自己 `enqueue` 一条 job、自己递一张一格 `handlers`。
    那证的是 hop 与 service 的接缝，**证不到 `processes/worker.py:build_handlers` 翻得对**——
    注册表把 `spec.model` 抄成 `settings.embedding_model`、把 `bucket` 取成 `settings.s3_bucket`、
    少给一格 `limits`，段内用例一条都不红，而 `make worker` 起得来、日志也漂亮，只是那三格的 job
    永远 pending（`claim_next_jobs` 的 `kinds` 取注册表键集）。步 K 交付的正是这张表，所以它得有一条
    以它为被测对象的用例。

    只顶掉两处上游，且都不改生产签名：

    - **`BailianEmbedder`** → 注入的 `StubEmbedder`（真凭据不可能进 `make test`）。先例
      `tests/test_process_worker.py`。
    - **`embedding_spec_from_settings`** → `stubs.embedding_spec(batch_size=BATCH_SIZE)`。这条
      **不是**为了让装配省事：`Settings._validate_embedding_dim` 只收 {256, …, 2560}，而 Lite 集合
      是按 `DIM=4` 建的（模块 fixture），所以「改 Settings 的字段值」这条路根本不成立。**留着这个
      不一致才是有用的**：注册表若绕过 spec 去重读 `settings.embedding_model` / `embedding_dim`，
      EMBED 会在烧第一颗 embedding 之前以 `ValidationError` 死掉（`vectorize.py` 口径 2），红落在
      本用例而不是 `test_process_worker.py` 的 kwargs 表上。

    第三处 `setattr` 顶的是 `worker.logger`，那不是上游而是**收件处**（`_Ledger` 里写了为什么一处
    不够）。入口是 `accept_upload`，**不是** `_import_version`——后者直接写 IR 七列，绕过了 PARSE，
    而本用例要的就是它不绕过。四件事各自有形状可红：

    1. **领取序**：`intake` 同事务排 PARSE + ACL_RECOMPUTE，PARSE 又排 CHUNK。ACL 那条 id 比 PARSE
       大而 CHUNK 比它更大，领取按 `(run_after ASC, id ASC)` ⇒ 第二轮是 ACL 而不是 CHUNK。这句
       此前只写在 `rules/ingest.md`，今天第一次被跑出来。
    2. **首版主体集有人物化**：第二轮 ACL 跳跑在 EMBED 之前，它把 `document_acl` 写出来，EMBED 才
       读得到（少了 `intake` 那次派发，链子在 EMBED 409 退避到烧满 `max_attempts`）。它的实时证据
       是一条 `nothing_indexed` 的 drift 痕——索引里那时一行都没有，**所以它是预期而不是噪声**。
    3. **落点**：`DocumentVersion.is_active` 与 `document.current_version_id` 被 INDEX 跳写住
       （此前全仓零写者），引用闸因此放行。
    4. **账本事件名从入口贯通**：`embed_batch` 的条数 == 真批次数（chunk 数除以注入的
       `batch_size`，向上取整），`acl_sync` 恰两条。注册表不接 `sinks` 的话这两串都是零。
    """
    embed_log: list[str] = []
    embedder = StubEmbedder(spec=embedding_spec(batch_size=BATCH_SIZE), log=embed_log)
    monkeypatch.setattr(worker, "BailianEmbedder", lambda **_kwargs: embedder)
    monkeypatch.setattr(
        worker,
        "embedding_spec_from_settings",
        lambda _settings: embedding_spec(batch_size=BATCH_SIZE),
    )
    # 只有两件是装配必需的：凭据占位、小分块预算（取模块 fixture 的同值，否则这篇正文只切出一块，
    # 「分批 embed」这个除法就无从发生）。embedding_* 一个都不动，理由见 docstring 第 2 条。
    chain_settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        dashscope_api_key=_FAKE_UPSTREAM_KEY,
        chunk_max_tokens=settings.chunk_max_tokens,
        chunk_min_tokens=settings.chunk_min_tokens,
    )
    ledger = _Ledger()
    # `drift` 那个 sink 绑的是本模块的 logger（不是注入的 event_logger），两处都得顶，理由见
    # `_Ledger`。`log_drift` 在调用时才解析全局名，所以顶在这里与顶在 build_sinks 之前等价。
    monkeypatch.setattr(worker, "logger", ledger)
    handlers = worker.build_handlers(
        chain_settings,
        client=collection,  # type: ignore[arg-type]
        store=store,  # type: ignore[arg-type]
        bucket=BUCKET,
        sinks=worker.build_sinks(event_logger=ledger),  # type: ignore[arg-type]
    )
    assert set(handlers) == {
        JobKind.PARSE,
        JobKind.CHUNK,
        JobKind.EMBED,
        JobKind.INDEX,
        JobKind.ACL_RECOMPUTE,
    }, "注册表不是五格：少的那一格 job 会安静 pending，且没有任何地方报错"

    tenant = f.make_tenant(db_session, "chain")
    kb = f.make_kb(db_session, tenant, slug="handbook")
    dept = f.make_department(db_session, tenant, "平台部")
    author = f.make_user(db_session, tenant, "author", primary_dept_id=dept.id)
    db_session.commit()
    # 桶由部署侧预置（`api/documents.py` 明写端点不建桶），所以现场要自己造齐这个前提
    ensure_bucket(store, bucket=BUCKET)

    accepted = accept_upload(
        db_session,
        store,
        raw=_DOC_A_V1.encode("utf-8"),
        file_name="差旅报销制度.md",
        kb_id=kb.id,
        tenant_id=tenant.id,
        uploader_id=author.id,
        bucket=BUCKET,
        max_bytes=settings.upload_max_bytes,
    )
    db_session.commit()
    version_id = accepted.version_id
    assert accepted.deduped is False and accepted.job_id is not None

    # --- 逐轮领：kind 与版本档位成对记，缺一侧就说不清「是谁把档位推走的」 -----------
    rounds: list[tuple[str, str]] = []
    for _ in range(_ROUND_CAP):
        batch = run_once(db_session, worker_id="chain-worker", now=_CLOCK, handlers=handlers)
        if not batch:
            break
        assert len(batch) == 1, f"一轮领到 {len(batch)} 条，与 `RUN_ONCE_BATCH = 1` 不符"
        result = batch[0]
        assert result.succeeded, f"{result.kind.value} 没跑成：{result.error!r}"
        assert result.settled_as is JobStatus.SUCCEEDED
        rounds.append((result.kind.value, _status(db_session, version_id)[0]))

    assert [kind for kind, _ in rounds] == [
        JobKind.PARSE.value,
        JobKind.ACL_RECOMPUTE.value,
        JobKind.CHUNK.value,
        JobKind.EMBED.value,
        JobKind.INDEX.value,
        JobKind.ACL_RECOMPUTE.value,
    ], f"领取序与预期不符：{rounds}"
    # PARSE 一个状态字节都不写（`VersionStatus` 没有 `PARSED` 档），第二跳 ACL 也不碰版本
    assert [status for _, status in rounds] == [
        VersionStatus.PARSING.value,
        VersionStatus.PARSING.value,
        VersionStatus.INDEXING.value,
        VersionStatus.READY.value,
        VersionStatus.READY.value,
        VersionStatus.READY.value,
    ], f"档位序列与预期不符：{rounds}"
    # 队列真空，不是「领不动」：`run_after` 被推到期外的东西也会让上面的循环早退
    assert (
        db_session.execute(select(IngestJob.id).where(IngestJob.status == JobStatus.PENDING)).all()
        == []
    )

    # --- 落点：激活写的那两列，以及它没顺手写的东西 -----------------------------
    activated = _activation_view(
        db_session, document_id=accepted.document_id, version_id=version_id
    )
    assert activated == (True, version_id)
    # `indexed_at` 由 EMBED 结算写。注册表**不传 `clock`**（那是入口的自由度），所以这里走真
    # `utc_now` 而不是注入的 `_CLOCK`——断「非空」而不是断等于 `_CLOCK`，否则这条红的是「入口给
    # 不给时钟」，与它本该证的「链子把档位推到了 READY 并落了索引时间」无关。
    assert _status(db_session, version_id)[1] is not None
    rows = _index_rows(collection, tenant_id=tenant.id, document_id=accepted.document_id)
    assert rows, "索引里没有这一版的行"
    assert all(bool(row["is_active"]) for row in rows), "EMBED 结算没把块级可见性翻上来"
    assert all(row[vs.PRINCIPALS_FIELD] for row in rows), "主体集是空的——intake 那次派发等于没跑"

    # --- 查询侧：作者召得回，且引用闸放行（步 I 之前这一格永远停在 VERSION_INACTIVE）---
    world = SimpleNamespace(tenant=tenant, kb=kb)
    hits = _recall(db_session, collection, world=world, user=author)
    assert _hits(hits) == {(accepted.document_id, version_id)}
    cited = load_citations(
        db_session, tenant_id=tenant.id, chunks=hits.chunks, visibility=hits.visibility
    )
    assert {int(item.version_id) for item in cited.citations} == {version_id}
    assert cited.dropped == (), f"仍有来源被摘掉：{[item.reason for item in cited.dropped]}"

    # --- 留痕与账本：一条痕 + 两串事件，数目都对得上真产出 --------------------------
    drifts = ledger.drifts()
    assert [item.get("outcome") for item in drifts] == [AclSyncOutcome.NOTHING_INDEXED.value], (
        f"drift 不是那唯一一条：{drifts}"
    )
    chunk_count = len(_chunk_rows(db_session, version_id))
    assert chunk_count > BATCH_SIZE, f"只切出 {chunk_count} 块，分批 embed 无从发生"
    full, tail = divmod(chunk_count, BATCH_SIZE)
    assert embed_log == [f"embed:{BATCH_SIZE}"] * full + ([f"embed:{tail}"] if tail else []), (
        f"批次形状与块数不符：{embed_log} vs {chunk_count} 块"
    )
    assert ledger.names().count(EventName.EMBED_BATCH.value) == len(embed_log)
    # 两条：受理派发那条（空索引，见上）与激活派发那条（已对齐，幂等空转）
    assert ledger.names().count(EventName.ACL_SYNC.value) == 2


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
    f"市内交通每自然月 {format_cents(MOCK_LIMITS_CENTS['市内交通'])} 以内凭票据实报，"
    "单笔两千元以上要总经理审批 [2]。",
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


# --- Agentic 段：一张图跑两个事实来源（图 + 两个工具 + 第一处审计行）-------------


#: 你举的那个原句，逐字进用例。`_AGENT_SEARCH_QUERY` 是剧本里模型**该填**的检索词，两者刻意
#: 不是同一个串：同串的话「工具把 query 原样透传」与「工具真的解析并归一化了参数」读起来一样，
#: 而去重键 `(tool, args)` 与 R7 的历史摘除都因此失去判别力。
_AGENT_QUESTION = "公司的差旅报销标准是什么？我这个月的报销有没有超标？"
#: 钉死的具体月份而不是哨件 `current`（定案 12）：哨件那条路径由 ④ 的单元用例钉，主链路不叠
#: 日历依赖——否则每月 1 号这条链换一份台账，红得恰好像检索坏了（R13）。
_AGENT_MONTH = MOCK_SEEDED_MONTH.as_string()
#: 三个词都只在 A 里出现（标题「差旅报销制度」、正文「差旅报销必须提供…」、节名「额度标准」），
#: B 一个都不含——于是「局外人召不回」断的是收权，而不是「这篇文档压根不相关」。
_AGENT_SEARCH_QUERY = "差旅报销 发票 额度标准"

#: 主链路的超标读数。**限额走 `MOCK_LIMITS_CENTS`，已用与超出写死**（R14 / 定案 9 补充）：
#: 前者必须与判定同源，否则「解释的标准」与「判定用的标准」两处各写各的、两侧单测各自全绿；
#: 后者是演示台账本身，写死才是「答案里的金额就是那一份台账」的直接读数。
#: 次序由 `build_facts` 定（判定行在前、明细行垫后），逐字串由 `tools/expense.py` 的三个渲染器定。
_EXPECTED_FACT_LINES = (
    f"{MARK_OVERRUN}差旅{FIELD_SEPARATOR}{_AGENT_MONTH}：已用 1200.00 元，"
    f"限额 {format_cents(MOCK_LIMITS_CENTS['差旅'])}，超出 200.00 元",
    f"{MARK_OVERRUN}市内交通{FIELD_SEPARATOR}{_AGENT_MONTH}：已用 200.01 元，"
    f"限额 {format_cents(MOCK_LIMITS_CENTS['市内交通'])}，超出 0.01 元",
    f"{MARK_UNRATED}通讯费{FIELD_SEPARATOR}{_AGENT_MONTH}：已用 80.00 元，"
    "该类别没有报销标准，无法判定是否超标",
    f"{MARK_IN_LIMIT}招待{FIELD_SEPARATOR}{_AGENT_MONTH}：已用 500.00 元，"
    f"限额 {format_cents(MOCK_LIMITS_CENTS['招待'])}",
)

#: 局外人的那一条：台账为空是一行**事实**，不是「查过了，没超标」（定案 9 补充的第三类形状）。
_NO_LEDGER_FACT = f"{MARK_NO_LEDGER}{_AGENT_MONTH}：没有报销记录，无法判断是否超标"


def _agent_turn() -> Any:
    """决策剧本：一次响应带两个 `tool_calls`，顺序是 kb 在前。

    取函数而不是模块常量：`add_messages` 按 id 合并，同一颗 `AIMessage` 对象被两条用例复用
    会让第二拍的追加变成**覆盖**（同 id），于是「图回到 decide 再要一轮」这支的形状被替身
    自己抹平。每条用例拿自己的新对象。
    """
    return assistant_with_calls(
        [
            ("kb_search", {"query": _AGENT_SEARCH_QUERY}, "call-kb"),
            ("expense_report", {"period": _AGENT_MONTH}, "call-expense"),
        ]
    )


class _HandClock:
    """图那侧的浮点时钟：**不自动推进**，只由慢网关 `advance`。

    与 `AgentNodes.clock` 同一坐标系（`time.monotonic` 语义）。让读数只能被人推而不是自己走，
    `elapsed_ms` 就成了「网关自己说它花了多久」的直接探针，与 CI 机器负载无关；而 `latency_ms`
    必须归零——它是对 `finish_outcome` 那句「`started_at` 往前推 `tool_seconds`」的实证，
    不推的话一次 1 秒的工具 RPC 会被记进模型健康度，而那正是熔断调参读的一列。
    """

    __slots__ = ("moments", "value")

    def __init__(self) -> None:
        self.value = 0.0
        self.moments: list[float] = []

    def __call__(self) -> float:
        self.moments.append(self.value)
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


class _LedgerClock:
    """`ExpenseTool` 那个 datetime 钟：只记账，不推进。

    主链路的剧本给的是具体 `YYYY-MM`，而 `parse_period` 在那一支**一次都不读钟**——`.reads`
    为空就是把这句话写成断言而不是注释。它仍返回一个真时刻：万一有人把剧本改成 `current`，
    这里会留下读数而不是当场以另一种形状坏掉。
    """

    __slots__ = ("reads",)

    def __init__(self) -> None:
        self.reads: list[datetime] = []

    def __call__(self) -> datetime:
        moment = _CLOCK
        self.reads.append(moment)
        return moment


class _SlowExpenseGateway:
    """真 mock 网关外面的一层壳：只编耗时，不编数据。

    推进的是**图那侧**的浮点钟，且在 `fetch` 内部——正好落在 `reflow._executed` 那两次
    `clock()` 之间，于是这一条 trace 的 `elapsed_ms` 是 1000，而 `kb_search` 那条是 0。
    两个数字不相等是有意的：相等就分不清「工具自己花时间」与「整个 run 花时间」。
    """

    __slots__ = ("calls", "hand", "inner")

    def __init__(self, hand: _HandClock) -> None:
        self.hand = hand
        self.inner = MockExpenseGateway()
        self.calls: list[tuple[int, int]] = []

    def fetch(self, period: Period, actor: ActorContext) -> ExpenseSnapshot:
        self.calls.append((actor.tenant_id, actor.actor_user_id))
        self.hand.advance(1.0)
        return self.inner.fetch(period, actor)


class _BrokenExpenseGateway:
    """恒抛的网关：⑥ 的那条「工具挂了但答案照出」负对照（定案 2 的 `prefilled_codes`）。

    它自己抛 `ToolExecutionError` 而不是一个陌生异常：`call_upstream` 的两条路都有用例钉，
    这里要的是「已经分过类的那一条」透传上来，与 ④ 的坏网关替身同形。
    """

    __slots__ = ()

    def fetch(self, _period: Period, _actor: ActorContext) -> ExpenseSnapshot:
        raise ToolExecutionError("报销系统查询失败")


def _agent_profile() -> ModelProfile:
    """退路留空、`rerank_top_n` 比 config 的 64 小：最终条数只可能来自档位（与生成段同口径）。"""
    return ModelProfile.create(
        profile_id="mainline-agent",
        display_name="Agentic 主链路档位",
        llm_model="qwen-max",
        rerank_model="qwen3-rerank",
        fallback_llm_model="",
        rerank_top_n=2,
    )


def _run_agent(
    session: Session,
    client: Any,
    *,
    world: Any,
    user: Any,
    profile: ModelProfile,
    settings: Settings,
    gateway: Any,
    chat: ChatStub,
    decision: DecisionStub,
    hand: _HandClock,
    ledger_clock: _LedgerClock,
    request_id: str,
) -> AgentOutcome:
    """把 P6 装配点该做的事在这里做一次：注册表、身份、两条链、四个预算旋钮。

    预算**全部取自 `settings.agent_*` 的出厂默认值**而不是在本文件抄第二遍字面量——依据是
    `test_llm_wiring.py::test_defaults_are_self_consistent` 的取向：照默认值就能装配。
    有人把 `agent_facts_max_chars` 调小到装不下那四条事实行，这条链必须当场红，而不是等到
    某个看板上的答案缺了一行结论。`max_steps` 由 `soft_max_steps(settings.agent_max_tool_calls)`
    算出，`build_runner` 再从 `nodes.max_steps` 派生 `recursion_limit`，于是本文件不出现
    第二个 14 或 18，软闸先于兜底闸这句话在数值上也是真的。
    """
    registry = ToolRegistry(
        [
            KbSearchTool(
                index=client,
                embedder=StubEmbedder(spec=embedding_spec(batch_size=1), log=[]),
                retry=RetryPolicy(max_attempts=1),
                config=_RETRIEVAL,
                profile=profile,
                max_chars=settings.agent_tool_result_max_chars,
                reranker=identity_reranker(),
                sleeper=lambda _seconds: None,
                rng=lambda: 0.5,
            ),
            ExpenseTool(
                gateway=gateway,
                max_chars=settings.agent_tool_result_max_chars,
                clock=ledger_clock,
            ),
        ]
    )
    nodes = AgentNodes(
        registry=registry,
        actor=ActorContext(
            tenant_id=world.tenant.id,
            actor_user_id=user.id,
            principal_view=principals_for_user(session, tenant_id=world.tenant.id, user_id=user.id),
            request_id=request_id,
            session=session,
        ),
        decision_client=decision,
        # 两条链都给单模型：`chat.calls` 于是只读出「一次开流」，链上换模型那一支归
        # `test_generation_answer.py`，混在这里会分不清降级与重试
        decision_chain=CallChain(("qwen-max",)),
        generation_chain=CallChain(("qwen-max",)),
        chat=chat,
        retry=RetryPolicy(max_attempts=1),
        # 工具那一跳的重试与上面同一档（1 次）而不是取 `settings.llm_max_attempts`：
        # 本链的断言建在「每个工具恰好一次往返」的计数上，让它真重试会把轨迹长度变成时序函数。
        # 超时那一格仍取出厂默认，与上面那段「预算全部取自 settings.agent_*」同一条取向。
        tool_retry=RetryPolicy(max_attempts=1),
        timeout=_ANSWER_TIMEOUT,
        token_budget=profile.chat_token_budget,
        max_tool_calls=settings.agent_max_tool_calls,
        max_steps=soft_max_steps(settings.agent_max_tool_calls),
        facts_max_chars=settings.agent_facts_max_chars,
        budget_seconds=settings.agent_total_budget_seconds,
        tool_timeout_seconds=settings.agent_tool_timeout_seconds,
        clock=hand,
        sleeper=lambda _seconds: None,
        rng=lambda: 0.5,
    )
    return build_runner(nodes).run(_AGENT_QUESTION)


def _audit_rows(session: Session, request_id: str) -> list[AuditLog]:
    """按 `request_id` 取这一次问答的审计行。

    排序取 `id`（自增主键）而不是 `created_at`：后者是 `server_default=now()`，实测只有秒精度，
    两次工具调用落在同一秒是常态，照它排序读出来的是随机序。`detail["step"]` 才是轨迹序的唯一
    依据，本函数只负责把行按写入序交给用例去比。
    """
    return list(
        session.execute(
            select(AuditLog).where(AuditLog.request_id == request_id).order_by(AuditLog.id)
        ).scalars()
    )


def test_one_question_answers_from_both_the_policy_and_the_ledger(
    db_session: Session, collection: Any, store: _StubStorage, settings: Settings
) -> None:
    """那句话一次答完：一个 `kb_search` 给标准，一个 `expense_report` 给超标结论。

    全程真 SQLite + Lite + 真分块 + 真物化，不手写任何 `DocumentAcl` / `Chunk` / 索引行；
    只有假的是决策剧本与生成剧本（最后一跳）。分段用例里来源与事实谁也不认识谁，这一条
    把它们钉进同一条答案账。
    """
    world = _build(db_session, collection, store, settings)
    # `vectorize_version` 不碰 `DocumentVersion.is_active`（与生成段同一句话）：不发布就没有引用
    world.a_v1.version.is_active = True
    world.a_v2.version.is_active = True
    db_session.flush()

    # 身份对偶：演示台账是按 (租户, 用户) 建的键，这条链跑的必须正好是 seeded 那一份。
    # 靠名字而不是抄数字——抄了之后「工厂把 id 排到 8」会让主链路安静地读到空台账，
    # 而空台账是一条**合法**答案（【无台账】），一点都不红（定案 13 破口 A 的另一种犯法方式）。
    assert (world.tenant.id, world.asker.id) == (MOCK_SEEDED_TENANT_ID, MOCK_SEEDED_ACTOR_ID)

    profile = _agent_profile()
    hand = _HandClock()
    ledger_clock = _LedgerClock()
    gateway = _SlowExpenseGateway(hand)
    decision = DecisionStub([_agent_turn()])
    chat = ChatStub({"qwen-max": [list(_ANSWER_BLOCKS)]})

    outcome = _run_agent(
        db_session,
        collection,
        world=world,
        user=world.asker,
        profile=profile,
        settings=settings,
        gateway=gateway,
        chat=chat,
        decision=decision,
        hand=hand,
        ledger_clock=ledger_clock,
        request_id="mainline-agent-1",
    )
    answer = outcome.answer

    # 四步 = decide / tools / evaluate / complete，单位是 super-step（边不计数）。
    # 用节点步数而不是「模型被调了几次」：后者数不出图走了几步，也就数不出软闸的位置。
    assert outcome.steps == 4
    assert outcome.tool_calls_used == 2, "一轮两个 tool_calls 一次烧掉两个配额"
    assert decision.hop_count == 1, "证据够了就不该再回 decide"
    # 并行工具调用的开关真的发出去了（定案 5 的串行前提，也是探针第 3 问要量的那一位）
    assert decision.calls[0][3] is False
    assert [name for name, _ in chat.calls] == ["qwen-max"], "答上了就不该有第二次开流"
    # 业务钟一次都没读：剧本给的是具体月份，`current` 那条路径不该出现在这条链上（R13）
    assert ledger_clock.reads == []

    # 两条 trace 的耗时分别是 0 与 1000，而答案的 `latency_ms` 归零——三个数一起才是
    # 「工具 RPC 不计进模型健康度」这件事的完整读数
    assert [entry.elapsed_ms for entry in outcome.trace] == [0, 1000]
    assert answer.latency_ms == 0
    assert hand.value == 1.0
    assert [entry.tool for entry in outcome.trace] == ["kb_search", "expense_report"]
    assert [entry.ok for entry in outcome.trace] == [True, True]
    # 网关收到的正是这个人的坐标，不是 period 一个键（定案 13 破口 A 在图上的读数）
    assert gateway.calls == [(MOCK_SEEDED_TENANT_ID, MOCK_SEEDED_ACTOR_ID)]

    assert answer.refusal_reason is None
    assert answer.is_refusal is False
    # 引用只可能来自 A：B 是 PRIVATE + 标签授权，asker 不在标签里。正对照是下面那两条真源在场
    assert [item.number for item in answer.citations] == [1, 2]
    assert all(item.document_id == world.doc_a.id for item in answer.citations)

    system, asked = chat.calls[0][1]
    assert asked.content == _AGENT_QUESTION
    for citation in answer.citations:
        assert f"[{citation.number}] 来源：" in system.content
    # facts 段排在来源之后，且**一条角标都不带**：给业务事实编 `[3]` 就是让角标指向
    # 一段库里不存在的文本（定案 9）。判据取「facts 段内部没有任何 [n]」而不是「行首没有 [」
    facts_block = system.content[system.content.index(_FACTS_HEADING) :]
    assert system.content.index(_FACTS_HEADING) > system.content.index("[1] 来源：")
    assert dangling_markers(facts_block, 0) == ()
    for line in _EXPECTED_FACT_LINES:
        assert fact_line(line) in system.content, line
    # 正向锚：预算给足时结论必须**完整在场**——少一行就是 facts 闸在起作用而没人会去查配置
    assert len(_EXPECTED_FACT_LINES) == 4

    rows = _audit_rows(db_session, "mainline-agent-1")
    assert [row.action for row in rows] == [AUDIT_ACTION, AUDIT_ACTION]
    assert [row.target_type for row in rows] == [AUDIT_TARGET_TYPE, AUDIT_TARGET_TYPE]
    assert [row.target_id for row in rows] == ["kb_search", "expense_report"]
    assert [row.detail["step"] for row in rows] == [1, 2], "轨迹序就是工具执行序"
    assert all(row.tenant_id == world.tenant.id for row in rows)
    assert [row.actor_id for row in rows] == [world.asker.id, world.asker.id]
    kb_detail, expense_detail = (row.detail for row in rows)
    assert kb_detail["call_id"] == "call-kb" and expense_detail["call_id"] == "call-expense"
    # 审计记的是**解析后的**具体月份而不是哨件（定案 12）；检索词是不可信用户内容，
    # 按形状闸折成长度读数而不是逐字外带
    assert expense_detail["arguments"] == {"period": _AGENT_MONTH}
    assert kb_detail["arguments"] == {"query": f"<masked:{len(_AGENT_SEARCH_QUERY)} chars>"}
    assert [row.detail["codes"] for row in rows] == [
        [],
        [GenerationCode.BUSINESS_DATA_SIMULATED.value],
    ]
    # 金额明细不进审计：这张表会被别的人读到，而它不是报销系统
    ledger_text = json.dumps([row.detail for row in rows], ensure_ascii=False)
    assert "已用" not in ledger_text and "1200.00" not in ledger_text

    # 假数据那一条降级码从网关一路走到答案账上（定案 11 的读数在图上而不是在工具里）
    assert GenerationCode.BUSINESS_DATA_SIMULATED.value in answer.degraded_codes
    for absent in (
        GenerationCode.FACTS_TRUNCATED,
        GenerationCode.FACTS_DROPPED,
        GenerationCode.TOOL_OUTPUT_TRUNCATED,
        GenerationCode.STEPS_EXHAUSTED,
        GenerationCode.CONTEXT_SHRUNK,
    ):
        assert absent.value not in answer.degraded_codes, absent
    assert answer.is_degraded is True
    assert dangling_markers(answer.content, len(answer.citations)) == ()

    # 本轮不落 `qa_message`：那一行属于 P6 的事务
    assert int(db_session.execute(select(func.count()).select_from(QaMessage)).scalar_one()) == 0

    # 同一次装配、同一句话，只把网关换掉：答案照出、来源照出，但降级码说「内部系统没回」。
    # 这条是定案 2 的 `prefilled_codes` 在图上的实证——不接的话用户拿到的是一条满血的假答案
    broken_chat = ChatStub({"qwen-max": [list(_ANSWER_BLOCKS)]})
    broken = _run_agent(
        db_session,
        collection,
        world=world,
        user=world.asker,
        profile=profile,
        settings=settings,
        gateway=_BrokenExpenseGateway(),
        chat=broken_chat,
        decision=DecisionStub([_agent_turn()]),
        hand=_HandClock(),
        ledger_clock=_LedgerClock(),
        request_id="mainline-agent-2",
    ).answer
    assert broken.refusal_reason is None
    assert [item.number for item in broken.citations] == [1, 2], "政策那半边不该被牵连"
    assert GenerationCode.TOOL_UNAVAILABLE.value in broken.degraded_codes
    assert GenerationCode.BUSINESS_DATA_SIMULATED.value not in broken.degraded_codes
    facts_only = broken_chat.calls[0][1][0].content
    assert _FACTS_HEADING not in facts_only, "网关挂了就不该有事实段，连标题一起清"

    broken_rows = _audit_rows(db_session, "mainline-agent-2")
    assert [row.target_id for row in broken_rows] == ["kb_search", "expense_report"]
    assert [row.detail["ok"] for row in broken_rows] == [True, False]
    # 被拒执行的那条不留参数：`_refused` 的 arguments 恒空，而它照样回灌了对应的 tool_call_id
    assert broken_rows[1].detail["arguments"] == {}


def test_the_outsider_gets_the_ledger_but_not_the_policy(
    db_session: Session, collection: Any, store: _StubStorage, settings: Settings
) -> None:
    """同一条图换一个人：业务事实照给，知识库那一个字都不给。

    这是 Agentic 段对「ACL 判定只有一处」的投影——工具不是第二条权限通道。它必须与同用例内的
    正对照成对：asker 召得回，outsider 召不回，说的才是收权而不是检索坏了。
    """
    world = _build(db_session, collection, store, settings)
    world.a_v1.version.is_active = True
    world.a_v2.version.is_active = True
    db_session.flush()
    # 负对照成立的前提：这位**不是** seeded 的那位。不钉这一条，「拿不到台账」可能只是
    # 工厂把 id 排到了同一个数上
    assert world.outsider.id != MOCK_SEEDED_ACTOR_ID

    profile = _agent_profile()
    inside = _run_agent(
        db_session,
        collection,
        world=world,
        user=world.asker,
        profile=profile,
        settings=settings,
        gateway=_SlowExpenseGateway(_HandClock()),
        chat=ChatStub({"qwen-max": [list(_ANSWER_BLOCKS)]}),
        decision=DecisionStub([_agent_turn()]),
        hand=_HandClock(),
        ledger_clock=_LedgerClock(),
        request_id="mainline-agent-inside",
    ).answer
    assert inside.citations, "正对照：同事在同一条链上召得回政策"

    # 局外人的答案剧本**不带角标**：他零来源，任何 `[n]` 在这里都是悬空引用
    outsider_parts = [
        ChatChunk("报销系统里没有你这个月的台账，因此无法判断是否超标。"),
        ChatChunk(usage_metadata={"input_tokens": 9, "output_tokens": 4, "total_tokens": 13}),
        ChatChunk(),
    ]
    outsider_chat = ChatStub({"qwen-max": [outsider_parts]})
    hand = _HandClock()
    outside_run = _run_agent(
        db_session,
        collection,
        world=world,
        user=world.outsider,
        profile=profile,
        settings=settings,
        gateway=_SlowExpenseGateway(hand),
        chat=outsider_chat,
        decision=DecisionStub([_agent_turn()]),
        hand=hand,
        ledger_clock=_LedgerClock(),
        request_id="mainline-agent-outside",
    )
    outside = outside_run.answer

    assert outside.citations == ()
    assert outside.refusal_reason is None, "零来源而事实在场走的是第三条分支，不是拒答"
    # 一次都没多烧：图走的步数与同事那条完全相同，工具照跑，只是知识库那半边被权限收掉。
    # 断这条而不是断「outsider 少一步」——后者才是危险的形状（权限影响控制流 = 可被探测）
    assert (outside_run.steps, outside_run.tool_calls_used) == (4, 2)
    assert [entry.tool for entry in outside_run.trace] == ["kb_search", "expense_report"]
    assert outside.content == "报销系统里没有你这个月的台账，因此无法判断是否超标。"
    assert dangling_markers(outside.content, 0) == ()

    system = outsider_chat.calls[0][1][0].content
    assert fact_line(_NO_LEDGER_FACT) in system
    assert _limit_rows() not in system
    invisible = (
        db_session.execute(select(Chunk.text).where(Chunk.version_id == world.a_v1.version.id))
        .scalars()
        .all()
    )
    assert invisible, "A 一篇都没切出来，「没进提示」就没有对照"
    assert all(text not in system for text in invisible)
    # 空台账也是台账：这一条走的是 fact 而不是拒答，所以必须有码说明「查过了，是空的」
    assert GenerationCode.KB_NO_HITS.value in outside.degraded_codes
    assert GenerationCode.BUSINESS_DATA_SIMULATED.value in outside.degraded_codes

    rows = _audit_rows(db_session, "mainline-agent-outside")
    assert [row.actor_id for row in rows] == [world.outsider.id, world.outsider.id]
    assert [row.detail["step"] for row in rows] == [1, 2]
    assert rows[1].detail["codes"] == [GenerationCode.BUSINESS_DATA_SIMULATED.value]
