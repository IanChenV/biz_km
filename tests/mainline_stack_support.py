"""整链真跑（`test_mainline_stack_server.py`）的常量、样本与「怎么读那三侧」的窄读件。

`test_api_search_server.py` 复用同一套读件（`wipe` / `drain` / `recall` / `report`），因为「怎么读」
在两个文件里必须一模一样——各写一份就会漂，而漂的方向是「一个文件读到了 Strong、另一个没读」。
它用自己的两个租户 slug（`wipe` 的 `slugs` 入参），不与主文件那两套数据混。
`test_documents_flow_server.py`（步 AD 串链真栈档）复用其中的 `wipe` / `index_rows` / `report`，
并因此给 `index_rows` 带来一个**集合级**入参（它用自己的集合，teardown 只许删自己那个）。
默认值保持不动，主文件与另两个服务端档的调用点一字未改。

拆出来只有一个原因：主文件要装四条用例加六个夹具，连这些一起就越过 800 行的上限。分界线是
**「主张什么」留在主文件，「怎么读」搬到这里**——改判据时不必在辅助件里翻，改读法时也不必碰断言。
名字不带下划线前缀：跨模块引用的东西写不成私有名（口径同 `documents_api_support.py`）。

本模块**不做门控**。门控留在被 `tests/test_server_gate.py` 的结构断言盯着的那个 `*_server.py`
主文件里，挪到这里就等于给「服务端欠账」开一条不受闸的旁路。模块级的那些构造（`Settings()`、
`EmbeddingSpec`、`RetrievalConfig`）都是纯值，不碰网络也不碰凭据，所以主文件被 skip 时
（skip 发生在 import 之后）导进本模块仍然安全——这一点是硬的：一旦这里出现「导入期开客户端」，
默认门禁就会在没起栈的机器上红在收集期。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import String, cast, func, select, text
from sqlalchemy.orm import Session

from kb.api.identity import TENANT_HEADER, USER_HEADER
from kb.core.config import Settings
from kb.db.base import Base
from kb.db.models import Chunk, Document, DocumentVersion, IngestJob, Tenant
from kb.db.models.enums import JobKind, JobStatus
from kb.llm.embeddings import BailianEmbedder
from kb.llm.wiring import embedding_spec_from_settings
from kb.services.retrieval import pipeline as pl
from kb.services.retrieval.config import RetrievalConfig
from kb.services.retrieval.pipeline import RetrievalResult
from kb.services.retrieval.principals import principals_for_user
from kb.services.retrieval.query import RetrievalQuery
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs
from kb.workers import JobRunResult, run_once

#: 一份 `Settings()`，与 `test_storage_rustfs.py` 同一口径：判据走生产解析路径，
#: 于是 `.env` 里的真值与 pydantic 的默认值不再是两件事。主文件拿它喂 `module_gate`。
SETTINGS = Settings()

#: 刻意不叫 `kb_chunks`：同机别的 worktree 可能在用生产名，且主文件的 teardown 会 drop。
#: **必须同时进下面的 `CHAIN`**：`processes/worker.py:build_handlers` 从
#: `settings.milvus_collection` 取集合名喂给 EMBED 与 ACL 两跳，只在本文件换个名字读数，
#: 写入侧照旧落在生产名上。2026-12-13 首跑就是这么红的——索引侧回 0 行而 MySQL 有 12 行，
#: 且那次跑在真 standalone 上留下一个没人 drop 的 `kb_chunks`（teardown 只删自己那个）。
COLLECTION = "l1stack_mainline"

#: 身份接缝只在整链用例里打开：入口必须是真 `POST /v1/documents`，而
#: `identity_source="disabled"` 时它在任何 SELECT 之前就是 401。其余字段都是运维口径。
CHAIN = SETTINGS.model_copy(
    update={
        "identity_source": "trusted_headers",
        "milvus_collection": COLLECTION,
        # 分块预算取小与 `test_mainline_lite.py` 同一条理由：默认 512 token 下样本只切一块，
        # 「真分块数 → 真批次数」那个除法就无从发生。走的仍是 from_settings 这条生产通路。
        "chunk_max_tokens": 48,
        "chunk_min_tokens": 8,
        # 批大小调到 2 只改变 RPC 次数，不改变任何判定（真上游的 batch 上界是 21，已实测）。
        "embedding_batch_size": 2,
    }
)
#: 集合与 embedder 的维度/模型**必须同源**：`EmbeddingSpec` 是「声明维度 vs 实际回来的长度」
#: 这条判据的唯一探测器（`llm/wiring.py` 明写它不预先清洗），绕开 spec 取值就是分叉成两处。
SPEC = embedding_spec_from_settings(CHAIN)

#: 两个租户各服务一条用例。清理按 slug 反查 id（而不是写死 id 段）——崩溃后重跑仍然清得掉。
SLUGS = ("l1-stack-chain", "l1-stack-dead")

#: `run_once` 一次只领一条（`runner.RUN_ONCE_BATCH = 1`）。上界 12：主链预期 6 轮，判死支两条
#: 文档各 2~3 轮，再加空队那一发。超上限时报错会打出已领序列，比「循环没退出」可定位得多。
ROUND_CAP = 12
#: 每轮之间推进的业务时钟量。退避基线是 5s（`workers/settle.py`），不推进就领不到重试那一发。
ROUND_GAP_SECONDS = 60
#: naive UTC 的起点，**不等于**墙上时钟（同 Lite 那条口径）。`indexed_at` 走真 `utc_now`
#: （注册表不传 clock），所以主文件对它只断非空、不断等于这个值。
NOW: list[datetime] = [datetime(2026, 12, 13, 3, 4, 5, tzinfo=UTC).replace(tzinfo=None)]

#: 召回用的查询文本。`recall` 用它，`test_api_search_server.py` 与 `test_api_acl_server.py` 也把它
#: 逐字发进 `POST /v1/search`——**必须是同一个串**，否则「端点召回」与「`recall` 召回」说的不是
#: 同一件事。2026-12-13 之前那两个文件各自重抄了一份字面量（当时写的理由是「跨模块 import 私有名
#: 会成第二真值源」，判反了：真值源恰恰是**抄**出来的，引用才是并成一份）。本模块不做门控，
#: 导入它没有副作用，所以引用是安全的。
QUERY = "总经理审批"
#: 索引侧要回看的列。`acl_version` 是字面量——`schema.py` 里它只有 FieldSchema 名字，没有常量
_INDEX_FIELDS = (
    "chunk_id",
    "version_id",
    "document_id",
    vs.PRINCIPALS_FIELD,
    "is_active",
    "acl_version",
)
RETRIEVAL = RetrievalConfig(
    collection=COLLECTION,
    embedding_model=SPEC.model,
    expected_vector_dim=SPEC.dim,
    candidate_width=64,
    rerank_top_n=64,
    hnsw_ef_search=64,
)
#: 直调受理层时要越的界。端点侧被 `kb_id: Form(le=BIGINT_SIGNED_MAX)` 挡着，永远量不到这件事
OVERSIZED_KB_ID = 2**70

MAIN_MD = """# 差旅报销制度

