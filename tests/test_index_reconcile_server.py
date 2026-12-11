"""真 Milvus standalone 上的索引对账：注入一次永久失败，看探针到底看不看得见残留。

跑法（前置：`docker/milvus.yml` 已起且 healthy）::

    RUN_INTEGRATION=1 MILVUS_URI=http://127.0.0.1:19530 \\
        uv run pytest tests/test_index_reconcile_server.py -q --no-cov -rs

`services/indexing/acl_sync.py` 口径 6 的原话是「索引没有事务，所以『半版已应用』是常态而不是
异常……作业永久失败时那份残留不会自愈，本仓此前**没有**对账探针」。本文件把那句从文档主张变成
可重跑的断言：真建两篇文档、真 embed、真改文档事实、真派发、真把一次权限重写炸在半路、真烧尽
`max_attempts`，然后交给 `evaluation/reconcile` 与它的 CLI 读路判。

三条只有真服务端才能证的事：

1. **残留的形状服务端真能读出来**：一次作业之后索引里同时留着两种 `acl_version`，而对账把它
   逐行报成 `stale_acl`——Lite 上「半版已应用」要靠替身假造，这里它是三次失败的自然产物。
2. **补派发真的归零**：换一个能用的 handler 重跑，`REWRITTEN` 只刷落后的那几行，对账回到 `OK`，
   且收权是收权（部门成员召不回、作者照常召得回）——全部走服务端的 Strong 读。
3. **探针的盲区是服务端事实而不是推理**：炸掉的那次作业把 `materialize` 的 MySQL 写一起回滚了，
   于是 `document_acl` 停在旧集合上，而对账只比「索引 vs `document_acl`」。停在旧集合的那批行
   被报成「一致」，而按文档事实它们本该对部门成员隐身。**`OK` 只说投影与投影源一致，不说权限
   正确**——这条写在用例里而不只在文档里。

顺带被真跑钉住的两个实现事实（都是本轮才看清的）：

- **本模块的窄读第一发就读得到自己刚写进去的行，默认档不保证**。本轮最初真跑是 4 failed，
  报错 `待放行的分块有 4 个不在索引的这一版里`——`vectorstore/client.py` 原先一处
  `consistency_level` 都不传，于是 `activate_chunks` 的归属回读与对账的索引侧窄读全跑在
  pymilvus 默认的 **Bounded** 上，读不到同一把客户端刚写完的那批行。修法是本模块五次
  `query` 一律显式带 `CONSISTENCY_LEVEL`（Strong）。修完重跑，`_await_states` 的**每一处**等待
  都是 lag=0（第一发就位），而刻意保留默认档的 `_await_row_count` 在四次「删到 0」的等待里
  **每次都要重读一发**才追上（约 50ms 一档）——同一台机器、同一份集合上两种档位的不同形状，
  就是这条修复的证据。方向上原本是**过报非绿**（重跑自愈）而不是假 `OK`，但假 409 白烧
  `max_attempts`，而 `read_indexed_acl_states` 漏行会把撤销滞留读成「已同步」（`acl_sync`
  口径 6）。「每一次 query 都传了档位」由 `tests/test_vectorstore_client.py` 的结构闸钉住。
- emptied 的终态在对账上**只能**是 `INCONCLUSIVE`：`read_acl_index_state` 对空主体集报 409，
  真相源因此读不到目标指纹（规则 2 抑制权限轴），而「索引里确实一行都不剩」这件事探针看不见
  （规则 7 不判 `missing_row`）。摘行成功只能由索引侧的行数交叉证明——这是本探针的一条真实上限。

它**不主张**的东西：批量与分页口径（`DEFAULT_QUERY_PAGE_LIMIT` 在服务端到底第几行截，仍未测，
本文件的数据量远小于它）、`count(*)` 在高并发下的新鲜度、以及任何评测分数。
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

import factories as f
from kb.core.config import Settings
from kb.db.models import DEFAULT_MAX_ATTEMPTS, AclGrant, IngestJob, JobStatus
from kb.db.models.enums import AclLevel, JobKind, PrincipalType
from kb.evaluation.reconcile import DriftKind, Verdict
from kb.llm.policy import RetryPolicy
from kb.services.acl import (
    AclTrigger,
    materialize_document_acl,
    principal_ref,
    read_acl_index_state,
)
from kb.services.chunking import ChunkConfig, chunk_document
from kb.services.indexing import (
    AclSyncOutcome,
    ChunkWriteTarget,
    VectorWriteTarget,
    read_document_chunk_truth,
    vectorize_version,
    write_chunks,
)
from kb.services.parsing import ParseLimits, digest_document, parse_document
from kb.services.retrieval import search
from kb.services.storage import ensure_bucket, load_ir, store_ir
from kb.tools.reconcile_index import build_context, render_report, run_scan, scan_document
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs
from kb.vectorstore.filters import ChunkVisibility
from kb.workers import run_once
from kb.workers.dispatch import dispatch_acl_change
from kb.workers.handlers import build_acl_recompute_handler
from server_gate import module_gate
from storage_fakes import BUCKET, _StubStorage
from stubs import DIM, MODEL, StubEmbedder, embedding_spec

_SETTINGS = Settings()
module_gate(flag=os.environ.get("RUN_INTEGRATION"), milvus_uri=_SETTINGS.milvus_uri)

#: 刻意不叫 `kb_chunks`：同一台机器上别的 worktree 可能正在用生产名，本文件的 teardown 会 drop
COLLECTION = "p5srv_reconcile"
_BATCH_SIZE = 3
#: 分块预算取小是**唯一**偏离出厂默认的地方：默认 512 token 下这两篇样本各只切一块，
#: 「半版已应用」就无从谈起（一行索引没有一半可切）
_CHUNK_MAX_TOKENS = 48
_CHUNK_MIN_TOKENS = 8
#: 每轮作业之间推进的时钟量。退避基线是 5s（`workers/settle.py`），不推进就领不到第二条
_ROUND_GAP_SECONDS = 60
#: 等的是**默认档**那一侧（只有 `_await_row_count` 真用到——窄读自本轮起显式 Strong，
#: 实测第一发就位）。本机量到的窗口在几十毫秒级（读数分别见本文件头部与
#: `test_consistency_window_server.py`），120 x 50ms 是数十倍余量，作用是「卡住时
#: 报一条可读的失败」而不是把没追上读成一致
_POLL_LIMIT = 120
_POLL_SLEEP_SECONDS = 0.05
_RECALL_LIMIT = 64
_EF_SEARCH = 64
_QUERY = "报销"

#: naive UTC 的业务时钟。放进可变持有器是因为 `run_once` 每轮都要看见**不同**的时刻，
#: 而退避判定与 `updated_at` 取的是同一个钟
_NOW: list[datetime] = [datetime(2026, 12, 11, 5, 6, 7, tzinfo=UTC).replace(tzinfo=None)]


def _advance(seconds: int) -> None:
    """不可变地换掉时钟值（列表是可变的持有器，元素是新对象）。"""
    _NOW[0] = _NOW[0] + timedelta(seconds=seconds)


_DOC_A_V1 = """# 差旅报销制度