## 发票要求

差旅报销必须提供增值税发票原件，同时附行程单。发票遗失需要书面说明并抄送财务负责人，缺一律退回补件。

## 额度标准

| 项目 | 每自然月标准 | 备注 |
| --- | --- | --- |
| 市内交通 | 300 元 | 凭票据实报，不结转 |
| 餐补 | 450 元 | 按出差自然日计 |
| 住宿 | 600 元 | 一线城市上限，超出部分个人承担 |

## 审批流程

单笔超过两千元的报销需要总经理审批，其余由部门负责人确认后即可提交财务。跨部门的联合出差由发起方部门负责人先行确认，另一方补签。

## 打款时间

财务在每周三集中打款，遇节假日顺延到下一个工作日，不再单独通知本人。

## 退票与追偿

已打款的报销若发现票据不实，财务有权从后续报销中直接抵扣，并同步抄送审计岗。

## 通讯费口径

通讯费与办公费不在上面的额度表里，由行政按职级另行核定，报销系统对它们不给出是否超标的结论。

## 生效日期

本制度自发布之日起执行，此前发布的旧版同时废止，解释权归财务部。
"""

#: 整篇只有标题——CHUNK 的 `chunk_nothing_to_index` 的触发件（`rules/workers.md` 给的处置例子）
HEADINGS_ONLY_MD = """# 目录页

## 第一章

## 第二章

## 附录
"""

#: 文本字节冒充 docx。声明 mime 与扩展名一致、magic bytes 缺席 ⇒ 三条证据不打架，按
#: `parsing/registry.py` 的判定它应当**放行到 PARSE**——那是本步要量的读数，不是预设结论
TEXT_AS_DOCX = ("这行字说明该文件根本不是 OOXML 包，只是被命名为 .docx。\r\n" * 6).encode("utf-8")


# --- 隔离与出口 ---------------------------------------------------------------


def wipe(conns: Any, slugs: Sequence[str] = SLUGS) -> None:
    """清掉给定 slug 那几个租户的行，按依赖序（子表在前）。

    `slugs` 可覆盖：`test_api_search_server.py` 用的是自己的两个租户，与本模块那两个**必须分开**
    ——共用一套 slug 时，谁先跑完谁的 teardown 就把对方的数据带走，而对方的断言是「索引侧有 N 行」。
    默认值仍是 `SLUGS`，主文件的调用点一字不改。
    `model_profile` 不在这里：它没有 `tenant_id` 列（全局表），下面那个筛选够不到它，
    要清的人在用例里显式删。

    表名不写死：取 `Base.metadata` 里**带 tenant_id 列**的那些，改模型不会让这里静默漏表。
    `alembic_version` 不在 metadata 里，因此碰不到它——它是主文件第一条用例的断言对象，不是数据。
    `tenant` 自己**没有** `tenant_id` 列，所以它被上面那个筛选跳过，必须在子表清完之后单独删——
    漏掉它的形状是「重跑撞 `uq_tenant_slug`」（2026-12-13 首跑就是这么红的，而且红在第三条例
    用例上，前两条例的残留行还让 `ingest_job` 的计数读数变得不可信）。
    """
    with conns.session_factory() as scope:
        tenant_ids = [
            int(one)
            for one in scope.execute(select(Tenant.id).where(Tenant.slug.in_(tuple(slugs))))
            .scalars()
            .all()
        ]
        for tenant_id in tenant_ids:
            for table in reversed(Base.metadata.sorted_tables):
                if "tenant_id" not in table.c:
                    continue
                scope.execute(
                    text(f"delete from `{table.name}` where tenant_id = :t"), {"t": tenant_id}
                )
            scope.execute(text("delete from `tenant` where id = :t"), {"t": tenant_id})
        scope.commit()


def report(*lines: str) -> None:
    """读数出口。默认门禁永远不导入主文件，故这些 print 不在门禁路径上。

    不用 `logging`：`core/logging.py` 是 `PrintLoggerFactory`，而链路自己的账走真 sinks
    （主文件一处都不顶 `worker.logger`）。这里的行是给跑这一步的人看的量，不是对外留痕。
    """
    for line in lines:
        print(f"[stack] {line}")


# --- 窄读：一律只取列、枚举走 CAST，不加载实体（规矩 11） ----------------------


def status_of(session: Session, version_id: int) -> tuple[str, Any]:
    row = session.execute(
        select(cast(DocumentVersion.status, String()), DocumentVersion.indexed_at).where(
            DocumentVersion.id == version_id
        )
    ).one()
    return str(row[0]), row[1]


def activation_view(session: Session, *, document_id: int, version_id: int) -> tuple[bool, Any]:
    """(version.is_active, document.current_version_id)——激活那两列的唯一可观测面。"""
    flag = session.execute(
        select(DocumentVersion.is_active).where(DocumentVersion.id == version_id)
    ).scalar_one()
    pointer = session.execute(
        select(Document.current_version_id).where(Document.id == document_id)
    ).scalar_one()
    return bool(flag), None if pointer is None else int(pointer)


def ir_view(session: Session, version_id: int) -> tuple[str, str, str, int]:
    """IR 四坐标（桶、键、摘要、长度）。PARSE 没跑过时它们是 NULL——只在前一跳成功后调用。"""
    row = session.execute(
        select(
            DocumentVersion.ir_bucket,
            DocumentVersion.ir_object_key,
            DocumentVersion.ir_sha256,
            DocumentVersion.ir_size_bytes,
        ).where(DocumentVersion.id == version_id)
    ).one()
    assert row[0] and row[1] and row[2], f"IR 坐标没落住：{row}"
    assert row[3] is not None, "ir_size_bytes 为 NULL——`load_ir` 的「先比长度」那一半就没有依据"
    return str(row[0]), str(row[1]), str(row[2]), int(row[3])


def job_view(session: Session, job_id: int) -> tuple[str, Any, Any, Any, int, int]:
    """(status, finished_at, run_after, last_error, attempts, max_attempts)。

    结算快照 `JobSettlement` 只有三列，这四列必须回库重读——「我们给它赋过值」证明不了
    「库里写住了」（`settle.py` 模块 docstring 明写）。
    """
    row = session.execute(
        select(
            cast(IngestJob.status, String()),
            IngestJob.finished_at,
            IngestJob.run_after,
            IngestJob.last_error,
            IngestJob.attempts,
            IngestJob.max_attempts,
        ).where(IngestJob.id == job_id)
    ).one()
    return str(row[0]), row[1], row[2], row[3], int(row[4]), int(row[5])


def chunk_ids(session: Session, version_id: int) -> list[int]:
    return [
        int(one)
        for one in session.execute(
            select(Chunk.id).where(Chunk.version_id == version_id).order_by(Chunk.id)
        )
        .scalars()
        .all()
    ]


def pending_count(session: Session) -> int:
    return int(
        session.execute(
            select(func.count()).select_from(IngestJob).where(IngestJob.status == JobStatus.PENDING)
        ).scalar_one()
    )


def document_count(session: Session) -> int:
    return int(session.execute(select(func.count()).select_from(Document)).scalar_one())


def index_rows(
    client: Any,
    *,
    tenant_id: int,
    document_id: int,
    collection: str = COLLECTION,
) -> list[dict[str, Any]]:
    """显式 `Strong` 的文档级窄读（规矩 13 第一次在链路上成立，此前只有两个探针文件用它）。

    不带 `is_active` 与主体条件：要断的是「这批行本身变成了什么」，加上可见性就只剩看得见的那些。

    `collection` 可覆盖，默认仍是 `COLLECTION`——**步 AD 的串链真栈档用自己的集合**
    （`l1stack_flow`），它的 teardown 只许删自己那个。留成入参而不是让那份自己拼 `client.query`：
    「怎么读」若在两个文件里各写一遍，就会漂成「一个读到了 Strong、另一个没读」，而这条恰恰
    是规矩 13 唯一的量具（口径同上面对 `wipe` 的 `slugs` 做的那件事）。
    """
    return client.query(
        collection,
        filter=f"tenant_id == {tenant_id} and document_id == {document_id}",
        output_fields=list(_INDEX_FIELDS),
        consistency_level=vc.CONSISTENCY_LEVEL,
    )


# --- 查询侧（真上游、真集合、真主体集） ----------------------------------------


def _query_vector() -> tuple[float, ...]:
    """查询向量也走真上游，与写入侧同一个 spec。

    手写一个向量就把「查询侧与写入侧同一套口径」换成了用例自己的假设（同 Lite 那条理由）。
    """
    vectors: Sequence[Any] = BailianEmbedder(
        api_key=CHAIN.require_dashscope_key(),
        base_url=CHAIN.dashscope_base_url,
        spec=SPEC,
    ).embed([QUERY])
    return tuple(float(item) for item in vectors[0])


def recall(
    session: Session, client: Any, *, tenant_id: int, kb_id: int, user_id: int
) -> RetrievalResult:
    view = principals_for_user(session, tenant_id=tenant_id, user_id=user_id)
    query = RetrievalQuery.create(
        text=QUERY,
        vector=_query_vector(),
        tenant_id=tenant_id,
        principal_refs=view.refs,
        kb_ids=(kb_id,),
    )
    vc.ensure_loaded(client, collection=COLLECTION)
    return pl.retrieve(client, query, config=RETRIEVAL, reranker=None)


def hits(result: RetrievalResult) -> frozenset[tuple[int, int]]:
    """命中折成 (document_id, version_id) 集合。

    两列在 `RetrievedChunk` 上是可空的（它们来自索引 `output_fields`，不来自 MySQL），所以缺列
    在这里当场红——「身份列没带回来」与「这条命中不属于本文档」是两种结论，顶成 `None`
    会把前者报成后者。
    """
    pairs: list[tuple[int, int]] = []
    for chunk in result.chunks:
        assert chunk.document_id is not None and chunk.version_id is not None, (
            f"命中缺身份列：chunk_id={chunk.chunk_id}"
        )
        pairs.append((int(chunk.document_id), int(chunk.version_id)))
    return frozenset(pairs)


# --- 入口与逐轮领 -------------------------------------------------------------


def upload(
    client: TestClient,
    *,
    tenant_id: int,
    user_id: int,
    kb_id: int,
    file_name: str,
    payload: bytes,
    mime: str,
) -> Any:
    """真 multipart POST。请求体的 Content-Length 由 httpx 在装配请求时算好，读数从那儿取。"""
    return client.post(
        "/v1/documents",
        headers={TENANT_HEADER: str(tenant_id), USER_HEADER: str(user_id)},
        data={"kb_id": str(kb_id)},
        files={"file": (file_name, payload, mime)},
    )


def drain(
    session: Session,
    handlers: dict[JobKind, Any],
    *,
    worker_id: str,
    observe: Callable[[JobRunResult, float], None],
) -> list[JobRunResult]:
    """逐轮领到**自然**空队。`observe` 在每轮结算后被调，用来记「这一轮之后的档位」与墙钟。

    留痕一处都不收：主文件不顶 `worker.logger`，也不给 `build_sinks()` 传 `event_logger`，
    于是 `job_drift` / `embed_batch` / `acl_sync` 全落进真结构化日志——`-s` 下那就是读数来源。
    """
    results: list[JobRunResult] = []
    for _ in range(ROUND_CAP):
        started = time.perf_counter()
        batch = run_once(session, worker_id=worker_id, now=NOW[0], handlers=handlers)
        elapsed = time.perf_counter() - started
        if not batch:
            return results
        assert len(batch) == 1, f"一轮领到 {len(batch)} 条，与 `RUN_ONCE_BATCH = 1` 不符"
        results.append(batch[0])
        observe(batch[0], elapsed)
        NOW[0] = NOW[0] + timedelta(seconds=ROUND_GAP_SECONDS)
    kinds = [item.kind.value for item in results]
    raise AssertionError(f"{ROUND_CAP} 轮后队列仍未领空，已领：{kinds}")