## 发票要求

差旅报销必须提供增值税发票原件，同时附行程单。发票遗失需要书面说明并抄送财务负责人。

## 打款节奏

财务在每周三集中打款，遇节假日顺延到下一个工作日，不再单独通知。

## 市内交通

市内交通按自然月累计计算，超出标准的部分由个人承担，不做结转。

## 住宿口径

住宿按实际发生额凭票据实报销，发票需注明入住与离店日期，缺日期不予受理。
"""

#: v2 只改「打款节奏」一节：文档 A 因此在索引里有**两个版本**的行，
#: 而「按文档全版本重写」这条口径需要至少两批行才验得出来
_DOC_A_V2 = _DOC_A_V1.replace(
    "财务在每周三集中打款，遇节假日顺延到下一个工作日，不再单独通知。",
    "财务在每周二与周五各打款一次，遇节假日顺延到下一个工作日，名单见内网公告。",
)

_DOC_B = """# 机房巡检手册

## 进入要求

进入机房需要双人同行，并在门禁系统里登记进出时间，离开时同步销记。

## 巡检项

巡检覆盖供电、温湿度与指示灯状态，异常项当天报给平台值班并挂工单。
"""


class _HalfApplyingClient:
    """把一次权限重写的 upsert 只落一半，然后抛错——注入的是**永久**失败而不是抖动。

    拦在 `upsert` 而不是 `rewrite_chunk_principals`：后者一次调用只发一次 RPC
    （`client.py:383`），要造出「半版已应用」就只能切在 RPC 这一层。判据带上
    `PRINCIPALS_FIELD` 是为了只认权限重写那一种 partial_update——
    `activate_chunks`（`client.py:737`）也带这个旗标但只写 `is_active`，
    误伤它就会把「放行」也炸掉，那条路径本文件不碰。

    余下的方法**全部透传真客户端**（`__getattr__`）。这不是省事：如果 `query` 被吞成本地假数据，
    本文件就不再证明服务端任何事，而看起来一样绿。
    """

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.split_calls: list[int] = []

    def upsert(self, *args: Any, **kwargs: Any) -> Any:
        rows = list(kwargs.get("data") or [])
        if kwargs.get("partial_update") and any(vs.PRINCIPALS_FIELD in row for row in rows):
            head = rows[: max(1, len(rows) // 2)]
            self._inner.upsert(*args, **{**kwargs, "data": head})
            self.split_calls.append(len(rows) - len(head))
            raise vc.ConflictError("注入：权限重写停在半版")
        return self._inner.upsert(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:  # pragma: no cover - 透传，由真跑覆盖
        return getattr(self._inner, name)


# --- 夹具 -------------------------------------------------------------------


@pytest.fixture(scope="module")
def settings() -> Settings:
    """走对账 CLI 自己的配置翻译（`build_context`），不在用例里另拼一套 Settings。

    `_env_file=None` 是那条译法的既有口径（不读 `.env`），所以地址必须显式给出——这里给的是
    门控刚验过的真 standalone 地址，集合名换成本文件自己的。`run_scan` 读的正是
    `settings.milvus_collection`，这一格接错就会去核对一个空集合而**全绿**。
    """
    return build_context(
        milvus_uri=_SETTINGS.milvus_uri,
        milvus_collection=COLLECTION,
        chunk_max_tokens=_CHUNK_MAX_TOKENS,
        chunk_min_tokens=_CHUNK_MIN_TOKENS,
    )


@pytest.fixture(scope="module")
def client(settings: Settings) -> Iterator[Any]:
    session = vc.open_client(settings)
    vc.ensure_collection(session, collection=COLLECTION, dim=DIM)
    try:
        yield session
    finally:
        vc.drop_collection(session, collection=COLLECTION)
        session.close()


@pytest.fixture(autouse=True)
def empty_collection(client: Any) -> None:
    """每个用例从空索引起步：集合是模块级的（服务端建一次集合要跑索引构建），
    不冲干净就会出现「上一个用例的残行被下一个用例的对账读进来」。"""
    client.delete(collection_name=COLLECTION, filter="chunk_id >= 0")
    _await_row_count(client, expression="chunk_id >= 0", want=0)


@pytest.fixture
def store() -> _StubStorage:
    return _StubStorage()


# --- 读路：全部走被测产品，不在用例里重拼一遍 ----------------------------------


def _row_count(client: Any, *, expression: str) -> int:
    """与 `count_chunks` 同一个形状（`output_fields=["count(*)"]`），但**刻意不传档位**。

    这是本节唯一一处不经产品的读：它要量的正是「默认档那一侧」还漏不漏（实测每次删到 0
    都要重读一发才追上），而 `count_chunks` 现在带着 Strong，拿它当量具就什么都量不到了。
    谓词由调用方给，因为本用例要按 document / version 分别交叉计数，而不只是按租户。
    """
    rows = client.query(collection_name=COLLECTION, filter=expression, output_fields=["count(*)"])
    if not rows:
        return 0
    first = rows[0]
    return int(first.get("count(*)", 0)) if isinstance(first, dict) else 0


def _await_row_count(client: Any, *, expression: str, want: int) -> None:
    """等**默认档**的 `count(*)` 追上刚才的写（这条读不传档位，见 `_row_count`）。

    读到上限仍不等时报失败而不是返回上一个数：把「没追上」当成「一致」正是定案 5 要躲的
    那种自我表扬，只不过这一次骗的是用例自己。报错里两个数都要出现——只报上限会把「服务端
    少删了三行」读成「用例没等够」。
    """
    last = None
    for _ in range(_POLL_LIMIT):
        last = _row_count(client, expression=expression)
        if last == want:
            return
        time.sleep(_POLL_SLEEP_SECONDS)
    raise AssertionError(
        f"默认档连读 {_POLL_LIMIT} 次仍停在 count(*)={last}，期望 {want}（表达式 {expression}）"
    )


def _states(client: Any, *, tenant_id: int, document_id: int) -> tuple[Any, ...]:
    return tuple(
        vc.read_indexed_acl_principal_states(
            client, collection=COLLECTION, tenant_id=tenant_id, document_id=document_id
        )
    )


def _await_states(
    client: Any,
    *,
    tenant_id: int,
    document_id: int,
    expect: Callable[[tuple[Any, ...]], bool],
    saying: str,
) -> tuple[Any, ...]:
    """连读窄读直到形状符合预期，返回那批行。

    谓词**不只是行数**：等「补派发把版本刷齐」时只看行数会立刻返回（注入前后行数不变），
    于是断的是时序而不是对账内核。等不到时报失败而不是返回最后一读——把「没追上」当成
    「一致」正是定案 5 要躲的那种自我表扬，只不过这一次骗的是用例自己。

    窄读自本轮起显式 Strong，实测每一处调用都是**第一发就位**（lag=0），所以这个循环今天是
    余量而不是前提。留着它挡的是「有人把档位下调或新读器漏传」——那种形状下这里报的是
    一条带行数与版本分布的可读失败，而不是一个指向对账内核的假断言失败。
    """
    rows: tuple[Any, ...] = ()
    for _ in range(_POLL_LIMIT):
        rows = _states(client, tenant_id=tenant_id, document_id=document_id)
        if expect(rows):
            return rows
        time.sleep(_POLL_SLEEP_SECONDS)
    raise AssertionError(
        f"窄读连等 {_POLL_LIMIT} 次仍未出现期望形状（{saying}）；"
        f"最后一次读到 {len(rows)} 行，版本分布 {sorted({row.acl_version for row in rows})}"
    )


def _query_vector() -> tuple[float, ...]:
    """查询向量也走同一个假 embedder，与主链路口径一致（向量规则只有一处出处）。"""
    return StubEmbedder(spec=embedding_spec(batch_size=1), log=[]).embed([_QUERY])[0]


def _recall(client: Any, *, tenant_id: int, refs: tuple[str, ...]) -> set[int]:
    visibility = ChunkVisibility.build(
        tenant_id=tenant_id, principal_refs=refs, embedding_model=MODEL
    )
    outcome = search.dense_candidates(
        client,
        collection=COLLECTION,
        vector=_query_vector(),
        visibility=visibility,
        limit=_RECALL_LIMIT,
        ef_search=_EF_SEARCH,
    )
    # Lite 的 COSINE 与向量长度无关，服务端同分也常见，故一律按集合而不是次序
    return {int(candidate.chunk_id) for candidate in outcome.candidates}


def _scan(
    session: Session, client: Any, settings: Settings, *, tenant_id: int, document_id: int
) -> Any:
    return scan_document(
        session,
        client,
        collection=settings.milvus_collection,
        tenant_id=tenant_id,
        document_id=document_id,
    )


# --- 装配：真解析 → 真分块 → 真物化 → 真 embed ----------------------------------


def _import_version(
    session: Session,
    store: _StubStorage,
    settings: Settings,
    *,
    tenant: Any,
    document: Any,
    version_no: int,
    file_name: str,
    source: str,
) -> Any:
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

    plan = chunk_document(load_ir(store, location), ChunkConfig.from_settings(settings))
    write_chunks(
        session,
        plan,
        ChunkWriteTarget(
            tenant_id=tenant.id,
            document_id=document.id,
            version_id=version.id,
            embedding_model=MODEL,
            is_active=False,
        ),
        ChunkConfig.from_settings(settings).digest(),
    )
    return version


def _embed(
    session: Session,
    client: Any,
    embedder: StubEmbedder,
    *,
    world: Any,
    document: Any,
    version: Any,
) -> Any:
    """先物化再向量放行——顺序与生产一致：EMBED 的守卫要读得到主体集，反过来必然 409。"""
    materialize_document_acl(
        session, tenant_id=world.tenant.id, document_id=document.id, now=_NOW[0]
    )
    return vectorize_version(
        session,
        client,
        target=VectorWriteTarget(
            tenant_id=world.tenant.id,
            document_id=document.id,
            version_id=version.id,
            collection=COLLECTION,
            embedding_model=MODEL,
            embedding_dim=DIM,
        ),
        embedder=embedder,
        now=_NOW[0],
        retry=RetryPolicy(max_attempts=1),
        sleeper=lambda _: None,
    )


def _build(session: Session, client: Any, store: _StubStorage, settings: Settings) -> Any:
    """两篇文档、三个版本，全程不手写一行 `Chunk` / `DocumentAcl` / 索引行。

    - 文档 A：`department` 档 + 归属部门 + 上传者，无人工授权；**embed 两个版本**，于是索引里
      同时有 v1 与 v2 的行——「半版已应用」要有行可切。
    - 文档 B：`private` 档 + 无上传者 + 一条标签授权；它是 emptied 那一支的入口，也是
      「非绿只有 A」的对照。
    """
    tenant = f.make_tenant(session, "p5srv")
    kb = f.make_kb(session, tenant, slug="handbook")
    dept = f.make_department(session, tenant, 100, "平台部")
    author = f.make_user(session, tenant, "author")
    colleague = f.make_user(session, tenant, "colleague", primary_dept_id=dept.id)
    label = f.make_label(session, tenant, slug="ops", name="运维专项")
    f.assign_label(session, tenant, label, user=colleague)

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
        "机房巡检手册",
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
        file_name="patrol.md",
        source=_DOC_B,
    )

    embedder = StubEmbedder(spec=embedding_spec(batch_size=_BATCH_SIZE), log=[])
    world = SimpleNamespace(
        tenant=tenant,
        kb=kb,
        dept=dept,
        label=label,
        author=author,
        colleague=colleague,
        doc_a=doc_a,
        doc_b=doc_b,
        grant_b=grant_b,
        a_v1=a_v1,
        a_v2=a_v2,
        b_v1=b_v1,
    )
    _embed(session, client, embedder, world=world, document=doc_a, version=a_v1)
    _embed(session, client, embedder, world=world, document=doc_a, version=a_v2)
    materialize_document_acl(session, tenant_id=tenant.id, document_id=doc_b.id, now=_NOW[0])
    vectorize_version(
        session,
        client,
        target=VectorWriteTarget(
            tenant_id=tenant.id,
            document_id=doc_b.id,
            version_id=b_v1.id,
            collection=COLLECTION,
            embedding_model=MODEL,
            embedding_dim=DIM,
        ),
        embedder=embedder,
        now=_NOW[0],
        retry=RetryPolicy(max_attempts=1),
        sleeper=lambda _: None,
    )
    session.commit()
    return world


def _dispatch(
    session: Session, world: Any, *, document_id: int, trigger: AclTrigger, batch: str
) -> None:
    job = dispatch_acl_change(
        session,
        tenant_id=world.tenant.id,
        trigger=trigger,
        document_id=document_id,
        batch=batch,
    )
    assert job is not None, "这两个触发点都该排一条 ACL_RECOMPUTE"
    assert job.kind == JobKind.ACL_RECOMPUTE
    # 派发只 flush：生产里那一提交属于改权限的 API 事务，本层必须自己补上
    session.commit()


def _drain(session: Session, client: Any, *, worker_id: str) -> tuple[list[Any], list[Any]]:
    """领一轮活，返回（`JobRunResult` 列表，handler 报上来的 `AclSyncResult` 列表）。

    时钟推进在**这里**：退避基线是 5s（`workers/settle.py`），不推进下一轮就领不到那条
    还在 `run_after` 里的作业，三次失败就会变成一次失败加两轮空跑——空跑的 `results` 是
    空列表，用例里那句 `len(claimed) == 1` 会红，但红得像是 worker 坏了。
    """
    reports: list[Any] = []
    results = list(
        run_once(
            session,
            worker_id=worker_id,
            now=_NOW[0],
            handlers={
                JobKind.ACL_RECOMPUTE: build_acl_recompute_handler(
                    client=client,
                    collection=COLLECTION,
                    clock=lambda: _NOW[0],
                    on_report=reports.append,
                )
            },
        )
    )
    _advance(_ROUND_GAP_SECONDS)
    return results, reports


def _make_doc_a_private(session: Session, world: Any) -> None:
    """把文档 A 从部门档收成私档，于是生效集从「部门 + 上传者」收窄为「上传者」。

    改的是**文档事实**而不是 `document_acl` 行——后者是投影，绕开物化模块直写它违反定案 4，
    而且那正是本探针要看住的那种漂移的成因，不是它的合法旋钮。
    """
    world.doc_a.acl_level = AclLevel.PRIVATE.value
    world.doc_a.owner_dept_id = None
    session.flush()
    session.commit()


# --- 用例 -------------------------------------------------------------------


def test_a_rewrite_that_died_halfway_leaves_a_drift_the_probe_can_see(
    db_session: Session, client: Any, store: _StubStorage, settings: Settings
) -> None:
    """永久失败的作业留下一半新索引行 → 对账逐行报 `stale_acl`；补派发后归零。

    这是 `acl_sync` 口径 6 那句「残留不会自愈」的第一次真跑证据：注入的是真失败（不是替身
    记账），残留的是真行（不是断言里的假设），而探针的结论来自产品读路
    （`scan_document` → `read_acl_index_state` + `read_indexed_acl_principal_states`）。
    """
    world = _build(db_session, client, store, settings)
    tenant_id = world.tenant.id

    # 注入前先归零：证明「后面的红是注入造成的，不是装配造成的」
    truth_rows = read_document_chunk_truth(
        db_session, tenant_id=tenant_id, document_id=world.doc_a.id
    )
    # 先让窄读追平再对账：反过来做的话，`verdict is OK` 断的是「读到了装配前一刻的快照」
    baseline_a_rows = _await_states(
        client,
        tenant_id=tenant_id,
        document_id=world.doc_a.id,
        expect=lambda rows: len(rows) == len(truth_rows),
        saying=f"{len(truth_rows)} 行追平 chunk 表",
    )
    baseline_a = _scan(
        db_session, client, settings, tenant_id=tenant_id, document_id=world.doc_a.id
    )
    assert baseline_a.report.verdict is Verdict.OK, baseline_a.report.drifts
    assert len(baseline_a_rows) == len(truth_rows) >= 3, "样本太小，切不出半版"

    version_at_baseline = read_acl_index_state(
        db_session, tenant_id=tenant_id, document_id=world.doc_a.id
    ).acl_version
    _make_doc_a_private(db_session, world)
    _dispatch(
        db_session,
        world,
        document_id=world.doc_a.id,
        trigger=AclTrigger.DOCUMENT_LEVEL_CHANGED,
        batch="p5srv-inject",
    )

    broken = _HalfApplyingClient(client)
    rounds: list[Any] = []
    for _ in range(DEFAULT_MAX_ATTEMPTS):
        claimed, _ = _drain(db_session, broken, worker_id="p5srv-broken")
        assert len(claimed) == 1, f"每轮都该领到那一条，实际 {len(claimed)}"
        rounds.append(claimed[0])

    assert all(not item.succeeded for item in rounds), "注入的失败没让作业失败，本用例的前提塌了"
    assert rounds[-1].settled_as is JobStatus.FAILED, "烧尽预算后该判死，而不是退回 pending"
    job_row = db_session.execute(
        select(IngestJob.attempts, IngestJob.last_error).where(IngestJob.id == rounds[-1].job_id)
    ).one()
    assert int(job_row[0]) == DEFAULT_MAX_ATTEMPTS
    # 报错得是**我注入的那一条**：否则「作业烧尽」可能是服务端拒了个真请求，
    # 那也会被读成「残留是权限同步的自然结果」
    assert "注入" in str(job_row[1]), f"失败原因不是注入的这次半途，而是 {job_row[1]!r}"
    assert broken.split_calls, "一次 partial_update 都没拦住，谈不上半版"

    # 真相源**没能**往前走：run_once 的回滚把 materialize 的 MySQL 写一起丢了。
    # 这一条既是「作业永久失败」的证据，也是下面那个探针盲区的成因。
    truth_after_failure = read_acl_index_state(
        db_session, tenant_id=tenant_id, document_id=world.doc_a.id
    )
    assert truth_after_failure.acl_version == version_at_baseline, (
        "真相源没停在撤销前，本用例断的就不再是「回滚留下的残留」"
    )

    # 「半版已应用」要等窄读真读到版本分叉，单次读可能只是还没追上
    after = _await_states(
        client,
        tenant_id=tenant_id,
        document_id=world.doc_a.id,
        expect=lambda rows: (
            len(rows) == len(truth_rows)
            and any(row.acl_version != version_at_baseline for row in rows)
        ),
        saying="注入后至少有一行抢先进到了新版本",
    )
    advanced = {row.chunk_id for row in after if row.acl_version != version_at_baseline}
    residue = {row.chunk_id for row in after if row.acl_version == version_at_baseline}
    # 「半版已应用」在服务端是一个能读出来的形状，不是一个推理
    assert advanced and residue, (
        f"索引里该同时留着两种版本，实际 advanced={len(advanced)} residue={len(residue)}"
    )
    assert len(after) == len(truth_rows), "注入没有增删行，只该改动权限列"

    scan = _scan(db_session, client, settings, tenant_id=tenant_id, document_id=world.doc_a.id)
    assert scan.notes == (), f"两侧都该读全，否则报的是存疑不是漂移：{scan.notes}"
    report = scan.report
    assert report.verdict is Verdict.DRIFT
    # 报出来的是「抢先刷新的那一半」——真相源自己停在旧集合上（见下一条断言）
    assert report.count_of(DriftKind.STALE_ACL) == len(advanced)
    assert {drift.chunk_id for drift in report.drifts} == advanced
    assert report.count_of(DriftKind.GHOST_ROW) == 0
    assert report.count_of(DriftKind.MISSING_ROW) == 0
    assert report.count_of(DriftKind.STALE_VISIBILITY) == 0
    # 另一篇文档一字未动：漂移是按 document_id 报的，牵连就等于谓词漏了租户/文档条件
    assert (
        _scan(
            db_session, client, settings, tenant_id=tenant_id, document_id=world.doc_b.id
        ).report.verdict
        is Verdict.OK
    )

    # --- 探针的盲区（本轮要记进 CLAUDE.md 的那一条，写成断言而不是注释）-----------
    # 对账比的是「索引 vs document_acl」，而 document_acl 自己也会停在过期值上（本轮就是被回滚
    # 停住的）。于是停在旧集合的那批行被判「一致」，而按现在的文档事实它们对本部门成员
    # **根本不该可见**——「探针说 OK」只说投影与投影源一致，不说权限正确。
    dept_ref = principal_ref(PrincipalType.DEPARTMENT, world.dept.id)
    assert dept_ref in truth_after_failure.principals, "投影源该仍带着那个部门，否则盲区不成立"
    colleague_view = _recall(client, tenant_id=tenant_id, refs=(dept_ref,))
    assert colleague_view == residue and colleague_view, (
        "越权残留要在服务端真能召回，否则这条盲区断的是纸面"
    )

    # --- 补派发：探针说的非绿，一次正常的重刷就能归零 ----------------------------
    _dispatch(
        db_session,
        world,
        document_id=world.doc_a.id,
        trigger=AclTrigger.DOCUMENT_LEVEL_CHANGED,
        batch="p5srv-repair",
    )
    repaired, repair_reports = _drain(db_session, client, worker_id="p5srv-repair")
    assert len(repaired) == 1 and repaired[0].succeeded, repaired
    assert len(repair_reports) == 1, repair_reports
    sync = repair_reports[0]
    assert sync.outcome is AclSyncOutcome.REWRITTEN
    # `acl_sync` 口径「只刷落后的那几行」第一次在真索引行上被消费：这两个数加起来
    # 必须等于读到的行数，且 rewritten 严格小于它——否则 skip 判据其实没在跳
    assert sync.index_rows_read == sync.skipped_current + len(sync.rewritten_chunk_ids)
    assert len(sync.rewritten_chunk_ids) < sync.index_rows_read

    # 这一次 materialize 真的提交了，于是投影源第一次走到收窄后的集合
    version_after_repair = read_acl_index_state(
        db_session, tenant_id=tenant_id, document_id=world.doc_a.id
    ).acl_version
    assert version_after_repair != version_at_baseline, "补派发没有推进真相源，归零就是假的"

    settled = _await_states(
        client,
        tenant_id=tenant_id,
        document_id=world.doc_a.id,
        expect=lambda rows: (
            len(rows) == len(truth_rows)
            and all(row.acl_version == version_after_repair for row in rows)
        ),
        saying="补派发后全部落到新版本",
    )
    final = _scan(db_session, client, settings, tenant_id=tenant_id, document_id=world.doc_a.id)
    assert final.report.verdict is Verdict.OK, final.report.drifts
    assert final.report.drifts == ()

    # 收权是真收权：部门成员召不回，作者召得回（同一次读里的正对照）
    assert _recall(client, tenant_id=tenant_id, refs=(dept_ref,)) == set()
    author_ref = principal_ref(PrincipalType.USER, world.author.id)
    assert _recall(client, tenant_id=tenant_id, refs=(author_ref,)) == {
        row.chunk_id for row in settled
    }


def test_the_probe_report_carries_coordinates_and_no_principal_strings(
    db_session: Session, client: Any, store: _StubStorage, settings: Settings
) -> None:
    """报告是给运维粘贴的东西：坐标与计数在内，主体串与正文在外（R3 纪律在真机上再走一遍）。

    这条不打桩——它渲染的是上一条**同一批**产品函数（`run_scan` + `render_report`）的产出，
    所以它断的是「真数据经真读路进真报告」之后仍然不漏内容，而不是替身级的字符串拼接。
    """
    world = _build(db_session, client, store, settings)
    tenant_id = world.tenant.id
    _make_doc_a_private(db_session, world)
    _dispatch(
        db_session,
        world,
        document_id=world.doc_a.id,
        trigger=AclTrigger.DOCUMENT_LEVEL_CHANGED,
        batch="p5srv-render",
    )
    for _ in range(DEFAULT_MAX_ATTEMPTS):
        _drain(db_session, _HalfApplyingClient(client), worker_id="p5srv-render")

    outcome = run_scan(db_session, client, settings=settings, tenant_id=tenant_id)
    text = render_report(outcome, settings)

    assert "## VERDICT" in text
    assert DriftKind.STALE_ACL.value in text
    assert f"document {world.doc_a.id}" in text
    # 主体串一条都不许出现：`user:7` 不是正文也不是凭据，但它是权限面数据，
    # 一份能贴进工单的输出不该随文档体积长成一张人员清单
    assert principal_ref(PrincipalType.DEPARTMENT, world.dept.id) not in text
    assert principal_ref(PrincipalType.USER, world.author.id) not in text
    assert "增值税发票" not in text
    assert "## 明细" in text


def test_an_emptied_document_reads_as_inconclusive_and_the_rows_really_leave(
    db_session: Session, client: Any, store: _StubStorage, settings: Settings
) -> None:
    """撤掉唯一一条授权 → 服务端真摘行，而对账只能说「存疑」——这是探针的真实上限，不是 bug。

    与 `test_mainline_lite.py` 第 3 条用例的分工：那边断的是「摘行发生在索引上」，
    这边断的是「摘完之后对账说什么」。两者合起来才是完整口径：**收权成功 ≠ 对账报绿**。
    把这条记下来的理由是它反直觉——一个只读探针最容易自我表扬成「我这次没报漂移」。
    """
    world = _build(db_session, client, store, settings)
    tenant_id = world.tenant.id
    b_rows = read_document_chunk_truth(db_session, tenant_id=tenant_id, document_id=world.doc_b.id)
    _await_states(
        client,
        tenant_id=tenant_id,
        document_id=world.doc_b.id,
        expect=lambda rows: len(rows) == len(b_rows),
        saying="B 的行在起步时就该全部就位",
    )

    db_session.delete(world.grant_b)
    db_session.flush()
    _dispatch(
        db_session,
        world,
        document_id=world.doc_b.id,
        trigger=AclTrigger.GRANT_REVOKED,
        batch="p5srv-empty",
    )
    results, reports = _drain(db_session, client, worker_id="p5srv-empty")
    assert len(results) == 1 and results[0].succeeded, results
    assert len(reports) == 1 and reports[0].outcome is AclSyncOutcome.EMPTIED, reports

    # 服务端真摘了行：窄读与租户计数两个口径同时归零（后者是 `count(*)`，第一次在真机上被吃）
    _await_row_count(
        client, expression=f"tenant_id == {tenant_id} and document_id == {world.doc_b.id}", want=0
    )
    assert _states(client, tenant_id=tenant_id, document_id=world.doc_b.id) == ()
    a_rows = read_document_chunk_truth(db_session, tenant_id=tenant_id, document_id=world.doc_a.id)
    _await_row_count(client, expression=f"tenant_id == {tenant_id}", want=len(a_rows))

    scan = _scan(db_session, client, settings, tenant_id=tenant_id, document_id=world.doc_b.id)
    assert scan.report.verdict is Verdict.INCONCLUSIVE
    assert scan.report.drifts == (), "存疑不该同时报漂移：读不到目标指纹就谈不上落后"
    assert any("主体集" in note for note in scan.notes), scan.notes
    assert any("权限轴" in reason for reason in scan.report.reasons), scan.report.reasons
    # A 不受牵连：非绿只有 B 这一篇
    assert (
        _scan(
            db_session, client, settings, tenant_id=tenant_id, document_id=world.doc_a.id
        ).report.verdict
        is Verdict.OK
    )
    outcome = run_scan(db_session, client, settings=settings, tenant_id=tenant_id)
    counts = outcome.counts
    assert counts[Verdict.INCONCLUSIVE] == 1 and counts[Verdict.DRIFT] == 0
    assert counts[Verdict.OK] == len(outcome.scans) - 1
    # 交叉计数在 emptied 之后仍然对齐：租户总行数 == 逐文档读到的行数，没有面外残留
    assert outcome.index_total == outcome.index_rows_read == len(a_rows)


def test_the_narrow_read_returns_exactly_what_the_writer_wrote_on_the_server(
    db_session: Session, client: Any, store: _StubStorage, settings: Settings
) -> None:
    """新窄读的第一次真服务端复验：同谓词、同行数、ARRAY 原样往返、文档级谓词不漏。

    清单 17 那条只在 Lite 上过（「与 `read_indexed_acl_states` 同谓词同行数，仅字段多出两列」）。
    Lite 与 2.6.8 在 ARRAY 字段的回包上不必一致，所以这里断的是**服务端**的四件事：
    行集与 `chunk` 表逐一对上；`is_active` 全是真（EMBED 的放行结算在服务端落了列）；
    `acl_version` 与真相源的指纹相等；`principals` 往返既不丢元素也不掺进重复项。
    第四件尤其要紧——`acl_sync` 的 skip 判据与检索的主体过滤都按集合语义读那一列，
    一旦服务端把数组回成别的样子（去重、排序、类型变化），**对账与召回会同时变哑**。

    2026-12-11 在 `kb-p5-standalone-1`（milvus v2.6.8）实测：ARRAY 连**写入次序**都原样回
    （断言取的是 `tuple(...)` 相等而不是集合等，服务端若排序过就会红）。这条只作为读数记录，
    不作为判据依据——比较侧（`evaluation/reconcile.py`）仍按集合比，因为「服务端保序」是
    一个版本行为而不是契约，把它写进判据就等于让下一次升级替我们决定对账会不会漏报。
    """
    world = _build(db_session, client, store, settings)
    tenant_id = world.tenant.id
    truth = read_acl_index_state(db_session, tenant_id=tenant_id, document_id=world.doc_a.id)
    a_truth = read_document_chunk_truth(db_session, tenant_id=tenant_id, document_id=world.doc_a.id)
    b_truth = read_document_chunk_truth(db_session, tenant_id=tenant_id, document_id=world.doc_b.id)

    a_rows = _await_states(
        client,
        tenant_id=tenant_id,
        document_id=world.doc_a.id,
        expect=lambda rows: len(rows) == len(a_truth),
        saying="A 的行在起步时就该全部就位",
    )
    b_rows = _await_states(
        client,
        tenant_id=tenant_id,
        document_id=world.doc_b.id,
        expect=lambda rows: len(rows) == len(b_truth),
        saying="B 的行在起步时就该全部就位",
    )

    assert {row.chunk_id for row in a_rows} == {chunk.chunk_id for chunk in a_truth}
    assert all(row.is_active for row in a_rows), "放行后仍有行不可见：EMBED 的结算没落上"
    assert {row.acl_version for row in a_rows} == {truth.acl_version}
    assert all(tuple(row.principals) == truth.principals for row in a_rows), (
        "ARRAY 原样往返破了：索引回的主体与物化写进去的不是同一串同一序"
    )
    # 文档级谓词在服务端真生效：B 的行一条都不该混进 A 的读数里
    b_ids = {chunk.chunk_id for chunk in b_truth}
    assert b_ids.isdisjoint(row.chunk_id for row in a_rows)
    assert vc.count_chunks(client, collection=COLLECTION, tenant_id=tenant_id) == len(a_rows) + len(
        b_rows
    )


__all__: list[str] = []
